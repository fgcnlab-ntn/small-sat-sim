#!/usr/bin/env python3
"""Build a ten-satellite static Mininet topology from generated CSV data."""

from __future__ import annotations

import argparse
import csv
import heapq
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LinkRecord:
    src: str
    dst: str
    distance_m: float
    delay_ms: float
    bandwidth_mbps: float
    loss_pct: float


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a static ten-satellite Mininet topology from CSV data.")
    parser.add_argument("--time", type=int, default=0, help="Snapshot time in seconds (default: 0).")
    parser.add_argument(
        "--satellites",
        nargs=10,
        default=[f"sat{index}" for index in range(10)],
        metavar="SAT",
        help="Exactly ten satellite names (default: sat0 through sat9).",
    )
    parser.add_argument("--sat-file", type=Path, default=Path("data/sat_node.csv"))
    parser.add_argument("--link-file", type=Path, default=Path("data/isl_links.csv"))
    parser.add_argument("--dry-run", action="store_true", help="Print the topology without starting Mininet.")
    parser.add_argument("--no-cli", action="store_true", help="Test connectivity and exit without the CLI.")
    return parser.parse_args()


def load_positions(path: Path, time_sec: int, selected: set[str]) -> dict[str, tuple[float, float, float]]:
    positions: dict[str, tuple[float, float, float]] = {}
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"time_sec", "node_id", "x_ecef_m", "y_ecef_m", "z_ecef_m"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            name = f"sat{int(row['node_id'])}"
            if int(row["time_sec"]) == time_sec and name in selected:
                positions[name] = tuple(float(row[key]) for key in ("x_ecef_m", "y_ecef_m", "z_ecef_m"))
    missing_sats = selected - positions.keys()
    if missing_sats:
        raise ValueError(f"Satellites not found at t={time_sec}: {', '.join(sorted(missing_sats))}")
    return positions


def load_links(path: Path, time_sec: int, selected: set[str]) -> list[LinkRecord]:
    links: list[LinkRecord] = []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"time_sec", "src", "dst", "distance_m", "delay_ms", "bandwidth_mbps", "loss_pct"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            if int(row["time_sec"]) == time_sec and row["src"] in selected and row["dst"] in selected:
                links.append(LinkRecord(
                    row["src"], row["dst"], float(row["distance_m"]), float(row["delay_ms"]),
                    float(row["bandwidth_mbps"]), float(row["loss_pct"]),
                ))
    if not links:
        raise ValueError(f"No ISL found between selected satellites at t={time_sec}")
    return links


def shortest_next_hop(source: str, destination: str, links: list[LinkRecord]) -> str:
    graph: dict[str, list[tuple[str, float]]] = {}
    for link in links:
        graph.setdefault(link.src, []).append((link.dst, link.delay_ms))
        graph.setdefault(link.dst, []).append((link.src, link.delay_ms))
    queue: list[tuple[float, str, str | None]] = [(0.0, source, None)]
    visited: set[str] = set()
    while queue:
        cost, node, first_hop = heapq.heappop(queue)
        if node in visited:
            continue
        visited.add(node)
        if node == destination and first_hop is not None:
            return first_hop
        for neighbour, weight in graph.get(node, []):
            if neighbour not in visited:
                heapq.heappush(queue, (cost + weight, neighbour, first_hop or neighbour))
    raise ValueError(f"{source} cannot reach {destination} through selected ISLs")


def print_summary(time_sec: int, satellites: list[str], positions: dict[str, tuple[float, float, float]], links: list[LinkRecord]) -> None:
    print(f"Static topology time: t={time_sec} seconds")
    for name in satellites:
        x, y, z = positions[name]
        print(f"  {name}: ECEF=({x:.3f}, {y:.3f}, {z:.3f}) m")
    print("Active ISLs:")
    for link in links:
        print(
            f"  {link.src} <-> {link.dst}: {link.distance_m / 1000:.3f} km, "
            f"{link.delay_ms:.6f} ms, {link.bandwidth_mbps:g} Mbps, loss={link.loss_pct:g}%"
        )


def run_mininet(args: argparse.Namespace, links: list[LinkRecord]) -> None:
    try:
        from mininet.cli import CLI
        from mininet.link import TCLink
        from mininet.log import info, setLogLevel
        from mininet.net import Mininet
        from mininet.node import Host
    except ImportError as error:
        raise SystemExit("Mininet is not installed; install it or use --dry-run.") from error

    setLogLevel("info")
    net = Mininet(controller=None, host=Host, link=TCLink, autoSetMacs=True, build=False)
    nodes = {name: net.addHost(name, ip=None) for name in args.satellites}
    gateway: dict[tuple[str, str], tuple[str, str]] = {}

    for index, link in enumerate(links):
        src_ip, dst_ip = f"10.0.{index}.1", f"10.0.{index}.2"
        mn_link = net.addLink(
            nodes[link.src], nodes[link.dst], cls=TCLink,
            params1={"ip": f"{src_ip}/30"}, params2={"ip": f"{dst_ip}/30"},
            bw=link.bandwidth_mbps, delay=f"{link.delay_ms:.6f}ms", loss=link.loss_pct,
            max_queue_size=1000, use_tbf=True,
        )
        gateway[(link.src, link.dst)] = (dst_ip, mn_link.intf1.name)
        gateway[(link.dst, link.src)] = (src_ip, mn_link.intf2.name)

    net.build()
    net.start()
    try:
        loopbacks = {name: f"10.255.0.{index + 1}" for index, name in enumerate(args.satellites)}
        for name, node in nodes.items():
            node.cmd("sysctl -qw net.ipv4.ip_forward=1")
            node.cmd(f"ip addr add {loopbacks[name]}/32 dev lo")

        for source in args.satellites:
            for destination in args.satellites:
                if source == destination:
                    continue
                next_hop = shortest_next_hop(source, destination, links)
                gateway_ip, interface = gateway[(source, next_hop)]
                nodes[source].cmd(f"ip route replace {loopbacks[destination]}/32 via {gateway_ip} dev {interface}")

        info("*** Routing tables\n")
        for name in args.satellites:
            info(f"[{name}]\n{nodes[name].cmd('ip route')}\n")
        first, last = args.satellites[0], args.satellites[-1]
        info(f"*** Testing {first} -> {last} ({loopbacks[last]})\n")
        info(nodes[first].cmd(f"ping -I {loopbacks[first]} -c 3 {loopbacks[last]}"))
        if not args.no_cli:
            info("*** Mininet CLI (type exit to stop)\n")
            CLI(net)
    finally:
        net.stop()


def main() -> None:
    args = parse_args()
    selected = set(args.satellites)
    positions = load_positions(args.sat_file, args.time, selected)
    links = load_links(args.link_file, args.time, selected)
    for destination in args.satellites[1:]:
        shortest_next_hop(args.satellites[0], destination, links)
    print_summary(args.time, args.satellites, positions, links)
    if not args.dry_run:
        run_mininet(args, links)


if __name__ == "__main__":
    main()
