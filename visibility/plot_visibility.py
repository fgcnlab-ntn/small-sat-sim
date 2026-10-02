"""Plot Taipei visibility at elevation >=25 degrees from existing results."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
RESULT = ROOT / "result"
plt.rcParams["font.family"] = "DejaVu Sans"
with (RESULT / "summary.csv").open(newline="") as f:
    rows = sorted(
        (r for r in csv.DictReader(f)
         if float(r["threshold_deg"]) == 25 and int(r["node_id"]) == 16
         and int(r["gs_id"]) == 0),
        key=lambda r: float(r["altitude_km"]),
    )
if not rows:
    raise ValueError("No matching Taipei visibility results")
x = [float(r["altitude_km"]) for r in rows]
y = [float(r["visible_sec"]) for r in rows]
fig, ax = plt.subplots(figsize=(11, 6.5), dpi=180)
fig.subplots_adjust(top=0.80, bottom=0.21, left=0.11, right=0.96)
fig.suptitle("Satellite Visibility Duration vs. Orbital Altitude", fontsize=21, y=0.96)
fig.text(0.5, 0.865, "Elevation ≥25°  |  Satellite ID 16  |  Taipei Ground Station", ha="center", fontsize=12, color="#475569")
ax.plot(x, y, color="#1766ad", linewidth=2.5, marker="o", markersize=6)
for altitude, seconds in zip(x, y):
    ax.annotate(f"{seconds:.1f}", (altitude, seconds), xytext=(0, 11),
                textcoords="offset points", ha="center", fontsize=10, color="#164b77")
ax.set(xlabel="Orbital altitude (km)", ylabel="Total visibility duration at elevation ≥25° (s)",
       xticks=x, ylim=(0, 450), xlim=(525, 1025))
ax.grid(axis="y", alpha=0.22)
ax.spines[["top", "right"]].set_visible(False)
ax.set_axisbelow(True)
fig.text(0.11, 0.095, "Observation: 2026-12-01, 08:00–10:00 Taipei time (UTC+8) | Sampling interval: 1 s", fontsize=10, color="#475569")
fig.text(0.11, 0.052, "Source: summary.csv | Threshold crossings: linear interpolation. Results apply to this 2-hour window only.", fontsize=10, color="#475569")
for suffix in ("png", "svg"):
    path = RESULT / f"taipei_visibility_above_25deg.{suffix}"
    fig.savefig(path, facecolor="white")
    print(path)
plt.close(fig)
