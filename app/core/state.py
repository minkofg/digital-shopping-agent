"""带来源和依赖关系的会话事实，以及独立的检查点快照。"""

from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from app.core.budget import BudgetFact


@dataclass
class Fact:
    value: Any
    source: str
    dependencies: tuple[str, ...] = ()
    valid: bool = True
    invalid_reason: str | None = None


class FactStore:
    def __init__(self):
        self._facts: dict[str, Fact] = {}

    def get(self, key):
        """只返回仍有效的事实副本，避免调用方绕过依赖更新。"""
        fact = self._facts.get(key)
        if fact is None or not fact.valid:
            return None
        return deepcopy(fact)

    def snapshot(self):
        """包含失效原因，供检查点和执行记录展示。"""
        return deepcopy(self._facts)

    def upstream(self, key):
        """由近及远列出上游依赖，供后续根因定位使用。"""
        pending = deque([key])
        seen = {key}
        result = []
        while pending:
            current = self._facts.get(pending.popleft())
            if current is None:
                continue
            for dependency in current.dependencies:
                if dependency not in seen:
                    seen.add(dependency)
                    result.append(dependency)
                    pending.append(dependency)
        return result

    def set(self, key, value, source, dependencies=()):
        """先检查依赖，再更新事实；内容变化时让下游结果失效。"""
        dependencies = tuple(dict.fromkeys(dependencies))
        for dependency in dependencies:
            fact = self._facts.get(dependency)
            if fact is None or not fact.valid:
                raise ValueError(f"依赖尚未满足：{dependency}")
            if dependency == key or key in self.upstream(dependency):
                raise ValueError(f"事实依赖不能形成循环：{key}")

        updated = Fact(deepcopy(value), source, dependencies)
        previous = self._facts.get(key)
        invalidated = []
        if previous is not None and previous != updated:
            invalidated = self.invalidate(key, f"上游事实已更新：{key}")
        self._facts[key] = updated
        return [name for name in invalidated if name != key]

    def invalidate(self, key, reason):
        """使指定事实及所有传递依赖失效，保留原值与原因供排查。"""
        pending = deque([key])
        seen = set()
        invalidated = []
        while pending:
            current_key = pending.popleft()
            if current_key in seen:
                continue
            seen.add(current_key)
            fact = self._facts.get(current_key)
            if fact is None:
                continue
            if fact.valid:
                fact.valid = False
                fact.invalid_reason = reason
                invalidated.append(current_key)
            for name, dependent in self._facts.items():
                if current_key in dependent.dependencies:
                    pending.append(name)
        return invalidated


@dataclass
class Checkpoint:
    name: str
    facts: dict[str, Fact]


@dataclass
class RecommendationTask:
    category: str | None = None
    budget: int | None = None
    requested_limit: int | None = None


@dataclass
class PendingRefund:
    confirmation_id: str
    user_id: str
    order: dict


@dataclass
class SessionState:
    facts: FactStore = field(default_factory=FactStore)
    checkpoints: list[Checkpoint] = field(default_factory=list)
    recommendation_task: RecommendationTask | None = None
    pending_refund: PendingRefund | None = None

    def set_budget(self, budget: BudgetFact):
        return self.facts.set("budget", budget, budget.source)

    def checkpoint(self, name):
        checkpoint = Checkpoint(name, self.facts.snapshot())
        self.checkpoints.append(checkpoint)
        return deepcopy(checkpoint)

    def reset(self):
        self.facts = FactStore()
        self.checkpoints.clear()
        self.recommendation_task = None
        self.pending_refund = None
