"""商品数据读取与查询工具。"""

import json
from pathlib import Path


PRODUCTS_PATH = Path(__file__).resolve().parents[2] / "data" / "products.json"


def load_products(path=None):
    """读取商品列表，默认使用项目自带数据。"""
    product_path = PRODUCTS_PATH if path is None else Path(path)
    with product_path.open("r", encoding="utf-8") as file:
        return json.load(file)


def search(products, category, max_price):
    """列出符合品类和价格上限的商品，包括缺货商品。"""
    result = []
    for product in products:
        if product["category"] == category and product["price"] <= max_price:
            result.append(product)
    return result


def get_detail(products, product_id):
    """按商品编号查详情，编号不存在时返回 None。"""
    for product in products:
        if product["id"] == product_id:
            return product
    return None
