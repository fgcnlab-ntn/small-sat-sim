# `sat_dynamic_topo.py` 動態拓撲說明

`sat_dynamic_topo.py` 使用 Mininet host、`TCLink`、loopback IP 與最短延遲路由，依序播放 `isl_links.csv` 和 `gsl_links.csv` 的時間快照。程式同時模擬衛星間鏈路（ISL）的變化，以及地面站與衛星間鏈路（GSL）的建立、斷線與換手。

靜態版本 `sat_topo.py` 適合檢查單一時間點；動態版本適合觀察鏈路切換、地面站換手、網路分裂、路由失效和連通性恢復。

## 節點

預設拓撲包含 48 個 Mininet host：

| 類型 | 節點 | 數量 | Loopback IP |
|---|---|---:|---|
| 衛星 | `sat0`～`sat39` | 40 | `10.255.0.1`～`10.255.0.40` |
| 地面站 | `gs0`～`gs7` | 8 | `10.255.0.41`～`10.255.0.48` |

衛星分布在四個軌道平面：

| 軌道平面 | 衛星 |
|---|---|
| Plane 0 | `sat0`～`sat9` |
| Plane 1 | `sat10`～`sat19` |
| Plane 2 | `sat20`～`sat29` |
| Plane 3 | `sat30`～`sat39` |

地面站編號與名稱來自 `gs_data/gs.csv`：

| 節點 | 地點 |
|---|---|
| `gs0` | Taipei |
| `gs1` | Seattle |
| `gs2` | Berlin |
| `gs3` | Lima |
| `gs4` | London |
| `gs5` | Tokyo |
| `gs6` | Sydney |
| `gs7` | Seoul |

程式中的 `DEFAULT_SATELLITES`、`DEFAULT_GROUND_STATIONS` 和 `DEFAULT_NODES` 分別保存衛星、地面站和完整節點清單。

## 輸入資料

- `data/isl_links.csv`：衛星間鏈路。
- `data/gsl_links.csv`：地面站到衛星的可見鏈路。

兩個檔案都必須包含 `time_sec`、`src`、`dst`、`distance_m`、`delay_ms`、`bandwidth_mbps` 和 `loss_pct`。程式把相同 `time_sec` 的 ISL 與 GSL 合併成一個 `Snapshot`。

預設播放範圍為 `t=0` 到 `t=2220` 秒。資料每 60 秒有一個軌道快照，程式預設每隔 0.25 秒套用下一個快照。

## 預設拓撲狀態

下表包含 ISL、GSL 和暫時沒有可見衛星的地面站。連通分量數字代表完整節點數。

| 軌道時間 | ISL | GSL | 全部有效鏈路 | 連通分量大小 |
|---:|---:|---:|---:|---|
| `t=0` | 56 | 7 | 63 | `[46, 1, 1]` |
| `t=120` | 48 | 9 | 57 | `[46, 1, 1]` |
| `t=720` | 48 | 9 | 57 | `[46, 1, 1]` |
| `t=1620` | 56 | 5 | 61 | `[45, 1, 1, 1]` |
| `t=2220` | 56 | 4 | 60 | `[44, 1, 1, 1, 1]` |

例如 `components=[46, 1, 1]` 表示 46 個節點位於主要網路，另有兩個沒有有效 GSL 的地面站各自形成單節點分量。沒有 GSL 的地面站仍存在於 Mininet，但當下無法到達衛星網路。

## 主要函式

### `Snapshot`

- `time_sec`：軌道時間。
- `links`：該時間有效的 ISL 和 GSL，以排序後的端點 pair 作為 key。

### `parse_args()`

- `--start-time`：開始時間，預設 `0`。
- `--end-time`：結束時間，預設 `2220`。
- `--interval`：快照間的實際等待秒數，預設 `0.25`；設為 `0` 可立即播放。
- `--no-cli`：播放完成後停止 Mininet。
- `--dry-run`：只顯示鏈路事件，不啟動 Mininet。

ISL 與 GSL 路徑目前由 `LINK_FILE` 和 `GSL_FILE` 常數指定，沒有命令列檔案路徑參數。

### `pair(src, dst)`

