#!/usr/bin/env python3
"""Emulate link outages and recovery for all satellites across four planes."""

from __future__ import annotations

import argparse
import csv
import ipaddress
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from mininet.sat_topo import LinkRecord, shortest_next_hop

DEFAULT_SATELLITES = [f"sat{index}" for index in range(40)]
DEFAULT_GROUND_STATIONS = [f"gs{index}" for index in range(8)]
DEFAULT_NODES = DEFAULT_SATELLITES + DEFAULT_GROUND_STATIONS
LINK_FILE = Path("data/isl_links.csv")
GSL_FILE = Path("data/gsl_links.csv")


@dataclass(frozen=True)
class Snapshot:
    time_sec: int
    links: dict[tuple[str, str], LinkRecord]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a dynamic 40-satellite, 8-ground-station Mininet topology.")
    # parser.add_argument("--link-file", type=Path, default=Path("data/isl_links.csv"))
    parser.add_argument("--start-time", type=int, default=0)
    parser.add_argument(
        "--end-time",
        type=int,
        default=2220,
        help="Last orbital snapshot to emulate (default: 2220, when connectivity recovers).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.25,
        help="Wall-clock seconds between orbital snapshots (default: 0.25).",
    )
    parser.add_argument("--no-cli", action="store_true", help="Exit after replay instead of opening the CLI.")
    parser.add_argument("--dry-run", action="store_true", help="Show link transitions without Mininet.")
    return parser.parse_args()


def pair(src: str, dst: str) -> tuple[str, str]:
    return tuple(sorted((src, dst)))


def load_snapshots(
    path: Path | str,
    start_time: int,
    end_time: int,
    gsl_path: Path | str = GSL_FILE,
) -> list[Snapshot]:
    selected = set(DEFAULT_NODES)
    by_time: dict[int, dict[tuple[str, str], LinkRecord]] = defaultdict(dict)
    paths = [Path(path), Path(gsl_path)]
    for link_path in paths:
        with link_path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            required = {"time_sec", "src", "dst", "distance_m", "delay_ms", "bandwidth_mbps", "loss_pct"}
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"{link_path} missing columns: {', '.join(sorted(missing))}")
            for row in reader:
                time_sec = int(row["time_sec"])
                if not start_time <= time_sec <= end_time:
                    continue
                if row["src"] not in selected or row["dst"] not in selected:
                    continue
                link = LinkRecord(
                    row["src"],
                    row["dst"],
                    float(row["distance_m"]),
                    float(row["delay_ms"]),
                    float(row["bandwidth_mbps"]),
                    float(row["loss_pct"]),
                )
                by_time[time_sec][pair(link.src, link.dst)] = link

    snapshots = [Snapshot(time_sec, by_time[time_sec]) for time_sec in sorted(by_time)]
    if not snapshots:
        raise ValueError(f"No selected links found between t={start_time} and t={end_time}")
    return snapshots


def components(active_pairs: set[tuple[str, str]]) -> list[set[str]]:
    remaining = set(DEFAULT_NODES)
    result: list[set[str]] = []
    while remaining:
        component = {remaining.pop()}
        changed = True
        while changed:
            changed = False
            for src, dst in active_pairs:
                if src in component and dst not in component:
                    component.add(dst)
                    remaining.discard(dst)
                    changed = True
                if dst in component and src not in component:
                    component.add(src)
                    remaining.discard(src)
                    changed = True
        result.append(component)
    return sorted(result, key=lambda item: (-len(item), sorted(item)))


def transition_text(snapshot: Snapshot, previous: set[tuple[str, str]]) -> str | None:
    current = set(snapshot.links)
    link_up = sorted(current - previous)
    link_down = sorted(previous - current)
    if not link_up and not link_down:
        return None
    groups = components(current)
    lines = [f"t={snapshot.time_sec}s: {len(current)} active links, components={[len(g) for g in groups]}"]
    lines.extend(f"  UP   {src} <-> {dst}" for src, dst in link_up)
    lines.extend(f"  DOWN {src} <-> {dst}" for src, dst in link_down)
    return "\n".join(lines)


def dry_run(snapshots: list[Snapshot]) -> None:
    previous: set[tuple[str, str]] = set()
    for snapshot in snapshots:
        message = transition_text(snapshot, previous)
        if message:
            print(message)
        previous = set(snapshot.links)


def route_links(source: str, destination: str, links: list[LinkRecord]) -> list[LinkRecord]:
    """Keep ground stations as path endpoints rather than transit routers."""
    endpoints = {source, destination}
    return [
        link
        for link in links
        if not link.src.startswith("gs") or link.src in endpoints
        if not link.dst.startswith("gs") or link.dst in endpoints
    ]


