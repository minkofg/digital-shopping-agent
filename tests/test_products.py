from app.tools.business import get_detail, load_products, search


def test_search_includes_price_boundary_and_out_of_stock_product():
    result = search(load_products(), "phone", 1399)
    assert [product["id"] for product in result] == ["P02"]
    assert result[0]["stock"] == 0


def test_search_returns_empty_when_budget_is_too_low():
    assert search(load_products(), "phone", 1000) == []


def test_search_respects_category():
    products = load_products()
    laptops = search(products, "laptop", 10000)
    assert laptops
    assert all(product["category"] == "laptop" and product["price"] <= 10000 for product in laptops)
    assert search(products, "laptop", 1000) == []
    assert search(products, "camera", 10000) == []


def test_get_detail_returns_product_and_none_for_unknown_id():
    products = load_products()
    assert get_detail(products, "P01")["price"] == 2999
    assert get_detail(products, "P99") is None


def test_load_products_from_outside_project(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    products = load_products()
    assert len(products) == 18
    assert {"P01", "P02"} <= {product["id"] for product in products}
    assert {product["category"] for product in products} == {"phone", "laptop", "tablet", "headphones"}
