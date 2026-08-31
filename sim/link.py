from typing import TYPE_CHECKING, Iterable, List
from .logger import RelationLogger
from .routing import *
from .utils import distance
import enum
import gzip
import pickle
import networkx as nx

if TYPE_CHECKING:
    from simulation import Scenario
    from manager import Manager
    from platforms import Platform
    from antenna import Terminal


class LinkType(enum.Enum):
    DEFAULT_LINK = enum.auto()
    FEEDER_LINK = enum.auto()
    USER_LINK = enum.auto()
    INTRA_PLANE_LINK = enum.auto()
    INTER_PLANE_LINK = enum.auto()
    INTER_LAYER_LINK = enum.auto()


class LinkMode(enum.Enum):
    RADIO_MODE = enum.auto()
    OPTICAL_MODE = enum.auto()


class Link:
    def __init__(
        self,
        scenario: "Scenario",
        peers: Iterable["Terminal"],
        link_type: LinkType = LinkType.DEFAULT_LINK,
        bandwidth_bps: float = 100_000_000.0,
        propagation_delay_ms: float = None,
        queue_delay_ms: float = 0.0,
        loss_rate: float = 0.0,
    ) -> None:
        if len(peers) != 2:
            raise
        if peers[0] == peers[1]:
            raise

        if peers[0] > peers[1]:
            peers: List["Terminal"] = list(reversed(peers))

        self.scenario: "Scenario" = scenario
        self.peers: Iterable["Terminal"] = peers
        self.link_type: LinkType = link_type
        if bandwidth_bps <= 0 or queue_delay_ms < 0 or not 0 <= loss_rate <= 1:
            raise ValueError("invalid link performance properties")
        self.bandwidth_bps = bandwidth_bps
        self.propagation_delay_ms = propagation_delay_ms
        self.queue_delay_ms = queue_delay_ms
        self.loss_rate = loss_rate
        self.available_at_ms = 0.0

        peers[0]._connect(peers[1], self)
        peers[1]._connect(peers[0], self)

        self.logger = RelationLogger(self, self.scenario.timer.get_time())

    def get_distance(self) -> float:
        return distance(self.peers[0].get_position(), self.peers[1].get_position())

    def get_propagation_delay_ms(self) -> float:
        if self.propagation_delay_ms is not None:
            return self.propagation_delay_ms
        return self.get_distance() / 299_792_458.0 * 1000.0

    def transmission_delay_ms(self, payload_bytes: int) -> float:
        if payload_bytes < 0:
            raise ValueError("payload_bytes must be non-negative")
        return payload_bytes * 8 / self.bandwidth_bps * 1000.0

    def latency_ms(self, payload_bytes: int) -> float:
        return self.get_propagation_delay_ms() + self.transmission_delay_ms(payload_bytes) + self.queue_delay_ms


