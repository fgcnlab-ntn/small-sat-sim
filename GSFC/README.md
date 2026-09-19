# GSFC 實驗架構

地面 NFVO 管理 VNF，地面 SDN controller 管理服務鏈與解析表，VSG 表示
由衛星組成的邏輯節點。保留簡化控制平面示範，並提供使用真實輸入座標的
離散事件封包實驗。座標來自預先產生的 CSV，量測結果是模型模擬值。

## 執行 20 分鐘實驗

將 repository（包含兩份 `data/*.csv`）複製到另一台機器後，在根目錄使用
Python 3.10 或相容版本建立環境並安裝實驗所需套件：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r GSFC/requirements.txt
.venv/bin/python -m GSFC.experiment --output output/gsfc_minute --plot-sfc-id 0
```

此指令會在執行機器跑完整實驗；本次實作驗證不執行完整或短版軌道實驗。
使用新的輸出目錄可保留先前逐秒結果。獨立設定檔為
`GSFC/experiment_config.json`，可用 `--config` 載入其他設定。
設定檔的輸入及輸出相對路徑以 repository 根目錄為準。

`statistics_interval_seconds` 預設 60，`plot_sfc_id` 預設 0；CLI 的
`--plot-sfc-id` 可改選 SFC 0–7。CSV 座標仍須從 0 秒起每秒完整、無重複。

只重新繪製某一條 SFC，不讀取軌道資料、不執行模擬：

```bash
.venv/bin/python -m GSFC.plot --csv output/gsfc_minute/sfc_delay.csv --plot-sfc-id 3 --output output/gsfc_minute/replot
```

獨立繪圖指令的路徑相對於工作目錄，未指定 `--output` 時存至 CSV 所在目錄。
只接受新的時間窗 CSV 格式；舊的 `time_sec` 逐秒 CSV 會明確拒絕，不能直接
把逐秒平均值或 P95 當作分鐘統計。需要在執行機器使用新版程式產生結果。

人工資料統計／繪圖測試可執行：

```bash
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q test/test_gsfc_results.py
```

其他 sim 單元測試需既有模組依賴；若執行既有測試集合但不希望跑軌道實驗，
使用 `-k 'not short_reproducible_experiment'` 排除原有短版整合測試。

## 實驗參數

| 項目 | 設定 |
|---|---|
| 輸入 | `data/sat_node.csv`、`data/gs_node.csv` |
| 範圍 | 0–1200 秒；40 顆衛星、8 個地面站 |
| VSG | 最近地面站分組；同距離取較小地面站 ID；8 個 VSG 共用一個 domain，無固定半徑／成員數上限 |
| 所需 VNF | 每個 VSG 都要求 1、2、3；active 與 pending 實例使用不同衛星 |
| SFC | 每個 VSG 一條 1→2→3，本地優先、跨 VSG 備援 |
| 遷移 | 初始可行實例預建；後續部署／替換耗時 30 秒，提前 31 秒觸發 |
| ISL | 沿用 sim 可視性幾何，地球半徑 6378 km、額外淨空 80 km |
| ISL 選擇 | 每秒按距離、節點 ID 排序，兩端均有名額才連線；每顆最多四條 |
| 路由 | 最短距離；地面站不承載資料路徑 |
| 流量 | 每條 SFC 每秒 100 包、每包 1500 bytes，各 SFC 固定錯開相位 |
| 鏈路 | 每個方向獨立的 100 Mbps FIFO，無額外背景流量、隨機丟包或佇列容量限制 |
| VNF | 每個實例一個 FIFO，每包處理 1 ms |

VSG 成員及 SFC 的三個 VNF 都可跨不同軌道面，沒有同軌道面限制；本次不新增
軌道面辨識或跨軌道統計。

少於三個可用 host 的 VSG 仍保留三種 VNF 的需求，但無法全部本地部署。
SDN 嘗試同 domain 的同類實例；沒有完整可達鏈時標示 blocked。備援採
本地優先的確定性搜尋，不保證全域最低延遲或負载平衡。

## 生命週期與事件順序

由完整 CSV 預算每顆衛星下一次換 VSG 的時間，視為已知預測。觀測結束仍
未離開的 host 使用 infinity 表示右設限，不在第 7200 秒製造假離開。
短時間試跑也使用完整資料進行離開預測。

NFVO 選擇停留時間最長且未占用／預留的 host，同分取較小衛星 ID。
新 host 必須在完成部署後仍留在該 VSG。旧 host 在 pending 期間繼續服務，
新實例完成後切換並移除舊實例；無候選則撤下公告、交由 SDN 備援並重試。
pending host 失效時取消。30 秒只代表部署完成等待，不生成額外迁移流量，
也不直接加進每包 E2E delay。

每個整數秒先更新位置、VSG 成員、ISL、NFVO、SDN，再處理同時間的封包
事件。初始可行實例於時間 0 建立。這個順序也適用於實驗結束的第 1200 秒。

封包從第一個 VNF 入隊開始計時。每一個 stage 完成後使用當時 flow rule
的 next-hop VNF egress，查詢所在衛星的解析表，並取得到目標 host 的路徑。
抵達下一個 VNF 前，沿選定路徑逐跳傳送，使用傳輸開始時的距離。

- 鏈路移除會使等待傳輸的封包失敗；已開始的傳輸可完成到下一跳。
- 目標實例移除會使正在處理、排隊或前往該實例的封包失敗。
- 解析或路徑失敗、準備進入下一個 stage 時 flow blocked，皆記錄失敗。
- 不重傳、不將已失敗封包重新排隊，也不將等待備援計入成功封包延遲。
- `[0, 1200)` 產生封包，1200 秒尚未完成者標為 censored，不外推座標。

## 延遲與輸出

**E2E delay = 第三個 VNF 處理完成時間 − 第一個 VNF 入隊時間**。
包括三次處理、VNF 與鏈路排隊、各跳傳播及封包序列化時間，不包含地面
進出或控制訊息延遲。每個成功封包都檢查四項延遲加總等於 E2E delay。

延遲每分鐘記錄一次，依封包產生時間分組：`[0,60)`、`[60,120)` 等。
封包跨分鐘完成仍歸入產生分鐘。每個時間窗直接使用成功封包樣本計算平均值
與 P95，不抽取分鐘邊界封包，也不平均逐秒摘要。拓撲及 NFVO 仍每秒更新，
封包事件精度不變。20 分鐘每條 SFC 有 20 筆，八條共 160 筆。

`statistics_interval_seconds` 可改變統計窗長；總時間不能整除時，最後一窗
截到觀測終點。新 CSV 時間欄位為 `window_start_sec`、`window_end_sec`、
`time_min`，其中 `time_min = window_end_sec / 60`，不再使用 `time_sec`。
初始點位於第 1 分鐘，最後一點第 20 分鐘，不虛構第 0 分鐘資料。

單一 SFC 圖使用藍色虛線、加大加粗的空心圓（每分鐘資料點均標記）、GSFC 圖例、淺色網格及四邊刻度。
橫軸 Timeline (min) 為 0–20，縱軸 End-to-end traffic delay (ms) 依實際
數值自動縮放。不平滑曲線；不套用參考圖的數值或階梯形狀。所有延遲圖只顯示 mean，
不繪製 P95；CSV 與全程摘要仍保留 P95 供分析。獨立繪圖若讀取較長資料，
只顯示前 20 分鐘的完整時間窗。
交付率為成功數除以產生數，因此包含截止封包的影響。沒有成功封包時，
延遲為 NaN、圖上留空，不能當作 0 ms。

輸出至 `output/gsfc/`（由既有 .gitignore 排除）：

| 檔案 | 內容 |
|---|---|
| `config.json` | 完整實驗設定、模型定義、輸入 SHA-256 |
| `summary.json` | 全程封包分類、平均及 P95、延遲分項、備援與遷移計數 |
| `sfc_delay.csv` | 每分鐘、每 SFC 的延遲、分項、交付率、失敗原因及截止數 |
| `overall_delay.csv` | 每分鐘合併所有封包的平均、P95、分項及交付率 |
| `lifecycle_events.csv` | 部署、遷移開始／完成、取消、移除與不可用事件 |
| `topology.csv` | 每秒 ISL、可用 SFC、VSG 成員及實例數 |
| `selected_sfc_<id>_delay.png / .svg` | 選定 SFC 的每分鐘平均 E2E delay |
| `sfc_delay.png / .svg` | 八條 SFC 各自的每分鐘平均延遲 |
| `overall_delay.png / .svg` | 全體成功封包平均（Mean），以及交付率 |
| `migration_events.png / .svg` | 遷移事件與每分鐘平均排隊延遲 |

`backup_success` 計算曾使用任何非偏好 VSG 的成功封包數。`failed` 的
`reason_*` 欄位記錄實際發生的失敗原因；所有 row 都滿足
`generated = success + failed + censored`。

## 控制平面 API

簡化示範仍可用 `.venv/bin/python -m GSFC.example` 執行。

- `NFVO(migration_threshold=0, migration_duration=0, distinct_hosts=False)`
  保留原來的即時部署與共置預設；軌道實驗明確設為 31、30、True。
- `initialize(now=0)` 建立初始可行實例；`update(now=seconds)` 推進生命週期。
  時間必須單調不減。一般延遲部署由 update 啟動與完成。
- `deploy_vnf()` 是手動預建的即時部署介面；`migrate_vnf()` 遵守配置的遷移耗時。
- `countdown_table[(vsg_id, vnf_type)]` 包含 host、leave_time、remaining、status；
  status 為 active、unavailable、deploying 或 migrating，pending 時另有
  pending_host、ready_at。`pending_deployments` 保存目標與完成時間。
- `deployment_count` 計算所有成功建立實例，`migration_count` 計算完成的替換；
  未完成或取消的部署不計入成功次數。
- `SDNController(link_manager=...)` 可使用既有 LinkManager；實驗使用具有相同
  `route(source, destination)` 介面的 `OrbitLinks`，以快照更新實體距離與路徑。
- `install_flow(flow_id, [(vsg_id, vnf_type), ...])` 的 VSG 是偏好位置，VNF
  類型與順序不變。恢復後重新偏好原 VSG。
- flow_rules 中 forwarding 的 egress_port 是下一個 `(VSG, VNF)`，末站為 None。
  每顆衛星保有獨立 `vnf_resolution_table`；新成員立即取得目前快照。

本模型不模擬 VNF 狀態內容、控制訊息傳播、CPU 容量競爭、多 domain 協調
或依負載調整路由。遷移造成的封包損失與備援行為均保留在輸出統計中。
