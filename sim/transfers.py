"""Whole-transfer FIFO forwarding using only SimPy.

Time is in simulation seconds. A persistent edge keeps its FIFO; interrupted
transfers either restart from their sender or wait at the last reached node.
"""

import csv
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import simpy


@dataclass
class HopResult:
    source: str
    target: str
    queued_at_s: float
    started_at_s: float | None = None
    transmission_s: float | None = None
    propagation_s: float | None = None
    fixed_delay_s: float | None = None
    arrived_at_s: float | None = None

    @property
    def queue_delay_ms(self):
        if self.started_at_s is None:
            return None
        return (self.started_at_s - self.queued_at_s) * 1000


@dataclass
class TransferResult:
    transfer_id: int
    flow_id: int | str
    source: str
    target: str
    size_bytes: int
    sent_at_s: float
    status: str = "pending"
    finished_at_s: float | None = None
    failure_reason: str | None = None
    hops: list[HopResult] = field(default_factory=list)
    retries: int = 0
    recovery_wait_ms: float = 0.0
    interrupted_network_ms: float = 0.0
    attempt_paths: list[list[str]] = field(default_factory=list)

    @property
    def delay_ms(self):
        if self.status != "delivered":
            return None
        return (self.finished_at_s - self.sent_at_s) * 1000

    @property
    def path(self):
        """Nodes actually reached, including the source for failed transfers."""
        return [self.source] + [hop.target for hop in self.hops if hop.arrived_at_s is not None]

    @property
    def paths(self):
        """Discarded attempt paths followed by the final retained path."""
        return [*self.attempt_paths, self.path]

    @property
    def components_ms(self):
        """Latency decomposition for a delivered transfer."""
        return dict(
            propagation_ms=sum(h.propagation_s or 0 for h in self.hops) * 1000,
            transmission_ms=sum(h.transmission_s or 0 for h in self.hops) * 1000,
            network_queue_ms=sum(h.queue_delay_ms or 0 for h in self.hops),
            fixed_delay_ms=sum(h.fixed_delay_s or 0 for h in self.hops) * 1000,
            recovery_wait_ms=self.recovery_wait_ms,
            interrupted_network_ms=self.interrupted_network_ms,
        )


@dataclass
class _Transfer:
    source: object
    target: object
    result: TransferResult
    done: simpy.Event
    attempt_started_at_s: float
    recovering: bool = False


class _DirectedQueue:
    """One serializer per direction; propagation does not occupy the queue."""

    def __init__(self, network, u, v, link, data):
        self.network = network
        self.env = network.env
        self.u, self.v, self.link = u, v, link
        self.data = dict(data)
        self.active = True
        self.resident = {}
        self.queued_count = 0
        self.store = simpy.Store(self.env)
        self.propagating = {}
        self.action = self.env.process(self.run())

    def put(self, transfer):
        if not self.active:
            self.network._recover(transfer, self.u)
            return
        if self.network.queue_limit_transfers is not None and self.queued_count >= self.network.queue_limit_transfers:
            self.network._fail(transfer, "queue_full")
            return
        transfer.result.hops.append(HopResult(self.u.get_name(), self.v.get_name(), self.env.now))
        self.queued_count += 1
        self.resident[transfer.result.transfer_id] = transfer
        self.store.put(transfer)

    def run(self):
        try:
            while True:
                with self.store.get() as ready:
                    transfer = yield ready
                hop = transfer.result.hops[-1]
                hop.started_at_s = self.env.now
                data = dict(self.data)
                hop.transmission_s = transfer.result.size_bytes * 8 / data["bandwidth_bps"]
                hop.propagation_s = data["propagation_delay_ms"] / 1000
                hop.fixed_delay_s = data["queue_delay_ms"] / 1000
                yield self.env.timeout(hop.transmission_s)
                self.queued_count -= 1
                self.propagating[transfer.result.transfer_id] = self.env.process(self._propagate(transfer, hop))
        except simpy.Interrupt:
            return

    def _propagate(self, transfer, hop):
        try:
            yield self.env.timeout(hop.propagation_s + hop.fixed_delay_s)
            self.resident.pop(transfer.result.transfer_id, None)
            if transfer.done.triggered:
                return
            hop.arrived_at_s = self.env.now
            self.network._forward(transfer, self.v)
        except simpy.Interrupt:
            return
        finally:
            self.propagating.pop(transfer.result.transfer_id, None)

    def close(self):
        self.active = False
        for transfer in self.resident.values():
            self.network._recover(transfer, self.u, interrupted_hop=transfer.result.hops[-1])
        self.resident.clear()
        self.store.items.clear()
        self.queued_count = 0
        if self.action.is_alive:
            self.action.interrupt()
        for process in list(self.propagating.values()):
            if process.is_alive:
                process.interrupt()


