"""FastAPI入口：python -m uvicorn app.main:app --host 127.0.0.1 --port 8001。"""

from copy import deepcopy
import json
import os
import sqlite3
from pathlib import Path
from queue import Queue
from threading import Thread
from time import perf_counter
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.llm.chat import ModelError
from app.runtime import AgentSession, Runtime


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class SessionInput(InputModel):
    user_id: str = Field(min_length=1, max_length=100)


class ChatInput(InputModel):
    message: str = Field(min_length=1, max_length=4000)


class ConfirmationInput(InputModel):
    confirmation_id: str = Field(min_length=1, max_length=100)


def _format_sse(event_type: str, payload: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _ensure_chat_model(session: AgentSession, runtime: Runtime):
    try:
        runtime.ensure_model(session)
    except ModelError as error:
        raise HTTPException(503, str(error)) from error


def _run_chat_turn(session: AgentSession, runtime: Runtime, message: str, on_event=None) -> dict:
    with session.lock, session.transaction():
        _ensure_chat_model(session, runtime)
        started = perf_counter()
        result = session.agent.chat(message, on_event=on_event, raise_model_errors=True)
        event = {
            "id": uuid4().hex,
            "type": "chat",
            "message": message,
            **result,
            "duration_ms": round((perf_counter() - started) * 1000, 3),
        }
        session.history.append(deepcopy(event))
        try:
            runtime.save_session(session)
        except sqlite3.Error as error:
            raise HTTPException(503, "暂时无法保存对话，会话未更新，请稍后重试。") from error
        return event


def create_app(runtime=None, *, offline_demo=False, live_demo=False):
    if runtime is None:
        default_db = Path(__file__).resolve().parents[1] / "data" / "gadget_agent.db"
        runtime = Runtime(db_path=os.getenv("APP_DB_PATH") or str(default_db))
    app = FastAPI(title="数码导购与售后 Agent", version="0.2.0")
    app.state.runtime = runtime
    web_dir = Path(__file__).resolve().parents[1] / "web"
    app.mount("/assets", StaticFiles(directory=web_dir), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(web_dir / "index.html")

    def current_session(authorization: Annotated[str | None, Header()] = None):
        scheme, _, token = (authorization or "").partition(" ")
        session = runtime.get_session(token) if scheme.lower() == "bearer" else None
        if session is None:
            raise HTTPException(401, "会话不存在，请先选择模拟用户创建会话。")
        return session

    SessionDependency = Annotated[AgentSession, Depends(current_session)]

    @app.get("/health")
    def health():
        storage_mode = "sqlite-memory" if runtime.db_path == ":memory:" else "sqlite"
        return {"status": "ok", "storage": storage_mode, "identity_mode": "demo"}

    @app.get("/api/demo-users")
    def demo_users():
        mode = "offline" if offline_demo else "live-demo" if live_demo else "model"
        return {"demo_mode": mode, "users": [{"id": user["id"], "name": user["name"]} for user in runtime.users]}

    @app.post("/api/sessions", status_code=201)
    def create_session(body: SessionInput):
        try:
            token = runtime.create_session(body.user_id)
        except ValueError as error:
            raise HTTPException(404, str(error)) from error
        except ModelError as error:
            raise HTTPException(503, str(error)) from error
        return {"session_token": token, "user_id": body.user_id, "identity_mode": "demo"}

    @app.get("/api/session")
    def session_info(session: SessionDependency):
        with session.lock:
            pending = session.agent.state.pending_refund
            return {
                "user_id": session.agent.user_id,
                "history": deepcopy(session.history),
                "pending_refund": None if pending is None else {
                    "confirmation_id": pending.confirmation_id,
                    "order_id": pending.order["id"],
                    "amount": pending.order["amount"],
                },
            }

    @app.post("/api/chat")
    def chat(body: ChatInput, session: SessionDependency):
        try:
            return _run_chat_turn(session, runtime, body.message)
        except ModelError as error:
            raise HTTPException(503, str(error)) from error

    @app.post("/api/chat/stream")
    def chat_stream(body: ChatInput, session: SessionDependency):
        with session.lock:
            _ensure_chat_model(session, runtime)
        events: Queue = Queue()
        sentinel = object()

        def emit(event_type: str, **payload):
            events.put((event_type, payload))

        def worker():
            try:
                final_event = _run_chat_turn(session, runtime, body.message, on_event=emit)
                events.put(("done", final_event))
            except Exception as error:
                detail = error.detail if isinstance(error, HTTPException) else str(error)
                events.put(("error", {"reply": f"处理请求失败：{detail}"}))
            finally:
                events.put(sentinel)

        Thread(target=worker, daemon=True).start()

        def generate():
            while True:
                item = events.get()
                if item is sentinel:
                    break
                event_type, payload = item
                yield _format_sse(event_type, payload)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/session/reset")
    def reset(session: SessionDependency):
        with session.lock, session.transaction():
            session.agent.reset()
            session.history.clear()
            try:
                runtime.save_session(session)
            except sqlite3.Error as error:
                raise HTTPException(503, "暂时无法保存重置操作，会话未更新，请稍后重试。") from error
            return {"kind": "reset", "reply": "已重置对话与任务状态，恢复用户初始默认偏好。"}

    def refund_action(body, session, *, confirm):
        try:
            result = runtime.record_refund(
                session, body.confirmation_id, confirm=confirm, event_id=uuid4().hex,
            )
        except sqlite3.Error as error:
            raise HTTPException(503, "暂时无法保存退款操作，订单与会话未更新，请稍后重试。") from error
        if result["kind"] == "blocked":
            raise HTTPException(409, result)
        return result

    @app.post("/api/refunds/confirm")
    def confirm(body: ConfirmationInput, session: SessionDependency):
        return refund_action(body, session, confirm=True)

    @app.post("/api/refunds/cancel")
    def cancel(body: ConfirmationInput, session: SessionDependency):
        return refund_action(body, session, confirm=False)

    return app


if os.getenv("GADGET_OFFLINE_DEMO") == "1":
    from app.demo import make_demo_runtime

    app = create_app(make_demo_runtime(), offline_demo=True)
elif os.getenv("GADGET_LIVE_DEMO") == "1":
    from app.demo import make_demo_runtime

    app = create_app(make_demo_runtime(offline=False), live_demo=True)
else:
    app = create_app()
