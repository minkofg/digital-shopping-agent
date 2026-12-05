"""运行数据与持久化会话管理，使用模拟用户进行本地演示。"""

from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import Lock, RLock

from app.agent import ShoppingAgent
from app.llm.chat import ChatModel
from app.llm.embeddings import OllamaEmbeddings
from app.retrieval.documents import build_knowledge_documents
from app.retrieval.hybrid import HybridRetriever
from app.storage import RefundConflict, SQLiteStore
from app.tools.business import get_detail, load_products
from app.tools.inventory import InventoryService
from app.tools.orders import get_user, load_orders, load_users


@dataclass
class AgentSession:
    agent: ShoppingAgent
    token: str = ""
    history: list = field(default_factory=list)
    lock: Lock = field(default_factory=Lock)

    @contextmanager
    def transaction(self):
        """调用方持有会话锁；持久化或处理失败时恢复完整对话状态。"""
        state, messages, history = deepcopy((self.agent.state, self.agent.messages, self.history))
        try:
            yield
        except Exception:
            self.agent.state = state
            self.agent.messages = messages
            self.history = history
            raise


class Runtime:
    def __init__(self, *, model_factory=None, retriever_factory=None, today=None, db_path=None):
        self.db_path = ":memory:" if db_path is None else str(db_path)
        self.store = SQLiteStore(self.db_path)
        self.users = load_users()
        self.products = load_products()
        self.store.seed_orders(load_orders())
        self.orders = self.store.list_orders()
        self.model_factory = model_factory or ChatModel.from_env
        self.retriever_factory = retriever_factory or (
            lambda: HybridRetriever(build_knowledge_documents(self.products), OllamaEmbeddings())
        )
        self.today = today
        self.sessions = {}
        self.sessions_lock = Lock()
        self.order_lock = RLock()

    def _build_agent(self, user_id, *, load_model=True):
        return ShoppingAgent(
            user_id=user_id,
            users=self.users,
            products=self.products,
            orders=self.orders,
            model=self.model_factory() if load_model else None,
            retriever=self.retriever_factory(),
            inventory=InventoryService(lambda product_id: get_detail(self.products, product_id)["stock"]),
            order_lock=self.order_lock,
            today=self.today,
        )

    def create_session(self, user_id):
        if get_user(self.users, user_id) is None:
            raise ValueError("模拟用户不存在")
        agent = self._build_agent(user_id)
        token = token_urlsafe(32)
        session = AgentSession(agent=agent, token=token)
        self.store.save_session(token, user_id, agent.state, agent.messages, session.history)
        with self.sessions_lock:
            self.sessions[token] = session
        return token

    def get_session(self, token):
        if not token:
            return None
        with self.sessions_lock:
            cached = self.sessions.get(token)
        if cached is not None:
            return cached
        saved = self.store.load_session(token)
        if saved is None:
            return None
        agent = self._build_agent(saved["user_id"], load_model=False)
        agent.state = saved["state"]
        agent.messages = saved["messages"]
        restored = AgentSession(agent=agent, token=token, history=saved["history"])
        with self.sessions_lock:
            return self.sessions.setdefault(token, restored)

    def ensure_model(self, session: AgentSession):
        """在会话锁内调用；读取或恢复状态无需初始化模型。"""
        if session.agent.model is None:
            session.agent.model = self.model_factory()

    def save_session(self, session: AgentSession, *, order=None):
        if session.token:
            self.store.save_session(
                session.token,
                session.agent.user_id,
                session.agent.state,
                session.agent.messages,
                session.history,
                order=order,
            )

    def record_refund(self, session: AgentSession, confirmation_id, *, confirm, event_id):
        """串行执行退款受理，持久化失败时回滚内存中的订单与会话状态。"""
        with session.lock, self.order_lock:
            agent = session.agent
            pending = deepcopy(agent.state.pending_refund)
            message_count, history_count = len(agent.messages), len(session.history)
            order = next((item for item in self.orders
                          if pending is not None and item["id"] == pending.order["id"]
                          and item["user_id"] == agent.user_id), None)
            order_before = deepcopy(order) if confirm and order is not None else None
            try:
                result = agent.confirm(confirmation_id) if confirm else agent.cancel(confirmation_id)
                session.history.append({
                    "id": event_id,
                    "type": "confirm_refund" if confirm else "cancel_refund",
                    **deepcopy(result),
                })
                try:
                    self.save_session(session, order=order if result["kind"] == "accepted" else None)
                except RefundConflict:
                    # 另一个 Runtime 已更新订单；丢弃本次受理并按数据库状态重新核验。
                    current = next(item for item in self.store.list_orders() if item["id"] == order["id"])
                    order.clear()
                    order.update(current)
                    order_before = deepcopy(current)
                    agent.state.pending_refund = pending
                    del agent.messages[message_count:]
                    del session.history[history_count:]
                    result = agent.confirm(confirmation_id)
                    session.history.append({"id": event_id, "type": "confirm_refund", **deepcopy(result)})
                    self.save_session(session)
                return result
            except Exception:
                agent.state.pending_refund = pending
                del agent.messages[message_count:]
                del session.history[history_count:]
                if order_before is not None:
                    order.clear()
                    order.update(order_before)
                raise
