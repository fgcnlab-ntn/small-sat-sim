# 有向鏈路與 uplink/downlink

拓樸使用 `nx.DiGraph`，每個方向有獨立的頻寬、延遲、丟包率與傳送排程狀態。
`connect()` 一次建立雙向鏈路；重複呼叫保留既有鏈路的參數。雙向共用一個鄰居名額，
`link_limit` 計算 outgoing 與 incoming 鄰居的聯集。

```python
gs.connect(satellite)  # uplink 10 Mbps，downlink 120 Mbps
uplink = manager.link_manager.get_link(gs, satellite)
downlink = manager.link_manager.get_link(satellite, gs)

# 修改既有連線設定時，先斷線再重建。
gs.disconnect(satellite)
gs.connect(satellite, bandwidth_mbps=10, queue_delay_ms=1,
           reverse_kwargs={"bandwidth_mbps": 120, "queue_delay_ms": 2})
uplink = manager.link_manager.get_link(gs, satellite)
downlink = manager.link_manager.get_link(satellite, gs)
print(uplink.bandwidth_mbps, downlink.bandwidth_mbps)
```

一般參數套用兩方向，`reverse_kwargs` 覆寫反向。未指定頻寬時，地面→衛星為 10 Mbps、
衛星→地面為 120 Mbps、地面間為 100 Mbps、衛星間為 10 Gbps（10,000 Mbps）。
`bandwidth_mbps` 使用 Mbps；`bandwidth_bps` 提供可讀寫的 bps 換算。
未指定 `propagation_delay_ms` 時以距離除以光速計算。

`Platform.links` 是 outgoing，`incoming_links` 是 incoming；`is_connected(peer)` 查詢 outgoing。
`disconnect(peer)` 移除雙向。需要單向控制時，使用
`manager.link_manager.add_link(source, target, **kwargs)` 與 `remove_link(source, target)`。
路由依有向邊尋路，保留原有選路指標。

CSV snapshot 每列的 `source → target` 表示單一方向，雙向必須各寫一列；
回放不會自動補反向。舊無向 CSV 也會依記錄方向解讀，請重新產生資料以保留雙向連線。

# ns.py 動態封包延遲實驗

封包模擬位於 `sim/packets.py`，使用 ns.py 的 `Packet`、`Port`（FIFO 與容量控制）
及 `PacketSink`。每條有向鏈路使用獨立輸出佇列，傳播以獨立 SimPy 事件執行，
不占用傳輸頻寬；輸出包含每包結果與逐跳延遲。

ns.py 0.5.0 要求 Python >=3.14，排除 3.14.1，且需要較新版 NumPy、NetworkX、Matplotlib。
請使用獨立環境與 `requirements-packets.txt` 安裝，不要與舊版 `requirements.txt` 的固定版本混裝：

```bash
python3.14 -m venv .venv-packets
.venv-packets/bin/python -m pip install -r requirements-packets.txt
.venv-packets/bin/python example_packets.py --output output/packet_demo
```

範例不需要軌道資料，會產生並回放三個 topology snapshots：先經 sat_a，1 秒時換手到
sat_b，2 秒時完全斷線。正向流量為 12 Mbps、反向為 6 Mbps，對應 10 Mbps uplink
與 120 Mbps downlink，因此可觀察排隊、換手丟包及無路由丟包。
輸出為 `topology.csv` 與 `packets.csv`；範例同時列印結果計數、平均與 P95 單向延遲。

## 接到現有軌道模擬

在建立 scenario、manager、衛星與地面站之後，使用以下模式取代原本的 timer 迴圈：

```python
# 註冊 manager 時會自動建立 PacketNetwork；自訂選項也在此指定。
scenario.add_manager(manager, packet_options={"queue_limit_packets": 1000, "seed": 42})
net = scenario.packet_networks[manager.name]
net.constant_rate(ground_stations[0], ground_stations[1],
                  start_s=0, stop_s=60, interval_s=0.01,
                  size_bytes=1500, flow_id="gs0_to_gs1")

results = scenario.run()
net.write_csv("output/packets.csv")  # 請先建立 output 目錄。
```

