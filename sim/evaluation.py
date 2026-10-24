"""Paired LLM placement experiment. All durations use simulation seconds internally."""

import csv
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import simpy
from tqdm import tqdm

from .constellations import Constellation
from .manager import Manager
from .packets import PacketNetwork
from .simulation import Scenario
from .utils import is_line_of_sight, is_line_of_sight_for_gs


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
        self.pairs = walker_pairs(len(self.satellites), planes)
        if isl_policy not in ("walker_grid", "visible_matching"):
            raise ValueError("isl_policy must be walker_grid or visible_matching")
        self.planes, self.isl_policy = planes, isl_policy
        self.links = links
        self.access = None
        self.compute = min(self.satellites, key=lambda s: (user.get_distance(s), s.id))
        manager.link_manager.satellites_graph.add_nodes_from([user, ground], endpoint_only=True)
        manager.link_manager.update_flag = True

    def update(self):
        """Refresh access, directed links and routes at the current scenario time."""
        sats = self.satellites
        positions = np.array([s.get_position() for s in sats])
        user_pos, ground_pos = self.user.get_position(), self.ground.get_position()
        visible = [i for i, p in enumerate(positions) if is_line_of_sight_for_gs(user_pos, p)[0]]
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

        pairs = visible_matching_pairs(positions, self.planes) if self.isl_policy == "visible_matching" else self.pairs
        for i, j in pairs:
            if is_line_of_sight(positions[i], positions[j])[0]:
                pair(sats[i], sats[j], positions[i], positions[j], self.links["isl_bps"], self.links["isl_bps"])
        for endpoint, pos, indices in (
            (self.user, user_pos, [] if access_index is None else [access_index]),
            (
                self.ground,
                ground_pos,
                [i for i, p in enumerate(positions) if is_line_of_sight_for_gs(ground_pos, p)[0]],
            ),
        ):
            for i in indices:
                pair(endpoint, sats[i], pos, positions[i], self.links["uplink_bps"], self.links["downlink_bps"])
        # Both ISL policies use at most four neighbors. Access links are separate.
        self.manager.link_manager.apply_snapshot(edges)
        self.manager.link_manager.update_routing_table()


class LLMRun:
    """Simulate requests for one deployment location and effective compute rate.

    ``lm`` provides the shared topology and routes; ``user`` and ``target`` are
    the request origin and LLM host. ``placement`` labels the deployment in the
    output, and ``capacity`` is the host's effective throughput in TFLOP/s.
    ``settings`` supplies packet sizes, queue limits and the random seed.

    Each run owns an independent SimPy environment, PacketNetwork and single
    FIFO inference server, so comparison runs never compete for network or
    compute resources. The caller must synchronize its network after topology
    changes and explicitly advance ``network.env``.

    submit() records a pending request and schedules its lifecycle: upload all
    request fragments, wait for the inference server, process the workload,
    then download all response fragments. Inference seconds equal workload
    TFLOP divided by capacity TFLOP/s. A dropped fragment fails the request;
    success requires the entire reply to arrive. finish() marks requests still
    pending at the observation boundary as incomplete without draining events.

    ``rows`` holds the mutable per-request output records. Simulation timestamps
    are seconds, while delay fields are milliseconds. Successful latency is
    decomposed into network delay, inference queue wait and inference service;
    network components use the last-arriving fragment of each transfer to
    avoid double-counting overlapping packet transmissions.
    """

    def __init__(self, lm, user, target, placement, capacity, settings):
        self.network = PacketNetwork(
            lm,
            env=simpy.Environment(),
            retain_results=False,
            queue_limit_packets=settings["queue_limit_packets"],
            seed=settings["seed"],
        )
        self.user, self.target = user, target
        self.placement, self.capacity, self.settings = placement, capacity, settings
        self.server = simpy.Resource(self.network.env, capacity=1)
        self.rows = []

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


def walker_pairs(count, planes):
    if planes <= 0 or count <= 0 or count % planes:
        raise ValueError("satellite count must be divisible by orbital_planes")
    slots = count // planes
    pairs = set()
    for plane in range(planes):
        for slot in range(slots):
            u = plane * slots + slot
            for v in (plane * slots + (slot + 1) % slots, ((plane + 1) % planes) * slots + slot):
                if u != v:
                    pairs.add(tuple(sorted((u, v))))
    return sorted(pairs)


