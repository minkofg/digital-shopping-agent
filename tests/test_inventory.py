import pytest

from app.core.dialogue import recommendation_turn
from app.core.state import SessionState
from app.tools.business import load_products
from app.tools.inventory import InventoryService


def test_live_observation_cache_copy_and_expiry_do_not_extend_on_failure():
    now = [0]
    response = [5]

    def fetch(product_id):
        if response[0] is None:
            raise TimeoutError()
        return response[0]

    service = InventoryService(fetch, cache_ttl=300, clock=lambda: now[0])
    live = service.query("P01")
    observed_at = live["observed_at"]
    live["quantity"] = 999
    response[0] = None
    now[0] = 300
    cached = service.query("P01")
    assert cached["source"] == "cache"
    assert cached["quantity"] == 5
    assert cached["observed_at"] == observed_at
    assert cached["warning"]
    now[0] = 301
    assert service.query("P01")["source"] == "unknown"
    assert service.query("P02")["quantity"] is None


@pytest.mark.parametrize("quantity", [-1, True, "5", None])
def test_invalid_service_data_is_unknown(quantity):
    service = InventoryService(lambda product_id: quantity)
    assert service.query("P01")["source"] == "unknown"


def test_recommendation_refreshes_stock_only_and_recovers_after_failure():
    failing = [False]
    quantities = {"P01": 0, "P02": 10}

    def fetch(product_id):
        if failing[0]:
            raise ConnectionError()
        return quantities[product_id]

    state, products = SessionState(), load_products()
    service = InventoryService(fetch)
    first = recommendation_turn(state, products, category="phone", budget=3000,
                                inventory=service)
    assert [p["id"] for p in first["recommendations"]] == ["P02", "P01"]
    assert first["recommendations"][0]["stock"] == 10  # 覆盖商品快照中的库存0。
    failing[0] = True
    cached = recommendation_turn(state, products, inventory=service)
    assert cached["degraded"] is True
    assert cached["steps"][1]["status"] == "reused"
    assert cached["steps"][2]["status"] == "degraded"
    assert all(p["stock_source"] == "cache" and p["stock_warning"]
               for p in cached["recommendations"])
    failing[0] = False
    quantities.update(P01=5, P02=0)
    recovered = recommendation_turn(state, products, inventory=service)
    assert recovered["degraded"] is False
    assert recovered["steps"][1]["status"] == "reused"
    assert recovered["steps"][3]["status"] == "executed"
    assert [p["id"] for p in recovered["recommendations"]] == ["P01", "P02"]
    assert recovered["recommendations"][0]["stock"] == 5


def test_partial_failure_has_unknown_stock_and_never_uses_catalog_quantity():
    def fetch(product_id):
        if product_id == "P01":
            raise TimeoutError()
        return 2

    result = recommendation_turn(SessionState(), load_products(), category="phone",
                                 budget=3000, inventory=InventoryService(fetch))
    assert result["degraded"]
    assert [p["id"] for p in result["recommendations"]] == ["P02", "P01"]
    unknown = result["recommendations"][1]
    assert unknown["stock"] is None
    assert unknown["stock_source"] == "unknown"
    assert unknown["stock_observed_at"] is None


def test_unexpected_programming_errors_are_not_disguised_as_outage():
    def fetch(product_id):
        raise TypeError("程序错误")

    with pytest.raises(TypeError):
        InventoryService(fetch).query("P01")
