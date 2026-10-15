from typing import TYPE_CHECKING, Iterable
from copy import deepcopy
import math
from .logger import RelationLogger
from .routing import *
from .utils import distance
import gzip
import pickle
import networkx as nx

if TYPE_CHECKING:
    from .simulation import Scenario
    from .manager import Manager
    from .platforms import Platform


class Link:

    def __init__(
        self,
        scenario: "Scenario",
        peers: Iterable["Platform"],
        bandwidth_mbps: float = 100_000_000.0,
        propagation_delay_ms: float = None,
        queue_delay_ms: float = 0.0,
        loss_rate: float = 0.0,
    ) -> None:
        peers = tuple(peers)
        if len(peers) != 2 or peers[0] == peers[1]:
            raise ValueError("a link requires two distinct nodes")
        self.scenario = scenario
        self.peers = tuple(sorted(peers))
        if bandwidth_mbps <= 0 or queue_delay_ms < 0 or not 0 <= loss_rate <= 1:
            raise ValueError("invalid link performance properties")
        self.bandwidth_mbps = bandwidth_mbps
        self.propagation_delay_ms = propagation_delay_ms
        self.queue_delay_ms = queue_delay_ms
        self.loss_rate = loss_rate
        self.available_at_ms = 0.0

        self.logger = RelationLogger(self, self.scenario.timer.get_time())

    def get_distance(self) -> float:
        return distance(self.peers[0].get_position(), self.peers[1].get_position())

    def transmission_delay_ms(self, payload_bytes: int) -> float:
        if payload_bytes < 0:
            raise ValueError("payload_bytes must be non-negative")
        return payload_bytes * 8 / self.bandwidth_mbps * 1000.0

    def latency_ms(self, payload_bytes: int) -> float:
        return self.propagation_delay_ms + self.transmission_delay_ms(payload_bytes) + self.queue_delay_ms


class LinkManager:
    """Manage one undirected link per pair of nodes."""

    def __init__(self, manager: "Manager", routing_policy: RoutingPolicy = None) -> None:
        self.manager = manager
        self.links: dict[tuple["Platform", "Platform"], Link] = {}
        self.loggers: list[RelationLogger] = []
        # Includes both satellites and ground stations.
        self.satellites_graph: nx.Graph = nx.Graph()
        self.routing_policy = routing_policy if routing_policy is not None else DijkstraRoutingPolicy()
        self.routing_table: dict = None
        self.update_flag = True
        self.new_established_link_count = 0
        self.new_removed_link_count = 0

    def sort_peers(self, u: "Platform", v: "Platform") -> tuple:
        return (v, u) if u > v else (u, v)

    def exist_link(self, u: "Platform", v: "Platform") -> bool:
        return self.sort_peers(u, v) in self.links

    def exist_link_between_platforms(self, u: "Platform", v: "Platform") -> bool:
        return self.exist_link(u, v)

    def get_link(self, u: "Platform", v: "Platform") -> Link | None:
        return self.links.get(self.sort_peers(u, v))

    def _edge_data(self, link: Link) -> dict:
        d = link.get_distance()
        return {
            "weight": d,
            "distance_m": d,
            "propagation_delay_ms": link.get_propagation_delay_ms(),
            "bandwidth_bps": link.bandwidth_bps,
            "queue_delay_ms": link.queue_delay_ms,
            "loss_rate": link.loss_rate,
        }

    def add_link(self, u: "Platform", v: "Platform", **kwargs) -> bool:
        from .platforms import GroundStation, Satellite

        if u == v or u.manager is not self.manager or v.manager is not self.manager:
            return False
        if self.exist_link(u, v):
            return True
        if u.get_link_remain() == 0 or v.get_link_remain() == 0 or not u.is_visible(v):
            return False

        if "bandwidth_mbps" not in kwargs:
            if isinstance(u, GroundStation) and isinstance(v, Satellite):
                kwargs["bandwidth_mbps"] = 10.0
            elif isinstance(u, Satellite) and isinstance(v, GroundStation):
                kwargs["bandwidth_mbps"] = 120.0
            elif isinstance(u, GroundStation) and isinstance(v, GroundStation):
                kwargs["bandwidth_mbps"] = 100.0
            elif isinstance(u, Satellite) and isinstance(v, Satellite):
                kwargs["bandwidth_mbps"] = 1000.0

        link = Link(self.manager.scenario, self.sort_peers(u, v), **kwargs)
        data = self._edge_data(link)
        self.links[link.peers] = link
        u.links[v] = link
        v.links[u] = link
        self.satellites_graph.add_edge(u, v, **data)
        self.loggers.append(link.logger)
        self.update_flag = True
        self.new_established_link_count += 1
        return True

    def remove_link(self, u: "Platform", v: "Platform") -> bool:
        peers = self.sort_peers(u, v)
        link = self.links.get(peers)
        if link is None:
            return False
        link.logger.end(self.manager.scenario.timer.get_time())
        del self.links[peers]
        del u.links[v]
        del v.links[u]
        self.satellites_graph.remove_edge(u, v)
        self.update_flag = True
        self.new_removed_link_count += 1
        return True

    def apply_snapshot(self, edges) -> None:
        """Apply trusted precomputed (u, v, attributes) edges without geometry calls."""
        desired = {self.sort_peers(u, v): data for u, v, data in edges}
        for u, v in list(self.links):
            if self.sort_peers(u, v) not in desired:
                self.remove_link(u, v)
        for (u, v), data in desired.items():
            link = self.get_link(u, v)
            if link is None:
                link = Link(self.manager.scenario, (u, v), propagation_delay_ms=data["propagation_delay_ms"])
                self.links[link.peers] = link
                u.links[v] = v.links[u] = link
                self.loggers.append(link.logger)
                self.new_established_link_count += 1
            for name in ("bandwidth_bps", "propagation_delay_ms", "queue_delay_ms", "loss_rate"):
                setattr(link, name, data[name])
            self.satellites_graph.add_edge(u, v, weight=data["distance_m"], **data)
        self.update_flag = True

    def update_link(self, u: "Platform", v: "Platform") -> None:
        data = self._edge_data(self.links[self.sort_peers(u, v)])
        if self.satellites_graph[u][v] != data:
            self.satellites_graph[u][v].update(data)
            self.update_flag = True

    def reset_update_flag(self):
        self.update_flag = False
        self.new_established_link_count = 0
        self.new_removed_link_count = 0

    def update_routing_table(self):
        self.routing_policy.update(self)

    def get_routing_table(self):
        if self.routing_table is None or self.update_flag:
            self.update_routing_table()
        return self.routing_table

    def route(self, u: "Platform", v: "Platform"):
        rt = self.get_routing_table()
        if u in rt and v in rt[u][0]:
            return rt[u][1][v]
        return None

    def init_cycle(self) -> None:
        for u, v in list(self.links):
            if not u.is_visible(v):
                self.remove_link(u, v)
            else:
                self.update_link(u, v)

    def dump(self, tofile=None):
        data = {
            "links": [tuple(sorted((u.id, v.id))) for u, v in self.links],
            "update_flag": self.update_flag,
            "new_established_link_count": self.new_established_link_count,
            "new_removed_link_count": self.new_removed_link_count,
        }
        if tofile is not None:
            with gzip.open(tofile, "wb") as f:
                pickle.dump(data, f)
        return data
