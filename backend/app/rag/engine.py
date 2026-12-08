"""Сборка RAG: контекстуализация диалога, семантический кэш, поиск фрагментов, веб-поиск MCP и потоковый ответ (design D1)."""
import asyncio
import logging
import time
from typing import Any, AsyncIterator, Protocol

from starlette.concurrency import run_in_threadpool

from ..config import Settings
from .prompt import build_messages, build_rewrite_messages, is_no_answer

log = logging.getLogger(__name__)

MAX_REWRITTEN_CHARS = 400


class Embedder(Protocol):
    ready: object
    error: str | None

    def encode(self, texts: list[str], max_length: int = 512): ...


class Store(Protocol):
    def search(self, dense, sparse, ready_ids, k, candidates, rrf_k) -> list[dict]: ...


class Llm(Protocol):
    def stream(self, messages: list[dict]) -> AsyncIterator[tuple[str, object]]: ...
    async def complete(self, messages: list[dict], temperature: float = 0.0, max_tokens: int = 100) -> str: ...
    async def health(self) -> str: ...


class WebSearch(Protocol):
    async def search(self, query: str) -> dict: ...


class SemanticCache(Protocol):
    def lookup(self, dense: list[float], threshold: float, now: float | None = None) -> dict | None: ...
    def put(self, question: str, dense: list[float], answer: str, sources: list[dict], ttl_s: int, now: float | None = None) -> None: ...
    def clear(self) -> int: ...
    def count(self) -> int: ...


