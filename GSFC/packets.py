"""Discrete-event, store-and-forward SFC packets with FIFO service queues."""

from collections import Counter, deque
from dataclasses import dataclass, field
from heapq import heappop, heappush
from itertools import count


@dataclass(slots=True)
class Packet:
    id: int
    flow: int
    born: float
    stage: int = 0
    current: object = None
    target: tuple = None
    path: list = field(default_factory=list)
    hop: int = 0
    propagation: float = 0.0
    transmission: float = 0.0
    processing: float = 0.0
    queue: float = 0.0
    used_backup: bool = False
    done: bool = False


@dataclass
class Server:
    key: object
    waiting: deque = field(default_factory=deque)
    busy: bool = False


class PacketSimulator:
    def __init__(self, nfvo, sdn, links, *, payload_bytes=1500,
                 bandwidth_bps=100_000_000, processing_ms=1, on_result=None):
        if payload_bytes <= 0 or bandwidth_bps <= 0 or processing_ms <= 0:
            raise ValueError("payload, bandwidth and processing time must be positive")
        self.nfvo, self.sdn, self.links = nfvo, sdn, links
        self.transmission_time = payload_bytes * 8 / bandwidth_bps
        self.processing_time = processing_ms / 1000
        self.on_result = on_result
        self.now = 0.0
        self.events = []
        self.serial = count()
        self.packet_ids = count()
        self.active = {}
        self.instances = {}
        self.vnf_servers = {}
        self.link_servers = {}
        self.counts = Counter()

    def schedule(self, when, callback, *args):
        if when < self.now:
            raise ValueError("cannot schedule an event in the past")
        heappush(self.events, (when, next(self.serial), callback, args))

    def advance(self, until, *, inclusive=False):
        """Runner applies integer-time control updates before same-time events."""
        while self.events and (self.events[0][0] <= until if inclusive else self.events[0][0] < until):
            self.now, _, callback, args = heappop(self.events)
            callback(*args)
        self.now = until

    def sync_control_plane(self):
        current = {}
        for vsg in self.nfvo.vsgs.values():
            for kind, host in vsg.vnf_hosts.items():
                key = (vsg.id, kind)
                current[key] = (key, host, self.nfvo.instance_versions.get(key, 0))
        self.instances = current
        valid = set(current.values())
        for packet in list(self.active.values()):
            if packet.target is not None and packet.target not in valid:
                self._finish(packet, "instance_removed")
        for token in list(self.vnf_servers):
            if token not in valid:
                del self.vnf_servers[token]
        for edge in list(self.link_servers):
            if edge not in self.links.distances:
                server = self.link_servers.pop(edge)
                while server.waiting:
                    packet, _ = server.waiting.popleft()
                    self._finish(packet, "link_removed")
                # An already-started transmission still reaches its next hop.

    def emit(self, flow):
        packet = Packet(next(self.packet_ids), flow, self.now)
        self.active[packet.id] = packet
        self.counts["generated"] += 1
        self._select_target(packet)
        return packet

    def _finish(self, packet, status):
        if packet.done:
            return
        packet.done = True
        self.active.pop(packet.id, None)
        self.counts[status] += 1
        if self.on_result:
            self.on_result(packet, status, self.now)

    def close(self):
        for packet in list(self.active.values()):
            self._finish(packet, "censored")
        self.events.clear()
        self.vnf_servers.clear()
        self.link_servers.clear()

    def _select_target(self, packet):
        rule = self.sdn.flow_rules.get(packet.flow)
        if rule is None or rule["status"] != "active":
            self._finish(packet, "sfc_blocked")
            return
        stage = packet.stage
        # At subsequent stages the rule's logical egress, not its cached host,
        # drives resolution. Actual source may be a host from the previous tick.
        key = rule["vnfs"][0] if stage == 0 else rule["forwarding"][stage - 1]["egress_port"]
        directory = self.sdn.vnf_locations if stage == 0 else packet.current.vnf_resolution_table
        host = directory.get(key)
        token = self.instances.get(key)
        if token is None or token[1] != host:
            self._finish(packet, "unresolved_vnf")
            return
        packet.target = token
        packet.used_backup |= key != self.sdn.flow_requests[packet.flow][stage]
        if stage == 0:
            packet.current = host
        route = self.links.route(packet.current, host)
        if route is None:
            self._finish(packet, "no_route")
            return
        packet.path, packet.hop = route, 0
        self._next_hop(packet)

    def _next_hop(self, packet):
        if packet.done:
            return
        if packet.hop == len(packet.path) - 1:
            self._enqueue_vnf(packet)
            return
        edge = (packet.path[packet.hop], packet.path[packet.hop + 1])
        if edge not in self.links.distances:
            self._finish(packet, "link_removed")
            return
        server = self.link_servers.setdefault(edge, Server(edge))
        server.waiting.append((packet, self.now))
        self._pump_link(server)

    def _pump_link(self, server):
        if server.busy:
            return
        while server.waiting:
            packet, entered = server.waiting.popleft()
            if packet.done:
                continue
            distance = self.links.distances.get(server.key)
            if distance is None:
                self._finish(packet, "link_removed")
                continue
            propagation = distance / 299_792_458
            packet.queue += self.now - entered
            packet.transmission += self.transmission_time
            packet.propagation += propagation
            server.busy = True
            self.schedule(self.now + self.transmission_time, self._release_link, server)
            self.schedule(self.now + self.transmission_time + propagation, self._arrive, packet)
            break

    def _release_link(self, server):
        server.busy = False
        if self.link_servers.get(server.key) is server:
            self._pump_link(server)

    def _arrive(self, packet):
        if packet.done:
            return
        packet.hop += 1
        packet.current = packet.path[packet.hop]
        self._next_hop(packet)

    def _enqueue_vnf(self, packet):
        if self.instances.get(packet.target[0]) != packet.target:
            self._finish(packet, "instance_removed")
            return
        server = self.vnf_servers.setdefault(packet.target, Server(packet.target))
        server.waiting.append((packet, self.now))
        self._pump_vnf(server)

    def _pump_vnf(self, server):
        if server.busy:
            return
        while server.waiting:
            packet, entered = server.waiting.popleft()
            if packet.done:
                continue
            packet.queue += self.now - entered
            packet.processing += self.processing_time
            server.busy = True
            self.schedule(self.now + self.processing_time, self._processed, server, packet)
            break

    def _processed(self, server, packet):
        server.busy = False
        if self.vnf_servers.get(server.key) is not server:
            return
        if not packet.done:
            packet.stage += 1
            if packet.stage == len(self.sdn.flow_requests[packet.flow]):
                self._finish(packet, "success")
            else:
                self._select_target(packet)
        self._pump_vnf(server)
