"""Deterministic, one-second orbital snapshots and a LinkManager-compatible router."""

from dataclasses import dataclass, field

import networkx as nx
import numpy as np
import pandas as pd


@dataclass(eq=False)
class OrbitSatellite:
    id: int
    vnf_resolution_table: dict = field(default_factory=dict)


def read_positions(path, identifier):
    columns = ["time_sec", identifier, "x_eci_m", "y_eci_m", "z_eci_m"]
    frame = pd.read_csv(path, usecols=columns).sort_values(["time_sec", identifier])
    if frame.empty or frame.duplicated(["time_sec", identifier]).any():
        raise ValueError(f"empty or duplicate position samples in {path}")
    times = np.sort(frame.time_sec.unique())
    ids = np.sort(frame[identifier].unique())
    if not np.array_equal(times, np.arange(len(times))):
        raise ValueError("position samples must cover contiguous seconds starting at zero")
    expected = pd.MultiIndex.from_product([times, ids], names=["time_sec", identifier])
    frame = frame.set_index(["time_sec", identifier]).reindex(expected)
    positions = frame.to_numpy(dtype=float).reshape(len(times), len(ids), 3)
    if not np.isfinite(positions).all():
        raise ValueError(f"incomplete or invalid position samples in {path}")
    return times, ids, positions


def group_and_predict(satellite_positions, ground_positions):
    """Return group indices and next departure; infinity means right-censored."""
    distances = np.sum((satellite_positions[:, :, None, :] - ground_positions[:, None, :, :]) ** 2, axis=-1)
    groups = distances.argmin(axis=2)  # ground IDs are sorted: ties choose low ID
    leave = np.full(groups.shape, np.inf)
    for second in range(len(groups) - 2, -1, -1):
        leave[second] = np.where(groups[second] != groups[second + 1], second + 1, leave[second + 1])
    return groups, leave


def select_edges(positions, max_isl=4, earth_radius_m=6378000, clearance_m=80000):
    """Existing LOS geometry: chord length <= sum of horizon distances."""
    radii2 = np.sum(positions ** 2, axis=1)
    horizon2 = radii2 - (earth_radius_m + clearance_m) ** 2
    if np.any(horizon2 < 0):
        raise ValueError("satellite positions must be above the visibility clearance")
    horizon = np.sqrt(horizon2)
    left, right = np.triu_indices(len(positions), 1)
    distances = np.linalg.norm(positions[left] - positions[right], axis=1)
    visible = distances <= horizon[left] + horizon[right]
    pairs = sorted(zip(distances[visible], left[visible], right[visible]))
    degree = np.zeros(len(positions), dtype=int)
    edges = []
    for distance, a, b in pairs:
        if degree[a] < max_isl and degree[b] < max_isl:
            degree[a] += 1
            degree[b] += 1
            edges.append((int(a), int(b), float(distance)))
    return edges


class OrbitLinks:
    """Snapshot graph with physical distances and cached shortest paths.

    Has the route(source, destination) interface consumed by SDNController.
    Queues live in the packet simulator, not in the topology snapshots.
    """

    def __init__(self, satellites):
        self.satellites = satellites
        self.graph = nx.Graph()
        self.distances = {}
        self.routes = {}

    def update(self, edges):
        self.graph = nx.Graph()
        self.graph.add_nodes_from(self.satellites)
        self.distances = {}
        for a, b, distance in edges:
            source, target = self.satellites[a], self.satellites[b]
            self.graph.add_edge(source, target, weight=distance)
            self.distances[source, target] = self.distances[target, source] = distance
        self.routes = dict(nx.all_pairs_dijkstra_path(self.graph, weight="weight"))

    def route(self, source, destination):
        return self.routes.get(source, {}).get(destination)
