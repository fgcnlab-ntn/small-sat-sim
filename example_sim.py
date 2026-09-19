import datetime
import json
from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation

with open("scenario_config.json", encoding="utf-8") as config_file:
    config = json.load(config_file)

simulation_config = config["simulation"]
satellite_config = config["satellite"]
ground_station_config = config["ground_station"]

start = datetime.datetime.fromisoformat(simulation_config["start_utc"]).replace(tzinfo=datetime.timezone.utc)
stop = datetime.datetime.fromisoformat(simulation_config["stop_utc"]).replace(tzinfo=datetime.timezone.utc)
step = simulation_config["step"]

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

const = Constellation(manager)
# 依 scenario_config.json 的衛星設定載入預先計算的資料。
const.load_from_csv(
    satellite_config["output_file"],
    satnum=satellite_config["total_satellites"],
    start=start,
    step=satellite_config["sample_seconds"],
)
ground_stations = manager.load_gs_from_csv(
    ground_station_config["output_file"],
    platnum=8,
    start=start,
    step=ground_station_config["sample_seconds"],
)

gs0 = ground_stations[0]

# 先跑幾步測試資料是否正常
for t in scenario.timer:
    scenario.init_cycle()

    # 每個時間步只維持目前可見的 gs0-satellite feeder links。
    for satellite in manager.get_satellites():
        gs0.connect(satellite)
