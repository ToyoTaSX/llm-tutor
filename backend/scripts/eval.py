"""Прогон контрольных наборов через тот же конвейер, что и приложение (spec quality-eval, design D7, D11).

Запуск (из корня проекта, при работающем docker compose):
    # ЛР 7: режимы course / web
    docker compose exec backend python scripts/eval.py --mode course
    docker compose exec backend python scripts/eval.py --mode web --questions scripts/questions_web.csv
    docker compose exec backend python scripts/eval.py --summarize /data/eval/results_course_….csv /data/eval/results_web_….csv

    # ЛР 8: диалоговая память (Вариант Г)
    docker compose exec backend python scripts/eval.py --eval-dialogs --no-memory --out /data/eval/lab8
    docker compose exec backend python scripts/eval.py --eval-dialogs --out /data/eval/lab8
    docker compose exec backend python scripts/eval.py --summarize-dialogs /data/eval/lab8/results_dialogs_*.csv

    # ЛР 8: семантический кэш (Вариант В)
    docker compose exec backend python scripts/eval.py --eval-cache --thresholds 0.88,0.91,0.93,0.95 --out /data/eval/lab8
    docker compose exec backend python scripts/eval.py --summarize-cache /data/eval/lab8/results_cache_*.csv

Результат: CSV (UTF-8 с BOM, разделитель «;», открывается в Excel) и сводка в консоли.
"""
import argparse
import asyncio
import csv
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIELDS = [
    "id", "type", "question", "reference", "allowed_sources", "checked_at", "mode", "answer",
    "lecture_sources", "cited", "web_status", "web_urls", "t_mcp", "t_search", "t_llm", "t_total", "no_answer",
    "correct", "citation_ok", "abstained",
]

DIALOG_FIELDS = [
    "dialog_id", "turn", "type", "memory", "question", "rewritten_query", "reference", "answer",
    "lecture_sources", "cited", "t_rewrite", "t_search", "t_llm", "t_total", "llm_calls", "no_answer", "correct",
]

CACHE_FIELDS = [
    "id", "group", "pair_id", "threshold", "expected_hit", "question", "reference", "answer",
    "cache_hit", "cache_score", "t_search", "t_llm", "t_total", "no_answer",
]


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise SystemExit("Не удалось определить кодировку CSV (нужна UTF-8 или Windows-1251)")


def read_csv(path: Path) -> list[dict]:
    text = _decode(path.read_bytes())
    first = text.splitlines()[0]
    delim = ";" if first.count(";") >= first.count(",") else ","
    return list(csv.DictReader(text.splitlines(), delimiter=delim))


def read_questions(path: Path) -> list[dict]:
    rows = read_csv(path)
    need = {"id", "type", "question", "reference"}
    if not rows or not need <= set(rows[0]):
        raise SystemExit(f"В {path} нужны колонки: id; type; question; reference [; allowed_sources; checked_at]")
    return [r for r in rows if (r.get("question") or "").strip()]


def read_dialog_questions(path: Path) -> list[dict]:
    rows = read_csv(path)
    need = {"dialog_id", "turn", "type", "question", "reference"}
    if not rows or not need <= set(rows[0]):
        raise SystemExit(f"В {path} нужны колонки: dialog_id; turn; type; question; reference")
    return [r for r in rows if (r.get("question") or "").strip()]


def read_cache_questions(path: Path) -> list[dict]:
    rows = read_csv(path)
    need = {"id", "group", "pair_id", "expected_hit", "question", "reference"}
    if not rows or not need <= set(rows[0]):
        raise SystemExit(f"В {path} нужны колонки: id; group; pair_id; expected_hit; question; reference")
    return [r for r in rows if (r.get("question") or "").strip()]


# ---------- сводки ----------

def _num(v) -> float | None:
    v = (str(v) if v is not None else "").strip().replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def _mean(xs: list[float]) -> float | None:
    return statistics.mean(xs) if xs else None


def _fmt(v, kind="f") -> str:
    if v is None:
        return "—"
    return f"{v:.0%}" if kind == "%" else f"{v:.2f}"