`packet_options` 支援 `queue_limit_packets`、`seed`、`hop_limit`，需在第一次加入 manager 時設定；
重複加入同一 manager 會保留原網路與選項。所有網路共用 `scenario.env`，結果以 manager 名稱索引，
也保留在各網路的 `results`。封包來源與目的必須屬於同一 manager。

`Scenario.run()` 只能從初始狀態執行一次，從 start 跑到 stop（不含 stop），執行開始後不能新增 manager。
每個拓樸時間點先更新位置、移除不可見鏈路並建立可見的雙向 feeder links，
再呼叫選用的無參數 `update_links()`，最後同步所有封包引擎。
可用 `scenario.run(update_links=rebuild_isl_links)` 補充 ISL 策略；請確保提供完整可達路徑。
同一時間的拓樸更新先於封包事件；兩次更新間以連續秒數處理封包，拓樸屬性維持固定。
原本的 `PacketNetwork.run_scenario()` 已移除，改用 `Scenario.run()`。

## CSV 拓樸回放

```python
from sim.topology import Topology

with Topology("output/topology.csv") as topology:
    scenario = topology.scenario
    net = scenario.packet_networks[topology.manager.name]
    source = topology.nodes["gs_a"]
    target = topology.nodes["gs_b"]
    net.constant_rate(source, target, start_s=0, stop_s=3,
                      interval_s=0.01, size_bytes=1500)
    scenario.run(topologies={topology.manager.name: topology})
    net.write_csv("output/packets.csv")
```

回放不查詢座標，以 snapshot 中的鏈路屬性計算延遲。每個 scenario 時間點必須有對應 snapshot。
`topologies` 以 manager 名稱指定讀取器，其節點必須屬於該 manager，時間範圍及步長須符合 Scenario。
未指定重播的 manager 仍執行即時幾何更新，可在同一 Scenario 混合兩種模式。
讀取器須尚未套用過快照，且由呼叫端負責關閉（例如使用 `with`）。

## 封包模型與結果

- Store-and-forward：完整接收後，依目前路由選擇下一跳；路由指標沿用原設定。
- 每方向 FIFO，`queue_limit_packets` 預設 1000（含正在傳送者，不含傳播中封包）；`None` 表示不限。
- 持續存在的鏈路保留佇列；頻寬、傳播延遲與丟包率在每包開始傳送時取樣，已開始的 hop 不追溯修改。
- 移除或重建 Link 時，該方向等待、傳送與傳播中的封包均立即以 `link_down` 丟棄；不等待重連、不自動重傳。
- 無路由立即以 `no_route` 丟棄；其他原因包括 `queue_full`、`loss`、`hop_limit`（預設最多 64 跳）。
- `loss_rate` 為每跳獨立丟包機率，使用局部亂數與固定 seed；於預計抵達時判定。
- 動態排隊延遲由 FIFO 計算。既有 `queue_delay_ms` 額外視為每跳固定延遲，通常設為 0。
- `packets.csv` 記錄送達／丟棄／pending、時間、送達封包的 `delay_ms`，以及 JSON 格式逐跳紀錄。
  時間原點為 scenario start，單位秒；逐跳包含排隊毫秒、傳輸／傳播／固定延遲秒數。
- stop 時仍未結束者保留 `pending`，不列入送達延遲統計；比較實驗時也應一併報告丟包與 pending 比例。

若手動使用 `net.env.run()`，每次修改 LinkManager 後需呼叫 `net.sync_topology()`。
`net.send(source, target, size_bytes)` 可立即送一包並取得會持續更新的結果物件。
本模型不含 TCP、ACK、重傳與協定標頭；`size_bytes` 是本次實驗要計入傳輸的完整大小。

測試：安裝 pytest 後執行 `python -m pytest -q`。

手動迭代 `scenario.timer` 並呼叫 `init_cycle()` 仍然可用，但只更新節點與連線，不推進封包環境。

`example_sim.py` 載入軌道資料後呼叫 `scenario.run()`，更新位置與可見的雙向 feeder links；
此範例未排程封包流量。`example_packets.py` 則展示 CSV 回放、流量排程與結果輸出。
執行軌道範例前請備妥 `scenario_config.json` 指定的衛星與地面站 CSV。

# TODO
- add performance evaluation in `example_sim.py`
- add processing time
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