MODES = ("course", "web")


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def _clean_rewritten(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    # Убираем возможный префикс вроде «Запрос:» и внешние кавычки
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    for prefix in ("Самостоятельный поисковый запрос:", "Поисковый запрос:", "Запрос:", "Вопрос:"):
        if first_line.lower().startswith(prefix.lower()):
            first_line = first_line[len(prefix):].strip()
    return first_line.strip('«»"\'').strip()


def _cache_sources(chunks: list[dict]) -> list[dict]:
    return [
        {
            "label": f"L{n}",
            "doc_id": c.get("doc_id"),
            "doc_title": c.get("doc_title"),
            "chunk_no": c.get("chunk_no"),
            "score": round(float(c.get("score", 0.0)), 6),
            "text": c.get("text", ""),
        }
        for n, c in enumerate(chunks, 1)
    ]


class RagEngine:
    def __init__(
        self,
        settings: Settings,
        embedder: Embedder,
        store: Store,
        llm: Llm,
        web: WebSearch | None = None,
        cache: SemanticCache | None = None,
    ):
        self.settings = settings
        self.embedder = embedder
        self.store = store
        self.llm = llm
        self.web = web
        self.cache = cache

    async def wait_embedder(self, timeout: float = 180) -> None:
        ok = await asyncio.to_thread(self.embedder.ready.wait, timeout)
        if not ok:
            raise RuntimeError("Модель эмбеддингов ещё загружается, попробуйте через минуту")
        if self.embedder.error:
            raise RuntimeError(f"Модель эмбеддингов недоступна: {self.embedder.error}")

    async def rewrite_query(
        self,
        question: str,
        history: list[tuple[str, str]] | None,
    ) -> tuple[str, str | None, int | None]:
        """Преобразует уточняющий вопрос в самостоятельный запрос по окну истории.

        На 1-й реплике (пустая история) LLM не вызывается: возвращает (question, None, None).
        При сбое, пустом или слишком длинном (> 400 симв.) ответе откатывается к исходному вопросу.
        """
        if not history or self.settings.dialog_history_turns <= 0:
            return question, None, None
        trimmed = history[-self.settings.dialog_history_turns :]
        messages = build_rewrite_messages(
            question,
            trimmed,
            max_answer_chars=self.settings.dialog_answer_chars,
        )
        t0 = time.perf_counter()
        try:
            raw = await self.llm.complete(messages, temperature=0.0, max_tokens=100)
            t_ms = _ms(t0)
        except Exception:  # noqa: BLE001
            log.warning("Сбой переформулирования вопроса, используется исходный текст", exc_info=True)
            return question, None, _ms(t0)

        cleaned = _clean_rewritten(raw)
        if not cleaned or len(cleaned) > MAX_REWRITTEN_CHARS:
            log.warning(
                "Некорректный результат переформулирования (len=%d), используется исходный текст",
                len(cleaned),
            )
            return question, None, t_ms
        return cleaned, cleaned, t_ms

    async def retrieve(self, question: str, ready_ids: list[int]) -> list[dict]:
        await self.wait_embedder()
        dense, sparse = await run_in_threadpool(self.embedder.encode, [question], 256)
        s = self.settings
        return await run_in_threadpool(
            self.store.search, dense[0], sparse[0], ready_ids, s.top_k, s.candidates, s.rrf_k
        )

    def stream_answer(
        self,
        question: str,
        chunks: list[dict],
        web: dict | None = None,
        mode: str = "course",
    ) -> AsyncIterator[tuple[str, object]]:
        return self.llm.stream(build_messages(question, chunks, web, mode))

    async def _search_web(self, question: str) -> dict:
        if self.web is None:
            return {
                "query": question,
                "status": "error",
                "results": [],
                "t_ms": 0,
                "error": "Веб-поиск не настроен",
                "tool": None,
            }
        return await self.web.search(question)

    async def answer_events(
        self,
        question: str,
        ready_ids: list[int],
        mode: str = "course",
        history: list[tuple[str, str]] | None = None,
        use_cache: bool = True,
        cache_threshold: float | None = None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """Общий конвейер для /api/ask и scripts/eval.py (design D1):
        1. Контекстуализация (если есть history) → standalone_query
        2. Один вызов embedder.encode([standalone_query])
        3. Проверка семантического кэша (только mode='course')
        4. При промахе: гибридный поиск (переиспользуя dense/sparse) + генерация + запись в кэш
        """
        t0 = time.perf_counter()
        standalone, rewritten_query, t_rewrite_ms = await self.rewrite_query(question, history)

        web_task: asyncio.Task | None = None
        if mode == "web":
            web_task = asyncio.create_task(self._search_web(standalone))
            yield "web_status", {"state": "searching"}

        try:
            t_search0 = time.perf_counter()
            await self.wait_embedder()
            dense_list, sparse_list = await run_in_threadpool(self.embedder.encode, [standalone], 256)
            dense, sparse = dense_list[0], sparse_list[0]

            cache_active = (
                mode == "course"
                and use_cache
                and self.cache is not None
                and self.settings.cache_enabled
            )
            if cache_active:
                thr = self.settings.cache_threshold if cache_threshold is None else cache_threshold
                hit = None
                try:
                    hit = await run_in_threadpool(self.cache.lookup, dense, thr)
                except Exception:  # noqa: BLE001
                    log.warning("Сбой поиска в семантическом кэше, продолжаю обычный RAG", exc_info=True)
                if hit is not None:
                    t_search = _ms(t_search0)
                    score = round(float(hit["score"]), 4)
                    yield "meta", {
                        "rewritten_query": rewritten_query,
                        "t_rewrite_ms": t_rewrite_ms,
                        "cache_hit": True,
                        "cache_score": score,
                    }
                    yield "sources", {"chunks": hit["sources"], "t_search_ms": t_search}
                    yield "token", hit["answer"]
                    yield "timings", {
                        "t_rewrite_ms": t_rewrite_ms,
                        "t_search_ms": t_search,
                        "t_mcp_ms": None,
                        "t_llm_ms": 0,
                        "t_total_ms": _ms(t0),
                    }
                    return

            yield "meta", {
                "rewritten_query": rewritten_query,
                "t_rewrite_ms": t_rewrite_ms,
                "cache_hit": False,
                "cache_score": None,
            }

            s = self.settings
            chunks = await run_in_threadpool(
                self.store.search, dense, sparse, ready_ids, s.top_k, s.candidates, s.rrf_k
            )
            t_search = _ms(t_search0)
            yield "sources", {"chunks": chunks, "t_search_ms": t_search}

            web = None
            if web_task is not None:
                web = await web_task
                yield "web_sources", web

            t1 = time.perf_counter()
            parts: list[str] = []
            async for kind, val in self.stream_answer(standalone, chunks, web, mode):
                if kind == "token":
                    parts.append(str(val))
                yield kind, val
            t_llm = _ms(t1)

            answer_text = "".join(parts).strip()
            if cache_active and answer_text and not is_no_answer(answer_text):
                try:
                    await run_in_threadpool(
                        self.cache.put,
                        standalone,
                        dense,
                        answer_text,
                        _cache_sources(chunks),
                        s.cache_ttl_s,
                    )
                except Exception:  # noqa: BLE001
                    log.warning("Не удалось сохранить ответ в семантический кэш", exc_info=True)

            yield "timings", {
                "t_rewrite_ms": t_rewrite_ms,
                "t_search_ms": t_search,
                "t_mcp_ms": web["t_ms"] if web else None,
                "t_llm_ms": t_llm,
                "t_total_ms": _ms(t0),
            }
        finally:
            if web_task is not None and not web_task.done():
                web_task.cancel()
