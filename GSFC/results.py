"""Generation-cohort statistics and standalone experiment figures."""

from array import array
import csv
import os
from pathlib import Path

import numpy as np


class Statistics:
    def __init__(self, duration, flows, statistics_interval_seconds=60):
        for name, value in (("duration", duration), ("statistics_interval_seconds", statistics_interval_seconds)):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer")
        self.duration, self.flows = duration, list(flows)
        if not self.flows or len(set(self.flows)) != len(self.flows):
            raise ValueError("flows must be non-empty and unique")
        self.interval = statistics_interval_seconds
        self.window_count = (duration + self.interval - 1) // self.interval
        self.flow_index = {flow: index for index, flow in enumerate(self.flows)}
        self.size = self.window_count * len(self.flows)
        self.samples = [array("d") for _ in range(self.size)]
        self.sums = [[0.0] * 4 for _ in range(self.size)]
        self.outcomes = {}
        self.backups = [0] * self.size

    def record(self, packet, status, now):
        if not 0 <= packet.born < self.duration:
            raise ValueError("packet generation time is outside the observation interval")
        index = int(packet.born // self.interval) * len(self.flows) + self.flow_index[packet.flow]
        if status not in self.outcomes:
            self.outcomes[status] = [0] * self.size
        self.outcomes[status][index] += 1
        if status == "success":
            delay = (now - packet.born) * 1000
            components = (packet.propagation, packet.transmission, packet.processing, packet.queue)
            if abs(delay - sum(components) * 1000) > 1e-5:
                raise AssertionError("E2E delay does not equal its components")
            self.samples[index].append(delay)
            for component, value in enumerate(components):
                self.sums[index][component] += value * 1000
            self.backups[index] += int(packet.used_backup)

    def row(self, indices):
        counts = {status: sum(values[i] for i in indices) for status, values in self.outcomes.items()}
        success, censored = counts.get("success", 0), counts.get("censored", 0)
        generated = sum(counts.values())
        samples = np.concatenate([np.asarray(self.samples[i]) for i in indices])
        components = np.sum([self.sums[i] for i in indices], axis=0)
        return {
            "generated": generated, "success": success,
            "failed": generated - success - censored, "censored": censored,
            "delivery_ratio": success / generated if generated else float("nan"),
            "mean_delay_ms": float(samples.mean()) if success else float("nan"),
            "p95_delay_ms": float(np.percentile(samples, 95)) if success else float("nan"),
            **{f"mean_{name}_ms": float(value / success) if success else float("nan")
               for name, value in zip(("propagation", "transmission", "processing", "queue"), components)},
            "backup_success": sum(self.backups[i] for i in indices),
            **{f"reason_{name}": counts.get(name, 0) for name in sorted(self.outcomes)
               if name not in ("success", "censored")},
        }

    def export(self, output):
        flow_rows, overall_rows = [], []
        for window in range(self.window_count):
            end = min((window + 1) * self.interval, self.duration)
            timing = {"window_start_sec": window * self.interval,
                      "window_end_sec": end, "time_min": end / 60}
            indices = list(range(window * len(self.flows), (window + 1) * len(self.flows)))
            for flow, index in zip(self.flows, indices):
                flow_rows.append({**timing, "sfc_id": flow, **self.row([index])})
            overall_rows.append({**timing, **self.row(indices)})
        write_csv(output / "sfc_delay.csv", flow_rows)
        write_csv(output / "overall_delay.csv", overall_rows)
        counts = {name: sum(values) for name, values in self.outcomes.items()}
        samples = np.concatenate([np.asarray(values) for values in self.samples])
        generated = sum(counts.values())
        success = counts.get("success", 0)
        return flow_rows, overall_rows, {
            "generated": generated, "success": success,
            "failed": generated - success - counts.get("censored", 0),
            "censored": counts.get("censored", 0),
            "delivery_ratio": success / generated if generated else None,
            "mean_delay_ms": float(samples.mean()) if success else None,
            "p95_delay_ms": float(np.percentile(samples, 95)) if success else None,
            "outcomes": counts,
            "backup_success": sum(self.backups),
            "mean_components_ms": {
                name: sum(row[i] for row in self.sums) / success if success else None
                for i, name in enumerate(("propagation", "transmission", "processing", "queue"))
            },
        }


def write_csv(path, rows, fields=None):
    fields = fields or list(dict.fromkeys(key for row in rows for key in row))
    with Path(path).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def plot_results(output, flow_rows, overall_rows, events, flows, plot_sfc_id=0):
    output = Path(output)
    plt = _pyplot(output)
    plot_selected_sfc(output, flow_rows, plot_sfc_id)
    flow_rows = [row for row in flow_rows if row["time_min"] <= 20]
    overall_rows = [row for row in overall_rows if row["time_min"] <= 20]

    def save(fig, name):
        for axis in fig.axes:
            axis.set_xlim(0, 20)
        fig.savefig(output / f"{name}.png", dpi=180)
        fig.savefig(output / f"{name}.svg")
        plt.close(fig)

    fig, axes = plt.subplots(len(flows), 1, figsize=(13, 2 * len(flows)), sharex=True, squeeze=False)
    for axis, flow in zip(axes[:, 0], flows):
        rows = [row for row in flow_rows if row["sfc_id"] == flow]
        axis.plot([r["time_min"] for r in rows], [r["mean_delay_ms"] for r in rows], linewidth=1.2, marker="o", markersize=7,
                  markerfacecolor="none", markeredgewidth=1.8)
        axis.set_ylabel(f"SFC {flow}\nDelay (ms)")
        axis.grid(alpha=0.25)
    axes[0, 0].set_title("SFC E2E delay: successful packets, grouped by generation window\nGaps indicate no successful packets")
    axes[-1, 0].set_xlabel("Timeline (min)")
    fig.tight_layout()
    save(fig, "sfc_delay")

    time = [r["time_min"] for r in overall_rows]
    fig, axes = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
    axes[0].plot(time, [r["mean_delay_ms"] for r in overall_rows], linewidth=1.5,
                 marker="o", markersize=8, markerfacecolor="none", markeredgewidth=2,
                 label="Mean")
    axes[0].set_ylabel("E2E delay (ms)")
    axes[0].legend()
    axes[0].set_title("All SFCs: successful-packet delay and delivery ratio")
    axes[1].plot(time, [100 * r["delivery_ratio"] for r in overall_rows], linewidth=0.8)
    axes[1].set_ylabel("Delivery ratio (%)")
    axes[1].set_ylim(-2, 102)
    axes[1].set_xlabel("Timeline (min)")
    for axis in axes:
        axis.grid(alpha=0.25)
    fig.tight_layout()
    save(fig, "overall_delay")

    fig, axes = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
    for kind, color, marker in [("migration_started", "tab:blue", "|"),
                                ("migration_completed", "tab:green", "."),
                                ("deployment_cancelled", "tab:red", "x")]:
        selected = [event for event in events if event["event"] == kind]
        axes[0].scatter([e["time_sec"] / 60 for e in selected], [e["vsg_id"] for e in selected],
                        s=22, marker=marker, color=color, label=kind.replace("_", " "))
    axes[0].set_ylabel("VSG ID")
    axes[0].set_yticks(flows)
    axes[0].legend(loc="upper right", fontsize=8)
    axes[0].set_title("VNF migration events and successful-packet queueing delay")
    axes[1].plot(time, [r["mean_queue_ms"] for r in overall_rows], linewidth=1.2,
                 marker="o", markersize=7, markerfacecolor="none", markeredgewidth=1.8)
    axes[1].set_ylabel("Mean queueing (ms)")
    axes[1].set_xlabel("Timeline (min)")
    for axis in axes:
        axis.grid(alpha=0.25)
    fig.tight_layout()
    save(fig, "migration_events")


def _pyplot(output):
    output.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(output / ".mplconfig"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def selected_sfc_rows(rows, sfc_id):
    """Validate the window CSV schema; never silently reinterpret legacy seconds."""
    required = {"sfc_id", "window_start_sec", "window_end_sec", "time_min",
                "mean_delay_ms", "success"}
    if not rows or any(not required.issubset(row) for row in rows):
        raise ValueError("Expected window-based SFC CSV with window_start_sec, window_end_sec, "
                         "time_min, sfc_id, mean_delay_ms and success; legacy per-second CSV is unsupported")
    parsed = []
    try:
        for row in rows:
            flow = float(row["sfc_id"])
            if not np.isfinite(flow) or not flow.is_integer():
                raise ValueError("invalid SFC ID")
            if int(flow) == sfc_id:
                parsed.append({key: float(row[key]) for key in required})
    except (ValueError, TypeError) as error:
        raise ValueError(f"Invalid numeric value in SFC CSV: {error}") from error
    if not parsed:
        raise ValueError(f"SFC {sfc_id} is not present in the CSV")
    parsed.sort(key=lambda row: row["window_start_sec"])
    previous_end = 0
    for row in parsed:
        start, end, minute = (row[key] for key in ("window_start_sec", "window_end_sec", "time_min"))
        if (not np.isfinite([start, end, minute]).all() or end <= start
                or not np.isclose(start, previous_end, rtol=0, atol=1e-8)
                or not np.isclose(minute, end / 60, rtol=0, atol=1e-8)):
            raise ValueError("SFC windows must start at zero, be contiguous without duplicates, "
                             "and have time_min = window_end_sec / 60")
        success, delay = row["success"], row["mean_delay_ms"]
        if not np.isfinite(success) or success < 0 or not success.is_integer():
            raise ValueError("success must be a non-negative integer")
        if success == 0:
            if not np.isnan(delay):
                raise ValueError("windows without successful packets must have NaN delay")
        elif not np.isfinite(delay) or delay < 0:
            raise ValueError("successful windows must have finite, non-negative delay")
        previous_end = end
    return parsed


def selected_sfc_figure(output, flow_rows, sfc_id=0):
    """Return a figure for testing or export; each marker is a full window mean."""
    rows = [row for row in selected_sfc_rows(flow_rows, sfc_id) if row["time_min"] <= 20]
    if not rows:
        raise ValueError("No complete statistics windows within the first 20 minutes")
    plt = _pyplot(Path(output))
    from matplotlib.ticker import AutoMinorLocator, MultipleLocator

    fig, axis = plt.subplots(figsize=(10, 7))
    axis.plot([r["time_min"] for r in rows], [r["mean_delay_ms"] for r in rows],
              color="tab:blue", linestyle="--", marker="o", markerfacecolor="none",
              markeredgewidth=2, markersize=8, linewidth=1.5, label="GSFC")
    axis.set(xlabel="Timeline (min)", ylabel="End-to-end traffic delay (ms)",
             xlim=(0, 20))
    axis.xaxis.set_major_locator(MultipleLocator(1))
    axis.xaxis.set_minor_locator(AutoMinorLocator(2))
    axis.yaxis.set_minor_locator(AutoMinorLocator(2))
    axis.tick_params(which="both", direction="in", top=True, right=True)
    axis.grid(which="major", color="0.88", linewidth=0.7)
    axis.grid(which="minor", color="0.94", linewidth=0.4)
    axis.legend(loc="upper right", framealpha=1, fancybox=False, edgecolor="0.4")
    fig.tight_layout()
    return fig


def plot_selected_sfc(output, flow_rows, sfc_id=0):
    output = Path(output)
    fig = selected_sfc_figure(output, flow_rows, sfc_id)
    try:
        for extension in ("png", "svg"):
            fig.savefig(output / f"selected_sfc_{sfc_id}_delay.{extension}", dpi=180)
    finally:
        _pyplot(output).close(fig)
