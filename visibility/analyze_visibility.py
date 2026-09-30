"""Analyze ground-station visibility from existing MATLAB ECEF exports."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
XYZ = ["x_ecef_m", "y_ecef_m", "z_ecef_m"]
PASS_COLUMNS = ["altitude_km", "node_id", "gs_id", "threshold_deg", "start_sec",
                "end_sec", "duration_sec", "start_utc", "end_utc",
                "max_sample_elevation_deg", "start_truncated", "end_truncated"]


def elevation_and_range(positions, station, latitude, longitude):
    lat, lon = np.deg2rad([latitude, longitude])
    up = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    delta = np.asarray(positions) - station
    distance = np.linalg.norm(delta, axis=-1)
    if np.any(distance == 0):
        raise ValueError("Satellite and station positions coincide")
    return np.rad2deg(np.arcsin(np.clip(delta @ up / distance, -1, 1))), distance


def visible_passes(times, elevation, threshold):
    """Connected visible sample runs, with linearly interpolated crossings.

    An isolated sample exactly at the threshold has zero duration and is not
    counted as a pass. Boundary flags indicate visibility at the data boundary.
    """
    times, elevation = np.asarray(times), np.asarray(elevation)
    visible = elevation >= threshold
    starts = np.flatnonzero(visible & ~np.r_[False, visible[:-1]])
    ends = np.flatnonzero(visible & ~np.r_[visible[1:], False])

    def crossing(i, j):
        return float(times[i] + (threshold - elevation[i]) *
                     (times[j] - times[i]) / (elevation[j] - elevation[i]))

    result = []
    for first, last in zip(starts, ends):
        start = float(times[first]) if first == 0 else crossing(first - 1, first)
        end = float(times[last]) if last == len(times) - 1 else crossing(last, last + 1)
        if end > start:
            result.append(dict(start_sec=start, end_sec=end, duration_sec=end - start,
                               max_sample_elevation_deg=float(elevation[first:last + 1].max()),
                               start_truncated=bool(first == 0),
                               end_truncated=bool(last == len(times) - 1)))
    return result


def read_selected(path, identifier, ids):
    blocks = []
    for chunk in pd.read_csv(path, usecols=["time_sec", identifier, *XYZ], chunksize=100_000):
        selected = chunk.loc[chunk[identifier].isin(ids)]
        if not selected.empty:
            blocks.append(selected)
    if not blocks:
        raise ValueError(f"{path}: missing requested {identifier}: {ids}")
    return pd.concat(blocks, ignore_index=True)


def validate_samples(frame, times, label):
    values = frame[["time_sec", *XYZ]].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{label}: non-finite time or coordinate")
    if frame.time_sec.duplicated().any():
        raise ValueError(f"{label}: duplicate timestamps")
    frame = frame.sort_values("time_sec")
    if not np.array_equal(frame.time_sec.to_numpy(), times):
        raise ValueError(f"{label}: missing satellite/station or missing/unexpected samples")
    return frame


def run(root, output, satellite_ids, gs_id, thresholds):
    metadata = pd.read_csv(root / "gs_data/gs.csv")
    station_row = metadata.loc[metadata.id == gs_id]
    if len(station_row) != 1:
        raise ValueError(f"Expected exactly one station metadata row for gs_id={gs_id}")
    station_row = station_row.iloc[0]
    lat, lon = float(station_row.lat), float(station_row.lng)
    if not np.isfinite([lat, lon]).all() or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid station latitude/longitude")
    ground = read_selected(root / "data/gs_node.csv", "gs_id", [gs_id])
    summaries, passes, series = [], [], []
    common_window = None
    for altitude in range(550, 1001, 50):
        directory = root / f"iridium_{altitude}"
        config = json.loads((directory / "scenario_config.json").read_text())
        start = pd.to_datetime(config["simulation"]["start_utc"], utc=True)
        stop = pd.to_datetime(config["simulation"]["stop_utc"], utc=True)
        duration = (stop - start).total_seconds()
        step = float(config["satellite"]["sample_seconds"])
        if not np.isfinite([duration, step]).all() or duration <= 0 or step <= 0:
            raise ValueError(f"{directory}: invalid time range or sampling interval")
        if not np.isclose(duration / step, round(duration / step)):
            raise ValueError(f"{directory}: duration not divisible by sample interval")
        if config["satellite"]["altitude_km"] != altitude:
            raise ValueError(f"{directory}: altitude disagrees with configuration")
        window = (start, stop, step)
        if common_window is not None and common_window != window:
            raise ValueError("Experiments must share the same observation window and sample interval")
        common_window = window
        times = np.linspace(0, duration, round(duration / step) + 1)
        gs = validate_samples(ground, times, f"gs_id={gs_id}")[XYZ].to_numpy()
        if not np.allclose(gs, gs[0], rtol=0, atol=1e-5):
            raise ValueError("Expected a fixed ECEF ground station")
        satellites = read_selected(directory / "sat_node.csv", "node_id", satellite_ids)
        for node in satellite_ids:
            frame = validate_samples(satellites.loc[satellites.node_id == node], times,
                                     f"{directory}, node_id={node}")
            elevation, distance = elevation_and_range(frame[XYZ].to_numpy(), gs, lat, lon)
            trace = pd.DataFrame(dict(altitude_km=altitude, node_id=node, gs_id=gs_id,
                                     time_sec=times, elevation_deg=elevation, slant_range_m=distance))
            previous_total = duration
            for threshold in thresholds:
                key = dict(altitude_km=altitude, node_id=node, gs_id=gs_id, threshold_deg=threshold)
                events = visible_passes(times, elevation, threshold)
                lengths = [event["duration_sec"] for event in events]
                total = sum(lengths)
                if not 0 <= total <= duration + 1e-7 or total > previous_total + 1e-7:
                    raise AssertionError("Visibility duration invariant failed")
                previous_total = total
                summaries.append(dict(**key, observation_sec=duration, visible_sec=total,
                                      visible_fraction=total / duration, visible_percent=100 * total / duration,
                                      pass_count=len(events), mean_pass_sec=float(np.mean(lengths)) if lengths else 0,
                                      longest_pass_sec=max(lengths, default=0),
                                      max_elevation_deg=float(elevation.max())))
                for event in events:
                    passes.append(dict(**key, **event,
                                       start_utc=(start + pd.to_timedelta(event["start_sec"], unit="s")).isoformat(),
                                       end_utc=(start + pd.to_timedelta(event["end_sec"], unit="s")).isoformat()))
                trace[f"visible_{threshold:g}_deg"] = elevation >= threshold
            series.append(trace)
        print(f"Analyzed {directory.name}", flush=True)

    summary = pd.DataFrame(summaries)
    events = pd.DataFrame(passes, columns=PASS_COLUMNS)
    output.mkdir(parents=True, exist_ok=True)
    summary.to_csv(output / "summary.csv", index=False)
    events.to_csv(output / "passes.csv", index=False)
    pd.concat(series, ignore_index=True).to_csv(output / "timeseries.csv", index=False)
    start, stop, step = common_window
    lines = [f"# {station_row['name']} 衛星可見度實驗", "",
             f"觀測：{start.isoformat()} ～ {stop.isoformat()}；取樣 {step:g} 秒。",
             f"台北時間：{start.tz_convert('Asia/Taipei').isoformat()} ～ {stop.tz_convert('Asia/Taipei').isoformat()}。",
             f"地面站 gs_id={gs_id}，緯度 {lat}°、經度 {lon}°；衛星 node_id={satellite_ids}。", "",
             "以 WGS84 大地經緯度建立當地向上方向，使用 ECEF 相對位置計算幾何仰角；未納入建物、地形、天候或鏈路品質。",
             "跨門檻時間採相鄰仰角線性插值，精度受取樣間隔限制；最高仰角為取樣最大值。",
             "邊界仍可見的時段標記截斷；孤立的零時長門檻接觸不計為一次通過。",
             "可見比例以觀測持續秒數為分母，不以取樣點數計算。結果僅代表此次觀測窗口，不能推論全天或長期覆蓋。", "",
             "## 結果摘要", "", "|高度 km|衛星 ID|最低仰角 °|可見秒數|可見比例 %|時段數|",
             "|---:|---:|---:|---:|---:|---:|"]
    for row in summary.itertuples():
        lines.append(f"|{row.altitude_km}|{row.node_id}|{row.threshold_deg:g}|{row.visible_sec:.3f}|{row.visible_percent:.3f}|{row.pass_count}|")
    lines += ["", "## 輸出與重跑", "", "在專案根目錄執行 `.venv/bin/python analyze_visibility.py`。",
              "自訂範例：`.venv/bin/python analyze_visibility.py --satellite-ids 16 --gs-id 0 --thresholds 0 10 25 --output result`。",
              "`summary.csv` 為組合統計；`passes.csv` 為可見時段（秒數與 UTC）；`timeseries.csv` 為逐秒仰角、斜距（公尺）與布林可見狀態。",
              "輸出僅包含 CSV 表格與本結果說明。", ""]
    (output / "README.md").write_text("\n".join(lines), encoding="utf-8")
    return summary, events


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--satellite-ids", type=int, nargs="+", default=[16])
    parser.add_argument("--gs-id", type=int, default=0)
    parser.add_argument("--thresholds", type=float, nargs="+", default=[0, 10, 25])
    parser.add_argument("--output", type=Path, default=ROOT / "result")
    args = parser.parse_args()
    if any(not np.isfinite(t) or not 0 <= t <= 90 for t in args.thresholds):
        parser.error("thresholds must be finite values between 0 and 90 degrees")
    if args.gs_id < 0 or any(node < 0 for node in args.satellite_ids):
        parser.error("IDs must be non-negative")
    try:
        run(ROOT, args.output, sorted(set(args.satellite_ids)), args.gs_id, sorted(set(args.thresholds)))
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Analysis failed: {error}\n")
    print(f"Results written to {args.output}")


if __name__ == "__main__":
    main()
