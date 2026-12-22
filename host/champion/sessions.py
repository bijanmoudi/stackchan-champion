"""Bounded in-memory session manager (no child data persistence)."""
from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass, field
import re
from threading import RLock
import time

from .game import GameEngine

@dataclass
class Session:
    engine: GameEngine = field(default_factory=GameEngine)
    last_access: float = 0.0

class Sessions:
    def __init__(self, *, capacity: int = 64, ttl_seconds: float = 3600, clock=time.monotonic):
        self._entries: OrderedDict[str, Session] = OrderedDict()
        self._capacity = capacity
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = RLock()

    def _get(self, key: str) -> Session:
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", key):
            raise ValueError("invalid session ID")
        now = self._clock()
        for expired in [k for k,v in self._entries.items() if now-v.last_access>self._ttl]:
            del self._entries[expired]
        if key not in self._entries:
            if len(self._entries) >= self._capacity:
                self._entries.popitem(last=False)
            self._entries[key] = Session()
        s = self._entries[key]
        s.last_access = now
        self._entries.move_to_end(key)
        return s

    def get(self, key: str) -> dict:
        with self._lock:
            return self._get(key).engine.snapshot()

    def event(self, key: str, event: dict) -> dict:
        with self._lock:
            return self._get(key).engine.handle(event, now=self._clock())