def summarize_rows(rows: list[dict]) -> dict:
    """Строка сравнительной таблицы ЛР7 по одному файлу результатов."""
    def acc(rs):
        return _mean([c for c in (_num(r.get("correct")) for r in rs) if c is not None])

    traps = [r for r in rows if r.get("type") == "trap"]
    cit = [c for c in (_num(r.get("citation_ok")) for r in rows) if c is not None]
    mcp = [t for t in (_num(r.get("t_mcp")) for r in rows) if t is not None]
    return {
        "mode": (rows[0].get("mode") if rows else "") or "",
        "n": len(rows),
        "acc_all": acc(rows),
        "acc_course": acc([r for r in rows if r.get("type") == "course"]),
        "acc_web": acc([r for r in rows if r.get("type") == "web"]),
        "traps_passed": sum(1 for r in traps if _num(r.get("abstained")) == 1),
        "traps_total": len(traps),
        "citation_ok_share": _mean(cit),
        "avg_t_mcp": _mean(mcp),
        "avg_t_total": _mean([t for t in (_num(r.get("t_total")) for r in rows) if t is not None]),
        "mcp_statuses": dict(Counter(r.get("web_status") for r in rows if r.get("web_status"))),
    }


def summarize_dialog_rows(rows: list[dict]) -> dict:
    """Сводка по результатам прогона диалоговых цепочек (ЛР 8, Вариант Г)."""
    def acc(rs):
        return _mean([c for c in (_num(r.get("correct")) for r in rs) if c is not None])

    t_rew = [t for t in (_num(r.get("t_rewrite")) for r in rows) if t is not None]
    t_tot = [t for t in (_num(r.get("t_total")) for r in rows) if t is not None]
    calls = [int(_num(r.get("llm_calls")) or 0) for r in rows]
    rewrites = sum(1 for r in rows if (r.get("rewritten_query") or "").strip())
    return {
        "memory": (rows[0].get("memory") if rows else "") or "",
        "n": len(rows),
        "dialogs": len({r.get("dialog_id") for r in rows if r.get("dialog_id")}),
        "acc_all": acc(rows),
        "acc_initial": acc([r for r in rows if r.get("type") == "initial"]),
        "acc_followup": acc([r for r in rows if r.get("type") == "followup"]),
        "rewrites": rewrites,
        "avg_t_rewrite": _mean(t_rew),
        "avg_t_total": _mean(t_tot),
        "total_llm_calls": sum(calls),
    }


def summarize_cache_rows(rows: list[dict]) -> dict:
    """Сводка по результатам прогона семантического кэша (ЛР 8, Вариант В)."""
    seed = [r for r in rows if r.get("group") == "seed"]
    para = [r for r in rows if r.get("group") == "paraphrase"]
    cont = [r for r in rows if r.get("group") == "contrast"]

    def is_hit(r) -> bool:
        return str(r.get("cache_hit", "")).strip().lower() in ("1", "true", "yes")

    para_hits = sum(1 for r in para if is_hit(r))
    false_pos = sum(1 for r in cont if is_hit(r))
    t_miss = [t for r in rows if not is_hit(r) for t in [_num(r.get("t_total"))] if t is not None]
    t_hit = [t for r in rows if is_hit(r) for t in [_num(r.get("t_total"))] if t is not None]
    avg_miss = _mean(t_miss)
    avg_hit = _mean(t_hit)
    speedup = (avg_miss / avg_hit) if (avg_miss and avg_hit and avg_hit > 0) else None

    return {
        "threshold": _num(rows[0].get("threshold")) if rows else None,
        "n_seed": len(seed),
        "n_paraphrase": len(para),
        "n_contrast": len(cont),
        "paraphrase_hits": para_hits,
        "hit_rate": (para_hits / len(para)) if para else None,
        "false_positives": false_pos,
        "fp_rate": (false_pos / len(cont)) if cont else None,
        "avg_t_miss": avg_miss,
        "avg_t_hit": avg_hit,
        "speedup": speedup,
    }


