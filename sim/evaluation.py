from typing import TYPE_CHECKING, Optional

from .simulation import Scenario
from .utils import random_pairs

from datetime import datetime
import os
import random
import time
import gzip
import pickle
import networkx as nx

if TYPE_CHECKING:
    from .platforms import Platform


class SampledStatistic:
    def __init__(
        self,
        scenario: Scenario,
        experiment_name: str,
        sample_count: int,
        manager_name: str = "DefaultManager",
        seed: int = 0,
        resample: bool = True,
        presampled: Optional[list[tuple[int]]] = None,
        fixed_pairs: list[tuple["Platform"]] = [],
    ) -> None:
        self.scenario = scenario
        self.manager = self.scenario.managers[manager_name]
        self.link_manager = self.scenario.managers[manager_name].link_manager

        self.sample_count = sample_count
        self.resample = resample
        self.sample_pairs = None

        self.seed = seed
        random.seed(seed)

        if self.resample and presampled is not None:
            raise ValueError(f"resample and presample cannot be enabled at the same time, check your code")

        if presampled is not None:
            if len(presampled) != self.sample_count:
                raise ValueError(
                    f"presample size unmatched ({len(presampled)} != {self.sample_count}), check your code"
                )
            self.sample_pairs = presampled
            print("presample enabled")
        elif not self.resample:
            sats = self.manager.get_satellites()
            self.sample_pairs = random_pairs(len(sats), self.sample_count)

        self.experiment_name = experiment_name
        self.output_path = os.path.join("output", self.experiment_name)

        self.fixed_pairs = fixed_pairs

        self.routing_path = {}

        print(f"Eval result path: {self.output_path}")

    def evaluate(self, t: int, throughput: bool = True):
        sats = self.manager.get_satellites()

        if self.resample:
            sat_pairs = random_pairs(len(sats), self.sample_count)
        else:
            sat_pairs = self.sample_pairs

        sp = self.link_manager.get_routing_table()

        if throughput:
            flows = {}

            for u, v in sat_pairs:
                sat_u = sats[u]
                sat_v = sats[v]

                if sat_u in sp and sat_v in sp[sat_u][0]:
                    path = sp[sat_u][1][sat_v]
                    edges = list(zip(path, path[1:]))

                    for edge in edges:
                        sorted_edge = self.link_manager.sort_peers(edge[0], edge[1])
                        flows[sorted_edge] = flows.get(sorted_edge, 0) + 1

            for plat_a, plat_b in self.fixed_pairs:
                if plat_a in sp and plat_b in sp[plat_a][0]:
                    path = sp[plat_a][1][plat_b]
                    edges = list(zip(path, path[1:]))

                    for edge in edges:
                        sorted_edge = self.link_manager.sort_peers(edge[0], edge[1])
                        flows[sorted_edge] = flows.get(sorted_edge, 0) + 1

        sat_pairs_set = set(sat_pairs)

        def dist(edges):
            result = 0
            G = self.link_manager.satellites_graph
            for edge in edges:
                result += G.get_edge_data(edge[0], edge[1])["weight"]
            return result

        data = []
        for u in range(len(sats)):
            for v in range(u + 1, len(sats)):
                record = {}
                record["t"] = t
                record["u"] = u
                record["v"] = v

                sat_u = sats[u]
                sat_v = sats[v]

                record["u_layer"] = sat_u.get_layer()
                record["v_layer"] = sat_v.get_layer()

                if self.link_manager.exist_link_between_platforms(sat_u, sat_v):
                    record["direct_link"] = 1
                elif self.link_manager.exist_link_candidate_between_platforms(sat_u, sat_v):
                    record["direct_link"] = 2
                else:
                    record["direct_link"] = 0

                if record["direct_link"] > 0:
                    sorted_edge = self.link_manager.sort_peers(sat_u, sat_v)
                    record["passing_flows"] = flows.get(sorted_edge, 0)
                else:
                    record["passing_flows"] = 0

                if (u, v) in sat_pairs_set:
                    record["sampled"] = True
                    if sat_u in sp and sat_v in sp[sat_u][0]:
                        record["has_path"] = True
                        record["real_dis"] = sat_u.get_distance(sat_v)
                        record["great_circle_dis"] = sat_u.get_great_cycle_distance(sat_v)

                        path = sp[sat_u][1][sat_v]
                        edges = list(zip(path, path[1:]))

                        record["path_dis"] = dist(edges)
                        record["hop_count"] = len(edges)

                        if throughput:
                            max_flow_edge = 0
                            for edge in edges:
                                sorted_edge = self.link_manager.sort_peers(edge[0], edge[1])
                                max_flow_edge = max(flows[sorted_edge], max_flow_edge)
                            record["throughput"] = 1 / max_flow_edge
                        else:
                            record["throughput"] = -1

                        if self.routing_path.get((u, v), None) == path:
                            record["new_path"] = False
                        else:
                            record["new_path"] = True

                        self.routing_path[(u, v)] = path
                    else:
                        record["has_path"] = False
                        record["real_dis"] = -1
                        record["great_circle_dis"] = -1
                        record["path_dis"] = -1
                        record["hop_count"] = -1
                        record["throughput"] = -1
                        record["new_path"] = True

                        self.routing_path[(u, v)] = None
                else:
                    record["sampled"] = False
                    record["has_path"] = False
                    record["real_dis"] = -1
                    record["great_circle_dis"] = -1
                    record["path_dis"] = -1
                    record["hop_count"] = -1
                    record["throughput"] = -1
                    record["new_path"] = True

                    self.routing_path[(u, v)] = None

                data.append(record)

        with gzip.open(os.path.join(self.output_path, f"samp_{t}.pkl"), "wb") as f:
            pickle.dump(data, f)

        if len(self.fixed_pairs) > 0:
            fixed_data = []
            for plat_a, plat_b in self.fixed_pairs:
                record = {}
                u = plat_a.id
                v = plat_b.id
                record["t"] = t
                record["u"] = u
                record["v"] = v
                record["u_es"] = -1
                record["v_es"] = -1

                if self.link_manager.exist_link_between_platforms(plat_a, plat_b):
                    record["direct_link"] = 1
                elif self.link_manager.exist_link_candidate_between_platforms(plat_a, plat_b):
                    record["direct_link"] = 2
                else:
                    record["direct_link"] = 0

                if record["direct_link"] > 0:
                    sorted_edge = self.link_manager.sort_peers(plat_a, plat_b)
                    record["passing_flows"] = flows.get(sorted_edge, 0)
                else:
                    record["passing_flows"] = 0

                if plat_a in sp and plat_b in sp[plat_a][0]:
                    record["has_path"] = True
                    record["real_dis"] = plat_a.get_distance(plat_b)
                    record["great_circle_dis"] = plat_a.get_great_cycle_distance(plat_b)

                    path = sp[plat_a][1][plat_b]
                    edges = list(zip(path, path[1:]))
                    record["u_es"] = path[1].id
                    record["v_es"] = path[-2].id

                    record["path_dis"] = dist(edges)
                    record["hop_count"] = len(edges)

                    if throughput:
                        max_flow_edge = 0
                        for edge in edges:
                            sorted_edge = self.link_manager.sort_peers(edge[0], edge[1])
                            max_flow_edge = max(flows[sorted_edge], max_flow_edge)
                        record["throughput"] = 1 / max_flow_edge
                    else:
                        record["throughput"] = -1

                    if self.routing_path.get((u, v), None) == path:
                        record["new_path"] = False
                    else:
                        record["new_path"] = True

                    self.routing_path[(u, v)] = path
                else:
                    record["has_path"] = False
                    record["real_dis"] = -1
                    record["great_circle_dis"] = -1
                    record["path_dis"] = -1
                    record["hop_count"] = -1
                    record["throughput"] = -1
                    record["new_path"] = True

                    self.routing_path[(u, v)] = None

                fixed_data.append(record)

            with gzip.open(os.path.join(self.output_path, f"fept_{t}.pkl"), "wb") as f:
                pickle.dump(fixed_data, f)


class PerformanceStatistic:
    def __init__(self, experiment_name: str):
        self.experiment_name = experiment_name

        self.output_path = os.path.join("output", self.experiment_name)

        self.data: dict[str, dict[str, list[float]]] = {}
        self.other_data: dict = {}

    def clear(self):
        self.data = {}
        self.other_data = {}

    def start(self, name: str):
        t = time.time()
        pt = time.process_time()

        self.data[name] = {}
        self.data[name]["time"] = [t]
        self.data[name]["process_time"] = [pt]

    def end(self, name: str):
        t = time.time()
        pt = time.process_time()

        self.data[name]["time"].append(t)
        self.data[name]["process_time"].append(pt)

    def render(self, t: int, debug: bool = False):
        odata = {}
        for item, val in self.data.items():
            for index, value in val.items():
                odata[f"{item}_{index}"] = value[1] - value[0]

        odata.update(self.other_data)

        if debug:
            print(f"{odata = }")

        with gzip.open(os.path.join(self.output_path, f"perf_{t}.pkl"), "wb") as f:
            pickle.dump(odata, f)
