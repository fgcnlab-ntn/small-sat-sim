"""Ground controller: routing over VSGs, never over physical satellites."""
from __future__ import annotations
from collections.abc import Callable
import math
import networkx as nx
from .events import EventLog
from .models import Flow, VNFType
from .vsg import VSG

PathPolicy = Callable[[nx.Graph, object, object], list]


def weighted_shortest_path(graph: nx.Graph, src: object, dst: object) -> list:
    """Stable Dijkstra traversal with graphs constructed in sorted order."""
    return nx.dijkstra_path(graph, src, dst, weight='weight')


class SDNController:
    """Own logical topology, SFC execution placement, and flow policies."""
    def __init__(self, events: EventLog | None = None,
                 path_policy: PathPolicy = weighted_shortest_path) -> None:
        self.graph = nx.Graph()
        self.vsgs: dict[str, VSG] = {}
        self.flows: dict[str, Flow] = {}
        self.events = events if events is not None else EventLog()
        self.path_policy = path_policy
        self.excluded_services: set[tuple[str, VNFType]] = set()

    def add_vsg(self, vsg: VSG) -> None:
        if vsg.vsg_id in self.vsgs and self.vsgs[vsg.vsg_id] is not vsg:
            raise ValueError('Duplicate VSG ID')
        self.vsgs[vsg.vsg_id] = vsg
        self.graph.add_node(vsg.vsg_id)

    def add_link(self, src: str, dst: str, weight: float = 1.0) -> None:
        if src not in self.vsgs or dst not in self.vsgs:
            raise ValueError('Links must reference registered VSGs')
        if not math.isfinite(weight) or weight < 0 or src == dst:
            raise ValueError('Need distinct endpoints and a finite non-negative weight')
        self.graph.add_edge(src, dst, weight=weight)
        self.vsgs[src].neighbors.add(dst)
        self.vsgs[dst].neighbors.add(src)

    def remove_link(self, src: str, dst: str) -> None:
        if self.graph.has_edge(src, dst):
            self.graph.remove_edge(src, dst)
            self.vsgs[src].neighbors.discard(dst)
            self.vsgs[dst].neighbors.discard(src)

    def _route(self, src: str, dst: str, sfc: list[VNFType]) -> tuple[list[str], list[tuple[VNFType, str]]]:
        """Solve the full ordered chain as a shortest path in a layered graph."""
        if src not in self.vsgs or dst not in self.vsgs:
            raise ValueError('Unknown flow endpoint')
        graph = nx.DiGraph()
        for stage in range(len(sfc) + 1):
            for node in sorted(self.vsgs):
                graph.add_node((node, stage))
        for stage in range(len(sfc) + 1):
            for node in sorted(self.vsgs):
                for peer in sorted(self.graph.neighbors(node)):
                    graph.add_edge((node, stage), (peer, stage),
                                   weight=self.graph[node][peer]['weight'])
                if stage < len(sfc) and self.vsgs[node].has_vnf(sfc[stage]):
                    if (node, sfc[stage]) not in self.excluded_services:
                        graph.add_edge((node, stage), (node, stage + 1), weight=0)
        states = self.path_policy(graph, (src, 0), (dst, len(sfc)))
        path = [src]
        placement: list[tuple[VNFType, str]] = []
        for (node, stage), (peer, next_stage) in zip(states, states[1:]):
            if next_stage > stage:
                placement.append((sfc[stage], node))
            else:
                path.append(peer)
        return path, placement

    def calculate_path(self, src: str, dst: str, sfc: list[VNFType] | None = None) -> list[str]:
        return self._route(src, dst, sfc or [])[0]

    def install_flow(self, flow: Flow, now: int = 0) -> bool:
        if flow.flow_id in self.flows:
            raise ValueError('Duplicate flow ID')
        # Validate endpoints even when the topology is disconnected.
        if flow.src not in self.vsgs or flow.dst not in self.vsgs:
            raise ValueError('Unknown flow endpoint')
        self.flows[flow.flow_id] = flow
        try:
            flow.path, flow.placement = self._route(flow.src, flow.dst, flow.sfc)
            flow.status = 'active'
            return True
        except nx.NetworkXNoPath:
            flow.status = 'blocked'
            return False

    def flow_available(self, flow: Flow) -> bool:
        return (bool(flow.path) and len(flow.placement) == len(flow.sfc)
                and all(self.graph.has_edge(a, b) for a, b in zip(flow.path, flow.path[1:]))
                and all(self.vsgs[vsg].has_vnf(vnf) for vnf, vsg in flow.placement))

    def reroute_flow(self, flow_id: str, now: int = 0) -> bool:
        """Keep an old usable policy if no alternative exists; count actual updates."""
        flow = self.flows[flow_id]
        try:
            path, placement = self._route(flow.src, flow.dst, flow.sfc)
        except nx.NetworkXNoPath:
            flow.status = 'active' if self.flow_available(flow) else 'blocked'
            return False
        changed = path != flow.path or placement != flow.placement
        if changed:
            self.events.emit(now, 'SDN_REROUTE', flow_id=flow_id,
                             old_placement=flow.placement, new_placement=placement)
            if path != flow.path:
                self.events.emit(now, 'FLOW_PATH_CHANGE', flow_id=flow_id,
                                 old_path=flow.path, new_path=path)
            flow.path, flow.placement = path, placement
        flow.status = 'active'
        return changed

    def handle_vnf_unavailable(self, vsg_id: str, vnf: VNFType, now: int = 0) -> None:
        self.excluded_services.add((vsg_id, vnf))
        for flow_id, flow in sorted(self.flows.items()):
            if (vnf, vsg_id) in flow.placement:
                self.reroute_flow(flow_id, now)

    def update_if_required(self, now: int = 0) -> None:
        """Reevaluate broken/blocked flows without rerouting host handovers."""
        for flow_id, flow in sorted(self.flows.items()):
            if not self.flow_available(flow):
                self.reroute_flow(flow_id, now)
            else:
                flow.status = 'active'