def print_summary(paths: list[Path]) -> None:
    print("| Конфигурация | Точность всего | Точность course | Точность web | Ловушки пройдены | "
          "Доля citation_ok = 1 | Среднее время MCP, с | Среднее полное время, с |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for p in paths:
        s = summarize_rows(read_csv(p))
        name = {"course": "Только курс", "web": "Курс + интернет"}.get(s["mode"], s["mode"] or p.name)
        print(f"| {name} | {_fmt(s['acc_all'])} | {_fmt(s['acc_course'])} | {_fmt(s['acc_web'])} | "
              f"{s['traps_passed']}/{s['traps_total']} | {_fmt(s['citation_ok_share'], '%')} | "
              f"{_fmt(s['avg_t_mcp']) if s['mode'] == 'web' else '—'} | {_fmt(s['avg_t_total'])} |")
    for p in paths:
        s = summarize_rows(read_csv(p))
        if s["mcp_statuses"]:
            print(f"{p.name}: статусы MCP {s['mcp_statuses']}")


def print_dialog_summary(paths: list[Path]) -> None:
    print("| Конфигурация | Реплик | Точность всего | Точность 1-х | Точность уточнений | "
          "Переформулирований | Средн. rewrite, с | Средн. всего, с | Вызовов LLM |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for p in paths:
        s = summarize_dialog_rows(read_csv(p))
        name = {"on": "С диалоговой памятью", "off": "Без памяти (база)"}.get(s["memory"], s["memory"] or p.name)
        print(
            f"| {name} | {s['n']} | {_fmt(s['acc_all'])} | {_fmt(s['acc_initial'])} | "
            f"{_fmt(s['acc_followup'])} | {s['rewrites']} | {_fmt(s['avg_t_rewrite'])} | "
            f"{_fmt(s['avg_t_total'])} | {s['total_llm_calls']} |"
        )


def print_cache_summary(paths: list[Path]) -> None:
    print("| Порог | Hit rate (перефразировки) | Ложные попадания (контраст) | "
          "Средн. MISS, с | Средн. HIT, с | Ускорение |")
    print("|---:|---:|---:|---:|---:|---:|")
    for p in paths:
        s = summarize_cache_rows(read_csv(p))
        thr = _fmt(s["threshold"])
        hr = f"{_fmt(s['hit_rate'], '%')} ({s['paraphrase_hits']}/{s['n_paraphrase']})" if s["n_paraphrase"] else "—"
        fp = f"{_fmt(s['fp_rate'], '%')} ({s['false_positives']}/{s['n_contrast']})" if s["n_contrast"] else "—"
        sp = f"{s['speedup']:.1f}×" if s["speedup"] is not None else "—"
        print(f"| {thr} | {hr} | {fp} | {_fmt(s['avg_t_miss'])} | {_fmt(s['avg_t_hit'])} | {sp} |")


# ---------- вспомогательная сборка движка ----------

def _build_engine(cache_collection: str | None = None):
    from sqlalchemy import select

    from app.config import load_settings
    from app.db import make_sessionmaker
    from app.models import Document
    from app.rag.cache import QdrantSemanticCache
    from app.rag.embedder import BgeM3Embedder
    from app.rag.engine import RagEngine
    from app.rag.llm import LlamaClient
    from app.rag.mcp_search import WebSearcher, install_secret_mask
    from app.rag.store import QdrantStore

    s = load_settings()
    install_secret_mask(s.mcp_api_key)
    sm = make_sessionmaker(s.data_dir / "app.db")
    with sm() as db:
        ready_ids = list(db.scalars(select(Document.id).where(Document.status == "ready")))
    if not ready_ids:
        raise SystemExit("Нет проиндексированных документов")

    emb = BgeM3Embedder(s.emb_model_path, s.emb_device, s.emb_batch)
    emb.load()
    if emb.error:
        raise SystemExit(emb.error)

    cache = None
    if cache_collection is not None:
        cache = QdrantSemanticCache(s.qdrant_url, cache_collection)
        cache.ensure_collection()

    engine = RagEngine(
        s,
        emb,
        QdrantStore(s.qdrant_url, s.collection),
        LlamaClient(s.llm_url, s.temperature, s.max_tokens),
        WebSearcher.from_settings(s),
        cache=cache,
    )
    return s, ready_ids, engine, cache


# ---------- прогоны ----------

async def run(questions: Path, mode: str, out_dir: Path) -> Path:
    from app.components_util import cited_labels
    from app.rag.prompt import is_no_answer

    _s, ready_ids, engine, _cache = _build_engine(cache_collection=None)

    rows = []
    for q in read_questions(questions):  # строго последовательно
        chunks, web, parts, tm = [], None, [], {}
        async for kind, val in engine.answer_events(q["question"], ready_ids, mode, use_cache=False):
            if kind == "sources":
                chunks = val["chunks"]
            elif kind == "web_sources":
                web = val
            elif kind == "token":
                parts.append(val)
            elif kind == "timings":
                tm = val
        answer = "".join(parts).strip()
        known = {f"L{n}" for n in range(1, len(chunks) + 1)} | {r["label"] for r in (web or {}).get("results", [])}
        cited = sorted(cited_labels(answer) & known, key=lambda x: (x[0], int(x[1:])))
        sec = lambda ms: "" if ms is None else f"{ms / 1000:.2f}"  # noqa: E731
        rows.append({
            "id": q["id"], "type": q["type"], "question": q["question"], "reference": q["reference"],
            "allowed_sources": q.get("allowed_sources", ""), "checked_at": q.get("checked_at", ""),
            "mode": mode, "answer": answer,
            "lecture_sources": ", ".join(f"[L{n}] {c['doc_title']}#{c['chunk_no']}" for n, c in enumerate(chunks, 1)),
            "cited": ",".join(cited),
            "web_status": (web or {}).get("status", ""),
            "web_urls": " ".join(f"[{r['label']}] {r['url']}" for r in (web or {}).get("results", [])),
            "t_mcp": sec(tm.get("t_mcp_ms")), "t_search": sec(tm.get("t_search_ms")),
            "t_llm": sec(tm.get("t_llm_ms")), "t_total": sec(tm.get("t_total_ms")),
            "no_answer": int(mode == "course" and is_no_answer(answer)),
            "correct": "", "citation_ok": "", "abstained": "",
        })
        print(f"[{q['id']}/{q['type']}] web={rows[-1]['web_status'] or '-'} cited={cited or '-'} "
              f"t={rows[-1]['t_total']}s {answer[:90]!r}", flush=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"results_{mode}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    s_ = summarize_rows(rows)
    print(f"\nСохранено: {out}")
    print(f"режим: {mode}; вопросов: {len(rows)}; со ссылками: {sum(1 for r in rows if r['cited'])}; "
          f"«тема не разбиралась»: {sum(r['no_answer'] for r in rows)}; среднее полное время: "
          f"{_fmt(s_['avg_t_total'])} с; среднее MCP: {_fmt(s_['avg_t_mcp'])} с; статусы MCP: {s_['mcp_statuses'] or '—'}")
    return out


async def run_dialogs(questions: Path, out_dir: Path, use_memory: bool = True) -> Path:
    from app.components_util import cited_labels
    from app.rag.prompt import is_no_answer

    s, ready_ids, engine, _cache = _build_engine(cache_collection=None)
    items = read_dialog_questions(questions)

    histories: dict[str, list[tuple[str, str]]] = {}
    rows = []
    sec = lambda ms: "" if ms is None else f"{ms / 1000:.2f}"  # noqa: E731

    for q in items:
        did = q["dialog_id"]
        hist = histories.get(did, []) if use_memory else None
        chunks, parts, tm, meta = [], [], {}, {}
        async for kind, val in engine.answer_events(
            q["question"], ready_ids, mode="course", history=hist, use_cache=False
        ):
            if kind == "meta":
                meta = val
            elif kind == "sources":
                chunks = val["chunks"]
            elif kind == "token":
                parts.append(val)
            elif kind == "timings":
                tm = val
        answer = "".join(parts).strip()
        if use_memory:
            histories.setdefault(did, []).append((q["question"], answer))
            histories[did] = histories[did][-s.dialog_history_turns :]

        known = {f"L{n}" for n in range(1, len(chunks) + 1)}
        cited = sorted(cited_labels(answer) & known, key=lambda x: (x[0], int(x[1:])))
        llm_calls = 1 + (1 if meta.get("t_rewrite_ms") is not None else 0)
        rows.append({
            "dialog_id": did,
            "turn": q["turn"],
            "type": q["type"],
            "memory": "on" if use_memory else "off",
            "question": q["question"],
            "rewritten_query": meta.get("rewritten_query") or "",
            "reference": q["reference"],
            "answer": answer,
            "lecture_sources": ", ".join(f"[L{n}] {c['doc_title']}#{c['chunk_no']}" for n, c in enumerate(chunks, 1)),
            "cited": ",".join(cited),
            "t_rewrite": sec(meta.get("t_rewrite_ms")),
            "t_search": sec(tm.get("t_search_ms")),
            "t_llm": sec(tm.get("t_llm_ms")),
            "t_total": sec(tm.get("t_total_ms")),
            "llm_calls": llm_calls,
            "no_answer": int(is_no_answer(answer)),
            "correct": "",
        })
        rw = f" -> {meta['rewritten_query']!r}" if meta.get("rewritten_query") else ""
        print(f"[{did}#{q['turn']}/{q['type']}] t={rows[-1]['t_total']}s calls={llm_calls}{rw} | {answer[:80]!r}", flush=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    tag = "memory" if use_memory else "nomem"
    out = out_dir / f"results_dialogs_{tag}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DIALOG_FIELDS, delimiter=";")
        w.writeheader()
        w.writerows(rows)
    print(f"\nСохранено: {out}")
    print_dialog_summary([out])
    return out


async def run_cache(questions: Path, out_dir: Path, thresholds: list[float], check_ttl: bool = False) -> list[Path]:
    from app.rag.prompt import is_no_answer

    s, ready_ids, engine, cache = _build_engine(cache_collection=f"{s_eval_prefix(questions)}")
    assert cache is not None
    items = read_cache_questions(questions)
    out_dir.mkdir(parents=True, exist_ok=True)
    sec = lambda ms: "" if ms is None else f"{ms / 1000:.3f}"  # noqa: E731
    paths: list[Path] = []

    for thr in thresholds:
        cache.clear()
        rows = []
        print(f"\n=== Семантический кэш: threshold={thr:.2f} ===", flush=True)
        for q in items:
            parts, tm, meta = [], {}, {}
            async for kind, val in engine.answer_events(
                q["question"], ready_ids, mode="course", use_cache=True, cache_threshold=thr
            ):
                if kind == "meta":
                    meta = val
                elif kind == "token":
                    parts.append(val)
                elif kind == "timings":
                    tm = val
            answer = "".join(parts).strip()
            hit = bool(meta.get("cache_hit", False))
            score = meta.get("cache_score")
            rows.append({
                "id": q["id"],
                "group": q["group"],
                "pair_id": q["pair_id"],
                "threshold": f"{thr:.2f}",
                "expected_hit": q["expected_hit"],
                "question": q["question"],
                "reference": q["reference"],
                "answer": answer,
                "cache_hit": int(hit),
                "cache_score": f"{score:.4f}" if score is not None else "",
                "t_search": sec(tm.get("t_search_ms")),
                "t_llm": sec(tm.get("t_llm_ms")),
                "t_total": sec(tm.get("t_total_ms")),
                "no_answer": int(is_no_answer(answer)),
            })
            flag = f"HIT ({score:.3f})" if hit and score is not None else "MISS"
            print(f"[{q['id']}/{q['group']}/{q['pair_id']}] {flag:12s} t={rows[-1]['t_total']}s {q['question'][:60]}", flush=True)

        out = out_dir / f"results_cache_t{int(round(thr * 100))}_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        with out.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CACHE_FIELDS, delimiter=";")
            w.writeheader()
            w.writerows(rows)
        paths.append(out)
        print(f"Сохранено: {out}")

    print("\nСводная таблица по порогам:")
    print_cache_summary(paths)

    if check_ttl:
        print("\n=== Проверка TTL и очистки кэша ===")
        cache.clear()
        orig_ttl = s.cache_ttl_s
        s.cache_ttl_s = 2
        q_test = items[0]["question"]
        try:
            # 1. Запись с TTL=2s
            async for _ in engine.answer_events(q_test, ready_ids, mode="course", use_cache=True, cache_threshold=0.90):
                pass
            assert cache.count() == 1
            # 2. Сразу -> HIT
            meta_hit = {}
            async for k, v in engine.answer_events(q_test, ready_ids, mode="course", use_cache=True, cache_threshold=0.90):
                if k == "meta":
                    meta_hit = v
            print(f"TTL=2s сразу после записи: cache_hit={meta_hit.get('cache_hit')} (ожидается True)")
            # 3. Через 2.5с -> MISS
            await asyncio.sleep(2.5)
            meta_exp = {}
            async for k, v in engine.answer_events(q_test, ready_ids, mode="course", use_cache=True, cache_threshold=0.90):
                if k == "meta":
                    meta_exp = v
            print(f"TTL=2s спустя 2.5 с:       cache_hit={meta_exp.get('cache_hit')} (ожидается False)")
            # 4. Очистка кэша -> entries == 0
            cleared = cache.clear()
            print(f"После clear():             cleared={cleared}, entries={cache.count()} (ожидается 0)")
        finally:
            s.cache_ttl_s = orig_ttl

    # Удаляем временную тестовую коллекцию, чтобы не засорять Qdrant
    try:
        cache.client.delete_collection(cache.collection)
    except Exception:  # noqa: BLE001
        pass
    return paths


def s_eval_prefix(_questions: Path) -> str:
    return "semantic_cache_eval"


def main() -> None:
    p = argparse.ArgumentParser(description="Прогон контрольных наборов и сводка по результатам")
    p.add_argument("--questions", default=None)
    p.add_argument("--mode", choices=["course", "web"], default="course")
    p.add_argument("--out", default="/data/eval")
    p.add_argument("--summarize", nargs="+", metavar="CSV", help="сводка ЛР 7 по размеченным CSV")
    p.add_argument("--eval-dialogs", action="store_true", help="прогон диалоговых цепочек (ЛР 8, Вариант Г)")
    p.add_argument("--no-memory", action="store_true", help="отключить диалоговую память (базовая линия)")
    p.add_argument("--summarize-dialogs", nargs="+", metavar="CSV", help="сводка по диалоговым CSV")
    p.add_argument("--eval-cache", action="store_true", help="прогон набора семантического кэша (ЛР 8, Вариант В)")
    p.add_argument("--threshold", type=float, default=0.93, help="порог сходства кэша")
    p.add_argument("--thresholds", default="", help="список порогов через запятую, например 0.88,0.91,0.93,0.95")
    p.add_argument("--check-ttl", action="store_true", help="дополнительно проверить истечение TTL и clear()")
    p.add_argument("--summarize-cache", nargs="+", metavar="CSV", help="сводка по CSV семантического кэша")
    a = p.parse_args()

    if a.summarize:
        print_summary([Path(x) for x in a.summarize])
        return
    if a.summarize_dialogs:
        print_dialog_summary([Path(x) for x in a.summarize_dialogs])
        return
    if a.summarize_cache:
        print_cache_summary([Path(x) for x in a.summarize_cache])
        return

    if a.eval_dialogs:
        q_path = Path(a.questions) if a.questions else Path(__file__).with_name("questions_dialogs.csv")
        asyncio.run(run_dialogs(q_path, Path(a.out), use_memory=not a.no_memory))
        return

    if a.eval_cache:
        q_path = Path(a.questions) if a.questions else Path(__file__).with_name("questions_cache.csv")
        if a.thresholds.strip():
            thresholds = [float(x.strip()) for x in a.thresholds.split(",") if x.strip()]
        else:
            thresholds = [a.threshold]
        asyncio.run(run_cache(q_path, Path(a.out), thresholds=thresholds, check_ttl=a.check_ttl))
        return

    q_path = Path(a.questions) if a.questions else Path(__file__).with_name("questions.csv")
    asyncio.run(run(q_path, a.mode, Path(a.out)))


if __name__ == "__main__":
    main()
