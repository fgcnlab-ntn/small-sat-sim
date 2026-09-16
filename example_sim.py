import datetime
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation

start = datetime.datetime(2026, 12, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2026, 12, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
# 依 config.ini 的星座設定，以模擬開始時間產生 TLE 並載入衛星。
const.load_from_tle("config.ini")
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
    for satellite in manager.get_satellites():
        gs0.connect(satellite)
