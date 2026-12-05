"""SQLite 持久化存储：保存模拟订单状态、会话历史与可恢复的事实状态。"""

from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from threading import RLock

from app.core.budget import BudgetFact
from app.core.state import (
    Checkpoint,
    Fact,
    FactStore,
    PendingRefund,
    RecommendationTask,
    SessionState,
)


class RefundConflict(RuntimeError):
    """订单已不处于可退款旧状态，本次事务未提交。"""


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _serialize_fact(fact: Fact):
    value = fact.value
    value_type = "json"
    if isinstance(value, BudgetFact):
        value = asdict(value)
        value_type = "budget_fact"
    return {
        "value_type": value_type,
        "value": value,
        "source": fact.source,
        "dependencies": list(fact.dependencies),
        "valid": fact.valid,
        "invalid_reason": fact.invalid_reason,
    }


def _deserialize_fact(raw: dict) -> Fact:
    value = raw["value"]
    if raw.get("value_type") == "budget_fact":
        value = BudgetFact(**value)
    return Fact(
        value=value,
        source=raw["source"],
        dependencies=tuple(raw.get("dependencies", ())),
        valid=raw.get("valid", True),
        invalid_reason=raw.get("invalid_reason"),
    )


def serialize_session_state(state: SessionState) -> dict:
    """将 SessionState（含 FactStore、检查点与待确认退款）转为可 JSON 序列化字典。"""
    facts = {
        key: _serialize_fact(fact)
        for key, fact in state.facts.snapshot().items()
    }
    checkpoints = [
        {
            "name": cp.name,
            "facts": {key: _serialize_fact(fact) for key, fact in cp.facts.items()},
        }
        for cp in state.checkpoints
    ]
    task = asdict(state.recommendation_task) if state.recommendation_task is not None else None
    pending = asdict(state.pending_refund) if state.pending_refund is not None else None
    return {
        "facts": facts,
        "checkpoints": checkpoints,
        "recommendation_task": task,
        "pending_refund": pending,
    }


def deserialize_session_state(payload: dict) -> SessionState:
    """从持久化字典还原 SessionState，保留依赖链、失效原因与待确认退款。"""
    store = FactStore()
    store._facts = {
        key: _deserialize_fact(raw)
        for key, raw in payload.get("facts", {}).items()
    }
    checkpoints = [
        Checkpoint(
            name=cp["name"],
            facts={key: _deserialize_fact(raw) for key, raw in cp.get("facts", {}).items()},
        )
        for cp in payload.get("checkpoints", [])
    ]
    raw_task = payload.get("recommendation_task")
    task = RecommendationTask(**raw_task) if raw_task is not None else None
    raw_pending = payload.get("pending_refund")
    pending = PendingRefund(**raw_pending) if raw_pending is not None else None
    return SessionState(
        facts=store,
        checkpoints=checkpoints,
        recommendation_task=task,
        pending_refund=pending,
    )


class SQLiteStore:
    """基于标准库 sqlite3 的线程安全持久化层。"""

    def __init__(self, db_path=":memory:"):
        self.db_path = str(db_path)
        self._lock = RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    messages_json TEXT NOT NULL,
                    history_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    def seed_orders(self, orders: list[dict]):
        """仅插入尚不存在的初始订单，不覆盖已持久化更新的订单状态。"""
        now = _utc_now()
        with self._lock:
            with self._conn:
                for order in orders:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO orders (id, user_id, data_json, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            order["id"],
                            order["user_id"],
                            json.dumps(order, ensure_ascii=False),
                            now,
                        ),
                    )

    def list_orders(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data_json FROM orders ORDER BY id ASC"
            ).fetchall()
            return [json.loads(row["data_json"]) for row in rows]

    def save_session(
        self,
        token: str,
        user_id: str,
        state: SessionState,
        messages: list[dict],
        history: list[dict],
        *,
        order: dict | None = None,
    ):
        """持久化会话状态，并在同一事务内按需同步已确认的订单状态。"""
        now = _utc_now()
        with self._lock, self._conn:
            if order is not None:
                if order["user_id"] != user_id:
                    raise ValueError("订单与会话用户不一致")
                written = self._conn.execute(
                    """
                    UPDATE orders SET data_json = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                        AND json_extract(data_json, '$.status') = 'delivered'
                    """,
                    (json.dumps(order, ensure_ascii=False), now, order["id"], user_id),
                )
                if written.rowcount != 1:
                    raise RefundConflict("订单状态已变化，未重复受理退款")
            self._conn.execute(
                """
                INSERT OR REPLACE INTO sessions
                    (token, user_id, state_json, messages_json, history_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    user_id,
                    json.dumps(serialize_session_state(state), ensure_ascii=False),
                    json.dumps(messages, ensure_ascii=False),
                    json.dumps(history, ensure_ascii=False),
                    now,
                ),
            )

    def load_session(self, token: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT user_id, state_json, messages_json, history_json
                FROM sessions WHERE token = ?
                """,
                (token,),
            ).fetchone()
            if row is None:
                return None
            return {
                "user_id": row["user_id"],
                "state": deserialize_session_state(json.loads(row["state_json"])),
                "messages": json.loads(row["messages_json"]),
                "history": json.loads(row["history_json"]),
            }
