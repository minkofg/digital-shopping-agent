from fastapi.testclient import TestClient

from app.demo import make_demo_runtime
from app.main import create_app


def test_scripted_demo_runs_business_rules_without_model_services():
    with TestClient(create_app(make_demo_runtime(), offline_demo=True)) as client:
        assert client.get("/api/demo-users").json()["demo_mode"] == "offline"
        token = client.post("/api/sessions", json={"user_id": "U01"}).json()["session_token"]
        auth = {"Authorization": f"Bearer {token}"}

        def chat(message):
            response = client.post("/api/chat", headers=auth, json={"message": message})
            assert response.status_code == 200
            return response.json()

        comparison = chat("搜索3000元以内的手机，再对比搜索到的两款商品。")
        assert [action["name"] for action in comparison["actions"]] == ["recommend", "compare"]
        policy = chat("手机保修多久？退货运费谁付？")["actions"][0]["result"]
        assert policy["retrieval_mode"] == "bm25_only"
        assert policy["citations"] and policy["uncovered_topics"] == ["return_shipping_fee"]
        assert not chat("退款到账了吗")["actions"]
        assert chat("请为订单 O02 申请模拟退款。")["confirmation_id"] is None
        c = chat("请为订单 O01 申请模拟退款。")["confirmation_id"]
        assert c
        assert client.post("/api/refunds/confirm", headers=auth, json={"confirmation_id": c}).json()["kind"] == "accepted"
        assert client.post("/api/refunds/confirm", headers=auth, json={"confirmation_id": c}).status_code == 409


def test_demonstration_date_is_isolated_from_normal_runtime():
    from datetime import date

    from app.demo import DEMO_DATE
    from app.runtime import Runtime
    from app.tools.orders import check_refund_eligibility

    normal = Runtime()
    offline = make_demo_runtime()
    live = make_demo_runtime(offline=False)
    try:
        assert normal.today is None
        assert offline.today == live.today == DEMO_DATE
        assert offline.db_path == live.db_path == ":memory:"
        assert offline.store is not live.store
        assert check_refund_eligibility(live.orders, "U01", "O01", today=live.today)["eligible"]
        assert not check_refund_eligibility(normal.orders, "U01", "O01",
                                            today=date(2026, 11, 26))["eligible"]
    finally:
        for runtime in (normal, offline, live):
            runtime.store.close()
