"""BM25和余弦向量召回，使用RRF融合名次而非直接相加分数。"""

from copy import deepcopy
from math import isfinite

from app.llm.embeddings import EmbeddingError, normalize_vectors
from app.retrieval.bm25 import BM25Retriever, tokenize


class HybridRetriever:
    def __init__(self, documents, embedder, *, rrf_k=60):
        if type(rrf_k) not in (int, float) or rrf_k <= 0:
            raise ValueError("rrf_k 必须是有限正数")
        try:
            if not isfinite(rrf_k):
                raise ValueError("rrf_k 必须是有限正数")
        except OverflowError as error:
            raise ValueError("rrf_k 过大") from error
        self.documents = deepcopy(documents)
        if len({doc["id"] for doc in documents}) != len(documents):
            raise ValueError("资料编号不能重复")
        self.embedder = embedder
        self.bm25 = BM25Retriever(self.documents)
        self.rrf_k = rrf_k
        self._vectors = None

    def _vector_hits(self, query, kind, limit):
        if self._vectors is None:
            texts = [f"{doc['title']}\n{doc['text']}" for doc in self.documents]
            # 失败不缓存半成品，下次检索可以重新建立索引。
            self._vectors = normalize_vectors(self.embedder.embed(texts), len(texts))
        vector = normalize_vectors(self.embedder.embed([query]), 1)[0]
        if len(vector) != len(self._vectors[0]):
            self._vectors = None
            raise EmbeddingError("查询向量与资料向量维度不一致")
        hits = []
        for document, stored in zip(self.documents, self._vectors):
            if kind is not None and document["kind"] != kind:
                continue
            similarity = sum(a * b for a, b in zip(vector, stored))
            if similarity > 0:
                hits.append({**deepcopy(document), "score": similarity})
        hits.sort(key=lambda hit: (-hit["score"], hit["id"]))
        return hits[:limit]

    def search(self, query, *, top_k=3, kind=None):
        if top_k <= 0 or not tokenize(query) or not self.documents:
            return {"hits": [], "mode": "no_search", "warnings": []}
        pool_size = max(top_k * 2, 6)
        keyword_hits = self.bm25.search(query, top_k=pool_size, kind=kind)
        warnings = []
        try:
            vector_hits = self._vector_hits(query, kind, pool_size)
            mode = "hybrid"
        except EmbeddingError as error:
            vector_hits = []
            mode = "bm25_only"
            warnings.append(str(error))

        merged = {}
        for channel, hits in (("bm25", keyword_hits), ("vector", vector_hits)):
            for rank, hit in enumerate(hits, 1):
                item = merged.setdefault(hit["id"], {
                    **{key: deepcopy(value) for key, value in hit.items()
                       if key not in ("score", "retriever")},
                    "score": 0.0, "channels": {},
                })
                item["score"] += 1 / (self.rrf_k + rank)
                item["channels"][channel] = {"rank": rank, "score": hit["score"]}
        ranked = sorted(merged.values(), key=lambda hit: (-hit["score"], hit["id"]))
        return {"hits": ranked[:top_k], "mode": mode, "warnings": warnings}
