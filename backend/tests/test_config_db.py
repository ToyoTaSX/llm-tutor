import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.config import Settings, load_settings
from app.db import make_sessionmaker
from app.models import Dialog, QaLog, User


def test_settings_require_secret(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(ValidationError):
        Settings()
    monkeypatch.setenv("JWT_SECRET", "   ")
    with pytest.raises(SystemExit) as e:
        load_settings()
    assert "JWT_SECRET" in str(e.value)


def test_lecturer_role_normalized():
    s = Settings(jwt_secret="x", lecturer_logins=" Ivanov , petrova,,")
    assert s.role_for(" IVANOV ") == "lecturer"
    assert s.role_for("petrova") == "lecturer"
    assert s.role_for("student1") == "student"


def test_schema_and_rating_check(tmp_path):
    sm = make_sessionmaker(tmp_path / "app.db")
    with sm() as db:
        u = User(login="a", password_hash="h")
        db.add(u)
        db.commit()
        db.add(QaLog(user_id=u.id, question="q", answer="a", rating=5))
        db.commit()
        for bad in (0, 6):
            db.add(QaLog(user_id=u.id, question="q", answer="a", rating=bad))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()


def test_dialog_and_cache_settings_defaults_and_env(monkeypatch):
    for k in (
        "DIALOG_HISTORY_TURNS",
        "DIALOG_ANSWER_CHARS",
        "CACHE_ENABLED",
        "CACHE_THRESHOLD",
        "CACHE_TTL_S",
        "CACHE_COLLECTION",
    ):
        monkeypatch.delenv(k, raising=False)
    s = Settings(jwt_secret="x")
    assert s.dialog_history_turns == 3
    assert s.dialog_answer_chars == 350
    assert s.cache_enabled is True
    assert s.cache_threshold == pytest.approx(0.93)
    assert s.cache_ttl_s == 86400
    assert s.cache_collection == "semantic_cache"

    monkeypatch.setenv("DIALOG_HISTORY_TURNS", "5")
    monkeypatch.setenv("DIALOG_ANSWER_CHARS", "500")
    monkeypatch.setenv("CACHE_ENABLED", "false")
    monkeypatch.setenv("CACHE_THRESHOLD", "0.95")
    monkeypatch.setenv("CACHE_TTL_S", "3600")
    monkeypatch.setenv("CACHE_COLLECTION", "custom_cache")
    s2 = Settings(jwt_secret="x")
    assert s2.dialog_history_turns == 5
    assert s2.dialog_answer_chars == 500
    assert s2.cache_enabled is False
    assert s2.cache_threshold == pytest.approx(0.95)
    assert s2.cache_ttl_s == 3600
    assert s2.cache_collection == "custom_cache"


def test_dialog_cascade_delete_qa_log(tmp_path):
    sm = make_sessionmaker(tmp_path / "app.db")
    with sm() as db:
        u = User(login="u1", password_hash="h")
        db.add(u)
        db.flush()
        d = Dialog(user_id=u.id, title="Первый вопрос")
        db.add(d)
        db.flush()
        q = QaLog(
            user_id=u.id,
            dialog_id=d.id,
            question="а почему?",
            rewritten_query="почему это работает?",
            t_rewrite_ms=120,
            cache_hit=True,
            cache_score=0.96,
            answer="ответ",
        )
        db.add(q)
        db.commit()
        qid = q.id
        did = d.id

    with sm() as db:
        row = db.get(QaLog, qid)
        assert row is not None
        assert row.dialog_id == did
        assert row.rewritten_query == "почему это работает?"
        assert row.t_rewrite_ms == 120
        assert row.cache_hit is True
        assert row.cache_score == pytest.approx(0.96)
        d = db.get(Dialog, did)
        db.delete(d)
        db.commit()

    with sm() as db:
        assert db.get(Dialog, did) is None
        assert db.get(QaLog, qid) is None
