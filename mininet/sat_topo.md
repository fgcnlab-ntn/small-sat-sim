# `sat_topo.py` 函式說明

本文說明 `sat_topo.py` 中除了 `main()` 之外的資料結構與函式。

## `LinkRecord`

`LinkRecord` 不是函式，而是使用 `@dataclass` 定義的資料結構，用來保存一條衛星間鏈路（ISL，Inter-Satellite Link）的資訊。

欄位如下：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `src` | `str` | 來源衛星名稱 |
| `dst` | `str` | 目的衛星名稱 |
| `distance_m` | `float` | 衛星間距離，單位為公尺 |
| `delay_ms` | `float` | 鏈路延遲，單位為毫秒 |
| `bandwidth_mbps` | `float` | 鏈路頻寬，單位為 Mbps |
| `loss_pct` | `float` | 封包遺失率，單位為百分比 |

`frozen=True` 表示建立物件後不能修改欄位內容。

## `parse_args()`

解析執行程式時從命令列傳入的參數，並回傳 `argparse.Namespace`。

支援的參數包括：

- `--time`：要載入的時間點，預設為 `0`。
- `--satellites`：十個衛星名稱，預設為 `sat0` 到 `sat9`。
- `--sat-file`：衛星位置 CSV 檔案，預設為 `data/sat_node.csv`。
- `--link-file`：衛星鏈路 CSV 檔案，預設為 `data/isl_links.csv`。
- `--dry-run`：只顯示拓撲，不啟動 Mininet。
- `--no-cli`：測試連線後直接結束，不進入 Mininet CLI。

最後透過 `parser.parse_args()` 取得使用者輸入。

## `load_positions(path, time_sec, selected)`

從衛星節點 CSV 檔案中讀取指定時間和指定衛星的位置。

### 參數

- `path`：CSV 檔案路徑。
- `time_sec`：要讀取的時間點。
- `selected`：要保留的衛星名稱集合，例如 `{"sat0", "sat1", ..., "sat9"}`。

### 主要流程

1. 開啟 CSV 檔案。
2. 確認必要欄位存在：`time_sec`、`node_id`、`x_ecef_m`、`y_ecef_m`、`z_ecef_m`。
3. 將 `node_id` 轉成衛星名稱，例如 `node_id=0` 會變成 `sat0`。
4. 只保留時間和衛星名稱都符合的資料。
5. 將 ECEF 座標轉成浮點數。
6. 將結果存成字典，例如：

   ```python
   {
       "sat0": (x, y, z),
       "sat1": (x, y, z),
   }
   ```

7. 如果指定的衛星在該時間點找不到資料，就丟出 `ValueError`。

### 回傳值

```python
dict[str, tuple[float, float, float]]
```

每顆衛星對應到一組 ECEF 座標，單位為公尺。

## `load_links(path, time_sec, selected)`

從 ISL 鏈路 CSV 檔案中讀取指定時間、指定衛星之間的鏈路。

### 參數

- `path`：鏈路 CSV 檔案路徑。
- `time_sec`：要讀取的時間點。
- `selected`：要保留的衛星名稱集合。

### 主要流程

1. 開啟鏈路 CSV 檔案。
2. 確認必要欄位存在：`time_sec`、`src`、`dst`、`distance_m`、`delay_ms`、`bandwidth_mbps`、`loss_pct`。
3. 只選取時間符合的資料。
4. 確認鏈路的來源和目的衛星都在 `selected` 中。
5. 將每筆資料建立成 `LinkRecord`。
6. 如果沒有找到任何符合的鏈路，就丟出 `ValueError`。

### 回傳值

```python
list[LinkRecord]
```

也就是多條衛星間鏈路的清單。

## `shortest_next_hop(source, destination, links)`

使用 Dijkstra 演算法，找出從來源衛星到目的衛星時應該先經過哪一個鄰居，也就是第一跳（next hop）。

例如鏈路路徑為：

```text
sat0 -> sat1 -> sat2
```

呼叫：

```python
shortest_next_hop("sat0", "sat2", links)
```

會回傳：

```python
"sat1"
```

### 路徑選擇方式

函式使用 `delay_ms` 作為每條鏈路的成本，因此選擇的是總延遲最低的路徑，而不是距離最短或頻寬最高的路徑。

### 主要流程

1. 將鏈路建立成圖形結構。
2. 將每條鏈路視為雙向鏈路。
3. 使用 `heapq` 優先處理目前累積延遲最低的節點。
4. 使用 `visited` 避免重複處理節點。
5. 使用 `first_hop` 記錄從來源出發的第一個鄰居。
6. 到達目的地後回傳第一跳節點。
7. 如果無法抵達目的地，就丟出 `ValueError`。

## `print_summary(time_sec, satellites, positions, links)`

將目前建立的靜態拓撲資訊印出到終端機。

### 顯示內容

1. 拓撲使用的時間點。
2. 每顆衛星的 ECEF 座標。
3. 目前啟用的 ISL。
4. 每條鏈路的：
   - 距離，並轉換成公里顯示。
   - 延遲，單位為毫秒。
   - 頻寬，單位為 Mbps。
   - 封包遺失率。

這個函式只負責顯示資料，不會修改拓撲，也不會啟動 Mininet。

## `run_mininet(args, links)`

根據命令列參數和鏈路資料建立並啟動 Mininet 網路。

### 主要流程

