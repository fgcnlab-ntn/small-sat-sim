# NetworkX 轉 Mininet

```python
from mininet.net import Mininet
from mininet.node import OVSBridge

topo = manager.link_manager.to_mininet_topo()
# 也可以：topo = manager.link_manager.to_mininet_topo(your_networkx_graph)
net = Mininet(topo=topo, switch=OVSBridge, controller=None)
try:
    net.start()
    satellite = net.get(topo.node_names[satellites[0]])
finally:
    net.stop()
```

轉換邏輯位於 `LinkManager.networkx_to_mininet()` 靜態方法。
不需要 Manager 實例時，可使用 `from sim.link import LinkManager`，
再呼叫 `LinkManager.networkx_to_mininet(graph)`。

- 支援無向 `Graph`、`MultiGraph`、孤立節點及平行鏈路；拒絕有向圖與自我連線。
- 節點可以是 `Platform`、字串或其他可雜湊物件。名稱依迭代順序產生為
  `s1`、`h2` 等，透過 `topo.node_names[原節點]` 查詢。
- 預設節點為 switch；可傳 `default_node_type="host"`，或設定節點屬性
  `mininet_type="host"`／`"switch"`。`kind` 不會自動決定 Mininet 角色。
- 節點的 `mininet={"ip": "10.0.0.1/24"}` 等選項直接傳入 Mininet。
- 鏈路預設使用 `TCLink`，自動將 `bandwidth_bps` 轉為 Mbps、
  `propagation_delay_ms` 轉為帶 `ms` 單位的延遲、`loss_rate`（0–1）轉為百分比。
  也接受 `bandwidth_mbps`、`delay_ms`、`loss_pct`，同時存在時以前者優先。
- 邊的 `mininet={"bw": 50, "delay": "2ms", "max_queue_size": 1000}`
  可覆寫轉換值並提供額外 Mininet 選項。未提供的參數使用 Mininet 預設。
  `queue_delay_ms`、`weight` 和座標不會轉換。
- 轉換不修改原圖，不會刷新模擬鏈路或啟動網路；需要更新距離時先呼叫
  `link_manager.init_cycle()`。後續修改圖不會同步至已產生的 Topo。
- 轉換需要 Python 環境可匯入 Mininet，但不需要 root；一般模擬使用不依賴 Mininet。
  啟動網路另需 Linux、Mininet/OVS 系統工具與 root 權限。
- 此功能不配置路由或控制器，也不自動新增測試主機。多跳 host 需要配置轉送與路由；
  有迴圈的 switch 網路需要配置 STP 或適當控制器。