class LinkManager:
    def __init__(self, manager: "Manager", routing_policy: RoutingPolicy = DijkstraRoutingPolicy()) -> None:
        self.manager = manager
        self.links: dict[tuple["Terminal"], Link] = {}
        self.links_candidate: dict[tuple["Terminal"], Link] = {}
        self.loggers: list[RelationLogger] = []
        self.satellites_graph: nx.Graph = nx.Graph()
        self.terminal_graph: nx.Graph = nx.Graph()

        self.satellites_pairs: dict[tuple["Platform"], int] = {}
        self.satellites_pairs_candidate: dict[tuple["Platform"], int] = {}

        self.routing_policy: RoutingPolicy = routing_policy
        self.routing_table: dict = None

        self.update_flag: bool = True
        self.new_established_link_count = 0
        self.new_removed_link_count = 0

    def sort_peers(self, m, n) -> tuple:
        if m > n:
            return (n, m)
        return (m, n)

    def exist_link(self, m: "Terminal", n: "Terminal") -> bool:
        return self.sort_peers(m, n) in self.links

    def exist_link_candidate(self, m: "Terminal", n: "Terminal") -> bool:
        return self.sort_peers(m, n) in self.links_candidate

    def exist_link_between_platforms(self, u: "Platform", v: "Platform") -> bool:
        return self.satellites_pairs.get(self.sort_peers(u, v), 0) > 0

    def exist_link_candidate_between_platforms(self, u: "Platform", v: "Platform") -> bool:
        return self.satellites_pairs_candidate.get(self.sort_peers(u, v), 0) > 0

    def get_link(self, m: "Terminal", n: "Terminal") -> bool:
        if self.exist_link(m, n):
            return self.links[self.sort_peers(m, n)]
        return None

    def add_link(self, m: "Terminal", n: "Terminal", **kwargs) -> bool:
        if self.exist_link(m, n) or self.exist_link_candidate(m, n):
            return True

        u: Platform = m.carrier
        v: Platform = n.carrier

        if self.exist_link_between_platforms(u, v) or self.exist_link_candidate_between_platforms(u, v):
            print(f"Warning: Enable more than one link between satellite {u.id} and {v.id}.")

        peers = self.sort_peers(m, n)

        if u.is_visible(v):
            try:
                link = Link(self.manager.scenario, peers, **kwargs)
                self.links_candidate[peers] = link
                sat_peers = self.sort_peers(u, v)
                self.satellites_pairs_candidate[sat_peers] = self.satellites_pairs_candidate.get(sat_peers, 0) + 1
                self.loggers.append(link.logger)

                self.establish_link(self.links_candidate[peers])

                return True
            except Exception as e:
                print("[ERROR]", e)
                return False
        else:
            print(f"Warning: No line-of-sight between satellite {u.id} and {v.id}.")

        return False

    def establish_link(self, link: Link) -> bool:
        m = link.peers[0]
        n = link.peers[1]
        u: Platform = m.carrier
        v: Platform = n.carrier

        if u.is_visible(v):
            if m.is_ready() and n.is_ready():
                try:
                    self.links[link.peers] = link

                    sat_peers = self.sort_peers(u, v)
                    self.satellites_pairs[sat_peers] = self.satellites_pairs.get(sat_peers, 0) + 1

                    d = link.get_distance()
                    edge_data = {
                        "weight": d,
                        "distance_m": d,
                        "propagation_delay_ms": link.get_propagation_delay_ms(),
                        "bandwidth_bps": link.bandwidth_bps,
                        "queue_delay_ms": link.queue_delay_ms,
                        "loss_rate": link.loss_rate,
                    }
                    self.terminal_graph.add_edge(m, n, **edge_data)
                    if self.satellites_pairs[sat_peers] == 1:
                        self.satellites_graph.add_edge(u, v, **edge_data)

                    link.logger.begin(self.manager.scenario.timer.get_time())

                    self.satellites_pairs_candidate[self.sort_peers(u, v)] -= 1
                    del self.links_candidate[link.peers]
                    self.update_flag = True
                    self.new_established_link_count += 1
                    return True
                except Exception as e:
                    print(f"[ERROR] {e}")
                    return False

        return False

    def remove_link(self, m: "Terminal", n: "Terminal") -> bool:
        peers = self.sort_peers(m, n)
        if peers in self.links:
            self.links[peers].logger.end(self.manager.scenario.timer.get_time())
            m._disconnect()
            n._disconnect()
            self.terminal_graph.remove_edge(m, n)

            self.satellites_pairs[self.sort_peers(m.carrier, n.carrier)] -= 1
            if self.satellites_pairs[self.sort_peers(m.carrier, n.carrier)] == 0:
                self.satellites_graph.remove_edge(m.carrier, n.carrier)

            del self.links[peers]
            self.update_flag = True
            self.new_removed_link_count += 1
            return True
        elif peers in self.links_candidate:
            self.links_candidate[peers].logger.end(self.manager.scenario.timer.get_time())
            m._disconnect()
            n._disconnect()
            self.satellites_pairs_candidate[self.sort_peers(m.carrier, n.carrier)] -= 1
            del self.links_candidate[peers]
            return True

        print(f"Failed to remove link between {m.id} and {n.id}.")
        return False

    def update_link(self, m: "Terminal", n: "Terminal") -> None:
        peers = self.sort_peers(m, n)
        d = self.links[peers].get_distance()
        link = self.links[peers]
        data = {"weight": d, "distance_m": d, "propagation_delay_ms": link.get_propagation_delay_ms()}
        self.satellites_graph.update([(m.carrier, n.carrier, data)])
        self.terminal_graph.update([(m, n, data)])

    def reset_update_flag(self):
        self.update_flag = 0
        self.new_established_link_count = 0
        self.new_removed_link_count = 0

    def update_routing_table(self):
        self.routing_policy.update(self)

    def get_routing_table(self):
        if self.routing_table is None:
            self.update_routing_table()
        return self.routing_table

    def route(self, u: "Platform", v: "Platform"):
        rt = self.get_routing_table()

        if u in rt and v in rt[u][0]:
            return rt[u][1][v]
        return None

    def init_cycle(self) -> None:
        for peers in list(self.links.keys()):
            if not peers[0].carrier.is_visible(peers[1].carrier):
                self.remove_link(peers[0], peers[1])
            else:
                self.update_link(peers[0], peers[1])

        for peers in list(self.links_candidate.keys()):
            if not peers[0].carrier.is_visible(peers[1].carrier):
                self.remove_link(peers[0], peers[1])
            else:
                self.establish_link(self.links_candidate[peers])

    def dump(self, tofile=None):
        data = {}

        data["links_candidate"] = []
        for pair in self.links_candidate.keys():
            data["links_candidate"].append(tuple(sorted((pair[0].id, pair[1].id))))

        data["links"] = []
        for pair in self.links.keys():
            data["links"].append(tuple(sorted((pair[0].id, pair[1].id))))

        if tofile is not None:
            with gzip.open(tofile, "wb") as f:
                pickle.dump(data, f)

        data["update_flag"] = self.update_flag
        data["new_established_link_count"] = self.new_established_link_count
        data["new_removed_link_count"] = self.new_removed_link_count

        return data