1. 匯入 Mininet 相關類別，例如 `Mininet`、`Host`、`TCLink` 和 `CLI`。
2. 建立沒有 Controller 的 Mininet 網路。
3. 將每顆衛星建立成一個 Mininet Host。
4. 為每條衛星鏈路建立 `TCLink`。
5. 設定每條鏈路的：
   - IP 位址。
   - 頻寬。
   - 延遲。
   - 封包遺失率。
   - 最大 queue size。
6. 記錄每個方向的 gateway IP 和網路介面名稱。
7. 啟動網路後，對每個節點開啟 IPv4 forwarding。
8. 為每顆衛星設定 loopback IP，例如：

   ```text
   sat0 -> 10.255.0.1
   sat1 -> 10.255.0.2
   sat2 -> 10.255.0.3
   ...
   sat9 -> 10.255.0.10
   ```

9. 對每一對衛星計算最短路徑，並加入靜態路由。
10. 印出各節點的 routing table。
11. 測試第一顆衛星到最後一顆衛星的 ping。
12. 如果沒有使用 `--no-cli`，就進入 Mininet CLI。
13. 無論中途是否發生錯誤，最後都會執行 `net.stop()`，確保 Mininet 網路被清理乾淨。

如果系統沒有安裝 Mininet，函式會提示安裝 Mininet，或使用 `--dry-run` 只查看拓撲。

## 啟動拓撲並進入 Mininet CLI

在專案目錄執行：

```bash
sudo python3 sat_topo.py
```

程式建立拓撲、設定路由並完成一次自動 ping 後，會出現：

```text
mininet>
```

後續的拓撲查看與 ping 指令都輸入在這個 Mininet CLI 中。輸入 `exit` 可結束模擬並清理虛擬網路：

```text
mininet> exit
```

如果只想確認 CSV 會產生哪些節點和 ISL，不需要 root 權限，也不會建立虛擬網路：

```bash
python3 sat_topo.py --dry-run
```

## 查看拓撲

### 查看所有節點

```text
mininet> nodes
```

預設會顯示：

```text
available nodes are: sat0 sat1 sat2 sat3 sat4 sat5 sat6 sat7 sat8 sat9
```

### 查看節點與介面的連線關係

```text
mininet> net
```

這會列出每顆衛星的介面及其連接對象。例如 `sat0` 在環狀拓撲中會分別連到 `sat1` 和 `sat9`。

### 查看所有鏈路

```text
mininet> links
```

這會列出 Mininet 中建立的每一條 ISL，以及鏈路兩端目前是否為啟用狀態。

若要查看更完整的節點、介面和 IP 資訊，可以使用：

```text
mininet> dump
```

### 查看特定衛星的介面與 IP

```text
mininet> sat0 ip -br addr
mininet> sat1 ip -br addr
```

查看 `sat0` 的路由表：

```text
mininet> sat0 ip route
```

查看封包前往 `sat5` loopback IP 時會選擇的路徑與下一跳：

```text
mininet> sat0 ip route get 10.255.0.6
```

## Ping 各衛星節點

使用預設衛星順序時，每顆衛星都有以下 loopback IP。這個 IP 代表衛星本身，不會依附在某一條 ISL 上：

| 衛星 | Loopback IP |
|---|---|
| `sat0` | `10.255.0.1` |
| `sat1` | `10.255.0.2` |
| `sat2` | `10.255.0.3` |
| `sat3` | `10.255.0.4` |
| `sat4` | `10.255.0.5` |
| `sat5` | `10.255.0.6` |
| `sat6` | `10.255.0.7` |
| `sat7` | `10.255.0.8` |
| `sat8` | `10.255.0.9` |
| `sat9` | `10.255.0.10` |

如果用 `--satellites` 傳入其他十顆衛星，loopback IP 會按照命令列中的先後順序由 `10.255.0.1` 開始配置，而不是根據衛星名稱中的編號配置。

Mininet CLI 指令的格式為：

```text
<來源衛星> ping -I <來源衛星 loopback IP> -c <次數> <目的衛星 loopback IP>
```

例如從 `sat0` ping 相鄰的 `sat1`：

```text
mininet> sat0 ping -I 10.255.0.1 -c 3 10.255.0.2
```

從 `sat0` ping 環狀拓撲另一側的 `sat5`：

```text
mininet> sat0 ping -I 10.255.0.1 -c 3 10.255.0.6
```

從 `sat9` 反向 ping `sat3`：

```text
mininet> sat9 ping -I 10.255.0.10 -c 3 10.255.0.4
```

若要由 `sat0` 依序測試其他九顆衛星，可執行：

```text
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.2
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.3
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.4
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.5
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.6
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.7
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.8
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.9
mininet> sat0 ping -I 10.255.0.1 -c 1 10.255.0.10
```

目前腳本的靜態路由是針對 loopback IP 建立，因此必須用 `ping -I` 指定來源 loopback IP，讓回程封包也能使用已建立的 `/32` 路由。Mininet 的 `pingall` 預設可能選用節點的 ISL 介面 IP，而不是 loopback IP；在目前的路由設計下，它不適合作為完整連通性的判定依據。

## 查看封包經過的路徑

若系統已安裝 `traceroute`，可以查看 `sat0` 到 `sat5` 的逐跳路徑：

```text
mininet> sat0 traceroute -n -s 10.255.0.1 10.255.0.6
```

在目前的環狀拓撲中，程式以總延遲作為最短路徑成本。當順時針和逆時針延遲相同時，實際選擇方向由 Dijkstra 搜尋時的節點順序決定。

如果沒有 `traceroute` 指令，可在主機安裝：

```bash
sudo apt install traceroute
```
