# 使用 `sim` 進行 VNF、SFC 與 E2E Latency 實驗

本文件說明如何使用本專案的 `sim` 模組載入衛星與地面站位置，建立動態網路拓撲，將不同 VNF 部署到各節點上，形成 Service Function Chain（SFC），並計算端到端（E2E）延遲。

## 1. 實驗架構

目前 `sim` 已提供：

- 從 CSV 讀取衛星及地面站的位置與速度。
- 根據模擬時間取得節點的動態位置。
- 計算節點距離與 Line of Sight（LOS）。
- Link、Terminal、NetworkX graph 與 routing policy 的基礎抽象。

目前尚未內建：

- VNF 與 SFC 類別。
- VNF processing delay。
- 封包大小、頻寬與 transmission delay 模型。
- Queueing delay 與節點資源使用率模型。
- 自動根據 `isl_links.csv`、`gsl_links.csv` 建立 `sim` 鏈路。

本專案已由 `fast_los.py` 使用 `sim.utils` 預先計算 LOS，因此 SFC 實驗不需要在每次執行時重算 LOS。建議直接讀取 `40_550km/isl_links.csv` 與 `40_550km/gsl_links.csv`，在每個模擬時間點建立 NetworkX graph，再於 graph 上計算 SFC 路徑與延遲。這也能確保不同 VNF placement 使用完全相同的底層拓撲。

整體流程如下：

```text
sat_node.csv / gs_node.csv
            ↓
fast_los.py 使用 sim.utils 計算 LOS
            ↓
isl_links.csv / gsl_links.csv
            ↓
Scenario、Manager、Constellation 載入節點
            ↓
依 time_sec 載入預先計算的 link 並建立 graph
            ↓
將 VNF 部署到衛星或地面站
            ↓
依照 SFC 順序串接網路路徑
            ↓
計算傳播、傳輸、排隊與 VNF 處理延遲
            ↓
輸出每個時間點的 E2E latency
```

## 2. E2E Latency 定義

假設 SFC 為：

```text
gs0 → Firewall → IDS → NAT → gs7
```

VNF placement 為：

```text
Firewall → sat3
IDS      → sat18
NAT      → sat27
```

網路路徑需要依序通過：

```text
gs0 → sat3 → sat18 → sat27 → gs7
```

E2E latency 定義為：

```text
E2E latency
= 所有 link 的 propagation delay
+ 所有 link 的 transmission delay
+ 所有 link/node 的 queueing delay
+ 所有 VNF 的 processing delay
```

### 2.1 Propagation delay

```python
propagation_ms = distance_m / 299_792_458 * 1000
```

### 2.2 Transmission delay

```python
packet_bits = packet_size_bytes * 8
transmission_ms = packet_bits / bandwidth_bps * 1000
```

例如 1500-byte 封包經過 100 Mbps GSL：

```text
1500 × 8 / 100,000,000 × 1000 = 0.12 ms
```

### 2.3 VNF processing delay

第一版可以先使用固定延遲：

```python
VNF_PROCESSING_MS = {
    "firewall": 0.8,
    "ids": 2.5,
    "nat": 0.4,
}
```

### 2.4 Queueing delay

第一版可以先設為 0：

```python
queue_delay_ms = 0.0
```

驗證基本模型後，再加入流量、CPU 使用率及 queueing model。

## 3. 建立 `sim` 環境

模擬日期、時間範圍與取樣間隔應和 `satRender.m`、`gsRender.m` 相同。

```python
import datetime

from sim.simulation import Scenario
from sim.manager import Manager
from sim.constellations import Constellation

start = datetime.datetime(
    2026, 12, 1, 0, 0, 0,
    tzinfo=datetime.timezone.utc,
)
stop = datetime.datetime(
    2026, 12, 2, 0, 0, 0,
    tzinfo=datetime.timezone.utc,
)
step = 60

scenario = Scenario(start=start, stop=stop, step=step)
manager = Manager(scenario, name="DefaultManager")
scenario.add_manager(manager)

constellation = Constellation(manager)
constellation.load_from_csv(
    "40_550km/sat_node.csv",
    satnum=40,
    start=start,
    step=step,
)

ground_stations = manager.load_gs_from_csv(
    "40_550km/gs_node.csv",
    platnum=8,
    start=start,
    step=step,
)

satellites = manager.get_satellites()
```

