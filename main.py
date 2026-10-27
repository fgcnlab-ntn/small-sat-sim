"""Run the satellite versus Taipei LLM latency experiment."""
import argparse
import csv
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from tqdm import tqdm

from sim.constellations import Constellation
from sim.experiment import ExperimentTopology, LLMRun, export_results, ground_connectivity, transfer_settings
from sim.manager import Manager
from sim.simulation import Scenario


def run_experiment(config_path, *, progress=True):
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    settings = transfer_settings(config["experiment"])
    config["experiment"] = settings
    # Shared LinkManager defaults also govern the experiment's snapshot links.
    link_config = config.get("link", {})
    links = {
        f"{direction}_bps": link_config.get(
            f"{direction}_mbps", settings.get("links", {}).get(f"{direction}_bps", default * 1_000_000) / 1_000_000
        )
        * 1_000_000
        for direction, default in (("uplink", 10), ("downlink", 120), ("isl", 10000))
    }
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
    for key in ("interval_s", "workload_rows"):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{key} must be a positive integer")
    for values in (settings["satellite_capacity_tflops"], settings["ground_capacity_tflops"]):
        if not values or len(set(values)) != len(values) or any(not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("capacities must be unique finite positive numbers")
    if any(not math.isfinite(v) or v <= 0 for v in links.values()):
        raise ValueError("link bandwidths must be finite and positive")

    """
    ================= Setup Environment =================
    """
    scene = Scenario(start=start, stop=stop, step=1)
    manager = Manager(scene, link_config=link_config)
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
        manager, user, ground, sat["orbital_planes"], links, settings.get("isl_policy", "walker_grid")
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
        LLMRun(manager, user, target, placement, capacity, settings)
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
                run.sync_topology()
                if second % settings["interval_s"] == 0:
                    request_id = second // settings["interval_s"]
                    run.submit(request_id, workloads[request_id % len(workloads)], topology.access)
                # Numeric run(until) stops before normal-priority boundary events;
                # the next iteration updates geometry before those events resume.
                run.run_until(second + 1)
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
            network_model=f"SimPy whole-transfer FIFO; link_down_policy={settings['link_down_policy']}; "
                          "no fragmentation or random loss",
            decomposition="retained hop delays + recovery wait + interrupted work per request/response transfer",
            inference_model="TFLOP / effective TFLOP/s; estimate, not hardware measurement",
        ),
    )
    return output, summaries


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('config.json'))
    parser.add_argument('--no-progress', action='store_true')
    args = parser.parse_args()
    output, summaries = run_experiment(args.config, progress=not args.no_progress)
    print(f'Results: {output}')
    for row in summaries:
        print(f"{row['placement']:9} {row['capacity_tflops']:g} TFLOP/s: "
              f"{row['success']}/{row['requests']} successful; mean={row['mean_ms']} ms")


if __name__ == '__main__':
    main()
