"""Generate snapshot CSV before running test_topo.py."""

import argparse
import csv
import datetime
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from sim.topology import FIELDS, Topology
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation

ROOT = Path(__file__).resolve().parent
start = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2026, 12, 2, tzinfo=datetime.timezone.utc)
step = 60
TLE_PATH = ROOT / "output" / "satellites.tle"
SNAPSHOT_PATH = ROOT / "output" / "snapshots.csv"


def create_precompute_scene(tle_file=TLE_PATH, *, start=start, stop=stop, step=step):
    if step <= 0 or stop <= start:
        raise ValueError("Require positive step and stop after start")
    scenario = Scenario(start=start, stop=stop, step=step)
    manager = Manager(scenario, name="DefaultManager")
    scenario.add_manager(manager)
    const = Constellation(manager).load_from_tle_file(str(tle_file), link_limit=12)
    satellites = const.get_satellites()
    ground_stations = manager.load_gs_from_csv(
        str(ROOT / "data" / "gs_node.csv"),
        platnum=8,
        start=start,
        step=step,
        link_limit=40,
    )
    topology = manager.link_manager.satellites_graph
    for kind, nodes in (("satellite", satellites), ("ground_station", ground_stations)):
        for node in nodes:
            topology.add_node(node, name=node.get_name(), kind=kind)
    return SimpleNamespace(
        scenario=scenario,
        manager=manager,
        satellites=satellites,
        ground_stations=ground_stations,
        link_manager=manager.link_manager,
        topology=topology,
    )


def calculate_topology(scene):
    """保留有效鏈路、移除失效鏈路，再依距離補建可見連線。"""
    satellites, ground_stations = scene.satellites, scene.ground_stations
    link_manager = scene.link_manager
    link_manager.init_cycle()
    # CSV 沒有軌道平面資訊，因此以距離排序，而不假設軌道內／軌道間關係。
    visible_pairs = [
        (left.get_distance(right), left.id, right.id, left, right)
        for left, right in combinations(satellites, 2)
        if not left.is_connected(right) and left.is_visible(right)
    ]
    for _, _, _, left, right in sorted(visible_pairs):
        left.connect(right)

    for station in ground_stations:
        for satellite in station.sort_by_distance(satellites):
            if not station.is_connected(satellite) and station.is_visible(satellite):
                station.connect(satellite)


def precompute_topology(output_file=None, tle_file=TLE_PATH, *, scene=None):
    """依時間順序預算所有快照並匯出 CSV；完成後清空鏈路並重設時間。"""
    scene = scene if scene is not None else create_precompute_scene(tle_file)
    scenario, link_manager, topology = scene.scenario, scene.link_manager, scene.topology
    path = Path(output_file) if output_file is not None else SNAPSHOT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    for u, v in list(link_manager.links):
        link_manager.remove_link(u, v)
    scenario.timer.reset()
    try:
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            Topology.write_metadata(writer, scene)
            for now in scenario.timer:
                calculate_topology(scene)
                Topology.write_snapshot(writer, now, topology)
    finally:
        for u, v in list(link_manager.links):
            link_manager.remove_link(u, v)
        scenario.timer.reset()
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="預先計算拓樸快照")
    parser.add_argument("--snapshots", type=Path, default=SNAPSHOT_PATH)
    parser.add_argument("--tle", type=Path, default=TLE_PATH)
    args = parser.parse_args()
    print(precompute_topology(args.snapshots, args.tle))
