import json
from pathlib import Path

from app.retrieval.documents import build_knowledge_documents
from app.tools.business import load_products
from app.tools.orders import REFUND_POLICY
from app.tools.policies import load_policies, policy_text


def test_documents_have_unique_ids_and_resolvable_sources(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    documents = build_knowledge_documents()
    expected_total = len(load_products()) + len(load_policies())
    assert len(documents) == len({doc["id"] for doc in documents}) == expected_total
    root = Path(__file__).resolve().parents[1]
    for document in documents:
        source = document["source"]
        records = json.loads((root / source["path"]).read_text(encoding="utf-8"))
        assert any(record["id"] == source["record_id"] for record in records)
        assert document["kind"] in {"product", "policy"}


def test_policy_documents_and_refund_checks_share_same_policy_data():
    policies = load_policies()
    returns = next(policy for policy in policies if policy["kind"] == "return")
    assert returns == REFUND_POLICY
    text = policy_text(returns)
    assert "7天" in text and "激活" in text and "手机、平板" in text
    assert "商品完好、配件齐全、不影响二次销售" in text
    returns["return_window_days"] = 3
    assert "3天" in policy_text(returns)
    assert "7天" not in policy_text(returns)


def test_product_documents_do_not_index_stale_price_or_stock():
    product_docs = [d for d in build_knowledge_documents() if d["kind"] == "product"]
    assert all("工具查询" in d["text"] for d in product_docs)
    assert any("天玑 8200" in d["text"] for d in product_docs)
    assert any("电池与快充：未知" in d["text"] for d in product_docs)
    assert not any("2999" in d["text"] or "1399" in d["text"] for d in product_docs)
    bare_docs = build_knowledge_documents(
        [{"id": "X1", "name": "Bare", "category": "phone", "price": 999, "stock": 1}], []
    )
    assert "资料未提供" in bare_docs[0]["text"]


def test_empty_data_does_not_silently_load_defaults():
    assert build_knowledge_documents([], []) == []
