# Data Preporcessing
- **輸出都在 output 底下**
- 先執行 `generate_tle.py` 生成 tle 檔案
- 再執行 `precompute_topology.py` 計算鏈路間的動態變化

# VDPA / GSFC 純 Python 模擬

可執行的 VSG logical routing、NFVO reactive/proactive recovery、延遲部署與實驗說明見 [GSFC/README.md](GSFC/README.md)。

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m GSFC.experiment --all
```
