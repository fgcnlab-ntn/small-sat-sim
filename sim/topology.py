"""CSV storage for precomputed topology snapshots, including empty snapshots."""

import csv
import math
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

import networkx as nx
from .platforms import Platform

ATTRIBUTES = ("distance_m", "propagation_delay_ms", "bandwidth_bps", "queue_delay_ms", "loss_rate")
FIELDS = ("record_type", "timestamp", "source", "target", *ATTRIBUTES,
          "start", "stop", "step", "node_id", "kind", "link_limit")


class SnapshotNode(Platform):
    """A topology-only node; no orbit or position dataset is needed for replay."""

    def __init__(self, manager, node_id, name, link_limit):
        super().__init__(manager, node_id, link_limit)
        self.name = name

    def get_name(self):
        return self.name

    def get_position(self, coordinate=None):
        raise RuntimeError("Snapshot nodes have no positions; use stored link attributes")


class Topology:
    """Stream time-ordered CSV snapshots; retain only the current snapshot."""

    def __init__(self, path: str | Path, platforms: Iterable[Any] | None = None):
        self.file = Path(path).open(newline="", encoding="utf-8-sig")
        self.reader = csv.DictReader(self.file)
        if not set(FIELDS).issubset(self.reader.fieldnames or []):
            self.close()
            raise ValueError("Invalid snapshot CSV columns; rerun precompute_topology.py")
        try:
            self._read_metadata(platforms)
        except Exception:
            self.close()
            raise
        self.groups = self._read_snapshots()
        self.current_time = None
        self.current_edges = []

    def _read_metadata(self, platforms):
        from itertools import chain
        from .simulation import Scenario
        from .manager import Manager

        metadata = next(self.reader, None)
        if metadata is None or metadata["record_type"] != "metadata":
            raise ValueError("Missing snapshot metadata; rerun precompute_topology.py")
        start, stop = (datetime.fromisoformat(metadata[key]) for key in ("start", "stop"))
        step = int(metadata["step"])
        if start.tzinfo is None or stop.tzinfo is None or stop <= start or step <= 0:
            raise ValueError("Invalid snapshot time range")
        self.scenario = Scenario(start=start, stop=stop, step=step)
        self.manager = Manager(self.scenario)
        self.scenario.add_manager(self.manager)
        supplied = list(platforms) if platforms is not None else None
        self.nodes = {node.get_name(): node for node in supplied} if supplied is not None else {}
        if supplied is not None and len(self.nodes) != len(supplied):
            raise ValueError("Snapshot replay requires unique node names")
        seen = set()
        for row in self.reader:
            if row["record_type"] != "node":
                self.reader = chain([row], self.reader)
                break
            name, kind = row["source"], row["kind"]
            if not name or name in seen or kind not in ("satellite", "ground_station"):
                raise ValueError("Invalid or duplicate snapshot node")
            seen.add(name)
            if supplied is None:
                node = SnapshotNode(self.manager, int(row["node_id"]), name,
                                    int(row["link_limit"]) if row["link_limit"] else None)
                self.nodes[name] = node
                if kind == "satellite":
                    self.manager.satellites.append(node)
                else:
                    self.manager.add_platform(name, node)
                self.manager.link_manager.satellites_graph.add_node(node, name=name, kind=kind)
        if not seen or set(self.nodes) != seen:
            raise ValueError("Snapshot node list does not match replay nodes")

    def _read_snapshots(self):
        from itertools import groupby

        previous = None
        for now, rows in groupby(self.reader, key=lambda row: datetime.fromisoformat(row["timestamp"])):
            if previous is not None and now <= previous:
                raise ValueError("Snapshot timestamps must be strictly increasing")
            previous = now
            edges = {}
            for row in rows:
                if row["record_type"] == "snapshot":
                    continue
                if row["record_type"] != "link":
                    raise ValueError("Invalid snapshot record type")
                u, v = self.nodes[row["source"]], self.nodes[row["target"]]
                key = frozenset((u, v))
                if u == v or key in edges:
                    raise ValueError("Self-link or duplicate link in snapshot CSV")
                data = {name: float(row[name]) for name in ATTRIBUTES}
                if (any(not math.isfinite(value) or value < 0 for value in data.values())
                        or data["bandwidth_bps"] == 0 or data["loss_rate"] > 1):
                    raise ValueError("Invalid snapshot link attributes")
                edges[key] = (u, v, data)
            yield now, list(edges.values())

    def apply(self, link_manager, now):
        if self.current_time is not None and now < self.current_time:
            raise ValueError("Replay time cannot move backwards; open a new Topology reader")
        while self.current_time is None or self.current_time < now:
            try:
                self.current_time, self.current_edges = next(self.groups)
            except StopIteration:
                raise ValueError(f"No precomputed snapshot for {now.isoformat()}") from None
        if self.current_time != now:
            raise ValueError(f"No precomputed snapshot for {now.isoformat()}")
        link_manager.apply_snapshot(self.current_edges)

    def close(self):
        self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def write_metadata(writer, scene):
        timer = scene.scenario.timer
        writer.writerow({"record_type": "metadata", "start": timer.start.isoformat(),
                         "stop": timer.stop.isoformat(), "step": timer.step})
        names = set()
        for node, data in scene.topology.nodes(data=True):
            if not node.get_name() or node.get_name() in names:
                raise ValueError("Snapshot nodes require unique nonempty names")
            names.add(node.get_name())
            writer.writerow({"record_type": "node", "source": node.get_name(),
                             "node_id": node.id, "kind": data["kind"],
                             "link_limit": node.link_limit})

    @staticmethod
    def write_snapshot(writer: csv.DictWriter, now: datetime, graph: nx.Graph) -> None:
        # A marker ensures that a snapshot with zero links can still be replayed.
        writer.writerow({"record_type": "snapshot", "timestamp": now.isoformat()})
        for u, v, data in graph.edges(data=True):
            writer.writerow(
                {
                    "record_type": "link",
                    "timestamp": now.isoformat(),
                    "source": u.get_name(),
                    "target": v.get_name(),
                    **{key: data[key] for key in ATTRIBUTES},
                }
            )
