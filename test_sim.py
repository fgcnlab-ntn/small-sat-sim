import datetime
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation

start = datetime.datetime(2024, 1, 1, 0, 0, 0, tzinfo=datetime.timezone.utc)
stop = datetime.datetime(2024, 1, 1, 0, 10, 0, tzinfo=datetime.timezone.utc)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
# sat_node.csv 包含 40 顆衛星，每 60 秒一筆時間快照。
const.load_from_csv("data/sat_node.csv", satnum=40, start=start, step=step)

# 先跑幾步測試資料是否正常
for t in scenario.timer:
    scenario.init_cycle()
    # 你可在這裡加 routing/evaluation 邏輯
