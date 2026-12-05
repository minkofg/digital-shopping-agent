"""通过本机Ollama获取真实嵌入，使用Python标准库。"""

import json
from math import isfinite, sqrt
from urllib.error import URLError
from urllib.request import Request, urlopen


class EmbeddingError(RuntimeError):
    pass


def normalize_vectors(vectors, expected_count):
    if not isinstance(vectors, list) or len(vectors) != expected_count:
        raise EmbeddingError("嵌入返回数量与输入不符")
    normalized = []
    dimension = None
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise EmbeddingError("嵌入向量为空或格式错误")
        try:
            if not all(type(value) in (int, float) and isfinite(value) for value in vector):
                raise EmbeddingError("嵌入向量包含无效数值")
            norm = sqrt(sum(value * value for value in vector))
        except OverflowError as error:
            raise EmbeddingError("嵌入向量数值过大") from error
        if dimension is None:
            dimension = len(vector)
        if len(vector) != dimension:
            raise EmbeddingError("嵌入向量维度不一致")
        if not isfinite(norm) or norm == 0:
            raise EmbeddingError("嵌入向量长度无效")
        normalized.append([value / norm for value in vector])
    return normalized


class OllamaEmbeddings:
    def __init__(self, base_url="http://127.0.0.1:11434", model="qwen3-embedding:0.6b",
                 *, timeout=45):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def embed(self, texts):
        if not texts:
            return []
        payload = json.dumps({"model": self.model, "input": texts,
                              "truncate": False}, ensure_ascii=False).encode("utf-8")
        request = Request(self.base_url + "/api/embed", data=payload,
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = json.load(response)
        except (URLError, OSError, ValueError) as error:
            raise EmbeddingError("嵌入服务请求失败或响应格式错误") from error
        if not isinstance(body, dict):
            raise EmbeddingError("嵌入响应必须是对象")
        return normalize_vectors(body.get("embeddings"), len(texts))
