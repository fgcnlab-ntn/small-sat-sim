"""Experiment interface and LLM placement simulation. Durations use simulation seconds."""

from abc import ABC, abstractmethod
from typing import Any

import csv
import json
import math
from pathlib import Path

import networkx as nx
import numpy as np
import simpy

from .manager import Manager
from .packets import PacketNetwork
from .utils import is_line_of_sight, is_line_of_sight_for_gs


class Experiment(ABC):
    """One experiment run with its own clock and result records.

    Call ``super().__init__()`` in subclasses, then create any experiment-specific
    resources using ``self.env``. The manager provides shared nodes and routes;
    it does not own this run's queues or advance its clock.

    The caller updates the manager's scenario time and topology, calls
    ``sync_topology()``, submits work, then calls ``run_until()``. Finally call
    ``finish()`` at the observation boundary. Subclasses define submission
    arguments, result columns, and how unfinished work is recorded.
    """

    def __init__(
        self,
        manager: "Manager",
        experiment_name: str,
    ) -> None:
        self.manager = manager
        self.experiment_name = experiment_name
        self.env = simpy.Environment()
        self.rows: list[dict[str, Any]] = []

    @abstractmethod
    def submit(self, *args, **kwargs) -> None:
        """Record and schedule work; concrete experiments define the inputs."""
        raise NotImplementedError

    @abstractmethod
    def sync_topology(self) -> None:
        """Refresh run-specific network state after shared topology changes.

        Experiments without network state may implement this as a no-op.
        """
        raise NotImplementedError

    def run_until(self, until_s: float) -> None:
        """Advance this run to an absolute simulation time in seconds.

        As with SimPy's numeric ``until``, normal-priority events exactly at the
        boundary remain pending. Update shared geometry before advancing again.
        This method does not update the manager's scenario clock or topology.
        """
        self.env.run(until=until_s)

    @abstractmethod
    def finish(self) -> None:
        """Finalize records at the observation boundary without advancing time."""
        raise NotImplementedError


class ExperimentTopology:
    """Build the moving network shared by all LLM placement comparisons.

    Satellites and ground endpoints belong to ``manager`` and obtain their
    positions from its current scenario time. Satellites are ordered by ID,
    with consecutive groups representing the ``planes`` orbital planes.
    ``links`` supplies ``isl_bps``, ``uplink_bps`` and ``downlink_bps`` rates.

    ``compute`` is the satellite closest to the user when this object is
    constructed; its identity stays fixed throughout the experiment. ``access``
    is instead updated to the closest currently visible satellite, or None
    during a coverage outage. Distance ties are resolved by satellite ID.

    Each update installs visible ISLs using either the fixed Walker grid or
    visible matching across adjacent planes. The user connects to one access
    satellite, while the Taipei ground endpoint connects to every visible
    satellite. Ground nodes are marked endpoint-only to prevent relaying.
    Link attributes and the routing table are updated through LinkManager.

    This class does not advance simulation time or own packet queues. The
    caller updates scenario time, calls update(), synchronizes each run's
    PacketNetwork, then advances the independent packet environments.
    """

    def __init__(self, manager, user, ground, planes, links, isl_policy="walker_grid"):
        self.manager, self.user, self.ground = manager, user, ground
        self.satellites = sorted(manager.satellites, key=lambda s: s.id)
        self.pairs = self.walker_pairs(planes)
        if isl_policy not in ("walker_grid", "visible_matching"):
            raise ValueError("isl_policy must be walker_grid or visible_matching")
        self.planes, self.isl_policy = planes, isl_policy
        self.links = links
        self.access = None
        self.compute = min(self.satellites, key=lambda s: (user.get_distance(s), s.id))
        manager.link_manager.satellites_graph.add_nodes_from([user, ground], endpoint_only=True)
        manager.link_manager.update_flag = True

    def walker_pairs(self, planes):
        satellite_count = len(self.satellites)
        if planes <= 0 or satellite_count <= 0 or satellite_count % planes:
            raise ValueError("satellite count must be divisible by orbital_planes")
        slots = satellite_count // planes
        pairs = set()
        for plane in range(planes):
            for slot in range(slots):
                u = plane * slots + slot
                for v in (plane * slots + (slot + 1) % slots, ((plane + 1) % planes) * slots + slot):
                    if u != v:
                        pairs.add(tuple(sorted((u, v))))
        return sorted(pairs)

    def visible_matching_pairs(self, positions, planes):
        """Keep intra-plane rings; match visible neighbors across adjacent planes.

        Each satellite gets at most one peer in each neighboring plane. Maximum
        cardinality favors connectivity, then minimum distance selects the pairing.
        Integer node IDs and sorted insertion make tie handling reproducible.
        """
        count = len(positions)
        grid = self.walker_pairs(planes)
        slots = count // planes
        pairs = [
            (i, j) for i, j in grid if i // slots == j // slots and is_line_of_sight(positions[i], positions[j])[0]
        ]
        plane_pairs = sorted({tuple(sorted((p, (p + 1) % planes))) for p in range(planes) if p != (p + 1) % planes})
        for left, right in plane_pairs:
            candidates = nx.Graph()
            for i in range(left * slots, (left + 1) * slots):
                for j in range(right * slots, (right + 1) * slots):
                    if is_line_of_sight(positions[i], positions[j])[0]:
                        candidates.add_edge(i, j, weight=-float(np.linalg.norm(positions[i] - positions[j])))
            matching = nx.max_weight_matching(candidates, maxcardinality=True)
            pairs.extend(tuple(sorted(edge)) for edge in matching)
        return sorted(pairs)

    def update(self):
        """Refresh access, directed links and routes at the current scenario time."""
        sats = self.satellites
        positions = np.array([s.get_position() for s in sats])
        user_pos, ground_pos = self.user.get_position(), self.ground.get_position()
        min_elevation = self.manager.link_manager.min_elevation_deg
        visible = [i for i, p in enumerate(positions) if is_line_of_sight_for_gs(user_pos, p, deg=min_elevation)[0]]
        access_index = (
            min(visible, key=lambda i: (np.linalg.norm(positions[i] - user_pos), sats[i].id)) if visible else None
        )
        self.access = sats[access_index] if access_index is not None else None
        edges = []

        def pair(u, v, a, b, forward, reverse):
            distance = float(np.linalg.norm(a - b))
            common = dict(
                distance_m=distance,
                propagation_delay_ms=distance / 299792458 * 1000,
                queue_delay_ms=0.0,
                loss_rate=0.0,
            )
            edges.extend([(u, v, dict(common, bandwidth_bps=forward)), (v, u, dict(common, bandwidth_bps=reverse))])

        pairs = (
            self.visible_matching_pairs(positions, self.planes)
            if self.isl_policy == "visible_matching"
            else self.pairs
        )
        for i, j in pairs:
            if is_line_of_sight(positions[i], positions[j])[0]:
                pair(sats[i], sats[j], positions[i], positions[j], self.links["isl_bps"], self.links["isl_bps"])
        for endpoint, pos, indices in (
            (self.user, user_pos, [] if access_index is None else [access_index]),
            (
                self.ground,
                ground_pos,
                [i for i, p in enumerate(positions) if is_line_of_sight_for_gs(ground_pos, p, deg=min_elevation)[0]],
            ),
        ):
            for i in indices:
                pair(endpoint, sats[i], pos, positions[i], self.links["uplink_bps"], self.links["downlink_bps"])
        # Both ISL policies use at most four neighbors. Access links are separate.
        self.manager.link_manager.apply_snapshot(edges)
        self.manager.link_manager.update_routing_table()


