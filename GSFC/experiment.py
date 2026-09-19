"""Run the reproducible orbital experiment: python -m GSFC.experiment."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np

from GSFC.nfvo import NFVO
from GSFC.orbit import OrbitLinks, OrbitSatellite, group_and_predict, read_positions, select_edges
from GSFC.packets import PacketSimulator
from GSFC.results import Statistics, plot_results, write_csv
from GSFC.sdn import SDNController
from GSFC.vsg import VSG

ROOT = Path(__file__).resolve().parents[1]


def validate_config(config):
    for name in ("duration_seconds", "max_isl", "packets_per_second", "payload_bytes", "statistics_interval_seconds"):
        value = config[name]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    if isinstance(config["plot_sfc_id"], bool) or not isinstance(config["plot_sfc_id"], int) or config["plot_sfc_id"] < 0:
        raise ValueError("plot_sfc_id must be a non-negative integer")
    for name in ("bandwidth_bps", "vnf_processing_ms", "earth_radius_m"):
        if not math.isfinite(config[name]) or config[name] <= 0:
            raise ValueError(f"{name} must be positive and finite")
    if config["vnf_types"] != [1, 2, 3]:
        raise ValueError("this experiment requires VNF types [1, 2, 3]")
    if config["migration_threshold_seconds"] < config["migration_duration_seconds"]:
        raise ValueError("migration threshold must cover deployment duration")
    if not math.isfinite(config["visibility_clearance_m"]) or config["visibility_clearance_m"] < 0:
        raise ValueError("visibility clearance must be finite and non-negative")


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(config, *, make_plots=True):
    config = {"statistics_interval_seconds": 60, "plot_sfc_id": 0, **config}
    validate_config(config)
    started = time.monotonic()
    output = (ROOT / config["output_dir"]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    sat_path = (ROOT / config["satellite_csv"]).resolve()
    gs_path = (ROOT / config["ground_station_csv"]).resolve()
    times, sat_ids, positions = read_positions(sat_path, "node_id")
    gs_times, gs_ids, ground = read_positions(gs_path, "gs_id")
    if not np.array_equal(times, gs_times):
        raise ValueError("satellite and ground-station sampling times differ")
    duration = config["duration_seconds"]
    if duration > times[-1]:
        raise ValueError("duration exceeds available orbital observations")
    if config["plot_sfc_id"] not in gs_ids:
        raise ValueError(f"plot_sfc_id must be one of {gs_ids.tolist()}")
    groups, leaves = group_and_predict(positions, ground)
    satellites = [OrbitSatellite(int(id)) for id in sat_ids]
    vsgs = [VSG(int(id), required_vnfs=config["vnf_types"]) for id in gs_ids]
    links = OrbitLinks(satellites)
    sdn = SDNController(link_manager=links)
    nfvo = NFVO(migration_threshold=config["migration_threshold_seconds"],
                migration_duration=config["migration_duration_seconds"], distinct_hosts=True)
    nfvo.register_sdn_controller(sdn)
    for vsg in vsgs:
        nfvo.register_vsg(vsg)
    stats = Statistics(duration, [vsg.id for vsg in vsgs], config["statistics_interval_seconds"])
    packets = PacketSimulator(nfvo, sdn, links, payload_bytes=config["payload_bytes"],
                              bandwidth_bps=config["bandwidth_bps"],
                              processing_ms=config["vnf_processing_ms"], on_result=stats.record)
    previous_groups = np.full(len(satellites), -1)
    topology_rows = []
    membership_changes = 0

    def snapshot(second):
        nonlocal membership_changes
        changed = np.flatnonzero(previous_groups != groups[second])
        # Remove first: a satellite cannot simultaneously belong to two VSGs.
        for i in changed:
            if previous_groups[i] >= 0:
                vsgs[previous_groups[i]].remove_satellite(satellites[i])
                membership_changes += 1
        for i in changed:
            vsgs[groups[second, i]].add_satellite(satellites[i])
        for i, satellite in enumerate(satellites):
            vsgs[groups[second, i]].set_leave_time(satellite, float(leaves[second, i]))
        previous_groups[:] = groups[second]
        edges = select_edges(positions[second], config["max_isl"], config["earth_radius_m"],
                             config["visibility_clearance_m"])
        links.update(edges)
        if second == 0:
            nfvo.initialize(now=0)
            for vsg in vsgs:
                sdn.install_flow(vsg.id, [(vsg.id, kind) for kind in config["vnf_types"]])
        else:
            nfvo.update(now=second)
        packets.sync_control_plane()
        row = {"time_sec": second, "isl_count": len(edges),
               "active_sfc": sum(r["status"] == "active" for r in sdn.flow_rules.values()),
               "pending_deployments": len(nfvo.pending_deployments)}
        for vsg in vsgs:
            row[f"vsg_{vsg.id}_members"] = len(vsg.satellites)
            row[f"vsg_{vsg.id}_instances"] = len(vsg.vnf_hosts)
        topology_rows.append(row)

    resolved = {**config, "satellite_count": len(satellites), "ground_station_count": len(vsgs),
                "input_sha256": {"satellite_csv": file_digest(sat_path), "ground_station_csv": file_digest(gs_path)},
                "position_step_seconds": 1, "statistics_schema": "generation_windows_v1", "initial_deployment": "pre-established",
                "host_policy": "distinct active and reserved hosts",
                "queue_policy": "unbounded FIFO; per-direction links; per-instance VNFs",
                "measurement": "first VNF queue entry to third VNF processing completion",
                "event_order": "integer-time control updates before same-time packet events",
                "observation_end": "unfinished packets censored; no coordinate extrapolation"}
    (output / "config.json").write_text(json.dumps(resolved, indent=2) + "\n")
    print(f"Running {duration}s, {len(vsgs)} SFCs, {len(satellites)} satellites", flush=True)
    rate = config["packets_per_second"]
    for second in range(duration):
        snapshot(second)
        for number in range(rate):
            for phase, vsg in enumerate(vsgs):
                packets.schedule(second + (number + phase / len(vsgs)) / rate, packets.emit, vsg.id)
        packets.advance(second + 1)
        if (second + 1) % 300 == 0:
            print(f"t={second + 1}s, generated={packets.counts['generated']:,}, "
                  f"success={packets.counts['success']:,}, elapsed={time.monotonic() - started:.1f}s", flush=True)
    snapshot(duration)
    packets.advance(duration, inclusive=True)
    packets.close()
    expected = duration * rate * len(vsgs)
    assert packets.counts["generated"] == expected
    assert sum(value for name, value in packets.counts.items() if name != "generated") == expected
    flow_rows, overall_rows, summary = stats.export(output)
    assert summary["generated"] == expected
    assert summary["success"] + summary["failed"] + summary["censored"] == expected
    summary.update(membership_changes=membership_changes,
                   deployment_count=nfvo.deployment_count, migration_count=nfvo.migration_count,
                   lifecycle_events=dict(Counter(e["event"] for e in nfvo.events)),
                   flow_rule_update_count=sdn.flow_rule_update_count,
                   elapsed_wall_seconds=time.monotonic() - started)
    write_csv(output / "lifecycle_events.csv", nfvo.events)
    write_csv(output / "topology.csv", topology_rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    if make_plots:
        plot_results(output, flow_rows, overall_rows, nfvo.events, [vsg.id for vsg in vsgs],
                     plot_sfc_id=config["plot_sfc_id"])
    print(json.dumps(summary, indent=2), flush=True)
    print(f"Results: {output}", flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("experiment_config.json"))
    parser.add_argument("--duration", type=int, help="Override duration for a short verification run")
    parser.add_argument("--output", help="Override output directory (relative to repository root)")
    parser.add_argument("--plot-sfc-id", type=int, help="Override the SFC displayed in the selected plot")
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    if args.duration is not None:
        config["duration_seconds"] = args.duration
    if args.output is not None:
        config["output_dir"] = args.output
    if args.plot_sfc_id is not None:
        config["plot_sfc_id"] = args.plot_sfc_id
    run(config, make_plots=not args.no_plots)


if __name__ == "__main__":
    main()