def visible_matching_pairs(positions, planes):
    """Keep intra-plane rings; match visible neighbors across adjacent planes.

    Each satellite gets at most one peer in each neighboring plane. Maximum
    cardinality favors connectivity, then minimum distance selects the pairing.
    Integer node IDs and sorted insertion make tie handling reproducible.
    """
    count = len(positions)
    grid = walker_pairs(count, planes)
    slots = count // planes
    pairs = [(i, j) for i, j in grid if i // slots == j // slots and is_line_of_sight(positions[i], positions[j])[0]]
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


def run_experiment(config_path, *, progress=True):
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    settings = config["experiment"]
    root = config_path.parent
    path = lambda value: (root / value).resolve()
    simulation, sat, gs = (config[k] for k in ("simulation", "satellite", "ground_station"))
    start, stop = (
        (
            datetime.fromisoformat(simulation[k]).replace(tzinfo=timezone.utc)
            if datetime.fromisoformat(simulation[k]).tzinfo is None
            else datetime.fromisoformat(simulation[k]).astimezone(timezone.utc)
        )
        for k in ("start_utc", "stop_utc")
    )
    duration = (stop - start).total_seconds()
    if duration <= 0 or simulation["step"] != 1 or not duration.is_integer():
        raise ValueError("experiment requires a positive whole-second duration and step=1")
    for key in ("request_bytes", "response_bytes", "packet_bytes", "interval_s", "workload_rows"):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{key} must be a positive integer")
    if settings["packet_bytes"] > 1500:
        raise ValueError("packet_bytes must not exceed 1500")
    for values in (settings["satellite_capacity_tflops"], settings["ground_capacity_tflops"]):
        if not values or len(set(values)) != len(values) or any(not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("capacities must be unique finite positive numbers")
    if any(not math.isfinite(v) or v <= 0 for v in settings["links"].values()):
        raise ValueError("link bandwidths must be finite and positive")

    """
    ================= Setup Environment =================
    """
    scene = Scenario(start=start, stop=stop, step=1)
    manager = Manager(scene)
    # No Scenario.add_manager(): this experiment owns six independent environments.
    const = Constellation(manager)
    const.load_from_csv(
        str(path(sat["output_file"])), satnum=sat["total_satellites"], start=start, step=sat["sample_seconds"]
    )
    gs_path = path(gs["output_file"])
    ids = sorted(pd.read_csv(gs_path, usecols=["gs_id"])["gs_id"].unique())
    if ids != list(range(len(ids))):
        raise ValueError("ground CSV IDs must be contiguous from zero")
    stations = manager.load_gs_from_csv(str(gs_path), platnum=len(ids), start=start, step=gs["sample_seconds"])
    by_id = {s.dataset_id: s for s in stations}
    user, ground = (by_id[settings[k]] for k in ("user_gs_id", "taipei_gs_id"))
    if user == ground:
        raise ValueError("user and Taipei must be distinct")
    # Fail before simulation if any requested sample is missing.
    for node in [*manager.satellites, user, ground]:
        dataset = node.dataset
        for second in range(int(duration)):
            dataset.get_position(node.dataset_id, start + timedelta(seconds=second))
    topology = ExperimentTopology(
        manager, user, ground, sat["orbital_planes"], settings["links"], settings.get("isl_policy", "walker_grid")
    )
    workload_path = path(settings["workload_file"])
    with workload_path.open(newline="", encoding="utf-8") as stream:
        workload_rows = list(csv.DictReader(stream))[: settings["workload_rows"]]
    workloads = [(i, float(row["tflops"])) for i, row in enumerate(workload_rows)]
    if not workloads or any(not math.isfinite(w) or w <= 0 for _, w in workloads):
        raise ValueError("workload must contain finite positive TFLOP counts")

    """
    ========== Start to Run Experiment ==========
    """
    runs = [
        LLMRun(manager.link_manager, user, target, placement, capacity, settings)
        for placement, target, capacities in (
            ("satellite", topology.compute, settings["satellite_capacity_tflops"]),
            ("ground", ground, settings["ground_capacity_tflops"]),
        )
        for capacity in capacities
    ]
    output = path(settings["output_dir"])
    # New directory per invocation avoids silently overwriting previous results.
    output.mkdir(parents=True, exist_ok=True)
    output = output / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    output.mkdir()
    with (output / "topology.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "time_s",
                "access_satellite",
                "directed_links",
                "taipei_visible_satellites",
                "connectivity",
                "user_to_taipei_path",
                "cross_plane_isl_links",
            ]
        )

        """
        =================== 這裡之後可能改用 solver 解 ===================
        """
        for second in tqdm(range(int(duration)), disable=not progress, desc="Simulating"):
            scene.timer.now = start + timedelta(seconds=second)
            topology.update()
            connectivity, route = ground_connectivity(manager, user, ground)
            slots = len(manager.satellites) // sat["orbital_planes"]
            cross_links = (
                sum(
                    a.id // slots != b.id // slots
                    for a, b in manager.link_manager.links
                    if a in manager.satellites and b in manager.satellites
                )
                // 2
            )
            writer.writerow(
                [
                    second,
                    topology.access.get_name() if topology.access else "",
                    len(manager.link_manager.links),
                    len(ground.links),
                    connectivity,
                    json.dumps(route),
                    cross_links,
                ]
            )
            for run in runs:
                run.network.sync_topology()
                if second % settings["interval_s"] == 0:
                    request_id = second // settings["interval_s"]
                    run.submit(request_id, workloads[request_id % len(workloads)], topology.access)
                # Numeric run(until) stops before normal-priority boundary events;
                # the next iteration updates geometry before those events resume.
                run.network.env.run(until=second + 1)
    for run in runs:
        run.finish()
    hashes = {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (config_path, path(sat["output_file"]), gs_path, workload_path)
    }
    summaries = export_results(
        output,
        runs,
        config,
        dict(
            selected_compute_satellite=topology.compute.get_name(),
            input_sha256=hashes,
            duration_s=duration,
            decomposition="last-arriving fragment per transfer",
            inference_model="TFLOP / effective TFLOP/s; estimate, not hardware measurement",
        ),
    )
    return output, summaries
