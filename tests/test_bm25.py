from math import log

import pytest

from app.retrieval.bm25 import BM25Retriever, tokenize
from app.retrieval.documents import build_knowledge_documents


@pytest.mark.parametrize("query,expected", [
    ("手机保修多久", "policy:mock-warranty-v1"),
    ("激活后能退货吗", "policy:mock-return-v1"),
    ("配件齐全才能退货吗", "policy:mock-return-v1"),
    ("Redmi Note 13", "product:P02"),
    ("Reno 11", "product:P01"),
])
def test_known_queries_recall_expected_document_and_citation(query, expected):
    hits = BM25Retriever(build_knowledge_documents()).search(query)
    assert hits[0]["id"] == expected
    assert hits[0]["source"]["record_id"] == expected.split(":", 1)[1]
    assert hits[0]["retriever"] == "bm25"


def test_score_matches_hand_calculated_single_term_example():
    documents = [
        {"id": "a", "title": "", "text": "apple apple", "kind": "product"},
        {"id": "b", "title": "", "text": "pear", "kind": "product"},
    ]
    hit = BM25Retriever(documents).search("apple")[0]
    expected = log(2) * 2 * 2.5 / (2 + 1.5 * (0.25 + 0.75 * 2 / 1.5))
    assert hit["score"] == pytest.approx(expected)


def test_kind_filter_and_limit_do_not_return_wrong_document_types():
    retriever = BM25Retriever(build_knowledge_documents())
    hits = retriever.search("手机", kind="policy", top_k=1)
    assert len(hits) == 1
    assert hits[0]["kind"] == "policy"
    assert retriever.search("Redmi", kind="policy") == []
    assert retriever.search("保修", top_k=0) == []


def test_no_matches_empty_query_and_empty_corpus_return_no_evidence():
    retriever = BM25Retriever(build_knowledge_documents())
    assert retriever.search("xyzneverexists") == []
    assert retriever.search("   ？！") == []
    assert BM25Retriever([]).search("退货") == []


def test_index_and_returned_documents_are_independent_copies():
    documents = build_knowledge_documents()
    retriever = BM25Retriever(documents)
    documents.clear()
    hits = retriever.search("保修")
    hits[0]["source"]["record_id"] = "changed"
    assert retriever.search("保修")[0]["source"]["record_id"] == "mock-warranty-v1"


def test_tokenization_supports_chinese_and_case_insensitive_model_names():
    assert tokenize("保修多久 Redmi NOTE 13") == ["保修", "修多", "多久", "redmi", "note", "13"]