class LLMRun(Experiment):
    def __init__(self, manager: Manager, user, target, placement, capacity, settings):
        super().__init__(manager, f"llm_{placement}_{capacity:g}_tflops")
        self.network = PacketNetwork(
            manager.link_manager,
            env=self.env,
            retain_results=False,
            queue_limit_packets=settings["queue_limit_packets"],
            seed=settings["seed"],
        )
        self.user, self.target = user, target
        self.placement, self.capacity, self.settings = placement, capacity, settings
        self.server = simpy.Resource(self.network.env, capacity=1)

    def sync_topology(self) -> None:
        """Refresh this run's packet queues using the manager's current links."""
        self.network.sync_topology()

    def submit(self, request_id, workload, access):
        """Schedule (workload index, TFLOP) now; log access without pinning routes."""
        row = dict(
            request_id=request_id,
            workload_index=workload[0],
            workload_tflop=workload[1],
            placement=self.placement,
            capacity_tflops=self.capacity,
            sent_at_s=self.network.env.now,
            access_satellite=access.get_name() if access else "",
            compute_node=self.target.get_name(),
            status="pending",
            failure_reason="",
            finished_at_s=None,
            total_delay_ms=None,
            request_network_ms=None,
            response_network_ms=None,
            inference_queue_ms=None,
            inference_ms=None,
            propagation_ms=None,
            transmission_ms=None,
            network_queue_ms=None,
            fixed_delay_ms=None,
            request_paths=[],
            response_paths=[],
        )
        self.rows.append(row)
        self.network.env.process(self._request(row))

    def _request(self, row):
        """Run upload, FIFO inference and reply, updating the request's record."""
        env, settings = self.network.env, self.settings
        totals = dict(propagation_ms=0.0, transmission_ms=0.0, network_queue_ms=0.0, fixed_delay_ms=0.0)
        for phase, source, target, size in (
            ("request", self.user, self.target, settings["request_bytes"]),
            ("response", self.target, self.user, settings["response_bytes"]),
        ):
            sent = env.now
            outcome = yield transfer(
                self.network, source, target, size, settings["packet_bytes"], f"{row['request_id']}:{phase}"
            )
            row[f"{phase}_paths"] = sorted(outcome["paths"])
            if not outcome["ok"]:
                row.update(status="failed", failure_reason=f"{phase}:{outcome['reason']}", finished_at_s=env.now)
                return
            row[f"{phase}_network_ms"] = (env.now - sent) * 1000
            for key in totals:
                totals[key] += outcome[key]
            if phase == "request":
                queued_at = env.now
                with self.server.request() as slot:
                    yield slot
                    row["inference_queue_ms"] = (env.now - queued_at) * 1000
                    duration = row["workload_tflop"] / self.capacity
                    yield env.timeout(duration)
                    row["inference_ms"] = duration * 1000
        row.update(totals)
        row.update(status="success", finished_at_s=env.now, total_delay_ms=(env.now - row["sent_at_s"]) * 1000)
        expected = sum(totals.values()) + row["inference_queue_ms"] + row["inference_ms"]
        if not math.isclose(row["total_delay_ms"], expected, abs_tol=1e-6):
            raise AssertionError("latency components do not sum to end-to-end latency")

    def finish(self):
        """Mark unfinished requests after the caller stops advancing this run."""
        for row in self.rows:
            if row["status"] == "pending":
                row.update(status="incomplete", failure_reason="simulation_end")


