"""Compute resources, admission control, queues, cache, and model migration."""

from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any, Optional

from .inference import ModelInstance
from .workload import InferenceRequest


@dataclass(frozen=True)
class Accelerator:
    name: str
    memory_gb: float
    speedup: float = 1.0

    def __post_init__(self) -> None:
        if self.memory_gb < 0 or self.speedup <= 0:
            raise ValueError("invalid accelerator capacity")


class ComputeNode:
    def __init__(
        self,
        platform: Any,
        cpu_capacity: float = 1.0,
        memory_gb: float = 0.0,
        accelerators: Optional[list[Accelerator]] = None,
        max_concurrency: int = 1,
        batching_window_ms: float = 0.0,
        max_batch_size: int = 1,
    ) -> None:
        if cpu_capacity <= 0 or memory_gb < 0 or max_concurrency <= 0:
            raise ValueError("invalid compute capacity")
        if batching_window_ms < 0 or max_batch_size <= 0:
            raise ValueError("invalid batching configuration")
        self.platform = platform
        self.cpu_capacity = cpu_capacity
        self.memory_gb = memory_gb
        self.accelerators = list(accelerators or [])
        self.max_concurrency = max_concurrency
        self.batching_window_ms = batching_window_ms
        self.max_batch_size = max_batch_size
        self.models: dict[str, ModelInstance] = {}
        self.active_requests: dict[str, InferenceRequest] = {}
        self._queue: list[tuple[int, float, int, InferenceRequest]] = []
        self._sequence = itertools.count()
        self.available_at_ms = 0.0

    @property
    def total_memory_gb(self) -> float:
        return self.memory_gb + sum(item.memory_gb for item in self.accelerators)

    @property
    def used_model_memory_gb(self) -> float:
        return sum(instance.profile.memory_gb for instance in self.models.values() if instance.loaded)

    @property
    def utilization(self) -> float:
        return len(self.active_requests) / self.max_concurrency

    def deploy_model(self, instance: ModelInstance, load: bool = False, now_ms: float = 0.0) -> None:
        name = instance.profile.name
        previous = self.models.get(name)
        previous_memory = previous.profile.memory_gb if previous and previous.loaded else 0.0
        requested = instance.profile.memory_gb if load else 0.0
        if self.used_model_memory_gb - previous_memory + requested > self.total_memory_gb:
            raise MemoryError(f"not enough memory to deploy {name}")
        self.models[name] = instance
        if load:
            instance.load(now_ms)

    def has_model(self, name: str) -> bool:
        return name in self.models

    def ensure_loaded(self, name: str, now_ms: float) -> float:
        instance = self.models[name]
        if not instance.loaded and self.used_model_memory_gb + instance.profile.memory_gb > self.total_memory_gb:
            self.evict_models(instance.profile.memory_gb)
        return instance.load(now_ms)

    def evict_models(self, required_gb: float = 0.0) -> list[str]:
        evicted = []
        candidates = sorted(
            (item for item in self.models.values() if item.loaded and item.active_requests == 0),
            key=lambda item: item.last_used_ms if item.last_used_ms is not None else float("-inf"),
        )
        while self.used_model_memory_gb + required_gb > self.total_memory_gb and candidates:
            instance = candidates.pop(0)
            instance.unload()
            evicted.append(instance.profile.name)
        if self.used_model_memory_gb + required_gb > self.total_memory_gb:
            raise MemoryError("not enough evictable model memory")
        return evicted

    def migrate_model_to(self, name: str, target: "ComputeNode", now_ms: float, bandwidth_bps: float) -> float:
        if bandwidth_bps <= 0:
            raise ValueError("bandwidth_bps must be greater than zero")
        source = self.models[name]
        clone = ModelInstance(source.profile, speedup=source.speedup, metadata=dict(source.metadata))
        transfer_ms = source.profile.memory_gb * 8e9 / bandwidth_bps * 1000.0
        target.deploy_model(clone, load=False)
        if source.loaded:
            if target.used_model_memory_gb + source.profile.memory_gb > target.total_memory_gb:
                target.evict_models(source.profile.memory_gb)
            clone.loaded = True
        clone.last_used_ms = now_ms + transfer_ms
        return transfer_ms

    def enqueue(self, request: InferenceRequest) -> None:
        heapq.heappush(
            self._queue,
            (-request.priority, request.arrival_time_ms, next(self._sequence), request),
        )

    def next_batch(self, limit: Optional[int] = None) -> list[InferenceRequest]:
        if not self._queue:
            return []
        first = heapq.heappop(self._queue)[3]
        batch = [first]
        deferred = []
        batch_limit = min(self.max_batch_size, limit if limit is not None else self.max_batch_size)
        while self._queue and len(batch) < batch_limit:
            item = heapq.heappop(self._queue)
            candidate = item[3]
            if candidate.model_name == first.model_name:
                batch.append(candidate)
            else:
                deferred.append(item)
        for item in deferred:
            heapq.heappush(self._queue, item)
        return batch

    def estimated_queue_delay_ms(self, now_ms: float) -> float:
        return max(0.0, self.available_at_ms - now_ms)
