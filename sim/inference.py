"""Inference model descriptions and deployed model instances."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class ModelProfile:
    """Hardware-independent characteristics of an inference model."""

    name: str
    memory_gb: float
    load_time_ms: float = 0.0
    input_bytes_per_token: float = 4.0
    output_bytes_per_token: float = 4.0
    prefill_ms_per_token: float = 0.0
    decode_ms_per_token: float = 0.0

    def __post_init__(self) -> None:
        numeric = (
            self.memory_gb,
            self.load_time_ms,
            self.input_bytes_per_token,
            self.output_bytes_per_token,
            self.prefill_ms_per_token,
            self.decode_ms_per_token,
        )
        if not self.name:
            raise ValueError("model name must not be empty")
        if any(value < 0 for value in numeric):
            raise ValueError("model profile values must be non-negative")

    def input_size_bytes(self, tokens: int, extra_bytes: int = 0) -> int:
        return int(tokens * self.input_bytes_per_token + extra_bytes)

    def output_size_bytes(self, tokens: int) -> int:
        return int(tokens * self.output_bytes_per_token)

    def execution_time_ms(self, input_tokens: int, output_tokens: int, speedup: float = 1.0) -> float:
        if speedup <= 0:
            raise ValueError("speedup must be greater than zero")
        return (
            input_tokens * self.prefill_ms_per_token
            + output_tokens * self.decode_ms_per_token
        ) / speedup


@dataclass
class ModelInstance:
    """A model deployment whose loaded/cache state belongs to one compute node."""

    profile: ModelProfile
    speedup: float = 1.0
    loaded: bool = False
    last_used_ms: Optional[float] = None
    active_requests: int = 0
    metadata: dict = field(default_factory=dict)

    def cold_start_delay_ms(self) -> float:
        return 0.0 if self.loaded else self.profile.load_time_ms

    def load(self, now_ms: float) -> float:
        delay = self.cold_start_delay_ms()
        self.loaded = True
        self.last_used_ms = now_ms + delay
        return delay

    def unload(self) -> None:
        if self.active_requests:
            raise RuntimeError("cannot unload a model with active requests")
        self.loaded = False

    def execution_time_ms(self, input_tokens: int, output_tokens: int, batch_size: int = 1) -> float:
        # A conservative, configurable batching approximation. Batch efficiency
        # may be overridden per instance for measured hardware profiles.
        efficiency = float(self.metadata.get("batch_efficiency", 0.75))
        multiplier = 1.0 + max(0, batch_size - 1) * (1.0 - efficiency)
        return self.profile.execution_time_ms(input_tokens, output_tokens, self.speedup) * multiplier
