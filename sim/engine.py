"""End-to-end, discrete-event inference simulation orchestration."""

from __future__ import annotations

from typing import Iterable, Optional

import networkx as nx

from .compute import ComputeNode
from .event import Event, EventLoop, EventType
from .metrics import InferenceMetrics, RequestTrace
from .scheduler import MinimumCompletionTimePolicy, ServerSelectionPolicy
from .traffic import FlowResult, NetworkModel
from .workload import InferenceRequest, RequestStatus


class InferenceEngine:
    def __init__(
        self,
        network: NetworkModel,
        servers: Iterable[ComputeNode],
        policy: Optional[ServerSelectionPolicy] = None,
        event_loop: Optional[EventLoop] = None,
        metrics: Optional[InferenceMetrics] = None,
    ) -> None:
        self.network = network
        self.servers = list(servers)
        self.policy = policy or MinimumCompletionTimePolicy()
        self.events = event_loop or EventLoop()
        self.metrics = metrics or InferenceMetrics()
        self.requests: dict[str, InferenceRequest] = {}
        self._flows: dict[str, dict[str, FlowResult]] = {}
        self._cold_start: dict[str, float] = {}
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.events.on(EventType.REQUEST_ARRIVED, self._on_arrival)
        self.events.on(EventType.UPLOAD_COMPLETED, self._on_upload_completed)
        self.events.on(EventType.INFERENCE_STARTED, self._on_inference_started)
        self.events.on(EventType.INFERENCE_COMPLETED, self._on_inference_completed)
        self.events.on(EventType.DOWNLOAD_COMPLETED, self._on_download_completed)
        self.events.on(EventType.REQUEST_TIMEOUT, self._on_timeout)

    def submit(self, request: InferenceRequest) -> None:
        if request.request_id in self.requests:
            raise ValueError(f"duplicate request id {request.request_id}")
        self.requests[request.request_id] = request
        self.events.schedule(request.arrival_time_ms, EventType.REQUEST_ARRIVED, request)
        if request.absolute_deadline_ms is not None:
            self.events.schedule(request.absolute_deadline_ms, EventType.REQUEST_TIMEOUT, request)

    def run(self, until_ms: Optional[float] = None) -> InferenceMetrics:
        self.events.run(until_ms)
        return self.metrics

    def _on_arrival(self, event: Event) -> None:
        request = event.payload
        estimate = self.policy.select(request, self.servers, self.network, event.time_ms)
        if estimate is None:
            self._fail(request, "no reachable server with the requested model", event.time_ms)
            return
        server = estimate.server
        request.selected_server = server
        profile = server.models[request.model_name].profile
        request.transition(RequestStatus.UPLOADING, event.time_ms)
        try:
            flow = self.network.transfer(
                request.source,
                server.platform,
                profile.input_size_bytes(request.input_tokens, request.input_extra_bytes),
                event.time_ms,
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound, ValueError) as error:
            self._fail(request, f"upload failed: {error}", event.time_ms)
            return
        self._flows.setdefault(request.request_id, {})["upload"] = flow
        self.events.schedule(flow.completed_ms, EventType.UPLOAD_COMPLETED, request)

    def _on_upload_completed(self, event: Event) -> None:
        request = event.payload
        if request.is_terminal:
            return
        request.transition(RequestStatus.QUEUED, event.time_ms)
        server = request.selected_server
        server.enqueue(request)
        start = max(event.time_ms + server.batching_window_ms, server.available_at_ms)
        self.events.schedule(start, EventType.INFERENCE_STARTED, server)

    def _on_inference_started(self, event: Event) -> None:
        server = event.payload
        if len(server.active_requests) >= server.max_concurrency:
            self.events.schedule(server.available_at_ms, EventType.INFERENCE_STARTED, server)
            return
        capacity = server.max_concurrency - len(server.active_requests)
        batch = [request for request in server.next_batch(capacity) if not request.is_terminal]
        if not batch:
            return
        model_name = batch[0].model_name
        instance = server.models[model_name]
        cold_start = server.ensure_loaded(model_name, event.time_ms)
        batch_size = len(batch)
        durations = []
        for request in batch:
            request.transition(RequestStatus.RUNNING, event.time_ms + cold_start)
            request.timestamps["queue_delay_ms"] = event.time_ms - request.timestamps["queued_ms"]
            server.active_requests[request.request_id] = request
            instance.active_requests += 1
            self._cold_start[request.request_id] = cold_start
            durations.append(instance.execution_time_ms(request.input_tokens, request.max_output_tokens, batch_size))
        finish = event.time_ms + cold_start + max(durations, default=0.0)
        server.available_at_ms = finish
        self.events.schedule(finish, EventType.INFERENCE_COMPLETED, (server, batch))

    def _on_inference_completed(self, event: Event) -> None:
        server, batch = event.payload
        instance = server.models[batch[0].model_name]
        instance.last_used_ms = event.time_ms
        for request in batch:
            server.active_requests.pop(request.request_id, None)
            instance.active_requests -= 1
            if request.is_terminal:
                continue
            request.transition(RequestStatus.DOWNLOADING, event.time_ms)
            profile = instance.profile
            try:
                # The graph is resolved again here, so a changed topology may
                # naturally produce a different return route.
                flow = self.network.transfer(
                    server.platform,
                    request.source,
                    profile.output_size_bytes(request.max_output_tokens),
                    event.time_ms,
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound, ValueError) as error:
                self._fail(request, f"download failed: {error}", event.time_ms)
                continue
            upload = self._flows[request.request_id]["upload"]
            flow.route_changes += int(upload.path != list(reversed(flow.path)))
            self._flows[request.request_id]["download"] = flow
            self.events.schedule(flow.completed_ms, EventType.DOWNLOAD_COMPLETED, request)

    def _on_download_completed(self, event: Event) -> None:
        request = event.payload
        if request.is_terminal:
            return
        request.transition(RequestStatus.COMPLETED, event.time_ms)
        self._record(request)

    def _on_timeout(self, event: Event) -> None:
        request = event.payload
        if not request.is_terminal:
            request.fail("deadline exceeded", event.time_ms, timed_out=True)
            self._record(request)

    def _fail(self, request: InferenceRequest, reason: str, at_ms: float) -> None:
        if not request.is_terminal:
            request.fail(reason, at_ms)
            self._record(request)

    def _record(self, request: InferenceRequest) -> None:
        flows = self._flows.get(request.request_id, {})
        upload = flows.get("upload")
        download = flows.get("download")
        timestamps = request.timestamps
        end = timestamps.get("completed_ms", timestamps.get("failed_ms", timestamps.get("timed_out_ms", self.events.now_ms)))
        running = timestamps.get("running_ms")
        downloading = timestamps.get("downloading_ms")
        inference_ms = max(0.0, downloading - running) if running is not None and downloading is not None else 0.0
        output_tokens = request.max_output_tokens if request.status is RequestStatus.COMPLETED else 0
        trace = RequestTrace(
            request_id=request.request_id,
            source=getattr(request.source, "get_name", lambda: str(request.source))(),
            selected_server=(
                getattr(request.selected_server.platform, "get_name", lambda: str(request.selected_server.platform))()
                if request.selected_server else ""
            ),
            model=request.model_name,
            arrival_ms=request.arrival_time_ms,
            upload_ms=upload.latency_ms if upload else 0.0,
            queue_ms=float(timestamps.get("queue_delay_ms", 0.0)),
            cold_start_ms=self._cold_start.get(request.request_id, 0.0),
            inference_ms=inference_ms,
            download_ms=download.latency_ms if download else 0.0,
            e2e_ms=end - request.arrival_time_ms,
            time_to_first_token_ms=(running - request.arrival_time_ms if running is not None else 0.0),
            output_tokens=output_tokens,
            tokens_per_second=(output_tokens / (inference_ms / 1000.0) if inference_ms > 0 else 0.0),
            bytes_uploaded=upload.bytes_transferred if upload else 0,
            bytes_downloaded=download.bytes_transferred if download else 0,
            route_changes=(upload.route_changes if upload else 0) + (download.route_changes if download else 0),
            status=request.status.name,
            failure_reason=request.failure_reason,
        )
        self.metrics.record(trace)
