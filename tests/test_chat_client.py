import io
import json

import pytest

from app.llm import chat
from app.llm.chat import ChatModel, ModelError


def test_chat_client_passes_tools_and_keeps_secret_out_of_body(monkeypatch):
    def fake_open(request, timeout):
        body = json.loads(request.data)
        assert request.full_url == "https://example.test/chat/completions"
        assert body["tools"] == [{"test": True}]
        assert "unit-test-key" not in request.data.decode()
        return io.BytesIO(json.dumps({"choices": [{"message": {
            "role": "assistant", "content": "你好"}}]}).encode())

    monkeypatch.setattr(chat, "urlopen", fake_open)
    model = ChatModel(api_key="unit-test-key", base_url="https://example.test")
    assert model.complete([], [{"test": True}])["content"] == "你好"


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{"message": {
    "role": "assistant", "tool_calls": [{"id": "broken"}]}}]}])
def test_invalid_model_response_is_typed_failure(monkeypatch, body):
    monkeypatch.setattr(chat, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(body).encode()))
    with pytest.raises(ModelError):
        ChatModel(api_key="unit-test-key").complete([], [])


def test_missing_api_key_is_explicit():
    with pytest.raises(ModelError):
        ChatModel(api_key="")