def ground_connectivity(manager, user, ground):
    """Separate ground coverage outages from a disconnected ISL network."""
    if not user.links:
        return "no_user_access", []
    if not ground.links:
        return "no_taipei_access", []
    route = manager.link_manager.route(user, ground)
    if route is None:
        return "isl_disconnected", []
    return "connected", [node.get_name() for node in route]


def transfer(network, source, target, size, mtu, flow_id):
    """Resolve on the first loss or after every fragment has arrived."""
    done = network.env.event()
    remaining = math.ceil(size / mtu)
    paths = set()
    critical = None

    def completed(packet):
        nonlocal remaining, critical
        paths.add(tuple([packet.source] + [h.target for h in packet.hops]))
        if done.triggered:
            return
        if packet.status == "dropped":
            done.succeed(dict(ok=False, reason=packet.drop_reason, paths=paths))
            return
        remaining -= 1
        critical = packet
        if remaining == 0:
            # Decompose the last arriving fragment, not the sum across parallel
            # packets. Its FIFO wait includes serialization of earlier fragments.
            components = dict(
                propagation_ms=sum(h.propagation_s for h in critical.hops) * 1000,
                transmission_ms=sum(h.transmission_s for h in critical.hops) * 1000,
                network_queue_ms=sum(h.queue_delay_ms for h in critical.hops),
                fixed_delay_ms=sum(h.fixed_delay_s for h in critical.hops) * 1000,
            )
            done.succeed(dict(ok=True, paths=paths, **components))

    for offset in range(0, size, mtu):
        network.send(source, target, min(mtu, size - offset), flow_id=flow_id, on_complete=completed)
    return done


def write_csv(path, rows):
    with Path(path).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {key: json.dumps(value) if isinstance(value, (list, dict)) else value for key, value in row.items()}
            )


def statistics(values):
    return {
        name: float(func(values)) if values else None
        for name, func in (
            ("mean_ms", np.mean),
            ("p50_ms", lambda x: np.percentile(x, 50)),
            ("p95_ms", lambda x: np.percentile(x, 95)),
        )
    }


def export_results(output, runs, config, metadata):
    rows = [row for run in runs for row in run.rows]
    write_csv(output / "requests.csv", rows)
    summaries = []
    for run in runs:
        successes = [r["total_delay_ms"] for r in run.rows if r["status"] == "success"]
        summaries.append(
            dict(
                placement=run.placement,
                capacity_tflops=run.capacity,
                requests=len(run.rows),
                success=len(successes),
                failed=sum(r["status"] == "failed" for r in run.rows),
                incomplete=sum(r["status"] == "incomplete" for r in run.rows),
                success_rate=len(successes) / len(run.rows),
                **statistics(successes),
            )
        )
    write_csv(output / "summary.csv", summaries)
    comparisons, paired_requests = [], []
    for satellite in (r for r in runs if r.placement == "satellite"):
        for ground in (r for r in runs if r.placement == "ground"):
            deltas = []
            for a, b in zip(satellite.rows, ground.rows, strict=True):
                assert (a["request_id"], a["sent_at_s"], a["workload_tflop"]) == (
                    b["request_id"],
                    b["sent_at_s"],
                    b["workload_tflop"],
                )
                delta = a["total_delay_ms"] - b["total_delay_ms"] if a["status"] == b["status"] == "success" else None
                if delta is not None:
                    deltas.append(delta)
                paired_requests.append(
                    dict(
                        request_id=a["request_id"],
                        satellite_capacity_tflops=satellite.capacity,
                        ground_capacity_tflops=ground.capacity,
                        satellite_status=a["status"],
                        ground_status=b["status"],
                        satellite_minus_ground_ms=delta,
                    )
                )
            comparisons.append(
                dict(
                    satellite_capacity_tflops=satellite.capacity,
                    ground_capacity_tflops=ground.capacity,
                    paired_success=len(deltas),
                    **statistics(deltas),
                )
            )
    write_csv(output / "comparisons.csv", comparisons)
    write_csv(output / "paired_requests.csv", paired_requests)
    (output / "experiment.json").write_text(json.dumps(dict(config=config, **metadata), indent=2), encoding="utf-8")
    return summaries
