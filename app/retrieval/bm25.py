"""小型知识库的BM25召回，中文使用相邻双字词元。"""

from collections import Counter
from copy import deepcopy
from math import log
import re


def tokenize(text):
    tokens = []
    for part in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text.lower()):
        if "\u4e00" <= part[0] <= "\u9fff" and len(part) > 1:
            tokens.extend(part[index:index + 2] for index in range(len(part) - 1))
        else:
            tokens.append(part)
    return tokens


class BM25Retriever:
    def __init__(self, documents, *, k1=1.5, b=0.75):
        self.documents = deepcopy(documents)
        self.k1 = k1
        self.b = b
        self.frequencies = [Counter(tokenize(f"{doc['title']} {doc['text']}"))
                            for doc in self.documents]
        self.lengths = [sum(freq.values()) for freq in self.frequencies]
        self.average_length = sum(self.lengths) / len(self.lengths) if self.lengths else 0
        self.document_frequency = Counter(
            term for freq in self.frequencies for term in freq
        )

    def search(self, query, *, top_k=3, kind=None):
        if top_k <= 0 or not self.average_length:
            return []
        query_terms = set(tokenize(query))
        hits = []
        count = len(self.documents)
        for index, document in enumerate(self.documents):
            if kind is not None and document["kind"] != kind:
                continue
            score = 0.0
            for term in query_terms:
                frequency = self.frequencies[index][term]
                if not frequency:
                    continue
                df = self.document_frequency[term]
                idf = log(1 + (count - df + 0.5) / (df + 0.5))
                normalization = self.k1 * (
                    1 - self.b + self.b * self.lengths[index] / self.average_length
                )
                score += idf * frequency * (self.k1 + 1) / (frequency + normalization)
            if score > 0:
                hits.append({**deepcopy(document), "score": score, "retriever": "bm25"})
        hits.sort(key=lambda hit: (-hit["score"], hit["id"]))
        return hits[:top_k]