def run_mininet(args: argparse.Namespace, snapshots: list[Snapshot]) -> None:
    try:
        from mininet.cli import CLI
        from mininet.link import TCLink
        from mininet.log import info, setLogLevel
        from mininet.net import Mininet
        from mininet.node import Host
    except ImportError as error:
        raise SystemExit("Mininet is not installed; install it or use --dry-run.") from error

    setLogLevel("output")
    net = Mininet(controller=None, host=Host, link=TCLink, autoSetMacs=True, build=False)
    nodes = {name: net.addHost(name, ip=None) for name in DEFAULT_NODES}
    all_pairs = sorted(set().union(*(snapshot.links.keys() for snapshot in snapshots)))
    first_record: dict[tuple[str, str], LinkRecord] = {}
    for snapshot in snapshots:
        for link_pair, record in snapshot.links.items():
            first_record.setdefault(link_pair, record)

    mn_links = {}
    gateways: dict[tuple[str, str], tuple[str, str]] = {}
    for index, link_pair in enumerate(all_pairs):
        src, dst = link_pair
        record = first_record[link_pair]
        subnet = ipaddress.IPv4Address("10.0.0.0") + index * 4
        src_ip, dst_ip = str(subnet + 1), str(subnet + 2)
        link = net.addLink(
            nodes[src],
            nodes[dst],
            cls=TCLink,
            params1={"ip": f"{src_ip}/30"},
            params2={"ip": f"{dst_ip}/30"},
            bw=record.bandwidth_mbps,
            delay=f"{record.delay_ms:.6f}ms",
            loss=record.loss_pct,
            max_queue_size=1000,
            use_tbf=True,
        )
        mn_links[link_pair] = link
        gateways[(src, dst)] = (dst_ip, link.intf1.name)
        gateways[(dst, src)] = (src_ip, link.intf2.name)

    net.build()
    net.start()
    loopbacks = {name: f"10.255.0.{index + 1}" for index, name in enumerate(DEFAULT_NODES)}
    previous: set[tuple[str, str]] = set(all_pairs)

    def refresh_routes(active_links: list[LinkRecord]) -> int:
        unreachable = 0
        for source in DEFAULT_NODES:
            for destination in DEFAULT_NODES:
                if source == destination:
                    continue
                nodes[source].cmd(f"ip route del {loopbacks[destination]}/32 2>/dev/null")
                try:
                    next_hop = shortest_next_hop(
                        source,
                        destination,
                        route_links(source, destination, active_links),
                    )
                except ValueError:
                    unreachable += 1
                    continue
                gateway_ip, interface = gateways[(source, next_hop)]
                nodes[source].cmd(f"ip route replace {loopbacks[destination]}/32 via {gateway_ip} dev {interface}")
        return unreachable

    try:
        for name, node in nodes.items():
            node.cmd("sysctl -qw net.ipv4.ip_forward=1")
            node.cmd(f"ip addr add {loopbacks[name]}/32 dev lo")

        for snapshot in snapshots:
            current = set(snapshot.links)
            changed = current != previous

            for link_pair in previous - current:
                net.configLinkStatus(*link_pair, "down")
            for link_pair in current:
                record = snapshot.links[link_pair]
                link = mn_links[link_pair]
                link.intf1.config(
                    bw=record.bandwidth_mbps,
                    delay=f"{record.delay_ms:.6f}ms",
                    loss=record.loss_pct,
                    max_queue_size=1000,
                    use_tbf=True,
                )
                link.intf2.config(
                    bw=record.bandwidth_mbps,
                    delay=f"{record.delay_ms:.6f}ms",
                    loss=record.loss_pct,
                    max_queue_size=1000,
                    use_tbf=True,
                )
            for link_pair in current - previous:
                net.configLinkStatus(*link_pair, "up")

            unreachable = refresh_routes(list(snapshot.links.values()))
            if changed or snapshot is snapshots[0]:
                message = transition_text(snapshot, previous if snapshot is not snapshots[0] else set())
                if message:
                    info(f"*** {message}\n")
                source, destination = DEFAULT_GROUND_STATIONS[0], DEFAULT_GROUND_STATIONS[-1]
                result = nodes[source].cmd(f"ping -I {loopbacks[source]} -c 1 -W 1 {loopbacks[destination]}")
                status = "reachable" if "1 received" in result else "unreachable"
                info(f"*** Probe {source} -> {destination}: {status}; unreachable ordered pairs={unreachable}\n")

            previous = current
            if args.interval > 0 and snapshot is not snapshots[-1]:
                time.sleep(args.interval)

        if not args.no_cli:
            info("*** Replay complete; current state remains available in the Mininet CLI\n")
            CLI(net)
    finally:
        net.stop()


def main() -> None:
    args = parse_args()
    if args.end_time < args.start_time:
        raise ValueError("--end-time must be greater than or equal to --start-time")
    if args.interval < 0:
        raise ValueError("--interval cannot be negative")
    snapshots = load_snapshots(LINK_FILE, args.start_time, args.end_time)
    if args.dry_run:
        dry_run(snapshots)
    else:
        run_mininet(args, snapshots)


if __name__ == "__main__":
    main()