將兩端名稱排序，使同一條雙向鏈路不因端點順序不同而重複。例如 `pair("gs0", "sat21")` 和 `pair("sat21", "gs0")` 會得到相同 tuple。

### `load_snapshots(path, start_time, end_time, gsl_path=GSL_FILE)`

讀取指定範圍內的 ISL 與 GSL，只保留 `DEFAULT_NODES` 內的端點，再依 `time_sec` 建立 `Snapshot` 清單。

### `components(active_pairs)`

計算 48 個節點目前的 connected components。未連接的地面站也會以大小為 1 的分量呈現。

### `transition_text(snapshot, previous)`

比較目前與上一個快照。新鏈路標記為 `UP`，消失的鏈路標記為 `DOWN`，並顯示有效鏈路總數和 connected components。拓撲未改變時回傳 `None`。

### `route_links(source, destination, links)`

限制最短路徑可使用的鏈路。衛星之間只能透過 ISL 轉送；地面站只能作為來源或目的端，不能成為兩顆衛星間的捷徑。地面站間的路徑形式為：

```text
來源地面站 -> GSL -> 衛星網路 -> GSL -> 目的地面站
```

### `run_mininet(args, snapshots)`

1. 建立 40 個衛星 host 和 8 個地面站 host。
2. 預先建立播放期間所有可能出現的 ISL 與 GSL。
3. 為每條鏈路配置獨立的 `/30` 子網。
4. 配置 48 個 loopback IP 並開啟 IPv4 forwarding。
5. 每個快照切換鏈路 up/down，並更新 delay、bandwidth 和 loss。
6. 清除舊路由，依目前鏈路重算所有節點間的最短延遲路由。
7. 無路徑的有向組合計入 `unreachable ordered pairs`。
8. 拓撲改變時測試 `gs0 -> gs7`。
9. 播放完成後進入 CLI；指定 `--no-cli` 時直接停止。

所有潛在鏈路在啟動時建立，播放時只切換狀態及更新參數，因此介面名稱與 IP 保持固定。點對點子網從 `10.0.0.0/30` 起連續配置；loopback 使用 `10.255.0.0/24`。

## 執行方式

查看鏈路事件：

```bash
python3 sat_dynamic_topo.py --dry-run
```

只查看 `t=0`：

```bash
python3 sat_dynamic_topo.py --dry-run --end-time 0
```

啟動 Mininet：

```bash
sudo python3 sat_dynamic_topo.py
```

放慢到每個快照一秒：

```bash
sudo python3 sat_dynamic_topo.py --interval 1
```

不等待並在播放後退出：

```bash
sudo python3 sat_dynamic_topo.py --interval 0 --no-cli
```

播放指定範圍：

```bash
sudo python3 sat_dynamic_topo.py --start-time 600 --end-time 1800
```

## 解讀輸出

首次快照會列出所有有效鏈路：

```text
t=0s: 63 active links, components=[46, 1, 1]
  UP   gs0 <-> sat21
  UP   gs1 <-> sat23
  ...
  UP   sat8 <-> sat9
```

GSL 換手時可能同時出現斷線與新連線：

```text
  DOWN gs0 <-> sat21
  UP   gs0 <-> sat30
```

探測輸出：

```text
Probe gs0 -> gs7: reachable; unreachable ordered pairs=186
```

`reachable` 只表示當下 `gs0` 能到達 `gs7`。`unreachable ordered pairs` 統計 48 個節點中所有沒有路徑的有向組合，因此其他地面站離線時仍可能大於零。

## Mininet CLI

未指定 `--no-cli` 時，程式保留最後一個快照並進入 CLI：

```text
mininet> nodes
mininet> net
mininet> links
mininet> dump
```

測試 `gs0` 到 `gs7`（`gs7` 的 loopback 是 `10.255.0.48`）：

```text
mininet> gs0 ping -c 3 10.255.0.48
```

查看路由：

```text
mininet> gs0 ip route
mininet> gs0 ip route get 10.255.0.48
mininet> sat0 ip route
```

CLI 顯示的是 `--end-time` 指定的最後狀態。若要檢查 `t=720`：

```bash
sudo python3 sat_dynamic_topo.py --end-time 720
```
