"""Тесты семантического кэша (FakeSemanticCache и интеграция очистки)."""
import time

import pytest

from tests.conftest import FakeSemanticCache, LECTURE, login_as, upload, wait_indexed


def test_semantic_cache_hit_miss_ttl_and_clear():
    cache = FakeSemanticCache()
    v1 = [1.0, 0.0, 0.0, 0.0]
    v_close = [0.99, 0.1, 0.0, 0.0]  # cosine ~ 0.9949
    v_far = [0.0, 1.0, 0.0, 0.0]     # cosine = 0.0

    assert cache.count() == 0
    assert cache.lookup(v1, threshold=0.93) is None

    now = time.time()
    cache.put(
        question="Что такое токен?",
        dense=v1,
        answer="Токен — это кусочек текста [L1].",
        sources=[{"label": "L1", "doc_id": 1, "doc_title": "Л1", "chunk_no": 0, "score": 0.5, "text": "..."}],
        ttl_s=60,
        now=now,
    )
    assert cache.count() == 1

    # Попадание выше порога
    hit = cache.lookup(v_close, threshold=0.93, now=now + 10)
    assert hit is not None
    assert hit["answer"] == "Токен — это кусочек текста [L1]."
    assert hit["score"] > 0.99

    # Промах ниже порога
    assert cache.lookup(v_far, threshold=0.93, now=now + 10) is None

    # Истечение TTL
    assert cache.lookup(v_close, threshold=0.93, now=now + 61) is None

    # Очистка
    cleared = cache.clear()
    assert cleared == 1
    assert cache.count() == 0
    assert cache.lookup(v1, threshold=0.5, now=now + 1) is None


def test_cache_cleared_on_document_index_and_delete(client, fake_cache):
    login_as(client, "lect")
    fake_cache.put("q1", [1.0, 0.0], "a1", [], ttl_s=3600)
    assert fake_cache.count() == 1

    # Загрузка и завершение индексации очищают кэш
    r = upload(client, "lec1.txt", LECTURE, title="Лекция 1")
    assert r.status_code == 200
    docs = wait_indexed(client)
    assert docs[0]["status"] == "ready"
    assert fake_cache.count() == 0

    # Пополняем кэш и удаляем документ -> кэш очищается
    fake_cache.put("q2", [1.0, 0.0], "a2", [], ttl_s=3600)
    assert fake_cache.count() == 1
    r_del = client.delete(f"/api/documents/{docs[0]['id']}")
    assert r_del.status_code == 200
    assert fake_cache.count() == 0
