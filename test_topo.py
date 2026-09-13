import csv
import datetime
import gzip
import json
from itertools import combinations
from pathlib import Path

import networkx as nx
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation
from sim.platforms import GroundStation

start = datetime.datetime(2026, 12, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2026, 12, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
data_dir = Path(__file__).resolve().parent / "data"

"""
======
從之前算好的 csv 檔載入衛星和地面站的位置
======

satellites: list[satellite]
ground_stations: list[PrecomputedGroundStation]
topology: nx.Graph()
"""
# sat_node.csv 包含 40 顆衛星，每 60 秒一筆時間快照。
const.load_from_csv(
    str(data_dir / "sat_node.csv"),
    satnum=40,
    start=start,
    step=step,
    link_limit=12,
)
ground_stations = manager.load_gs_from_csv(
    str(data_dir / "gs_node.csv"),
    platnum=8,
    start=start,
    step=step,
    link_limit=40,
)


satellites = const.get_satellites()
link_manager = manager.link_manager
topology = link_manager.satellites_graph

"""
======
1. 在 topology (nx.Graph()) 加入衛星和地面站的節點
2. 利用 platform.py 中的 is_visible 判斷 los
3. 將可連線的邊也加入 topology
======
"""

# 即使沒有可見鄰居，也保留節點，讓孤立節點能被檢查到。
for platform in [*satellites, *ground_stations]:
    topology.add_node(
        platform,
        name=platform.get_name(),
        kind="satellite" if platform in satellites else "ground_station",
    )


def update_topology():
    """保留有效鏈路、移除失效鏈路，再依距離補建可見連線。"""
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

    link_manager.update_routing_table()


def export_topology(output_dir=None):
    """將 [start, stop) 的統計、鏈路與事件匯出至同一個 topology.csv.gz。

    record_type 為 summary、links 或 events 每次執行覆寫同名檔案。"""
    output_dir = Path(output_dir) if output_dir is not None else Path(__file__).resolve().parent / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    for u, v in list(link_manager.links):
        link_manager.remove_link(u, v)
    scenario.timer.reset()
    # 不適用該 record_type 的欄位留白。
    fields = [
        "timestamp",
        "record_type",
        "event",
        "source",
        "target",
        "kind",
        "distance_m",
        "propagation_delay_ms",
        "nodes",
        "links",
        "isl_links",
        "feeder_links",
        "added_links",
        "removed_links",
        "connected",
        "components",
        "isolated_nodes",
    ]
    with gzip.open(output_dir / "topology.csv.gz", "wt", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()

        for now in scenario.timer:
            previous = set(link_manager.links)
            update_topology()
            current = set(link_manager.links)
            added, removed = current - previous, previous - current
            timestamp = now.isoformat()
            # 第一個時間點的所有鏈路均記為 added。
            for event, pairs in (("added", added), ("removed", removed)):
                for u, v in sorted(pairs, key=lambda pair: (pair[0].id, pair[1].id)):
                    writer.writerow(
                        {
                            "record_type": "events",
                            "timestamp": timestamp,
                            "event": event,
                            "source": u.get_name(),
                            "target": v.get_name(),
                            "kind": link_kind((u, v)),
                        }
                    )
            feeder_count = 0
            for u, v in sorted(current, key=lambda pair: (pair[0].id, pair[1].id)):
                kind = link_kind((u, v))
                feeder_count += kind == "feeder"
                edge = topology[u][v]
                writer.writerow(
                    {
                        "record_type": "links",
                        "timestamp": timestamp,
                        "source": u.get_name(),
                        "target": v.get_name(),
                        "kind": kind,
                        "distance_m": edge["distance_m"],
                        "propagation_delay_ms": edge["propagation_delay_ms"],
                    }
                )
            writer.writerow(
                {
                    "record_type": "summary",
                    "timestamp": timestamp,
                    "nodes": topology.number_of_nodes(),
                    "links": len(current),
                    "isl_links": len(current) - feeder_count,
                    "feeder_links": feeder_count,
                    "added_links": len(added),
                    "removed_links": len(removed),
                    "connected": nx.is_connected(topology),
                    "components": nx.number_connected_components(topology),
                    "isolated_nodes": json.dumps(sorted(node.get_name() for node in nx.isolates(topology))),
                }
            )


def link_kind(peers):
    return "feeder" if any(isinstance(peer, GroundStation) for peer in peers) else "ISL"


def build_mininet_topology():
    """建立目前模擬時間的鏈路，並回傳可交給 Mininet 的拓樸快照。"""
    update_topology()
    return link_manager.networkx_to_mininet(topology)


if __name__ == "__main__":
    # 保留 NetworkX 圖供動態模擬與統計使用，另外建立起始時間的 Mininet 快照。
    # 可傳入 Mininet(topo=mininet_topology)；節點名稱由 node_names[platform] 查詢。
    mininet_topology = build_mininet_topology()
    export_topology()
