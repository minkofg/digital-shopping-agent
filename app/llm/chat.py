"""OpenAI兼容的工具调用客户端；密钥只从环境读取，不写入文件。"""

import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen


class ModelError(RuntimeError):
    pass


class ChatModel:
    def __init__(self, *, api_key, base_url="https://api.deepseek.com",
                 model="deepseek-flash", timeout=45):
        if not api_key:
            raise ModelError("未配置DEEPSEEK_API_KEY")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls):
        return cls(api_key=os.getenv("DEEPSEEK_API_KEY"),
                   base_url=os.getenv("CHAT_BASE_URL", "https://api.deepseek.com"),
                   model=os.getenv("CHAT_MODEL", "deepseek-flash"))

    def complete(self, messages, tools):
        payload = {"model": self.model, "messages": messages, "tools": tools,
                   "tool_choice": "auto", "temperature": 0, "max_tokens": 1500,
                   "thinking": {"type": "disabled"}}
        request = Request(self.base_url + "/chat/completions",
                          data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          headers={"Authorization": f"Bearer {self.api_key}",
                                   "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = json.load(response)
            if not isinstance(body, dict) or not isinstance(body.get("choices"), list):
                raise ValueError("响应必须包含 choices 列表")
            choice = body["choices"][0]
            if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
                raise ValueError("choice 与 message 必须是对象")
            message = choice["message"]
            if message.get("role") != "assistant":
                raise ValueError("响应角色错误")
            if message.get("content") is not None and not isinstance(message["content"], str):
                raise ValueError("响应内容必须是文本或 null")
            calls = message.get("tool_calls")
            calls = [] if calls is None else calls
            if not isinstance(calls, list) or len(calls) > 8:
                raise ValueError("工具调用列表有误")
            for call in calls:
                if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                    raise ValueError("工具调用必须是对象")
                if not all(isinstance(value, str) and value for value in (
                    call["id"], call["function"]["name"], call["function"]["arguments"]
                )):
                    raise ValueError("工具调用格式错误")
            return {key: message[key] for key in ("role", "content", "tool_calls") if key in message}
        except (URLError, OSError, ValueError, KeyError, IndexError, TypeError) as error:
            raise ModelError("模型服务不可用或返回格式错误，请稍后重试。") from error