class TransferNetwork:
    """Store-and-forward transfers over current routes and directed FIFO queues.

    Call sync_topology after changing links, then advance env explicitly.
    With 'resend', link interruptions restart the whole transfer at its source
    after retry_interval_s. With 'wait', the last reached node retains the data
    and retries the interrupted hop when a route is available. Neither policy
    repeats application inference. No-route work waits for topology updates;
    there is no recovery deadline beyond the caller's observation boundary.
    queue_limit_transfers includes service, but excludes propagation. None means
    unlimited capacity; zero rejects every nonlocal transfer.
    """

    def __init__(self, link_manager, *, env=None, queue_limit_transfers=1000, hop_limit=64,
                 retain_results=True, link_down_policy="resend", retry_interval_s=1.0):
        validate_queue_limit(queue_limit_transfers)
        validate_recovery_settings(link_down_policy, retry_interval_s)
        if isinstance(hop_limit, bool) or not isinstance(hop_limit, int) or hop_limit <= 0:
            raise ValueError("hop_limit must be a positive integer")
        self.link_manager = link_manager
        self.env = env if env is not None else simpy.Environment()
        self.queue_limit_transfers = queue_limit_transfers
        self.hop_limit = hop_limit
        self.link_down_policy = link_down_policy
        self.retry_interval_s = retry_interval_s
        self.queues = {}
        self.results = []
        self.retain_results = retain_results
        self._next_transfer_id = 0
        self._topology_changed = self.env.event()
        self.sync_topology()

    def sync_topology(self):
        """Synchronize after link changes; use stored attributes for CSV nodes."""
        lm = self.link_manager
        for key, queue in list(self.queues.items()):
            if lm.links.get(key) is not queue.link:
                queue.close()
                del self.queues[key]
        for (u, v), link in lm.links.items():
            data = lm.satellites_graph[u][v]
            key = (u, v)
            if key not in self.queues:
                self.queues[key] = _DirectedQueue(self, u, v, link, data)
            else:
                self.queues[key].data = dict(data)
        changed = self._topology_changed
        self._topology_changed = self.env.event()
        changed.succeed()

    def send(self, source, target, size_bytes, *, flow_id=0):
        """Inject a whole transfer now; return an Event yielding TransferResult.

        The event succeeds once, including on network failure (status='failed').
        retain_results=False avoids keeping a network-wide trace.
        """
        self._validate_send(source, target, size_bytes, flow_id)
        result = TransferResult(
            self._next_transfer_id, flow_id, source.get_name(), target.get_name(), size_bytes, self.env.now
        )
        self._next_transfer_id += 1
        if self.retain_results:
            self.results.append(result)
        done = self.env.event()
        self._forward(_Transfer(source, target, result, done, self.env.now), source)
        return done

    def _recover(self, transfer, node, *, interrupted_hop=None):
        if transfer.done.triggered or transfer.recovering:
            return
        transfer.recovering = True
        result = transfer.result
        result.retries += 1
        if self.link_down_policy == "resend":
            result.attempt_paths.append(result.path)
            result.interrupted_network_ms += (self.env.now - transfer.attempt_started_at_s) * 1000
            result.hops.clear()
            node = transfer.source
        elif interrupted_hop is not None:
            # Only the incomplete hop is discarded; earlier hops remain valid.
            result.interrupted_network_ms += (self.env.now - interrupted_hop.queued_at_s) * 1000
            result.hops.pop()
        self.env.process(self._resume(transfer, node, self.env.now))

    def _resume(self, transfer, node, waiting_since):
        if self.link_down_policy == "resend":
            yield self.env.timeout(self.retry_interval_s)
        while not transfer.done.triggered:
            route = self.link_manager.route(node, transfer.target)
            queue = self.queues.get((node, route[1])) if route and len(route) >= 2 else None
            if node == transfer.target or (queue is not None and queue.active):
                transfer.result.recovery_wait_ms += (self.env.now - waiting_since) * 1000
                transfer.recovering = False
                if self.link_down_policy == "resend":
                    transfer.attempt_started_at_s = self.env.now
                self._forward(transfer, node)
                return
            # Event-driven waiting allows a different access satellite or route.
            yield self._topology_changed

    def _fail(self, transfer, reason):
        if not transfer.done.triggered:
            transfer.result.status = "failed"
            transfer.result.failure_reason = reason
            transfer.result.finished_at_s = self.env.now
            transfer.done.succeed(transfer.result)

    def _forward(self, transfer, node):
        if transfer.done.triggered:
            return
        if node == transfer.target:
            transfer.result.status = "delivered"
            transfer.result.finished_at_s = self.env.now
            transfer.done.succeed(transfer.result)
            return
        if len(transfer.result.hops) >= self.hop_limit:
            self._fail(transfer, "hop_limit")
            return
        route = self.link_manager.route(node, transfer.target)
        if not route or len(route) < 2:
            self._recover(transfer, node)
            return
        queue = self.queues.get((node, route[1]))
        if queue is None:
            self._recover(transfer, node)
            return
        queue.put(transfer)

    def _validate_send(self, source, target, size_bytes, flow_id):
        validate_size(size_bytes, "size_bytes")
        if isinstance(flow_id, bool) or not isinstance(flow_id, (int, str)):
            raise ValueError("flow_id must be an integer or string")
        if source.manager is not self.link_manager.manager or target.manager is not self.link_manager.manager:
            raise ValueError("transfer endpoints must belong to the network manager")

    def constant_rate(self, source, target, *, size_bytes, start_s=0, stop_s, interval_s, flow_id=0):
        """Schedule transfers in [start_s, stop_s), seconds from scenario start."""
        if (
            not all(math.isfinite(x) for x in (start_s, stop_s, interval_s))
            or start_s < self.env.now
            or stop_s <= start_s
            or interval_s <= 0
        ):
            raise ValueError("invalid traffic schedule")
        # Validate before creating a process so errors surface at the call site.
        self._validate_send(source, target, size_bytes, flow_id)

        def generate():
            yield self.env.timeout(start_s - self.env.now)
            index = 0
            while start_s + index * interval_s < stop_s:
                self.send(source, target, size_bytes, flow_id=flow_id)
                index += 1
                next_time = start_s + index * interval_s
                if next_time >= stop_s:
                    break
                yield self.env.timeout(max(0, next_time - self.env.now))

        return self.env.process(generate())

    def write_csv(self, path):
        """Write one row per injected transfer, including pending/failure outcomes."""
        fields = [
            "transfer_id",
            "flow_id",
            "source",
            "target",
            "size_bytes",
            "sent_at_s",
            "status",
            "finished_at_s",
            "failure_reason",
            "delay_ms",
            "hops",
            "retries",
            "recovery_wait_ms",
            "interrupted_network_ms",
            "attempt_paths",
        ]
        with Path(path).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for result in self.results:
                row = asdict(result)
                row["delay_ms"] = result.delay_ms
                row["hops"] = json.dumps(
                    [{**asdict(hop), "queue_delay_ms": hop.queue_delay_ms} for hop in result.hops], ensure_ascii=False
                )
                row["attempt_paths"] = json.dumps(result.attempt_paths, ensure_ascii=False)
                writer.writerow(row)


def validate_size(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def validate_queue_limit(value):
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
        raise ValueError("queue_limit_transfers must be a nonnegative integer or None")


def validate_recovery_settings(policy, interval):
    if policy not in ("resend", "wait"):
        raise ValueError("link_down_policy must be 'resend' or 'wait'")
    if (isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not math.isfinite(interval) or interval <= 0):
        raise ValueError("retry_interval_s must be a finite positive number")
