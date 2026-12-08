"""Семантический кэш ответов на базе Qdrant (design D3)."""
import logging
import time
import uuid

from qdrant_client import QdrantClient, models

log = logging.getLogger(__name__)


class QdrantSemanticCache:
    """Хранит пары (вектор самостоятельного вопроса -> ответ + источники) в отдельной коллекции Qdrant."""

    def __init__(self, url: str, collection: str = "semantic_cache", dim: int = 1024):
        self.client = QdrantClient(url=url, timeout=30)
        self.collection = collection
        self.dim = dim

    def ensure_collection(self) -> None:
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection,
                vectors_config=models.VectorParams(size=self.dim, distance=models.Distance.COSINE),
            )
        self.client.create_payload_index(self.collection, "expires_at", models.PayloadSchemaType.FLOAT)

    def lookup(self, dense: list[float], threshold: float, now: float | None = None) -> dict | None:
        ts = time.time() if now is None else now
        flt = models.Filter(
            must=[models.FieldCondition(key="expires_at", range=models.Range(gt=ts))]
        )
        res = self.client.query_points(
            self.collection,
            query=dense,
            limit=1,
            score_threshold=threshold,
            with_payload=True,
            query_filter=flt,
        ).points
        if not res:
            return None
        p = res[0]
        payload = p.payload or {}
        return {
            "question": payload.get("question", ""),
            "answer": payload.get("answer", ""),
            "sources": payload.get("sources") or [],
            "score": float(p.score),
            "created_at": payload.get("created_at"),
            "expires_at": payload.get("expires_at"),
        }

    def put(
        self,
        question: str,
        dense: list[float],
        answer: str,
        sources: list[dict],
        ttl_s: int,
        now: float | None = None,
    ) -> None:
        created_at = time.time() if now is None else now
        expires_at = created_at + ttl_s
        point = models.PointStruct(
            id=str(uuid.uuid4()),
            vector=dense,
            payload={
                "question": question,
                "answer": answer,
                "sources": sources,
                "created_at": created_at,
                "expires_at": expires_at,
            },
        )
        self.client.upsert(self.collection, points=[point], wait=True)

    def count(self) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        return self.client.count(self.collection, exact=True).count

    def clear(self) -> int:
        n = self.count()
        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.ensure_collection()
        return n
