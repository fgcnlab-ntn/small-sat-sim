# Data Preporcessing
- **輸出都在 output 底下**
- 先執行 `generate_tle.py` 生成 tle 檔案
- 再執行 `precompute_topology.py` 計算鏈路間的動態變化


# 台北站衛星可見度分析

執行 `.venv/bin/python analyze_visibility.py`，直接分析 `iridium_550`～`iridium_1000`
現有資料，預設選取 CSV `node_id=16`、台北 `gs_id=0`，比較最低仰角 0°、10°、25°。
使用各高度目錄內的時間設定；目前觀測窗口為 2026-12-01 台北時間 08:00～10:00。

```bash
.venv/bin/python analyze_visibility.py --satellite-ids 16 --gs-id 0 --thresholds 0 10 25 --output result
.venv/bin/python -m pytest tests/test_visibility.py -q
```

輸出包含 `summary.csv`（可見時間、比例與時段統計）、`passes.csv`（插值進出時間、UTC 與截斷標記）、
`timeseries.csv`（仰角、斜距及可見狀態），以及包含摘要表格的結果 README。
結果位於 [result/README.md](result/README.md)。
仰角採 WGS84 當地水平面，跨門檻時間採線性插值；可見比例為持續時間除以觀測時長。
這是幾何可見度，未考慮遮蔽物、天候及鏈路品質；兩小時結果不代表全天覆蓋。

# TODO
- 封包在 `platform` 間傳送的測量。總之就是缺少 layer-3 的測量
- `link.py` 中，缺少考量不同 link type 間，transmission delay 的變因
