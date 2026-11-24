from datetime import date
import json

from fastapi.testclient import TestClient

from app.llm.embeddings import EmbeddingError
from app.main import create_app
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.runtime import Runtime


class StreamApiModel:
    def complete(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return {"role": "assistant", "content": "已查询"}
        question = messages[-1]["content"]
        if "退款" in question:
            name, arguments = "request_refund", {"order_id": "O01"}
        else:
            name, arguments = "recommend", {"category": "phone", "budget": 1500}
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "stream-call",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }],
        }


class Offline:
    def embed(self, texts):
        raise EmbeddingError("测试关闭嵌入")


def make_runtime(db_path):
    return Runtime(
        db_path=db_path,
        model_factory=StreamApiModel,
        today=date(2026, 11, 17),
        retriever_factory=lambda: HybridRetriever(build_knowledge_documents(), Offline()),
    )


def parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_type = "message"
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_type = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        events.append((event_type, json.loads("\n".join(data_lines))))
    return events


def test_sqlite_persists_sessions_budget_facts_and_refund_across_restarts(tmp_path):
    db_file = tmp_path / "persist.db"

    runtime1 = make_runtime(db_file)
    with TestClient(create_app(runtime1)) as client1:
        assert client1.get("/health").json()["storage"] == "sqlite"
        token = client1.post("/api/sessions", json={"user_id": "U01"}).json()["session_token"]
        headers = {"Authorization": f"Bearer {token}"}
        client1.post("/api/chat", headers=headers, json={"message": "找1500元手机"})
        pending = client1.post("/api/chat", headers=headers, json={"message": "申请退款"}).json()
        confirmation_id = pending["confirmation_id"]
        assert confirmation_id
    runtime1.store.close()

    # 模拟服务重启：全新 Runtime 读取同一个 SQLite 数据库
    runtime2 = make_runtime(db_file)
    with TestClient(create_app(runtime2)) as client2:
        info = client2.get("/api/session", headers=headers).json()
        assert info["user_id"] == "U01"
        assert len(info["history"]) == 2
        assert info["pending_refund"]["confirmation_id"] == confirmation_id

        restored_session = runtime2.get_session(token)
        budget_fact = restored_session.agent.state.facts.get("budget")
        assert budget_fact is not None
        assert budget_fact.value.max_price == 1500
        assert budget_fact.value.source == "user"

        confirm = client2.post(
            "/api/refunds/confirm",
            headers=headers,
            json={"confirmation_id": confirmation_id},
        )
        assert confirm.status_code == 200
        assert confirm.json()["kind"] == "accepted"
    runtime2.store.close()

    # 再次重启：订单状态应保持 refund_requested，不会被种子数据覆盖，且不能重复确认
    runtime3 = make_runtime(db_file)
    with TestClient(create_app(runtime3)) as client3:
        assert runtime3.orders[0]["status"] == "refund_requested"
        assert client3.post(
            "/api/refunds/confirm",
            headers=headers,
            json={"confirmation_id": confirmation_id},
        ).status_code == 409
    runtime3.store.close()


def test_chat_stream_emits_stage_events_and_persists_history(tmp_path):
    db_file = tmp_path / "stream.db"
    runtime = make_runtime(db_file)
    with TestClient(create_app(runtime)) as client:
        assert client.post("/api/chat/stream", json={"message": "找手机"}).status_code == 401
        token = client.post("/api/sessions", json={"user_id": "U01"}).json()["session_token"]
        headers = {"Authorization": f"Bearer {token}"}

        assert client.post("/api/chat/stream", headers=headers, json={"message": "  "}).status_code == 422

        response = client.post("/api/chat/stream", headers=headers, json={"message": "找1500元手机"})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        events = parse_sse(response.text)
        types = [event_type for event_type, _ in events]
        assert types == ["status", "tool_start", "tool_result", "status", "done"]
        assert events[1][1]["name"] == "recommend"
        assert events[2][1]["result"]["actual_max_price"] == 1500
        done_payload = events[-1][1]
        assert done_payload["actions"][0]["name"] == "recommend"
        assert "1500元" in done_payload["reply"]

        session_info = client.get("/api/session", headers=headers).json()
        assert len(session_info["history"]) == 1
        assert session_info["history"][0]["id"] == done_payload["id"]
    runtime.store.close()


def test_refund_session_write_failure_rolls_back_order_and_allows_retry(tmp_path):
    db_file = tmp_path / "atomic.db"
    runtime = make_runtime(db_file)
    with TestClient(create_app(runtime), raise_server_exceptions=False) as client:
        token = client.post("/api/sessions", json={"user_id": "U01"}).json()["session_token"]
        auth = {"Authorization": f"Bearer {token}"}
        confirmation = client.post("/api/chat", headers=auth, json={"message": "申请退款"}).json()["confirmation_id"]
        snapshot = client.get("/api/session", headers=auth).json()
        # 在订单更新后、写入会话表前触发异常，验证事务回滚。
        runtime.store._conn.execute("""
            CREATE TRIGGER fail_session BEFORE INSERT ON sessions
            BEGIN SELECT RAISE(ABORT, 'injected session failure'); END
        """)
        failed = client.post("/api/refunds/confirm", headers=auth, json={"confirmation_id": confirmation})
        assert failed.status_code == 503
        assert client.get("/api/session", headers=auth).json() == snapshot
        assert runtime.orders[0]["status"] == "delivered"
        assert runtime.store.list_orders()[0]["status"] == "delivered"
        runtime.store._conn.execute("DROP TRIGGER fail_session")
    runtime.store.close()

    restarted = make_runtime(db_file)
    with TestClient(create_app(restarted)) as client:
        assert client.get("/api/session", headers=auth).json() == snapshot
        result = client.post("/api/refunds/confirm", headers=auth, json={"confirmation_id": confirmation})
        assert result.json()["kind"] == "accepted"
        assert restarted.store.list_orders()[0]["status"] == "refund_requested"
    restarted.store.close()


def test_restored_session_read_and_refund_do_not_need_model_key(tmp_path, monkeypatch):
    db_file = tmp_path / "missing-key.db"
    runtime = make_runtime(db_file)
    with TestClient(create_app(runtime)) as client:
        token = client.post("/api/sessions", json={"user_id": "U01"}).json()["session_token"]
        auth = {"Authorization": f"Bearer {token}"}
        confirmation = client.post("/api/chat", headers=auth, json={"message": "申请退款"}).json()["confirmation_id"]
    runtime.store.close()

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    restarted = Runtime(db_path=db_file, today=date(2026, 11, 17))
    with TestClient(create_app(restarted), raise_server_exceptions=False) as client:
        snapshot = client.get("/api/session", headers=auth)
        assert snapshot.status_code == 200
        assert snapshot.json()["pending_refund"]["confirmation_id"] == confirmation
        for path in ("/api/chat", "/api/chat/stream"):
            assert client.post(path, headers=auth, json={"message": "找手机"}).status_code == 503
        assert client.get("/api/session", headers=auth).json() == snapshot.json()
        assert client.post("/api/refunds/confirm", headers=auth,
                           json={"confirmation_id": confirmation}).json()["kind"] == "accepted"
    restarted.store.close()
