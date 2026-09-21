"""Structured, deterministic events and human-readable logging."""
from dataclasses import dataclass, field
import logging
from typing import Any


@dataclass(frozen=True)
class Event:
    timestamp: int
    event_type: str
    related_vsg: str | None
    related_satellite: str | None
    related_vnf: str | None
    details: dict[str, Any] = field(default_factory=dict)
    sequence: int = 0


class EventLog:
    """Single event sink; sequence resolves simultaneous event ordering."""
    def __init__(self) -> None:
        self.events: list[Event] = []
        self.logger = logging.getLogger('GSFC')

    def emit(self, timestamp: int, event_type: str, related_vsg: str | None = None,
             related_satellite: str | None = None, related_vnf: str | None = None,
             **details: Any) -> None:
        event = Event(timestamp, event_type, related_vsg, related_satellite,
                      related_vnf, details, len(self.events))
        self.events.append(event)
        self.logger.info('[t=%s] %s %s %s %s %s', timestamp, event_type,
                         related_vsg or '', related_satellite or '', related_vnf or '', details)
