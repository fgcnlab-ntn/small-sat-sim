"""CSV movement adapter; no orbital calculations or simulator dependencies."""
from __future__ import annotations
import csv
import math
from pathlib import Path
from collections.abc import Iterable
from typing import Protocol


def require_time(value: int, name: str, step: int = 1, positive: bool = False) -> None:
    if type(value) is not int or value < (1 if positive else 0) or value % step:
        raise ValueError(f'{name} must be an aligned {"positive" if positive else "non-negative"} integer')


class MovementInput(Protocol):
    """Interface for future precomputed ephemeris adapters (absolute seconds)."""
    def validate_step(self, step: int) -> None: ...
    def membership_at(self, now: int) -> dict[str, str | None]: ...
    def next_leave(self, satellite: str, vsg: str, now: int) -> float: ...
    def ingress_times(self, satellite: str, vsg: str, now: int) -> list[int]: ...


class CSVMovement:
    """Sparse change records; final membership persists indefinitely."""
    def __init__(self, records: Iterable[tuple[int, str, str | None]],
                 satellite_ids: Iterable[str], vsg_ids: Iterable[str], step: int = 1) -> None:
        require_time(step, 'step', positive=True)
        self.timelines: dict[str, list[tuple[int, str | None]]] = {s: [] for s in satellite_ids}
        valid_vsgs = set(vsg_ids)
        seen: set[tuple[int, str]] = set()
        for time, sat, vsg in records:
            require_time(time, 'movement time', step)
            if sat not in self.timelines or (vsg is not None and vsg not in valid_vsgs):
                raise ValueError('Unknown satellite/VSG in movement')
            if (time, sat) in seen:
                raise ValueError('Duplicate time/satellite movement')
            seen.add((time, sat))
            self.timelines[sat].append((time, vsg))
        for timeline in self.timelines.values():
            timeline.sort()

    def validate_step(self, step: int) -> None:
        """Reject trajectories that would be silently skipped by the runner."""
        require_time(step, "step", positive=True)
        for timeline in self.timelines.values():
            for time, _ in timeline:
                require_time(time, "movement time", step)

    @classmethod
    def from_csv(cls, path: str | Path, satellite_ids: Iterable[str],
                 vsg_ids: Iterable[str], step: int = 1) -> CSVMovement:
        with open(path, newline='', encoding='utf-8') as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != ['time', 'satellite', 'vsg']:
                raise ValueError('CSV header must be time,satellite,vsg')
            records = []
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError('Malformed movement CSV row')
                records.append((int(row['time']), row['satellite'].strip(), row['vsg'].strip() or None))
        return cls(records, satellite_ids, vsg_ids, step)

    def membership_at(self, now: int) -> dict[str, str | None]:
        result: dict[str, str | None] = {}
        for sat, timeline in sorted(self.timelines.items()):
            result[sat] = None
            for time, vsg in timeline:
                if time > now:
                    break
                result[sat] = vsg
        return result

    def next_leave(self, satellite: str, vsg: str, now: int) -> float:
        for time, destination in self.timelines[satellite]:
            if time > now and destination != vsg:
                return time
        return math.inf

    def ingress_times(self, satellite: str, vsg: str, now: int) -> list[int]:
        previous = None
        result = []
        for time, destination in self.timelines[satellite]:
            if time > now and destination == vsg and previous != vsg:
                result.append(time)
            previous = destination
        return result
