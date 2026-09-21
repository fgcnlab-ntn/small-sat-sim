"""Interval metrics and portable structured experiment exports."""
from __future__ import annotations
from collections import Counter
from dataclasses import asdict, dataclass
import csv
import json
import math
from pathlib import Path
from typing import Any
from .events import EventLog


@dataclass
class Interruption:
    kind: str
    entity: str
    vnf: str | None
    start: int
    end: int
    duration: int


def json_safe(value: Any) -> Any:
    """Use null for unbounded times instead of non-standard JSON Infinity."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_safe(v) for v in value]
    return value


class Results:
    """Measure service and flow outages independently over half-open intervals."""
    def __init__(self, events: EventLog) -> None:
        self.events = events
        self.interruptions: list[Interruption] = []
        self.samples: list[dict[str, Any]] = []
        self._open: dict[tuple[str, str, str | None], int] = {}
        self._previous: dict[tuple[str, str, str | None], bool] = {}

    def measure(self, now: int, kind: str, entity: str, vnf: str | None, available: bool) -> None:
        key = (kind, entity, vnf)
        previous = self._previous.get(key, True)
        self.samples.append(dict(timestamp=now, kind=kind, entity=entity, vnf=vnf, available=available))
        if not available and previous:
            self._open[key] = now
            self.events.emit(now, 'VNF_UNAVAILABLE' if kind == 'service' else 'FLOW_BLOCKED',
                             related_vsg=entity if kind == 'service' else None,
                             related_vnf=vnf, entity=entity)
        if available and not previous:
            self._close(key, now)
            self.events.emit(now, 'VNF_AVAILABLE' if kind == 'service' else 'FLOW_RECOVERED',
                             related_vsg=entity if kind == 'service' else None,
                             related_vnf=vnf, entity=entity)
        self._previous[key] = available

    def _close(self, key: tuple[str, str, str | None], end: int) -> None:
        start = self._open.pop(key)
        if end > start:
            self.interruptions.append(Interruption(*key, start, end, end - start))

    def finish(self, end: int) -> None:
        for key in list(self._open):
            self._close(key, end)

    def metrics(self) -> dict[str, Any]:
        counts = Counter(e.event_type for e in self.events.events)
        starts = [e for e in self.events.events if e.event_type == 'VNF_DEPLOYMENT_START']
        failures = Counter(e.details['reason'] for e in self.events.events
                           if e.event_type == 'VNF_DEPLOYMENT_FAILED')
        services = [r for r in self.interruptions if r.kind == 'service']
        flows = [r for r in self.interruptions if r.kind == 'flow']
        return {
            'total_vnf_deployments': len(starts),
            'proactive_vnf_deployments': sum(e.details['mode'] == 'proactive' for e in starts),
            'reactive_vnf_deployments': sum(e.details['mode'] == 'reactive' for e in starts),
            'failed_vnf_deployments': counts['VNF_DEPLOYMENT_FAILED'],
            'failed_vnf_deployments_by_reason': dict(sorted(failures.items())),
            'nfvo_to_sdn_notifications': counts['NFVO_NOTIFY_SDN'],
            'sdn_reroutes': counts['SDN_REROUTE'],
            'service_interruptions': len(services),
            'total_service_interruption_time': sum(r.duration for r in services),
            'flow_interruptions': len(flows),
            'total_flow_interruption_time': sum(r.duration for r in flows),
            'flow_path_changes': counts['FLOW_PATH_CHANGE'],
        }

    def export(self, directory: str | Path, deployments: list[Any]) -> None:
        """Export raw events, interval/sample tables, deployment history and metrics."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._csv(directory / 'events.csv', [asdict(e) for e in self.events.events],
                  ['timestamp','event_type','related_vsg','related_satellite','related_vnf','details','sequence'])
        self._csv(directory / 'interruptions.csv', [asdict(r) for r in self.interruptions],
                  ['kind','entity','vnf','start','end','duration'])
        self._csv(directory / 'samples.csv', self.samples,
                  ['timestamp','kind','entity','vnf','available'])
        jobs = [asdict(d) for d in deployments]
        self._csv(directory / 'deployments.csv', jobs,
                  ['deployment_id','related_vsg','related_satellite','related_vnf','mode','detection_time',
                   'deployment_start_time','scheduled_complete_time','satellite_leave_time',
                   'deployment_complete_time','status','failure_reason'])
        (directory / 'metrics.json').write_text(json.dumps(self.metrics(), indent=2, allow_nan=False) + '\n', encoding='utf-8')

    @staticmethod
    def _csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
        with path.open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                row = json_safe(row)
                writer.writerow({key: json.dumps(value, sort_keys=True, allow_nan=False)
                                 if isinstance(value, (dict, list)) else value for key, value in row.items()})
