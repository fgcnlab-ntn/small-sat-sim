import datetime
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation
from sim.link import LinkType, LinkMode

start = datetime.datetime(2026, 12, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2026, 12, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
# sat_node.csv 包含 40 顆衛星，每 60 秒一筆時間快照。
const.load_from_csv("data/sat_node.csv", satnum=40, start=start, step=step)
ground_stations = manager.load_gs_from_csv(
    "data/gs_node.csv",
    platnum=8,
    start=start,
    step=step,
)

gs0 = ground_stations[0]

# 先跑幾步測試資料是否正常
for t in scenario.timer:
    scenario.init_cycle()

    # 每個時間步只維持目前可見的 gs0-satellite feeder links。
    gs_terminals = gs0.terminals[LinkMode.OPTICAL_MODE]
    for satellite in manager.get_satellites():
        already_connected = any(
            terminal.peer is not None and terminal.peer.carrier is satellite for terminal in gs_terminals
        )
        if already_connected:
            continue

        gs_terminal = next((terminal for terminal in gs_terminals if terminal.is_idle()), None)
        sat_terminal = next(
            (terminal for terminal in satellite.terminals[LinkMode.OPTICAL_MODE] if terminal.is_idle()),
            None,
        )
        if gs_terminal is not None and sat_terminal is not None:
            gs_terminal.connect(sat_terminal, link_type=LinkType.FEEDER_LINK)
