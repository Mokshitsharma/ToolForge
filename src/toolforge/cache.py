"""In-process caches for parsed specs and first-round tool plans (used by `serve`).

What / where / TTL / invalidation / stampede (see ADR 0003):
  * parsed specs: key = (user, sha256 of the canonical spec JSON). In memory, LRU,
    TTL 1 h. A changed spec has a new hash, so there is nothing to invalidate.
  * tool plans: key = (user, spec hash, designer, model, max_tools). Only the first
    design of a build (no feedback) is cached; redesigns always call the model.
  * single-flight: one lock per key, so concurrent builds of the same spec make one
    parse / one LLM call.
  * keys always include the user, so one user's pasted (possibly private) spec or plan
    is never served to another.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, TypeVar

from .models import ApiSpec, ToolPlan

T = TypeVar("T")


def content_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class TTLCache:
    def __init__(self, max_entries: int = 128, ttl_s: float = 3600.0) -> None:
        self.max_entries, self.ttl_s = max_entries, ttl_s
        self._data: OrderedDict[tuple, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self._key_locks: dict[tuple, threading.Lock] = {}
        self.hits = self.misses = 0

    def _get(self, key: tuple) -> tuple[bool, Any]:
        with self._lock:
            item = self._data.get(key)
            if item and item[0] > time.monotonic():
                self._data.move_to_end(key)
                return True, item[1]
            if item:
                del self._data[key]
            return False, None

    def get_or_compute(self, key: tuple, compute: Callable[[], T]) -> T:
        found, value = self._get(key)
        if found:
            with self._lock:
                self.hits += 1
            return value
        with self._lock:
            key_lock = self._key_locks.setdefault(key, threading.Lock())
        with key_lock:  # single flight: one computation per key at a time
            found, value = self._get(key)
            with self._lock:
                if found:
                    self.hits += 1
                else:
                    self.misses += 1
            if found:
                return value
            value = compute()
            with self._lock:
                self._data[key] = (time.monotonic() + self.ttl_s, value)
                self._data.move_to_end(key)
                while len(self._data) > self.max_entries:
                    old, _ = self._data.popitem(last=False)
                    self._key_locks.pop(old, None)
            return value

    @property
    def hit_ratio(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0


class BuildCache:
    def __init__(self, ttl_s: float = 3600.0) -> None:
        self.specs = TTLCache(128, ttl_s)
        self.plans = TTLCache(256, ttl_s)


class CachingDesigner:
    """Wraps a designer; caches the first-round plan per (user, spec, settings)."""

    def __init__(self, inner: Any, cache: BuildCache, user: str, name: str) -> None:
        self.inner, self.cache, self.user, self.name = inner, cache, user, name

    def design(self, api: ApiSpec, max_tools: int, feedback: list[str]) -> ToolPlan:
        if feedback:
            return self.inner.design(api, max_tools, feedback)
        key = (self.user, content_hash(api.model_dump()), self.name, max_tools)
        plan = self.cache.plans.get_or_compute(key, lambda: self.inner.design(api, max_tools, []))
        return plan.model_copy(deep=True)
