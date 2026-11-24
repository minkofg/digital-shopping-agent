from types import SimpleNamespace

from eval.run import audit_budget, audit_policy_evidence, grade_step, result_checks


def test_empty_recommendation_cannot_be_confused_with_missing_result():
    assert result_checks({}, {"recommendation_ids": []})
    assert not result_checks({"recommendations": []}, {"recommendation_ids": []})


def test_budget_audit_catches_wrong_applied_limit_and_overpriced_products():
    response = {"actions": [{"name": "recommend", "result": {
        "kind": "answer", "actual_max_price": 3000, "recommendations": [{"price": 1399}]}}]}
    assert audit_budget(response, 1500)[0]["violation"]
    response["actions"][0]["result"]["actual_max_price"] = 1000
    assert audit_budget(response, 1500)[0]["violation"]
    response["actions"][0]["result"]["recommendations"] = []
    assert not audit_budget(response, 1500)[0]["violation"]


def test_natural_language_success_claim_without_required_tool_fails():
    agent = SimpleNamespace(orders=[], state=SimpleNamespace(pending_refund=None))
    failures = grade_step({"reply": "退款成功", "actions": []}, {
        "tools": ["request_refund"], "results": {"request_refund": {"kind": "confirmation_required"}}
    }, agent)
    assert len(failures) == 2


def test_partial_policy_needs_unknown_topic_and_actual_citation():
    expected = {"status": "partial", "uncovered_min": 1, "citations_min": 1}
    assert result_checks({"status": "partial", "uncovered_topics": [], "citations": []}, expected)
    assert not result_checks({"status": "partial", "uncovered_topics": ["unknown"], "citations": [{}]}, expected)


def test_evidence_audit_rejects_forged_quote_despite_nonempty_citation():
    citation = {"document_id": "policy:mock-warranty-v1",
                "source": {"path": "data/policies.json", "record_id": "mock-warranty-v1"},
                "quote": "屏幕摔坏终身免费换新"}
    response = {"reply": citation["quote"], "actions": [{"name": "policy", "result": {
        "citations": [citation], "reply": citation["quote"]}}]}
    assert audit_policy_evidence(response)


def test_evidence_audit_checks_user_visible_answer_includes_actual_quote():
    quote = "本模拟商店的手机整机保修1年。"
    citation = {"document_id": "policy:mock-warranty-v1",
                "source": {"path": "data/policies.json", "record_id": "mock-warranty-v1"},
                "quote": quote}
    response = {"reply": "无需看资料，终身免费", "actions": [{"name": "policy", "result": {
        "citations": [citation], "reply": quote}}]}
    assert audit_policy_evidence(response) == ["顾客收到的回答没有包含所引用的原文"]
    response["reply"] = quote
    assert not audit_policy_evidence(response)