注意：目前 `Scenario.timer` 不包含 `stop` 時間點。上述設定會執行 `time_sec=0` 到 `time_sec=86340`；CSV 中 `time_sec=86400` 的最後一筆不會進入迴圈。

## 4. 定義 VNF、SFC 與 Placement

初期可以用 dictionary 和 list 表示，不必先建立複雜類別。

```python
sfc = [
    "firewall",
    "ids",
    "nat",
]

vnf_placement = {
    "firewall": satellites[3],
    "ids": satellites[18],
    "nat": satellites[27],
}

vnf_processing_ms = {
    "firewall": 0.8,
    "ids": 2.5,
    "nat": 0.4,
}
```

來源與目的地可以選擇地面站：

```python
source = manager.get_platform("gs_0")
destination = manager.get_platform("gs_7")
```

依照 SFC 順序，完整 checkpoints 為：

```python
checkpoints = [source]
checkpoints.extend(vnf_placement[vnf_name] for vnf_name in sfc)
checkpoints.append(destination)
```

## 5. 載入 `fast_los.py` 產生的 Link Snapshots

`fast_los.py` 已完成以下工作：

- 從 `40_550km/sat_node.csv` 與 `40_550km/gs_node.csv` 讀取位置。
- 使用 `sim.utils.is_line_of_sight()` 過濾 degree-4 ISL 候選鏈路。
- 使用 `sim.utils.is_line_of_sight_for_gs(..., deg=10)` 計算 GSL。
- 計算每條鏈路的距離、傳播延遲、頻寬與 packet loss。
- 輸出 `40_550km/isl_links.csv` 與 `40_550km/gsl_links.csv`。

因此 SFC 實驗只需依照 `time_sec` 載入這兩個輸出檔：

```python
import csv


def load_links_by_time(*paths):
    links_by_time = {}

    for path in paths:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = {
                "time_sec",
                "src",
                "dst",
                "link_type",
                "distance_m",
                "delay_ms",
                "bandwidth_mbps",
                "loss_pct",
            }
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise ValueError(
                    f"{path} 缺少欄位：{', '.join(sorted(missing))}"
                )

            for row in reader:
                time_sec = int(row["time_sec"])
                links_by_time.setdefault(time_sec, []).append(row)

    return links_by_time


links_by_time = load_links_by_time(
    "40_550km/isl_links.csv",
    "40_550km/gsl_links.csv",
)
```

這些 link snapshots 是 SFC 實驗的共同底層拓撲。比較不同 placement 時，不要為每一組 placement 重新產生 LOS，否則各組實驗可能使用不同拓撲而失去公平性。

## 6. 根據 Link Snapshot 建立 NetworkX Graph

CSV 中的節點名稱是 `sat0`、`sat1`、`gs0`、`gs1`；`sim` 內則是 `PrecomputedSatellite` 與 `PrecomputedGroundStation` 物件。因此先建立名稱到物件的 mapping：

```python
import networkx as nx


def build_node_mapping(satellites, ground_stations):
    nodes = {
        f"sat{index}": satellite
        for index, satellite in enumerate(satellites)
    }
    nodes.update(
        {
            f"gs{index}": ground_station
            for index, ground_station in enumerate(ground_stations)
        }
    )
    return nodes


nodes = build_node_mapping(satellites, ground_stations)
```

接著只把指定 `time_sec` 的 active links 放進 graph：

```python
def build_graph(time_sec, links_by_time, nodes):
    graph = nx.Graph()
    graph.add_nodes_from(nodes.values())

    for row in links_by_time.get(time_sec, []):
        if row["src"] not in nodes or row["dst"] not in nodes:
            raise ValueError(
                f"未知節點：{row['src']} → {row['dst']}"
            )

        source = nodes[row["src"]]
        destination = nodes[row["dst"]]

        graph.add_edge(
            source,
            destination,
            link_type=row["link_type"],
            distance_m=float(row["distance_m"]),
            propagation_ms=float(row["delay_ms"]),
            bandwidth_mbps=float(row["bandwidth_mbps"]),
            loss_pct=float(row["loss_pct"]),
            queue_ms=0.0,
        )

    return graph
```

