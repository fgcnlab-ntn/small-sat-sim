"""Request-level traces and aggregate inference metrics."""

from __future__ import annotations

import csv
import math
from dataclasses import asdict, dataclass
from typing import Iterable, Optional

from .workload import InferenceRequest, RequestStatus


@dataclass
class RequestTrace:
    request_id: str
    source: str
    selected_server: str
    model: str
    arrival_ms: float
    upload_ms: float
    queue_ms: float
    cold_start_ms: float
    inference_ms: float
    download_ms: float
    e2e_ms: float
    time_to_first_token_ms: float
    output_tokens: int
    tokens_per_second: float
    bytes_uploaded: int
    bytes_downloaded: int
    route_changes: int
    status: str
    failure_reason: Optional[str] = None


class InferenceMetrics:
    def __init__(self) -> None:
        self.traces: list[RequestTrace] = []

    def record(self, trace: RequestTrace) -> None:
        self.traces.append(trace)

    @staticmethod
    def _percentile(values: list[float], percentile: float) -> float:
        if not values:
            return math.nan
        ordered = sorted(values)
        index = (len(ordered) - 1) * percentile
        lower, upper = math.floor(index), math.ceil(index)
        if lower == upper:
            return ordered[lower]
        return ordered[lower] * (upper - index) + ordered[upper] * (index - lower)

    def summary(self) -> dict[str, float]:
        completed = [trace for trace in self.traces if trace.status == RequestStatus.COMPLETED.name]
        latencies = [trace.e2e_ms for trace in completed]
        total = len(self.traces)
        return {
            "requests": total,
            "completed": len(completed),
            "completion_rate": len(completed) / total if total else 0.0,
            "timeout_rate": sum(t.status == RequestStatus.TIMED_OUT.name for t in self.traces) / total if total else 0.0,
            "mean_e2e_ms": sum(latencies) / len(latencies) if latencies else math.nan,
            "p50_e2e_ms": self._percentile(latencies, 0.50),
            "p95_e2e_ms": self._percentile(latencies, 0.95),
            "p99_e2e_ms": self._percentile(latencies, 0.99),
        }

    def write_csv(self, path: str) -> None:
        if not self.traces:
            return
        rows = [asdict(trace) for trace in self.traces]
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
