"""Юнит-тесты контрольных наборов и расчёта метрик ЛР 8 в scripts/eval.py (задачи 5.1–5.2)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import eval as ev  # noqa: E402

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def test_questions_dialogs_csv_valid():
    rows = ev.read_dialog_questions(SCRIPTS_DIR / "questions_dialogs.csv")
    dialogs = {r["dialog_id"] for r in rows}
    assert len(dialogs) >= 5
    assert any(r["type"] == "isolation" for r in rows)
    assert any(r["type"] == "followup" for r in rows)
    for r in rows:
        assert r["question"].strip() and r["reference"].strip()


def test_questions_cache_csv_valid():
    rows = ev.read_cache_questions(SCRIPTS_DIR / "questions_cache.csv")
    groups = [r["group"] for r in rows]
    assert groups.count("seed") >= 8
    assert groups.count("paraphrase") >= 8
    assert groups.count("contrast") >= 8
    for r in rows:
        assert r["expected_hit"] in ("0", "1")
        if r["group"] == "paraphrase":
            assert r["expected_hit"] == "1"
        if r["group"] == "contrast":
            assert r["expected_hit"] == "0"


def test_summarize_dialog_rows(tmp_path):
    csv_text = (
        "dialog_id;turn;type;memory;question;rewritten_query;t_rewrite;t_total;llm_calls;correct\n"
        "d1;1;initial;on;q1;; ;1.00;1;1\n"
        "d1;2;followup;on;q2;q2_rw;0.20;1.40;2;1\n"
        "d1;3;followup;on;q3;q3_rw;0.30;1.50;2;0.5\n"
    )
    p = tmp_path / "dialogs.csv"
    p.write_bytes(csv_text.encode("utf-8-sig"))
    s = ev.summarize_dialog_rows(ev.read_csv(p))
    assert s["memory"] == "on"
    assert s["n"] == 3
    assert s["dialogs"] == 1
    assert s["acc_all"] == pytest.approx((1 + 1 + 0.5) / 3)
    assert s["acc_initial"] == pytest.approx(1.0)
    assert s["acc_followup"] == pytest.approx(0.75)
    assert s["rewrites"] == 2
    assert s["avg_t_rewrite"] == pytest.approx(0.25)
    assert s["avg_t_total"] == pytest.approx((1.0 + 1.4 + 1.5) / 3)
    assert s["total_llm_calls"] == 5


def test_summarize_cache_rows(tmp_path):
    csv_text = (
        "id;group;pair_id;threshold;expected_hit;question;cache_hit;cache_score;t_total\n"
        "1;seed;p1;0.93;0;q1;0;;1.20\n"
        "2;seed;p2;0.93;0;q2;0;;1.00\n"
        "3;paraphrase;p1;0.93;1;q1p;1;0.96;0.10\n"
        "4;paraphrase;p2;0.93;1;q2p;0;;1.10\n"
        "5;contrast;p1;0.93;0;q1c;1;0.94;0.10\n"
        "6;contrast;p2;0.93;0;q2c;0;;1.10\n"
    )
    p = tmp_path / "cache.csv"
    p.write_bytes(csv_text.encode("utf-8-sig"))
    s = ev.summarize_cache_rows(ev.read_csv(p))
    assert s["threshold"] == pytest.approx(0.93)
    assert s["n_seed"] == 2
    assert s["n_paraphrase"] == 2
    assert s["n_contrast"] == 2
    assert s["paraphrase_hits"] == 1
    assert s["hit_rate"] == pytest.approx(0.5)
    assert s["false_positives"] == 1
    assert s["fp_rate"] == pytest.approx(0.5)
    assert s["avg_t_miss"] == pytest.approx(1.1)
    assert s["avg_t_hit"] == pytest.approx(0.1)
    assert s["speedup"] == pytest.approx(11.0)