`delay_ms` 是 `fast_los.py` 已經根據 `distance_m / 光速` 算好的單向傳播延遲；不要在 SFC 實驗中再次把它除以光速。

如果某個 `time_sec` 沒有任何 link，`build_graph()` 仍會包含所有節點，但沒有 edge，後續的路徑查詢會得到 `NetworkXNoPath`。

只有在要比較不同 degree、不同最低 elevation、不同大氣層高度或不同 LOS 規則時，才需要修改並重新執行 `fast_los.py`。一般 VNF placement 實驗直接重用同一組 link CSV 即可。

## 7. 計算 Link Latency

```python
def edge_latency_ms(edge_data, packet_size_bytes=1500):
    propagation_ms = edge_data["propagation_ms"]

    packet_bits = packet_size_bytes * 8
    bandwidth_bps = edge_data["bandwidth_mbps"] * 1_000_000
    transmission_ms = packet_bits / bandwidth_bps * 1000

    queue_ms = edge_data.get("queue_ms", 0.0)

    return propagation_ms + transmission_ms + queue_ms
```

## 8. 計算兩個 Checkpoint 間的最短路徑

```python
def path_latency(graph, source, destination, packet_size_bytes=1500):
    def weight(first, second, edge_data):
        return edge_latency_ms(edge_data, packet_size_bytes)

    path = nx.shortest_path(
        graph,
        source=source,
        target=destination,
        weight=weight,
    )

    latency_ms = sum(
        edge_latency_ms(graph[first][second], packet_size_bytes)
        for first, second in zip(path, path[1:])
    )

    return latency_ms, path
```

這裡使用 latency 作為 Dijkstra weight，而不是 `sim.LinkManager` 目前使用的距離 weight。

## 9. 計算完整 SFC 的 E2E Latency

```python
def sfc_latency(
    graph,
    source,
    destination,
    sfc,
    vnf_placement,
    vnf_processing_ms,
    packet_size_bytes=1500,
):
    checkpoints = [source]
    checkpoints.extend(vnf_placement[name] for name in sfc)
    checkpoints.append(destination)

    network_latency_ms = 0.0
    segment_paths = []

    for first, second in zip(checkpoints, checkpoints[1:]):
        latency_ms, path = path_latency(
            graph,
            first,
            second,
            packet_size_bytes,
        )

        network_latency_ms += latency_ms
        segment_paths.append(path)

    processing_latency_ms = sum(
        vnf_processing_ms[name]
        for name in sfc
    )

    return {
        "network_latency_ms": network_latency_ms,
        "processing_latency_ms": processing_latency_ms,
        "e2e_latency_ms": network_latency_ms + processing_latency_ms,
        "segment_paths": segment_paths,
    }
```

使用方式：

```python
result = sfc_latency(
    graph=graph,
    source=source,
    destination=destination,
    sfc=sfc,
    vnf_placement=vnf_placement,
    vnf_processing_ms=vnf_processing_ms,
    packet_size_bytes=1500,
)

print(result["e2e_latency_ms"])
```

## 10. 執行完整的動態實驗

```python
import csv
import networkx as nx


with open("sfc_latency.csv", "w", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(
        [
            "time_sec",
            "network_latency_ms",
            "processing_latency_ms",
            "e2e_latency_ms",
            "reachable",
        ]
    )

    for current_time in scenario.timer:
        time_sec = int((current_time - start).total_seconds())
        graph = build_graph(time_sec, links_by_time, nodes)

        try:
            result = sfc_latency(
                graph=graph,
                source=source,
                destination=destination,
                sfc=sfc,
                vnf_placement=vnf_placement,
                vnf_processing_ms=vnf_processing_ms,
                packet_size_bytes=1500,
            )

            writer.writerow(
                [
                    time_sec,
                    result["network_latency_ms"],
                    result["processing_latency_ms"],
                    result["e2e_latency_ms"],
                    1,
                ]
            )

        except nx.NetworkXNoPath:
            writer.writerow([time_sec, -1, -1, -1, 0])
```

