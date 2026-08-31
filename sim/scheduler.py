"""Policies for inference server selection and admission control."""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Iterable, Optional

import networkx as nx

from .compute import ComputeNode
from .traffic import NetworkModel
from .workload import InferenceRequest


@dataclass
class PlacementEstimate:
    server: ComputeNode
    upload_ms: float
    queue_ms: float
    cold_start_ms: float
    execution_ms: float
    download_ms: float

    @property
    def completion_ms(self) -> float:
        return self.upload_ms + self.queue_ms + self.cold_start_ms + self.execution_ms + self.download_ms


class ServerSelectionPolicy(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    def select(
        self,
        request: InferenceRequest,
        servers: Iterable[ComputeNode],
        network: NetworkModel,
        now_ms: float,
    ) -> Optional[PlacementEstimate]:
        raise NotImplementedError


class MinimumCompletionTimePolicy(ServerSelectionPolicy):
    def estimate(self, request: InferenceRequest, server: ComputeNode, network: NetworkModel, now_ms: float):
        if not server.has_model(request.model_name):
            return None
        instance = server.models[request.model_name]
        profile = instance.profile
        try:
            upload = network.estimate_transfer_ms(
                request.source, server.platform,
                profile.input_size_bytes(request.input_tokens, request.input_extra_bytes), now_ms,
            )
            queue = server.estimated_queue_delay_ms(now_ms + upload)
            cold = instance.cold_start_delay_ms()
            execution = instance.execution_time_ms(request.input_tokens, request.max_output_tokens)
            download = network.estimate_transfer_ms(
                server.platform, request.source,
                profile.output_size_bytes(request.max_output_tokens), now_ms + upload + queue + cold + execution,
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None
        return PlacementEstimate(server, upload, queue, cold, execution, download)

    def select(self, request, servers, network, now_ms):
        estimates = [self.estimate(request, server, network, now_ms) for server in servers]
        valid = [estimate for estimate in estimates if estimate is not None]
        if request.absolute_deadline_ms is not None:
            valid = [e for e in valid if now_ms + e.completion_ms <= request.absolute_deadline_ms]
        return min(valid, key=lambda item: item.completion_ms, default=None)

    def select_replicas(self, request, servers, network, now_ms, replica_count=2):
        """Return distinct ranked replicas for speculative/HA execution."""
        if replica_count <= 0:
            raise ValueError("replica_count must be greater than zero")
        valid = [self.estimate(request, server, network, now_ms) for server in servers]
        valid = [estimate for estimate in valid if estimate is not None]
        return sorted(valid, key=lambda item: item.completion_ms)[:replica_count]


class LeastLoadedPolicy(MinimumCompletionTimePolicy):
    def select(self, request, servers, network, now_ms):
        candidates = [server for server in servers if server.has_model(request.model_name)]
        candidates.sort(key=lambda server: (server.utilization, server.estimated_queue_delay_ms(now_ms)))
        for server in candidates:
            estimate = self.estimate(request, server, network, now_ms)
            if estimate is not None:
                return estimate
        return None
