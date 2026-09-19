# GSFC 實驗架構

此版本模擬一個 domain 的控制平面：地面 NFVO 管理 VNF，地面 SDN
controller 管理服務鏈與解析表，VSG 是由衛星組成的邏輯節點。
部署立即完成，不限制衛星運算容量，因此同一衛星可承載多種 VNF。

```bash
python -m GSFC.example
python -m pytest -q
```

## 建立與更新

1. 建立 `VSG(id, required_vnfs=[...])`，用 `add_satellite()` 加入成員，
   用 `set_leave_time(satellite, seconds)` 提供離開時間。
2. 建立 `SDNController(link_manager=manager.link_manager)` 與
   `NFVO(migration_threshold=20)`，將 VSG 與 controller 註冊到 NFVO。
   `SDNController(scenario)` 也接受只有一個 Manager 的 Scenario；多個
   Manager 時必須明確指定 LinkManager。
3. 初次呼叫 `nfvo.update(now=0)` 會部署所需 VNF。
4. 使用 `sdn.install_flow(flow_id, [(vsg_id, vnf_type), ...])` 安裝服務鏈。
5. 每次更新成員、離開預測及實體拓撲後呼叫 `nfvo.update(now=seconds)`。
   時間是從實驗開始算起的秒數，必須單調不減；現有 Scenario 可使用
   `(scenario.timer.get_time() - scenario.timer.start).total_seconds()`。

VSG 成員與離開時間由實驗驅動程式維護，本版本沒有自動軌道分群或離開預測。
NFVO 不會自動推進 Scenario。成員移除後，下一次 update 會補部署或通知失敗。

## 部署與倒數

`nfvo.countdown_table[(vsg_id, vnf_type)]` 包含 `host`、`leave_time`、
`remaining` 與 `status`（`active` / `unavailable`）；remaining 是最近一次
update 時的倒數。VNF 需求獨立保存在 `vsg.required_vnfs`，移除 instance
或衛星不會取消需求。

剩餘時間小於等於 migration_threshold 時，NFVO 在同 VSG 選擇離開時間
最晚的衛星。候選衛星必須具有已知離開時間，且剩餘時間嚴格大於門檻。
新實例建立後才切換 host、更新 timetable 並通知 SDN。deployment_count
計算所有成功建立的實例（含替換），migration_count 計算 host 間的替換。
手動 `deploy_vnf()` 需先提供未來的離開時間。

找不到候選時，即使舊 instance 尚未離開，也先撤下其 SDN 公告以提前改道；
countdown table 可同時保存尚未離開的舊 host 與 unavailable 狀態。
每次 update 重試，host 過期後移除 instance。建議使用正數提前門檻；
預設 0 只會在到期時替換。

## 服務鏈與衛星解析

服務鏈中的 VSG 是偏好位置，VNF 類型與順序必須保留。SDN 優先嘗試指定
VSG，再按穩定順序搜尋同 domain 的替代實例，確認整條鏈各段都可達。
此版本選擇第一條可行鏈，不保證全域最低成本。恢復時會重新優先使用原 VSG。
無可行鏈時保留 flow_requests，flow_rules 的 status 設為 blocked 並清除
轉送計畫；後續位置通知或 NFVO update 會重試。也可在拓撲變化後直接呼叫
`sdn.refresh_flows()`。

`flow_rules[id]['forwarding']` 每個 stage 包含 `chain_stage`、`vnf` 與
`egress_port`；egress_port 是下一個 `(vsg_id, vnf_type)`，末站是 None。
`hosts` 與 `segments` 是解析後的實體路徑快照。同 VSG 內換 host 不改變
邏輯 egress，但更新實體路徑。

SDN 將 domain 中可用 VNF 的完整解析表發布至每個已註冊 VSG 的所有衛星，
各衛星透過 `satellite.vnf_resolution_table[(vsg_id, vnf_type)]` 查到 host。
新成員立即取得最新快照；各衛星字典互不共用。next-hop 實體路由使用
LinkManager 的既有 route 方法。本版本產生控制平面轉送計畫，尚未模擬
封包執行、傳播延遲、狀態轉移或多 domain controller 協調。

每個 NFVO/controller 註冊集合代表一個 domain；跨 VSG 備援限於 controller
已知的實例。每個 VSG 應由單一 controller 管理，衛星同時屬於一個 VSG。
