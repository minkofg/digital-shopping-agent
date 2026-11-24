from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json

from fastapi.testclient import TestClient
import pytest

from app.llm.chat import ModelError
from app.llm.embeddings import EmbeddingError
from app.main import create_app
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.runtime import Runtime


class ApiModel:
    def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return {"role": "assistant", "content": "已查询"}
        question = messages[-1]["content"]
        if question == "申请退款":
            name, arguments = "request_refund", {"order_id": "O01"}
        elif question == "查订单":
            name, arguments = "list_orders", {}
        else:
            name, arguments = "recommend", {"category": "phone", "budget": 1500}
        return {"role": "assistant", "content": None, "tool_calls": [{
            "id": "test-call", "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments)}}]}


class Offline:
    def embed(self, texts):
        raise EmbeddingError("测试中未使用真实嵌入")


@pytest.fixture
def api():
    runtime = Runtime(model_factory=ApiModel, today=date(2026, 11, 17),
                      retriever_factory=lambda: HybridRetriever(build_knowledge_documents(), Offline()))
    with TestClient(create_app(runtime)) as client:
        yield client, runtime


def headers(client, user_id="U01"):
    response = client.post("/api/sessions", json={"user_id": user_id})
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["session_token"]}


def pending(client, auth):
    response = client.post("/api/chat", headers=auth, json={"message": "申请退款"})
    assert response.status_code == 200
    return response.json()["confirmation_id"]


def test_health_and_demo_user_listing_do_not_require_model(api):
    client, _ = api
    assert client.get("/health").json()["identity_mode"] == "demo"
    users = client.get("/api/demo-users").json()["users"]
    assert users == [{"id": "U01", "name": "顾客甲"}, {"id": "U02", "name": "顾客乙"}]
    assert client.post("/api/sessions", json={"user_id": "missing"}).status_code == 404


@pytest.mark.parametrize("auth", [{}, {"Authorization": "Bearer unknown"},
                                   {"Authorization": "Basic anything"}])
def test_missing_or_wrong_session_cannot_access_state_or_actions(api, auth):
    client, _ = api
    assert client.get("/api/session", headers=auth).status_code == 401
    assert client.post("/api/chat", headers=auth, json={"message": "找手机"}).status_code == 401
    assert client.post("/api/refunds/confirm", headers=auth,
                       json={"confirmation_id": "any"}).status_code == 401


def test_chat_has_trace_and_sessions_do_not_share_history_or_budget(api):
    client, runtime = api
    first, second = headers(client), headers(client)
    response = client.post("/api/chat", headers=first, json={"message": "找手机"})
    assert response.status_code == 200
    event = response.json()
    assert "1500元" in event["reply"]
    assert event["actions"][0]["name"] == "recommend"
    assert event["duration_ms"] >= 0
    first_info = client.get("/api/session", headers=first).json()
    assert len(first_info["history"]) == 1
    assert client.get("/api/session", headers=second).json()["history"] == []
    second_token = second["Authorization"].split()[1]
    assert runtime.get_session(second_token).agent.state.facts.get("budget") is None


@pytest.mark.parametrize("payload", [{"message": "  "}, {"message": 1500},
    {"message": "找手机", "user_id": "U02"}, {"message": "a" * 4001}])
def test_invalid_chat_payload_rejected_before_model(api, payload):
    client, _ = api
    auth = headers(client)
    assert client.post("/api/chat", headers=auth, json=payload).status_code == 422
    assert client.get("/api/session", headers=auth).json()["history"] == []


def test_refund_confirm_and_repeat_and_order_status_visible_to_other_session(api):
    client, runtime = api
    auth = headers(client)
    confirmation_id = pending(client, auth)
    assert runtime.orders[0]["status"] == "delivered"
    info = client.get("/api/session", headers=auth).json()
    assert info["pending_refund"]["order_id"] == "O01"
    assert info["pending_refund"]["amount"] == 2999
    response = client.post("/api/refunds/confirm", headers=auth,
                           json={"confirmation_id": confirmation_id})
    assert response.status_code == 200
    assert response.json()["kind"] == "accepted"
    assert client.post("/api/refunds/confirm", headers=auth,
                       json={"confirmation_id": confirmation_id}).status_code == 409
    second = headers(client)
    result = client.post("/api/chat", headers=second, json={"message": "查订单"}).json()
    assert result["actions"][0]["result"]["orders"][0]["status"] == "refund_requested"


def test_other_user_session_cannot_confirm_first_sessions_pending_refund(api):
    client, runtime = api
    owner, other = headers(client), headers(client, "U02")
    confirmation_id = pending(client, owner)
    assert client.post("/api/refunds/confirm", headers=other,
                       json={"confirmation_id": confirmation_id}).status_code == 409
    assert runtime.orders[0]["status"] == "delivered"
    assert client.get("/api/session", headers=other).json()["pending_refund"] is None


def test_cancel_and_reset_clear_pending_without_refunding(api):
    client, runtime = api
    auth = headers(client)
    confirmation_id = pending(client, auth)
    assert client.post("/api/refunds/cancel", headers=auth,
                       json={"confirmation_id": confirmation_id}).json()["kind"] == "cancelled"
    confirmation_id = pending(client, auth)
    assert client.post("/api/session/reset", headers=auth).status_code == 200
    assert client.get("/api/session", headers=auth).json()["history"] == []
    assert client.post("/api/refunds/confirm", headers=auth,
                       json={"confirmation_id": confirmation_id}).status_code == 409
    assert runtime.orders[0]["status"] == "delivered"


def test_concurrent_confirmations_in_two_sessions_accept_order_only_once(api):
    client, runtime = api
    auths = [headers(client), headers(client)]
    tokens = [pending(client, auth) for auth in auths]

    def confirm(index):
        return client.post("/api/refunds/confirm", headers=auths[index],
                           json={"confirmation_id": tokens[index]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, [0, 1])) == [200, 409]
    assert runtime.orders[0]["refund"]["request_id"] in tokens


def test_missing_model_configuration_returns_503_without_breaking_health():
    def missing():
        raise ModelError("未配置DEEPSEEK_API_KEY")

    with TestClient(create_app(Runtime(model_factory=missing))) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/api/sessions", json={"user_id": "U01"}).status_code == 503


def test_openapi_lists_chat_and_separate_confirm_routes(api):
    client, _ = api
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/chat", "/api/refunds/confirm", "/api/refunds/cancel"} <= set(paths)


def test_web_page_and_assets_are_served_from_project_path(api, monkeypatch, tmp_path):
    client, _ = api
    monkeypatch.chdir(tmp_path)
    page = client.get("/")
    assert page.status_code == 200
    assert "数码导购" in page.text
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/style.css").status_code == 200
    assert client.get("/assets/icon.svg").status_code == 200


def test_static_routes_do_not_expose_business_data_or_env(api):
    client, _ = api
    assert client.get("/data/orders.json").status_code == 404
    assert client.get("/.env").status_code == 404
    assert client.get("/assets/%2e%2e/data/orders.json").status_code == 404
