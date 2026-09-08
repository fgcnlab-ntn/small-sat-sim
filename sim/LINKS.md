# 節點連線模型

`Platform` 代表衛星或地面站，直接管理與其他節點的連線，不再建立 Terminal。
每對節點最多一條無向 `Link`；兩端的 `platform.links[peer]` 指向同一個 Link。

```python
# a、b 為同一個 Manager 下的 Platform。
a.connect(b, bandwidth_bps=100_000_000, propagation_delay_ms=5)
assert a.is_connected(b)
link = a.links[b]
a.disconnect(b)
```

- `connect()` 成功或連線已存在時回傳 `True`。自我連線、不同 Manager、
  任一節點已達連線上限或無可見性時回傳 `False`。
- `disconnect(peer)` 移除雙向連線；連線不存在時回傳 `False`。
- `link_limit` 為節點的總鄰居數上限，`None` 表示不限。
  衛星預設為 4，地面站預設不限；`get_link_remain()` 在不限時回傳 `None`。
- 不再區分光學／無線連接埠。原先按 LinkMode 設定的限制須改為單一整數，
  不再有各模式獨立保留的連線配額。
- `LinkManager.init_cycle()` 依節點可見性移除失效連線並更新距離與傳播延遲；
  建立新連線由呼叫端決定。
- `Link` 保留用途分類、頻寬、傳播延遲、排隊延遲與丟包率。
  未指定傳播延遲時，以節點距離除以光速計算。
- `LinkManager.satellites_graph` 是包含衛星與地面站的節點圖，供路由及
  `NetworkModel.from_link_manager()` 使用。
- `dump()` 的 `links` 現在存放節點 ID 對，不再包含端點索引與候選連線。

舊呼叫 `terminal.connect(other_terminal)` 改為 `platform.connect(other_platform)`；
`Terminal`、`TerminalStatus`、`LinkMode` 與 `terminal_graph` 已移除。