每次從 `scenario.timer` 取得新時間後，程式會用相同的 `time_sec` 選取 `fast_los.py` 預先計算的 active links。因此 `build_graph()` 每次建立的都是該時間點的動態拓撲，不會重算 LOS。

此處仍載入 `PrecomputedSatellite` 與 `PrecomputedGroundStation`，是為了讓 VNF placement、SFC checkpoint 與後續節點資源模型繼續使用 `sim` 的平台物件；graph edge 則以 link CSV 為唯一來源。

## 11. 比較不同 Placement

```python
placements = {
    "distributed_a": {
        "firewall": satellites[3],
        "ids": satellites[18],
        "nat": satellites[27],
    },
    "distributed_b": {
        "firewall": satellites[2],
        "ids": satellites[12],
        "nat": satellites[22],
    },
    "co_located": {
        "firewall": satellites[0],
        "ids": satellites[0],
        "nat": satellites[0],
    },
}
```

在每個時間點對所有 placement 執行 `sfc_latency()`，即可比較：

- 集中部署與分散部署。
- 平均 E2E latency。
- 最大、最小、P95 與 P99 latency。
- SFC 不可達比例。
- Placement 造成的路徑 hop count。
- VNF migration 或 handover 次數。

## 12. 一種 VNF 有多個 Replica

如果同一種 VNF 部署在多個節點，例如 Firewall 位於 `sat3`、`sat12`、`sat25`，可以建立 state-expanded graph：

```text
Layer 0：尚未執行任何 VNF
Layer 1：已執行 Firewall
Layer 2：已執行 Firewall、IDS
Layer 3：已完成 Firewall、IDS、NAT
```

每個實體節點會在每個 SFC stage 出現一次：

```text
(sat0, stage0)
(sat0, stage1)
(sat0, stage2)
(sat0, stage3)
```

一般網路傳輸只在同一 stage 移動：

```text
(sat0, stage0) → (sat1, stage0)
```

如果 `sat1` 有 Firewall，可以執行 VNF 並進入下一個 stage：

```text
(sat1, stage0) → (sat1, stage1)
```

這條 transition 的 weight 是 Firewall processing delay。最後從 `(source, stage0)` 找到 `(destination, final_stage)` 的最短路，即可同時決定：

- 使用哪一個 VNF replica。
- 各段網路路徑。
- 完整 SFC 的最小 E2E latency。

## 13. 建議的實驗順序

1. 執行 `fast_los.py`，產生固定版本的 `isl_links.csv` 與 `gsl_links.csv`。
2. 驗證 link CSV 的時間範圍為 0 到 86400 秒、間隔為 60 秒。
3. 載入 40 顆衛星、8 個地面站與 link snapshots。
4. 依 `time_sec` 建立 NetworkX graph，統計 ISL、GSL 與 connected components。
5. 使用固定 VNF processing delay 計算單一 placement。
6. 在相同 link snapshots 上比較集中與分散 placement。
7. 加入多個 VNF replica，使用 state-expanded graph 選擇服務節點。
8. 加入 VNF CPU capacity、flow rate 與 queueing delay。
9. 加入 VNF cold start、migration cost 與 handover cost。
10. 比較 latency-oriented、load-balancing 與 stability-oriented placement policy。

## 14. 第一版建議參數

```text
Packet size        = 1500 bytes
ISL bandwidth      = 1000 Mbps
GSL bandwidth      = 100 Mbps
Minimum elevation  = 10 degrees
Queueing delay     = 0 ms
Firewall delay     = 0.8 ms
IDS delay          = 2.5 ms
NAT delay          = 0.4 ms
Simulation step    = 60 seconds
```

這一版先驗證路徑、SFC 順序與 latency 計算。確認結果合理後，再逐步加入負載與資源模型，會比較容易定位問題。
