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
- Link bandwidth
- Whole-transfer queueing (FIFO)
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

## SimPy 傳輸模型與資料大小

網路層使用純 SimPy，整筆請求與回應各自作為一個傳輸單位，不切分封包。
在 `config.json` 的 `experiment` 設定大小，單位皆為 bytes：

```json
{
  "request_bytes": 1048576,
  "response_bytes": 1024,
  "queue_limit_transfers": 1000,
  "link_down_policy": "resend",
  "retry_interval_s": 1.0
}
```

上述值也是省略欄位時的預設值。請求與回應大小必須為正整數，不接受布林值，
且沒有 1500 bytes 上限。修改大小會改變每一跳的傳輸時間：
`size_bytes * 8 / bandwidth_bps` 秒。

每條有向鏈路有獨立 FIFO；整筆資料傳完並經過傳播與固定延遲後，才依當下
路由進入下一跳。傳播與固定延遲不占用鏈路傳輸容量。
`queue_limit_transfers` 計入等待及傳輸中的筆數，不計傳播中的筆數；
可設為非負整數，`0` 拒絕所有需經鏈路的傳輸，`null` 表示無上限。
同一個節點內的傳輸不經鏈路，可立即完成。

拓撲同步偵測到鏈路移除或替換時，該鏈路上等待、傳輸及傳播中的工作停止，
依 `link_down_policy` 恢復；初次發送或中途遇到無路徑也使用相同策略：

| 策略 | 中斷後的處理 |
| --- | --- |
| `resend`（預設） | 丟棄這次傳輸進度，至少等待 `retry_interval_s` 秒，再從該段原發送端重傳整份資料。若仍無路徑，等待拓撲更新，直到有可用路由。 |
| `wait` | 保留在最後完整收到資料的節點，等有可用路由後重傳中斷的那一跳。可改走新鏈路，不必等原鏈路恢復；若已有替代路由，可立即重新排隊。 |

`retry_interval_s` 必須為有限正數，僅在 `resend` 模式生效。
完整資料模型無法保留半跳的傳輸進度；等待模式也必須重傳整份資料到下一跳。
恢復後重新加入鏈路 FIFO 尾端。等待路由的資料不占用鏈路佇列容量；佇列滿載
或超出跳數上限仍會失敗，不自動重試這兩種錯誤。不模擬隨機丟失。

恢復期間維持同一個 `request_id`，不建立新的邏輯請求。上傳中斷重送上傳；
回應中斷只重送回應，不重新上傳或重做推論。已開始或排隊中的推論繼續執行。
新請求仍依 `interval_s` 獨立提交，不會取消尚未完成的舊請求。
兩種策略都以拓撲更新喚醒等待工作，不設定額外重試次數或等待期限；
一直無法恢復的請求在模擬結束時記為 `incomplete / simulation_end`。

推論仍使用獨立 FIFO，耗時為 workload TFLOP / capacity TFLOP/s。
完整資料逐跳轉送不具封包管線式傳輸效果，因此 RTT 可能與舊模型不同。

舊設定請移除 `packet_bytes`、`seed` 與 `link.loss_rate`，並將
`queue_limit_packets` 改名為 `queue_limit_transfers`；佇列上限現在以整筆傳輸計數。
程式介面為 `sim.transfers.TransferNetwork`，`send(source, target, size_bytes,
flow_id=...)` 回傳可等待的 SimPy event，值為 `TransferResult`，包含狀態、
失敗原因、實際抵達路徑、各跳紀錄與延遲分項。
Scenario 使用 `transfer_networks` 與 `add_manager(..., transfer_options=...)`。

請求 CSV 保留原有欄位，新增 `request_retries`、`response_retries`、
`recovery_wait_ms` 與 `interrupted_network_ms`。重試次數表示該階段進入恢復的次數，
包含首次無路徑而等待；尚未完成的階段為空值。
`recovery_wait_ms` 包含重送間隔與等候路由的時間；`interrupted_network_ms`
為被丟棄工作的耗時（含已消耗的排隊時間）。成功請求的 RTT 等於原有六個延遲
分項加上這兩項，不會遺漏失敗嘗試的耗時。
request/response paths 依序記錄丟棄嘗試抵達的路徑與最後保留的路徑；等待模式
保留已完成的前綴路徑。比較報表欄位維持不變。
`experiment.json` 記錄套用預設值後的設定與網路模型。
拓撲快照不再需要 `loss_rate` 欄位，舊快照的額外欄位會被忽略。

執行實驗：`uv run python main.py --config config.json`。
執行測試：`uv run python -m unittest discover -s tests -v`。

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
使用網路的實驗應以 `self.env` 建立自己的 `TransferNetwork`，避免不同實驗共用佇列。
每次更新共享拓撲後，先呼叫 `sync_topology()`，再提交工作與 `run_until()`；
基底類別不會自動更新 Manager 的場景時間或拓撲。
時間邊界上的一般事件會留待下一次推進處理；`finish()` 不應繼續推進時間。
`LLMRun`、實驗拓撲與 CSV 匯出位於 `sim/experiment.py`，傳輸引擎位於 `sim/transfers.py`；
負責讀取設定、建立場景與執行實驗的 `run_experiment()` 位於 `main.py`。
