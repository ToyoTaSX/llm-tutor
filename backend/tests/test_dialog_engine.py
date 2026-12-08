"""Юнит-тесты промпта переформулирования и конвейера RagEngine (задачи 2.1–2.2)."""
import asyncio

from app.config import Settings
from app.rag.engine import RagEngine
from app.rag.prompt import NO_ANSWER_PHRASE, SYSTEM_PROMPT_REWRITE, build_rewrite_messages
from tests.conftest import FakeEmbedder, FakeLLM, FakeSemanticCache, FakeStore, FakeWebSearcher


def _run(coro):
    return asyncio.run(coro)


def _make_engine(**settings_kw):
    emb = FakeEmbedder()
    emb.load()
    store = FakeStore()
    store.upsert_chunks(
        1,
        "Лекция 1",
        0,
        ["Токен — это кусочек текста, с которым работает модель. Трансформер использует внимание."],
        [[1.0]],
        [None],
    )
    llm = FakeLLM()
    web = FakeWebSearcher()
    cache = FakeSemanticCache()
    s = Settings(jwt_secret="test", **settings_kw)
    return RagEngine(s, emb, store, llm, web=web, cache=cache), emb, store, llm, web, cache


def test_build_rewrite_messages_window_and_truncation():
    history = [
        ("q1", "a1 " + "x" * 500),
        ("q2", "a2 short"),
        ("q3", "a3 short"),
        ("q4", "a4 " + "y" * 500),
    ]
    msgs = build_rewrite_messages("а почему?", history, max_answer_chars=50, max_turns=2)
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == SYSTEM_PROMPT_REWRITE
    user = msgs[1]["content"]
    assert "q1" not in user and "q2" not in user
    assert "q3" in user and "q4" in user
    assert "а почему?" in user
    assert "y" * 60 not in user
    assert "…" in user


def test_rewrite_query_first_turn_and_fallbacks():
    engine, _emb, _store, llm, _web, _cache = _make_engine()

    # 1-й вопрос без истории — LLM не вызывается
    standalone, rewritten, t_ms = _run(engine.rewrite_query("Что такое токен?", None))
    assert standalone == "Что такое токен?"
    assert rewritten is None
    assert t_ms is None
    assert llm.complete_calls == 0

    # Уточняющий вопрос с историей — вызывается LLM
    llm.rewrite_response = "Почему токен используется в языковых моделях?"
    standalone, rewritten, t_ms = _run(engine.rewrite_query("а почему?", [("Что такое токен?", "Кусочек текста.")]))
    assert standalone == "Почему токен используется в языковых моделях?"
    assert rewritten == standalone
    assert t_ms is not None
    assert llm.complete_calls == 1

    # Fallback при пустом ответе
    llm.rewrite_response = "   "
    standalone, rewritten, _ = _run(engine.rewrite_query("а зачем?", [("q", "a")]))
    assert standalone == "а зачем?"
    assert rewritten is None

    # Fallback при слишком длинном ответе (>400 символов — модель начала отвечать)
    llm.rewrite_response = "Длинный ответ " * 40
    standalone, rewritten, _ = _run(engine.rewrite_query("а зачем?", [("q", "a")]))
    assert standalone == "а зачем?"
    assert rewritten is None

    # Fallback при ошибке LLM
    llm.rewrite_fail = True
    standalone, rewritten, _ = _run(engine.rewrite_query("а зачем?", [("q", "a")]))
    assert standalone == "а зачем?"
    assert rewritten is None


async def _collect(agen):
    out = []
    async for ev in agen:
        out.append(ev)
    return out


def test_engine_pipeline_cache_hit_miss_rewrite_web_and_no_answer():
    engine, emb, _store, llm, _web, cache = _make_engine()

    # 1. Первый вопрос (miss) -> один вызов embedder.encode, 1 вызов llm.stream, запись в кэш
    evs1 = _run(_collect(engine.answer_events("Что такое токен?", [1], mode="course")))
    meta1 = dict(evs1)["meta"]
    assert meta1["rewritten_query"] is None
    assert meta1["t_rewrite_ms"] is None
    assert meta1["cache_hit"] is False
    assert emb.calls == 1
    assert llm.complete_calls == 0
    assert llm.stream_calls == 1
    assert cache.count() == 1

    # 2. Повторный вопрос (hit) -> без llm.stream, t_llm_ms == 0, cache_hit == True
    evs2 = _run(_collect(engine.answer_events("Что такое токен?", [1], mode="course")))
    meta2 = dict(evs2)["meta"]
    timings2 = dict(evs2)["timings"]
    tokens2 = "".join(v for k, v in evs2 if k == "token")
    assert meta2["cache_hit"] is True
    assert meta2["cache_score"] >= 0.99
    assert timings2["t_llm_ms"] == 0
    assert "Токен" in tokens2
    assert llm.stream_calls == 1  # не выросло!
    assert emb.calls == 2

    # 3. Уточняющий вопрос с историей -> переформулируется и попадает в тот же кэш!
    llm.rewrite_response = "Что такое токен?"
    evs3 = _run(
        _collect(
            engine.answer_events(
                "а это что?",
                [1],
                mode="course",
                history=[("Расскажи про токены", "Токены — кусочки текста.")],
            )
        )
    )
    meta3 = dict(evs3)["meta"]
    assert meta3["rewritten_query"] == "Что такое токен?"
    assert meta3["t_rewrite_ms"] is not None
    assert meta3["cache_hit"] is True
    assert llm.complete_calls == 1
    assert llm.stream_calls == 1

    # 4. Режим web не опрашивает и не пополняет кэш
    cache_before = cache.count()
    evs4 = _run(_collect(engine.answer_events("Что такое токен?", [1], mode="web")))
    meta4 = dict(evs4)["meta"]
    assert meta4["cache_hit"] is False
    assert llm.stream_calls == 2
    assert cache.count() == cache_before

    # 5. Ответ no_answer не кэшируется
    llm.answer = f"{NO_ANSWER_PHRASE}."
    evs5 = _run(_collect(engine.answer_events("Как варить борщ?", [1], mode="course")))
    assert dict(evs5)["meta"]["cache_hit"] is False
    assert cache.count() == cache_before
