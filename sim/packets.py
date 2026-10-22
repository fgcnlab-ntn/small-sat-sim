"""ns.py packet forwarding over the current directed LinkManager topology.

Time is in simulation seconds. A persistent edge keeps its FIFO; a removed or
replaced Link drops all its queued, serializing and propagating packets.
"""

import csv
import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

import simpy
from ns.packet.packet import Packet
from ns.packet.sink import PacketSink
from ns.port.port import Port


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
class PacketResult:
    packet_id: int
    flow_id: int | str
    source: str
    target: str
    size_bytes: int
    sent_at_s: float
    status: str = "pending"
    finished_at_s: float | None = None
    drop_reason: str | None = None
    hops: list[HopResult] = field(default_factory=list)

    @property
    def delay_ms(self):
        if self.status != "delivered":
            return None
        return (self.finished_at_s - self.sent_at_s) * 1000


class _DirectedPort(Port):
    """Use ns.py FIFO storage, adding admission, lifecycle and hop tracing.

    Service overrides Port.run so a hop snapshots its attributes at service
    start, and removal can terminate service without leaking packet ownership.
    Propagation uses independent events, so it never occupies the output port.
    """

    def __init__(self, network, u, v, link, data):
        self.network = network
        self.u, self.v, self.link = u, v, link
        self.data = dict(data)
        self.active = True
        self.resident = {}
        self.queued_count = 0
        # ns.py 0.4.x admission undercounts/overcounts the packet in service.
        # Keep explicit occupancy while retaining its Store and FIFO behavior.
        super().__init__(network.env, rate=data["bandwidth_bps"], qlimit=None)

    def put(self, packet):
        if not self.active:
            self.network._drop(packet, "link_down")
            return
        packet.result.hops.append(HopResult(self.u.get_name(), self.v.get_name(), self.env.now))
        if self.network.queue_limit_packets is not None and self.queued_count >= self.network.queue_limit_packets:
            self.packets_received += 1
            self.packets_dropped += 1
            self.network._drop(packet, "queue_full")
            return
        self.queued_count += 1
        self.resident[packet.packet_id] = packet
        return super().put(packet)

    def run(self):
        try:
            while True:
                packet = yield self.store.get()
                hop = packet.result.hops[-1]
                hop.started_at_s = self.env.now
                data = dict(self.data)
                hop.transmission_s = packet.size * 8 / data["bandwidth_bps"]
                hop.propagation_s = data["propagation_delay_ms"] / 1000
                hop.fixed_delay_s = data["queue_delay_ms"] / 1000
                self.busy, self.busy_packet_size = 1, packet.size
                yield self.env.timeout(hop.transmission_s)
                self.busy, self.busy_packet_size = 0, 0
                self.byte_size -= packet.size
                self.queued_count -= 1
                self.env.process(self._propagate(packet, hop, data["loss_rate"]))
        except simpy.Interrupt:
            return

    def _propagate(self, packet, hop, loss_rate):
        yield self.env.timeout(hop.propagation_s + hop.fixed_delay_s)
        self.resident.pop(packet.packet_id, None)
        if packet.result.status != "pending":
            return
        if self.network.random.random() < loss_rate:
            self.network._drop(packet, "loss")
            return
        hop.arrived_at_s = self.env.now
        self.network._forward(packet, self.v)

    def close(self):
        self.active = False
        for packet in self.resident.values():
            self.network._drop(packet, "link_down")
        self.resident.clear()
        self.store.items.clear()
        self.busy = self.busy_packet_size = self.byte_size = self.queued_count = 0
        if self.action.is_alive:
            self.action.interrupt()


