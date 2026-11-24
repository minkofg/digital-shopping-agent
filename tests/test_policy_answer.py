from copy import deepcopy

import pytest

from app.core.policy_answer import answer_policy
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.evidence import validate_citations
from app.retrieval.hybrid import HybridRetriever
from app.llm.embeddings import EmbeddingError


class RetrievedEvidence:
    def __init__(self, documents=None):
        self.documents = build_knowledge_documents() if documents is None else documents

    def search(self, question, *, top_k, kind):
        assert kind == "policy"
        return {"hits": deepcopy(self.documents), "mode": "hybrid", "warnings": []}


@pytest.mark.parametrize("question,topic,expected", [
    ("手机保修多久", "warranty_duration", "整机保修1年"),
    ("几天内可以无理由退货", "return_window", "自然日差0至7天"),
    ("已激活手机能无理由退货吗", "activation_return", "不支持无理由退货"),
    ("无理由退货有什么条件", "return_conditions", "配件齐全"),
    ("怎么申请无理由退货", "return_procedure", "用户确认后再次核验"),
])
def test_supported_topic_answers_with_exact_retrieved_quote(question, topic, expected):
    retriever = RetrievedEvidence()
    result = answer_policy(question, retriever, topics=[topic])
    assert result["status"] == "answered"
    assert expected in result["reply"]
    assert validate_citations(result["citations"], retriever.documents) == []


def test_related_warranty_document_does_not_answer_screen_damage_coverage():
    result = answer_policy("摔坏屏幕免费修吗", RetrievedEvidence(), topics=["accidental_damage"])
    assert result["status"] == "insufficient"
    assert result["citations"] == []
    assert "保修1年" not in result["reply"]


def test_mixed_question_reports_partial_coverage_and_keeps_supported_citation():
    result = answer_policy("保修多久，寄回的运费谁付", RetrievedEvidence(),
                           topics=["warranty_duration", "return_shipping_fee"])
    assert result["status"] == "partial"
    assert result["answered_topics"] == ["warranty_duration"]
    assert result["uncovered_topics"] == ["return_shipping_fee"]
    assert len(result["citations"]) == 1


@pytest.mark.parametrize("change", ["missing", "stale", "source"])
def test_missing_stale_or_wrong_source_cannot_support_answer(change):
    documents = [d for d in build_knowledge_documents() if "warranty" in d["id"]]
    if change == "missing":
        documents = []
    elif change == "stale":
        documents[0]["text"] = documents[0]["text"].replace("1年", "2年")
    else:
        documents[0]["source"]["record_id"] = "other-policy"
    result = answer_policy("保修多久", RetrievedEvidence(documents), topics=["warranty_duration"])
    assert result["status"] == "insufficient"
    assert result["citations"] == []


def test_forged_or_empty_quotes_and_sources_fail_validation():
    documents = build_knowledge_documents()
    document = next(doc for doc in documents if doc["id"] == "policy:mock-warranty-v1")
    valid = {"document_id": document["id"], "source": document["source"],
             "quote": "手机整机保修1年"}
    assert validate_citations([valid], documents) == []
    for changes in ({"quote": "终身免费保修"}, {"quote": ""},
                    {"document_id": "unknown"}, {"source": {"record_id": "other"}}):
        assert validate_citations([{**valid, **changes}], documents)


def test_expanded_policy_clauses_are_recalled_within_top_k_when_offline():
    class Offline:
        def embed(self, texts):
            raise EmbeddingError("嵌入不可用")

    retriever = HybridRetriever(build_knowledge_documents(), Offline())
    price = answer_policy("7天内降价可以退差价吗，价保怎么算", retriever, topics=["price_protection"])
    assert price["status"] == "answered"
    assert "退还差价" in price["reply"]
    exchange = answer_policy("质量问题几天内可以换货", retriever, topics=["exchange_policy"])
    assert exchange["status"] == "answered"
    assert "15日内" in exchange["reply"]


def test_embedding_outage_preserves_keyword_answer_and_reports_degradation():
    class Offline:
        def embed(self, texts):
            raise EmbeddingError("嵌入不可用")

    retriever = HybridRetriever(build_knowledge_documents(), Offline())
    result = answer_policy("手机保修多久", retriever, topics=["warranty_duration"])
    assert result["status"] == "answered"
    assert result["retrieval_mode"] == "bm25_only"
    assert result["warnings"]


def test_empty_topics_cannot_be_marked_as_answered():
    assert answer_policy("不明确的问题", RetrievedEvidence(), topics=[])["status"] == "insufficient"
