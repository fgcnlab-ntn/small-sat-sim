import datetime
from itertools import combinations
from pathlib import Path

import networkx as nx
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation
from sim.link import LinkType

start = datetime.datetime(2026, 12, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2026, 12, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
data_dir = Path(__file__).resolve().parent / "data"
# sat_node.csv 包含 40 顆衛星，每 60 秒一筆時間快照。
const.load_from_csv(
    str(data_dir / "sat_node.csv"), satnum=40, start=start, step=step,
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

# 即使沒有可見鄰居，也保留節點，讓孤立節點能被檢查到。
for platform in [*satellites, *ground_stations]:
    topology.add_node(
        platform, name=platform.get_name(),
        kind="satellite" if platform in satellites else "ground_station",
    )

# CSV 沒有軌道平面資訊，因此以距離排序，而不假設軌道內／軌道間關係。
visible_pairs = [
    (left.get_distance(right), left.id, right.id, left, right)
    for left, right in combinations(satellites, 2)
    if left.is_visible(right)
]
for _, _, _, left, right in sorted(visible_pairs):
    left.connect(right, link_type=LinkType.DEFAULT_LINK)

for station in ground_stations:
    for satellite in station.sort_by_distance(satellites):
        if station.is_visible(satellite):
            station.connect(satellite, link_type=LinkType.FEEDER_LINK)

link_manager.update_routing_table()

if __name__ == "__main__":
    feeder_count = sum(link.link_type == LinkType.FEEDER_LINK for link in link_manager.links.values())
    print(f"Topology snapshot: {scenario.timer.get_time().isoformat()}")
    print(f"Nodes: {topology.number_of_nodes()} (satellites={len(satellites)}, ground stations={len(ground_stations)})")
    print(f"Links: {topology.number_of_edges()} (ISL={len(link_manager.links) - feeder_count}, feeder={feeder_count})")
    print(f"Connected: {nx.is_connected(topology)}; components: {nx.number_connected_components(topology)}")
    print(f"Isolated nodes: {[node.get_name() for node in nx.isolates(topology)]}")
