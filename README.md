# Experiment
- Compare rtt between LLM on satellite and LLM at ground station (Taipei)
- user at sea area, so the base station is LEO satellite

# TODO
- [x] add `experiment.py`
- [x] add estimated processing time
- [x] record the current user access satellite
- routing policy need to improved
- using starlink topology
- considering difference between mobile device and ground station
- considering scenario of space datacenter

## 參數
- Packet bandwdth
- Rule for packet queuning (FIFO)
- Delay
  - Transmission
  - Propagation
  - Processing
- Routing
  - Dijkestra
- Gemma3 workload
  - tflops 18.4131960054605

在 `config.json` 的 `link.min_elevation_deg` 設定地面與衛星連線的最低仰角。
目前由 15° 放寬至 5°，讓較接近地平線的衛星也能提供連線，減少 `no access`。
此設定同時套用於 `Platform.is_visible()` 與實驗拓撲；執行入口會傳入設定。
可設定範圍為 0–90°，未設定時維持 15°，0° 代表地平線。
低仰角的大氣衰減與地形遮蔽未納入模型，仍可能有覆蓋空窗。

## 新增實驗類別

繼承 `sim.experiment.Experiment` 並實作 `submit()`、`sync_topology()`、
`finish()`。基底類別提供 `manager`、`experiment_name`、獨立的 SimPy
`env`、結果紀錄 `rows`，以及 `run_until(until_s)`（推進至絕對模擬秒數）。
`submit()` 的參數與結果欄位可由實驗自行定義。例如：

```python
from sim.experiment import Experiment


class DelayExperiment(Experiment):
    def submit(self, request_id, duration_s):
        row = {"request_id": request_id, "status": "pending"}
        self.rows.append(row)
        self.env.process(self._process(row, duration_s))

    def _process(self, row, duration_s):
        yield self.env.timeout(duration_s)
        row.update(status="success", finished_at_s=self.env.now)

    def sync_topology(self):
        pass  # 此實驗不使用網路。

    def finish(self):
        for row in self.rows:
            if row["status"] == "pending":
                row["status"] = "incomplete"


# manager 為現有的 Manager。
run = DelayExperiment(manager, "delay_example")
run.sync_topology()
run.submit(request_id=0, duration_s=0.5)
run.run_until(1)
run.finish()
print(run.rows)
```

自訂 `__init__()` 時需呼叫 `super().__init__(manager, experiment_name)`。
使用網路的實驗應以 `self.env` 建立自己的 `PacketNetwork`，避免不同實驗共用佇列。
每次更新共享拓撲後，先呼叫 `sync_topology()`，再提交工作與 `run_until()`；
基底類別不會自動更新 Manager 的場景時間或拓撲。
時間邊界上的一般事件會留待下一次推進處理；`finish()` 不應繼續推進時間。
`LLMRun`、實驗拓撲、封包傳輸與 CSV 匯出位於 `sim/experiment.py`；
負責讀取設定、建立場景與執行實驗的 `run_experiment()` 位於 `main.py`。
