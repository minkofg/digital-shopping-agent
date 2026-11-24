from copy import deepcopy

import pytest

from app.tools.business import load_products
from app.tools.comparison import compare_products
from app.tools.inventory import InventoryService


def test_comparison_preserves_selection_and_facts_without_inventing_specs():
    products = load_products()
    before = deepcopy(products)
    result = compare_products(products, ["P02", "P01"])
    assert [p["id"] for p in result["products"]] == ["P02", "P01"]
    assert result["lowest_price_ids"] == ["P02"]
    assert result["price_difference"] == 1600
    assert result["spec_fields"] == ["内存与存储", "处理器", "屏幕", "电池与快充"]
    assert result["products"][0]["stock"] == 0
    assert result["products"][0]["specs"]["处理器"] == "天玑 6080"
    assert products == before


def test_comparison_without_specs_returns_empty_spec_fields():
    bare = [
        {"id": "X1", "name": "A", "category": "phone", "price": 100, "stock": 1},
        {"id": "X2", "name": "B", "category": "phone", "price": 200, "stock": 2},
    ]
    result = compare_products(bare, ["X1", "X2"])
    assert result["spec_fields"] == []
    assert result["products"][0]["specs"] == {}


def test_missing_spec_is_unknown_and_tied_prices_are_all_reported():
    products = load_products()
    products[0]["specs"] = {"memory_gb": 8}
    products[1]["price"] = products[0]["price"]
    result = compare_products(products, ["P01", "P02"])
    assert result["products"][1]["specs"]["memory_gb"] is None
    assert result["lowest_price_ids"] == ["P01", "P02"]
    assert result["price_difference"] == 0


@pytest.mark.parametrize("ids,code", [
    ([], "comparison_count"), (["P01", "P01"], "comparison_count"),
    (["P01", "P02", "P03", "P04", "P05"], "comparison_count"),
    (["P01", "P99"], "product_not_found"),
])
def test_invalid_selection_does_not_produce_partial_comparison(ids, code):
    result = compare_products(load_products(), ids)
    assert result["code"] == code
    assert "products" not in result


def test_cross_category_comparison_requests_reselection():
    products = load_products()
    products[1]["category"] = "laptop"
    assert compare_products(products, ["P01", "P02"])["code"] == "category_mismatch"


def test_stock_failure_uses_inventory_contract_in_comparison():
    def fetch(product_id):
        raise TimeoutError()

    result = compare_products(load_products(), ["P01", "P02"], inventory=InventoryService(fetch))
    assert result["degraded"]
    assert all(p["stock"] is None and p["stock_warning"] for p in result["products"])
