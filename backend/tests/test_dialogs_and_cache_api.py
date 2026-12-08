"""API-тесты диалогов, семантического кэша и обновлённой статистики (задачи 3.1–3.3)."""
from .conftest import LECTURE, login_as, parse_sse, upload, wait_indexed


def _prepare(client, student="student1"):
    login_as(client, "lect")
    upload(client, "Лекция 1.txt", LECTURE)
    wait_indexed(client)
    client.post("/api/auth/logout")
    login_as(client, student)


def _ask(client, q: str, dialog_id: int | None = None, mode: str = "course"):
    payload = {"question": q, "mode": mode}
    if dialog_id is not None:
        payload["dialog_id"] = dialog_id
    r = client.post("/api/ask", json=payload)
    return r, parse_sse(r.text) if r.status_code == 200 else []


def test_dialogs_chain_crud_and_isolation(client, fakes):
    _prepare(client, "student1")
    llm = fakes[2]

    # 1-й вопрос создаёт диалог без rewrite
    r1, ev1 = _ask(client, "Что такое токен?")
    assert r1.status_code == 200
    d1 = dict(ev1)["done"]
    meta1 = dict(ev1)["meta"]
    dialog_id = d1["dialog_id"]
    assert dialog_id is not None
    assert meta1["dialog_id"] == dialog_id
    assert meta1["rewritten_query"] is None
    assert meta1["t_rewrite_ms"] is None
    assert meta1["cache_hit"] is False
    assert llm.complete_calls == 0

    # 2-й вопрос в том же диалоге -> вызывается rewrite
    llm.rewrite_response = "Зачем нужны токены в языковой модели?"
    r2, ev2 = _ask(client, "а зачем они нужны?", dialog_id=dialog_id)
    assert r2.status_code == 200
    d2 = dict(ev2)["done"]
    assert d2["dialog_id"] == dialog_id
    assert d2["rewritten_query"] == "Зачем нужны токены в языковой модели?"
    assert d2["t_rewrite_ms"] is not None
    assert llm.complete_calls == 1

    # 3-й вопрос в том же диалоге -> rewrite получает 2 предыдущие реплики
    llm.rewrite_response = "Как трансформер обрабатывает токены?"
    r3, ev3 = _ask(client, "как трансформер с ними работает?", dialog_id=dialog_id)
    assert r3.status_code == 200
    d3 = dict(ev3)["done"]
    assert d3["rewritten_query"] == "Как трансформер обрабатывает токены?"
    assert llm.complete_calls == 2
    last_rewrite_prompt = llm.complete_messages[-1][1]["content"]
    assert "Что такое токен?" in last_rewrite_prompt
    assert "а зачем они нужны?" in last_rewrite_prompt

    # Список диалогов и полная лента
    lst = client.get("/api/dialogs").json()
    assert lst["total"] == 1
    assert lst["items"][0]["id"] == dialog_id
    assert lst["items"][0]["turns_count"] == 3

    detail = client.get(f"/api/dialogs/{dialog_id}").json()
    assert detail["id"] == dialog_id
    assert [t["question"] for t in detail["turns"]] == [
        "Что такое токен?",
        "а зачем они нужны?",
        "как трансформер с ними работает?",
    ]
    assert detail["turns"][1]["rewritten_query"] == "Зачем нужны токены в языковой модели?"

    # Изоляция: другой студент получает 404 на GET, DELETE и POST /api/ask с чужим dialog_id
    client.post("/api/auth/logout")
    login_as(client, "student2")
    assert client.get("/api/dialogs").json()["items"] == []
    assert client.get(f"/api/dialogs/{dialog_id}").status_code == 404
    assert client.delete(f"/api/dialogs/{dialog_id}").status_code == 404
    r_other, _ = _ask(client, "чужой вопрос", dialog_id=dialog_id)
    assert r_other.status_code == 404

    # Удаление владельцем
    client.post("/api/auth/logout")
    login_as(client, "student1")
    assert client.delete(f"/api/dialogs/{dialog_id}").status_code == 200
    assert client.get(f"/api/dialogs/{dialog_id}").status_code == 404
    assert client.get("/api/dialogs").json()["items"] == []


def test_cache_api_and_stats_cached_filter(client, fakes):
    _prepare(client, "student1")
    llm = fakes[2]

    # 1-й запрос -> miss, попадает в кэш
    r1, ev1 = _ask(client, "Что такое токен?")
    assert r1.status_code == 200
    assert dict(ev1)["done"]["cache_hit"] is False
    qa1 = dict(ev1)["done"]["qa_id"]

    # 2-й такой же запрос (в новом диалоге) -> cache hit!
    r2, ev2 = _ask(client, "Что такое токен?")
    assert r2.status_code == 200
    d2 = dict(ev2)["done"]
    assert d2["cache_hit"] is True
    assert d2["cache_score"] >= 0.99
    assert d2["t_llm_ms"] == 0
    assert llm.stream_calls == 1
    qa2 = d2["qa_id"]

    # Студент получает 403 на /api/cache/*
    assert client.get("/api/cache/stats").status_code == 403
    assert client.delete("/api/cache").status_code == 403

    # Лектор видит статистику кэша, сводку и фильтр cached
    client.post("/api/auth/logout")
    login_as(client, "lect")

    cs = client.get("/api/cache/stats").json()
    assert cs["enabled"] is True
    assert cs["entries"] == 1
    assert cs["hits_total"] == 1
    assert cs["course_total"] == 2
    assert cs["hit_rate"] == 0.5

    sm = client.get("/api/stats/summary?period=all").json()
    assert sm["cache_hits"] == 1
    assert sm["cache_hit_rate"] == 0.5

    cached_log = client.get("/api/stats/log?filter=cached").json()
    assert [i["id"] for i in cached_log["items"]] == [qa2]
    assert cached_log["items"][0]["cache_hit"] is True

    detail = client.get(f"/api/stats/log/{qa2}").json()
    assert detail["cache_hit"] is True
    assert detail["cache_score"] >= 0.99
    assert detail["dialog_id"] is not None
    assert qa1 != qa2

    # Очистка кэша лектором
    cleared = client.delete("/api/cache").json()
    assert cleared == {"ok": True, "cleared": 1}
    assert client.get("/api/cache/stats").json()["entries"] == 0
