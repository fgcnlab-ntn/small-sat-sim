"""Small deterministic discrete-event kernel used by inference simulations."""

from __future__ import annotations

import enum
import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, Optional


class EventType(enum.Enum):
    REQUEST_ARRIVED = enum.auto()
    UPLOAD_COMPLETED = enum.auto()
    INFERENCE_STARTED = enum.auto()
    INFERENCE_COMPLETED = enum.auto()
    DOWNLOAD_COMPLETED = enum.auto()
    LINK_CHANGED = enum.auto()
    REQUEST_TIMEOUT = enum.auto()


@dataclass(order=True)
class Event:
    time_ms: float
    sequence: int
    event_type: EventType = field(compare=False)
    payload: Any = field(default=None, compare=False)


class EventLoop:
    def __init__(self, start_ms: float = 0.0) -> None:
        self.now_ms = start_ms
        self._events: list[Event] = []
        self._sequence = itertools.count()
        self._handlers: dict[EventType, list[Callable[[Event], None]]] = {}

    def on(self, event_type: EventType, handler: Callable[[Event], None]) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def schedule(self, time_ms: float, event_type: EventType, payload: Any = None) -> Event:
        if time_ms < self.now_ms:
            raise ValueError("cannot schedule an event in the past")
        event = Event(time_ms, next(self._sequence), event_type, payload)
        heapq.heappush(self._events, event)
        return event

    def run(self, until_ms: Optional[float] = None) -> None:
        while self._events and (until_ms is None or self._events[0].time_ms <= until_ms):
            event = heapq.heappop(self._events)
            self.now_ms = event.time_ms
            for handler in self._handlers.get(event.event_type, []):
                handler(event)
        if until_ms is not None:
            self.now_ms = max(self.now_ms, until_ms)

    def clear(self) -> None:
        self._events.clear()
