import pytest

from app.llm.embeddings import EmbeddingError, OllamaEmbeddings, normalize_vectors
from app.retrieval.hybrid import HybridRetriever


DOCUMENTS = [
    {"id": "a", "title": "保修", "text": "手机整机保修1年", "kind": "policy",
     "source": {"path": "policies.json", "record_id": "a"}},
    {"id": "b", "title": "退货", "text": "激活后的手机不支持无理由退货", "kind": "policy",
     "source": {"path": "policies.json", "record_id": "b"}},
    {"id": "c", "title": "Reno 11", "text": "手机资料", "kind": "product",
     "source": {"path": "products.json", "record_id": "c"}},
]


class FakeEmbeddings:
    """使用固定向量验证混合检索排序与降级逻辑。"""
    def __init__(self):
        self.calls = []
        self.failed = False

    def embed(self, texts):
        self.calls.append(texts)
        if self.failed:
            raise EmbeddingError("测试服务故障")
        if len(texts) == 3:
            return [[1, 0], [0, 1], [-1, 0]]
        return [[1, 0]]


def test_semantic_channel_can_recall_without_keyword_overlap():
    result = HybridRetriever(DOCUMENTS, FakeEmbeddings()).search("坏了多久包修", kind="policy")
    hit = result["hits"][0]
    assert hit["id"] == "a"
    assert "vector" in hit["channels"]
    assert "bm25" not in hit["channels"]
    assert hit["source"]["record_id"] == "a"


def test_rrf_scores_combine_ranks_and_keep_one_document():
    result = HybridRetriever(DOCUMENTS, FakeEmbeddings()).search("保修", top_k=1)
    hit = result["hits"][0]
    assert hit["id"] == "a"
    assert hit["score"] == pytest.approx(2 / 61)
    assert set(hit["channels"]) == {"bm25", "vector"}


def test_document_vectors_are_cached_and_filter_is_enforced():
    embedder = FakeEmbeddings()
    retriever = HybridRetriever(DOCUMENTS, embedder)
    retriever.search("保修")
    result = retriever.search("手机", kind="policy")
    assert [len(texts) for texts in embedder.calls] == [3, 1, 1]
    assert all(hit["kind"] == "policy" for hit in result["hits"])


def test_outage_falls_back_to_bm25_and_recovery_rebuilds_vectors():
    embedder = FakeEmbeddings()
    embedder.failed = True
    retriever = HybridRetriever(DOCUMENTS, embedder)
    result = retriever.search("退货")
    assert result["mode"] == "bm25_only"
    assert result["warnings"]
    assert result["hits"][0]["id"] == "b"
    assert set(result["hits"][0]["channels"]) == {"bm25"}
    assert retriever.search("xyzunknown")["hits"] == []
    embedder.failed = False
    assert retriever.search("保修")["mode"] == "hybrid"


def test_query_outage_after_index_built_also_falls_back():
    embedder = FakeEmbeddings()
    retriever = HybridRetriever(DOCUMENTS, embedder)
    retriever.search("保修")
    embedder.failed = True
    assert retriever.search("保修")["mode"] == "bm25_only"


def test_dimension_change_is_reported_and_index_discarded():
    embedder = FakeEmbeddings()
    retriever = HybridRetriever(DOCUMENTS, embedder)
    retriever.search("保修")
    embedder.embed = lambda texts: [[1, 0, 0]]
    result = retriever.search("保修")
    assert result["mode"] == "bm25_only"
    assert retriever._vectors is None


@pytest.mark.parametrize("vectors,count", [
    ([], 1), ([[0, 0]], 1), ([[float("nan")]], 1), ([[True]], 1),
    ([[1], [1, 0]], 2), ([[]], 1), (None, 1),
])
def test_invalid_embeddings_are_rejected(vectors, count):
    with pytest.raises(EmbeddingError):
        normalize_vectors(vectors, count)


def test_normalization_and_empty_queries():
    assert normalize_vectors([[3, 4]], 1) == [[0.6, 0.8]]
    embedder = FakeEmbeddings()
    assert HybridRetriever(DOCUMENTS, embedder).search(" ？")["hits"] == []
    assert HybridRetriever([], embedder).search("保修")["hits"] == []
    assert embedder.calls == []


def test_ollama_client_sends_model_input_and_disables_truncation(monkeypatch):
    import io
    import json
    from app.llm import embeddings

    def fake_open(request, timeout):
        payload = json.loads(request.data)
        assert payload == {"model": "local-test", "input": ["保修"], "truncate": False}
        assert request.full_url == "http://127.0.0.1:11434/api/embed"
        assert timeout == 45
        return io.BytesIO(b'{"embeddings": [[3, 4]]}')

    monkeypatch.setattr(embeddings, "urlopen", fake_open)
    assert OllamaEmbeddings(model="local-test").embed(["保修"]) == [[0.6, 0.8]]


def test_ollama_unreachable_is_a_typed_failure(monkeypatch):
    from app.llm import embeddings

    def fail(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(embeddings, "urlopen", fail)
    with pytest.raises(EmbeddingError):
        OllamaEmbeddings().embed(["保修"])
