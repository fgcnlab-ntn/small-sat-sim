"""Generate GSL and ISL snapshots from the MATLAB-rendered coordinates."""

from __future__ import annotations

import csv
import datetime
import math
from pathlib import Path
from typing import Iterator

import numpy as np

from sim.utils import distance, is_line_of_sight, is_line_of_sight_for_gs

# Keep these settings in sync with satRender.m and gsRender.m.
SIMULATION_START = datetime.datetime(2026, 12, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
SIMULATION_STOP = datetime.datetime(2026, 12, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
SAMPLE_TIME_SEC = 60

DATA_DIR = Path(__file__).resolve().parent / "data"
SAT_FILE = DATA_DIR / "sat_node.csv"
GS_FILE = DATA_DIR / "gs_node.csv"
GSL_OUTPUT = DATA_DIR / "gsl_links.csv"
ISL_OUTPUT = DATA_DIR / "isl_links.csv"

TOTAL_PLANES = 4
MIN_ELEVATION_DEG = 10.0
GSL_BANDWIDTH_MBPS = 100.0
ISL_BANDWIDTH_MBPS = 1000.0
LOSS_PCT = 0.0
LIGHT_SPEED_MPS = 299_792_458.0

Position = np.ndarray


def require_columns(reader: csv.DictReader, required: set[str], source: Path) -> None:
    missing = sorted(required - set(reader.fieldnames or []))
    if missing:
        raise ValueError(f"{source} is missing columns: {', '.join(missing)}")


def load_ground_stations(path: Path) -> dict[int, dict[int, Position]]:
    positions: dict[int, dict[int, Position]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        require_columns(reader, {"time_sec", "gs_id", "x_ecef_m", "y_ecef_m", "z_ecef_m"}, path)
        for row in reader:
            time_sec = int(row["time_sec"])
            gs_id = int(row["gs_id"])
            by_id = positions.setdefault(time_sec, {})
            if gs_id in by_id:
                raise ValueError(f"Duplicate gs_id {gs_id} at time_sec={time_sec} in {path}")
            by_id[gs_id] = np.array([float(row["x_ecef_m"]), float(row["y_ecef_m"]), float(row["z_ecef_m"])])
    if not positions:
        raise ValueError(f"No ground-station positions found in {path}")
    return positions


def iter_satellites_by_time(path: Path) -> Iterator[tuple[int, dict[int, Position]]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        require_columns(reader, {"time_sec", "node_id", "x_ecef_m", "y_ecef_m", "z_ecef_m"}, path)
        current_time: int | None = None
        satellites: dict[int, Position] = {}
        for row in reader:
            row_time = int(row["time_sec"])
            node_id = int(row["node_id"])
            if current_time is None:
                current_time = row_time
            elif row_time != current_time:
                if row_time < current_time:
                    raise ValueError(f"Rows in {path} must be sorted by time_sec")
                yield current_time, satellites
                current_time = row_time
                satellites = {}
            if node_id in satellites:
                raise ValueError(f"Duplicate node_id {node_id} at time_sec={row_time} in {path}")
            satellites[node_id] = np.array([float(row["x_ecef_m"]), float(row["y_ecef_m"]), float(row["z_ecef_m"])])
        if current_time is None:
            raise ValueError(f"No satellite positions found in {path}")
        yield current_time, satellites


def degree_four_edges(node_ids: list[int], total_planes: int) -> list[tuple[int, int]]:
    if node_ids != list(range(len(node_ids))):
        raise ValueError("node_id values must be contiguous and start at zero")
    if total_planes < 3 or len(node_ids) % total_planes != 0:
        raise ValueError("Satellite count must be divisible by at least three planes")
    per_plane = len(node_ids) // total_planes
    edges: set[tuple[int, int]] = set()
    for plane in range(total_planes):
        for slot in range(per_plane):
            node = plane * per_plane + slot
            same_plane = plane * per_plane + (slot + 1) % per_plane
            next_plane = ((plane + 1) % total_planes) * per_plane + slot
            edges.add(tuple(sorted((node, same_plane))))
            edges.add(tuple(sorted((node, next_plane))))
    return sorted(edges)


def elevation_deg(ground: Position, satellite: Position) -> float:
    line = satellite - ground
    cosine = np.dot(ground, line) / (np.linalg.norm(ground) * np.linalg.norm(line))
    return math.degrees(math.asin(float(np.clip(cosine, -1.0, 1.0))))


def expected_times() -> list[int]:
    duration = int((SIMULATION_STOP - SIMULATION_START).total_seconds())
    return list(range(0, duration + 1, SAMPLE_TIME_SEC))


def validate_inputs() -> None:
    if SIMULATION_STOP < SIMULATION_START:
        raise ValueError("SIMULATION_STOP must not be earlier than SIMULATION_START")
    if SAMPLE_TIME_SEC <= 0:
        raise ValueError("SAMPLE_TIME_SEC must be greater than zero")
    for input_file in (SAT_FILE, GS_FILE):
        if not input_file.is_file():
            raise FileNotFoundError(f"Input file not found: {input_file}")


def main() -> None:
    validate_inputs()
    ground_by_time = load_ground_stations(GS_FILE)
    required_times = expected_times()

    if sorted(ground_by_time) != required_times:
        raise ValueError(
            f"{GS_FILE} does not cover the configured MATLAB simulation range "
            f"({SIMULATION_START.isoformat()} to {SIMULATION_STOP.isoformat()}, "
            f"step={SAMPLE_TIME_SEC}s)"
        )

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    gsl_count = 0
    isl_count = 0
    seen_times: list[int] = []
    topology_edges: list[tuple[int, int]] | None = None

    with (
        GSL_OUTPUT.open("w", newline="", encoding="utf-8") as gsl_handle,
        ISL_OUTPUT.open("w", newline="", encoding="utf-8") as isl_handle,
    ):
        gsl_writer = csv.writer(gsl_handle)
        isl_writer = csv.writer(isl_handle)
        gsl_writer.writerow(
            [
                "time_sec",
                "src",
                "dst",
                "link_type",
                "distance_m",
                "delay_ms",
                "elevation_deg",
                "bandwidth_mbps",
                "loss_pct",
            ]
        )
        isl_writer.writerow(
            [
                "time_sec",
                "src",
                "dst",
                "link_type",
                "distance_m",
                "delay_ms",
                "bandwidth_mbps",
                "loss_pct",
            ]
        )

        snapshots = iter_satellites_by_time(SAT_FILE)
        for snapshot_index, (time_sec, satellites) in enumerate(snapshots, start=1):
            seen_times.append(time_sec)
            ground_stations = ground_by_time.get(time_sec)
            if ground_stations is None:
                raise ValueError(f"No ground-station snapshot at time_sec={time_sec}")

            node_ids = sorted(satellites)
            if topology_edges is None:
                topology_edges = degree_four_edges(node_ids, TOTAL_PLANES)

            for gs_id, ground in sorted(ground_stations.items()):
                for sat_id, satellite in sorted(satellites.items()):
                    visible = is_line_of_sight_for_gs(ground, satellite, deg=MIN_ELEVATION_DEG)[0]
                    if not visible:
                        continue
                    link_elevation_deg = elevation_deg(ground, satellite)
                    distance_m = distance(ground, satellite)
                    gsl_writer.writerow(
                        [
                            time_sec,
                            f"gs{gs_id}",
                            f"sat{sat_id}",
                            "GSL",
                            f"{distance_m:.3f}",
                            f"{distance_m / LIGHT_SPEED_MPS * 1000.0:.6f}",
                            f"{link_elevation_deg:.6f}",
                            f"{GSL_BANDWIDTH_MBPS:.3f}",
                            f"{LOSS_PCT:.3f}",
                        ]
                    )
                    gsl_count += 1

            for first_id, second_id in topology_edges:
                first = satellites[first_id]
                second = satellites[second_id]
                if not is_line_of_sight(first, second)[0]:
                    continue
                distance_m = distance(first, second)
                isl_writer.writerow(
                    [
                        time_sec,
                        f"sat{first_id}",
                        f"sat{second_id}",
                        "ISL",
                        f"{distance_m:.3f}",
                        f"{distance_m / LIGHT_SPEED_MPS * 1000.0:.6f}",
                        f"{ISL_BANDWIDTH_MBPS:.3f}",
                        f"{LOSS_PCT:.3f}",
                    ]
                )
                isl_count += 1

            if snapshot_index % 100 == 0 or snapshot_index == len(required_times):
                print(f"Computed {snapshot_index}/{len(required_times)} snapshots", end="\r")

    if seen_times != required_times:
        raise ValueError(
            f"{SAT_FILE} does not cover the configured MATLAB simulation range "
            f"({SIMULATION_START.isoformat()} to {SIMULATION_STOP.isoformat()}, "
            f"step={SAMPLE_TIME_SEC}s)"
        )

    print()
    print(f"Wrote {gsl_count} GSL links to {GSL_OUTPUT}")
    print(f"Wrote {isl_count} ISL links to {ISL_OUTPUT}")


if __name__ == "__main__":
    main()
