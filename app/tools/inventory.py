"""可注入库存查询，失败时使用限时缓存并保留观测来源。"""

from copy import deepcopy
from datetime import datetime, timezone
from time import monotonic


class InventoryService:
    def __init__(self, fetch_quantity, *, cache_ttl=300, clock=monotonic):
        self.fetch_quantity = fetch_quantity
        self.cache_ttl = cache_ttl
        self.clock = clock
        self._cache = {}

    def query(self, product_id):
        try:
            quantity = self.fetch_quantity(product_id)
            if type(quantity) is not int or quantity < 0:
                raise ValueError("库存数量无效")
        except (TimeoutError, ConnectionError, OSError, ValueError):
            cached = self._cache.get(product_id)
            if cached is not None and self.clock() - cached[0] <= self.cache_ttl:
                return {**deepcopy(cached[1]), "source": "cache",
                        "warning": "库存查询失败，使用历史缓存，需再次确认。"}
            return {"quantity": None, "source": "unknown", "observed_at": None,
                    "warning": "库存查询失败且无有效缓存，当前库存未知。"}
        observation = {
            "quantity": quantity, "source": "live",
            "observed_at": datetime.now(timezone.utc).isoformat(), "warning": None,
        }
        self._cache[product_id] = (self.clock(), deepcopy(observation))
        return observation
