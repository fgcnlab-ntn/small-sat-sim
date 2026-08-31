"""Payload-aware network paths, contention, loss, retry, and rerouting."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import networkx as nx


@dataclass
class FlowResult:
    source: Any
    destination: Any
    payload_bytes: int
    path: list[Any]
    started_ms: float
    completed_ms: float
    propagation_ms: float
    transmission_ms: float
    queue_ms: float
    retransmission_ms: float = 0.0
    route_changes: int = 0
    bytes_transferred: int = 0

    @property
    def latency_ms(self) -> float:
        return self.completed_ms - self.started_ms


class NetworkModel:
    """A dynamic graph whose edge attributes describe network capacity.

    Required/default edge attributes are ``bandwidth_bps`` (or
    ``bandwidth_mbps``), ``propagation_delay_ms`` (or ``delay_ms``),
    ``queue_delay_ms`` and ``loss_rate`` (or ``loss_pct``).
    """

    def __init__(
        self,
        graph: Optional[nx.Graph] = None,
        topology_provider: Optional[Callable[[float], nx.Graph]] = None,
        max_retries: int = 2,
        transfer_chunk_bytes: Optional[int] = None,
    ) -> None:
        self.graph = graph or nx.Graph()
        self.topology_provider = topology_provider
        self.max_retries = max_retries
        if transfer_chunk_bytes is not None and transfer_chunk_bytes <= 0:
            raise ValueError("transfer_chunk_bytes must be greater than zero")
        self.transfer_chunk_bytes = transfer_chunk_bytes
        self.edge_available_at_ms: dict[frozenset, float] = {}

    @classmethod
    def from_link_manager(cls, link_manager, **kwargs) -> "NetworkModel":
        """Use the performance attributes maintained by an existing LinkManager."""
        return cls(graph=link_manager.satellites_graph, **kwargs)

    def graph_at(self, time_ms: float) -> nx.Graph:
        return self.topology_provider(time_ms) if self.topology_provider else self.graph

    @staticmethod
    def bandwidth_bps(data: dict) -> float:
        value = data.get("bandwidth_bps")
        if value is None:
            value = float(data.get("bandwidth_mbps", 100.0)) * 1_000_000
        if value <= 0:
            raise ValueError("edge bandwidth must be greater than zero")
        return float(value)

    @staticmethod
    def propagation_ms(data: dict) -> float:
        return float(data.get("propagation_delay_ms", data.get("delay_ms", 0.0)))

    @staticmethod
    def loss_rate(data: dict) -> float:
        if "loss_rate" in data:
            return min(1.0, max(0.0, float(data["loss_rate"])))
        return min(1.0, max(0.0, float(data.get("loss_pct", 0.0)) / 100.0))

    def edge_latency_ms(self, data: dict, payload_bytes: int, now_ms: float = 0.0, edge=None) -> float:
        transmission = payload_bytes * 8 / self.bandwidth_bps(data) * 1000.0
        queue = float(data.get("queue_delay_ms", data.get("queue_ms", 0.0)))
        if edge is not None:
            queue += max(0.0, self.edge_available_at_ms.get(frozenset(edge), now_ms) - now_ms)
        return self.propagation_ms(data) + transmission + queue

    def shortest_path(self, source: Any, destination: Any, payload_bytes: int, now_ms: float = 0.0) -> list[Any]:
        graph = self.graph_at(now_ms)
        return nx.shortest_path(
            graph,
            source,
            destination,
            weight=lambda u, v, data: self.edge_latency_ms(data, payload_bytes, now_ms, (u, v)),
        )

    def estimate_transfer_ms(self, source: Any, destination: Any, payload_bytes: int, now_ms: float = 0.0) -> float:
        path = self.shortest_path(source, destination, payload_bytes, now_ms)
        graph = self.graph_at(now_ms)
        return sum(
            self.edge_latency_ms(graph[u][v], payload_bytes, now_ms, (u, v))
            for u, v in zip(path, path[1:])
        )

    def transfer(self, source: Any, destination: Any, payload_bytes: int, now_ms: float = 0.0) -> FlowResult:
        if payload_bytes < 0:
            raise ValueError("payload_bytes must be non-negative")
        cursor = now_ms
        propagation = transmission = queue = retry = 0.0
        remaining = payload_bytes
        previous_path = None
        route_changes = 0
        path = []
        # Chunking lets a topology provider change routes between portions of a
        # large transfer while retaining already delivered bytes.
        while remaining > 0 or (payload_bytes == 0 and previous_path is None):
            chunk = min(remaining, self.transfer_chunk_bytes or max(1, payload_bytes))
            path = self.shortest_path(source, destination, chunk, cursor)
            if previous_path is not None and path != previous_path:
                route_changes += 1
            previous_path = path
            graph = self.graph_at(cursor)
            for u, v in zip(path, path[1:]):
                data = graph[u][v]
                edge_key = frozenset((u, v))
                edge_queue = max(0.0, self.edge_available_at_ms.get(edge_key, cursor) - cursor)
                edge_queue += float(data.get("queue_delay_ms", data.get("queue_ms", 0.0)))
                edge_transmission = chunk * 8 / self.bandwidth_bps(data) * 1000.0
                edge_propagation = self.propagation_ms(data)
                loss = self.loss_rate(data)
                retries = min(self.max_retries, int(math.ceil(loss / max(1e-12, 1.0 - loss)))) if loss else 0
                edge_retry = retries * (edge_transmission + edge_propagation)
                propagation += edge_propagation
                transmission += edge_transmission
                queue += edge_queue
                retry += edge_retry
                cursor += edge_queue + edge_transmission + edge_propagation + edge_retry
                self.edge_available_at_ms[edge_key] = cursor - edge_propagation
            remaining -= chunk
            if payload_bytes == 0:
                break
        return FlowResult(
            source, destination, payload_bytes, path, now_ms, cursor,
            propagation, transmission, queue, retry, route_changes,
            bytes_transferred=payload_bytes,
        )