class PacketNetwork:
    """Packet engine using current routes, ns.py FIFO ports and PacketSink.

    Call sync_topology after changing links, then advance env explicitly. No-route packets drop immediately; there are no retransmits.
    queue_limit_packets includes the packet in service, but excludes propagation.
    """

    def __init__(self, link_manager, *, env=None, queue_limit_packets=1000, seed=0, hop_limit=64, retain_results=True):
        if queue_limit_packets is not None and (not isinstance(queue_limit_packets, int) or queue_limit_packets < 0):
            raise ValueError("queue_limit_packets must be a nonnegative integer or None")
        if not isinstance(hop_limit, int) or hop_limit <= 0:
            raise ValueError("hop_limit must be a positive integer")
        self.link_manager = link_manager
        self.env = env if env is not None else simpy.Environment()
        self.queue_limit_packets = queue_limit_packets
        self.hop_limit = hop_limit
        self.random = random.Random(seed)
        self.ports = {}
        self.results = []
        self.retain_results = retain_results
        self._next_packet_id = 0
        self.sink = PacketSink(self.env)
        self.sync_topology()

    def sync_topology(self):
        """Synchronize after link changes; use stored attributes for CSV nodes."""
        lm = self.link_manager
        for key, port in list(self.ports.items()):
            if lm.links.get(key) is not port.link:
                port.close()
                del self.ports[key]
        for (u, v), link in lm.links.items():
            data = lm.satellites_graph[u][v]
            key = (u, v)
            if key not in self.ports:
                self.ports[key] = _DirectedPort(self, u, v, link, data)
            else:
                self.ports[key].data = dict(data)
                self.ports[key].rate = data["bandwidth_bps"]

    def send(self, source, target, size_bytes=1500, *, flow_id=0, on_complete=None):
        """Inject now; optionally call on_complete(result) once on delivery/drop.

        The callback can run synchronously (e.g. no route). retain_results=False
        avoids keeping a network-wide packet trace; IDs remain unique.
        """
        if not isinstance(size_bytes, int) or size_bytes <= 0:
            raise ValueError("size_bytes must be a positive integer")
        if not isinstance(flow_id, (int, str)):
            raise ValueError("flow_id must be an integer or string")
        if source.manager is not self.link_manager.manager or target.manager is not self.link_manager.manager:
            raise ValueError("packet endpoints must belong to the network manager")
        result = PacketResult(
            self._next_packet_id, flow_id, source.get_name(), target.get_name(), size_bytes, self.env.now
        )
        self._next_packet_id += 1
        if self.retain_results:
            self.results.append(result)
        packet = Packet(self.env.now, size_bytes, result.packet_id, src=source, dst=target, flow_id=flow_id)
        packet.result = result
        packet.on_complete = on_complete
        self._forward(packet, source)
        return result

    def _drop(self, packet, reason):
        if packet.result.status == "pending":
            packet.result.status = "dropped"
            packet.result.drop_reason = reason
            packet.result.finished_at_s = self.env.now
            if packet.on_complete is not None:
                packet.on_complete(packet.result)

    def _forward(self, packet, node):
        if node == packet.dst:
            packet.result.status = "delivered"
            packet.result.finished_at_s = self.env.now
            self.sink.put(packet)
            if packet.on_complete is not None:
                packet.on_complete(packet.result)
            return
        if len(packet.result.hops) >= self.hop_limit:
            self._drop(packet, "hop_limit")
            return
        route = self.link_manager.route(node, packet.dst)
        if not route or len(route) < 2:
            self._drop(packet, "no_route")
            return
        port = self.ports.get((node, route[1]))
        if port is None:
            self._drop(packet, "link_down")
            return
        port.put(packet)

    def constant_rate(self, source, target, *, start_s=0, stop_s, interval_s, size_bytes=1500, flow_id=0):
        """Schedule packets in [start_s, stop_s), seconds from scenario start."""
        if (
            not all(math.isfinite(x) for x in (start_s, stop_s, interval_s))
            or start_s < self.env.now
            or stop_s <= start_s
            or interval_s <= 0
        ):
            raise ValueError("invalid traffic schedule")
        # Validate before creating a process so errors surface at the call site.
        if not isinstance(size_bytes, int) or size_bytes <= 0:
            raise ValueError("size_bytes must be a positive integer")
        if not isinstance(flow_id, (int, str)):
            raise ValueError("flow_id must be an integer or string")
        if source.manager is not self.link_manager.manager or target.manager is not self.link_manager.manager:
            raise ValueError("packet endpoints must belong to the network manager")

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
        """Write one row per injected packet, including pending/drop outcomes."""
        fields = [
            "packet_id",
            "flow_id",
            "source",
            "target",
            "size_bytes",
            "sent_at_s",
            "status",
            "finished_at_s",
            "drop_reason",
            "delay_ms",
            "hops",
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
                writer.writerow(row)
