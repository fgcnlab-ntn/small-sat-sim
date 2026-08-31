"""Inference requests and their lifecycle."""

from __future__ import annotations

import enum
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional


class RequestStatus(enum.Enum):
    CREATED = enum.auto()
    UPLOADING = enum.auto()
    QUEUED = enum.auto()
    RUNNING = enum.auto()
    DOWNLOADING = enum.auto()
    COMPLETED = enum.auto()
    FAILED = enum.auto()
    TIMED_OUT = enum.auto()


@dataclass
class InferenceRequest:
    source: Any
    model_name: str
    arrival_time_ms: float
    input_tokens: int
    max_output_tokens: int
    deadline_ms: Optional[float] = None
    priority: int = 0
    input_extra_bytes: int = 0
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: RequestStatus = field(default=RequestStatus.CREATED, init=False)
    selected_server: Any = field(default=None, init=False, repr=False)
    timestamps: dict[str, float] = field(default_factory=dict, init=False)
    metadata: dict = field(default_factory=dict)
    failure_reason: Optional[str] = field(default=None, init=False)

    def __post_init__(self) -> None:
        if not self.model_name:
            raise ValueError("model_name must not be empty")
        if self.input_tokens < 0 or self.max_output_tokens < 0 or self.input_extra_bytes < 0:
            raise ValueError("token and byte counts must be non-negative")
        if self.deadline_ms is not None and self.deadline_ms <= 0:
            raise ValueError("deadline_ms must be greater than zero")
        self.timestamps["created_ms"] = self.arrival_time_ms

    @property
    def absolute_deadline_ms(self) -> Optional[float]:
        if self.deadline_ms is None:
            return None
        return self.arrival_time_ms + self.deadline_ms

    @property
    def is_terminal(self) -> bool:
        return self.status in {RequestStatus.COMPLETED, RequestStatus.FAILED, RequestStatus.TIMED_OUT}

    def transition(self, status: RequestStatus, at_ms: float) -> None:
        if self.is_terminal:
            raise RuntimeError("a terminal request cannot transition")
        self.status = status
        self.timestamps[status.name.lower() + "_ms"] = at_ms

    def fail(self, reason: str, at_ms: float, timed_out: bool = False) -> None:
        self.failure_reason = reason
        self.transition(RequestStatus.TIMED_OUT if timed_out else RequestStatus.FAILED, at_ms)

