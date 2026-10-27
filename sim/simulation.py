from skyfield.api import load
from .manager import *
from .constellations import *
from .platforms import *

# from .visualizer import Visualizer
import datetime

import simpy
from .transfers import TransferNetwork


class Timer:
    ts = load.timescale()

    def __init__(self, start: datetime.datetime, stop: datetime.datetime, step: int = 1) -> None:
        # if start > stop:
        #     raise

        self.start = start
        self.stop = stop
        self.step = step

        self.index = 0
        self.now = self.start
        self.paused = False

    def __len__(self):
        duration = (self.stop - self.start).total_seconds()
        return max(0, int(duration // self.step))

    def __iter__(self):
        return self

    def __next__(self):
        if self.paused:
            return self.now

        self.now = self.start + datetime.timedelta(seconds=self.step * self.index)
        self.index += 1

        if (self.step > 0 and self.now < self.stop) or (self.step < 0 and self.now > self.stop):
            return self.now
        else:
            raise StopIteration

    def reset(self) -> None:
        self.index = 0
        self.now = self.start

    def next(self) -> bool:
        self.index += 1
        self.now = self.start + datetime.timedelta(seconds=self.step * self.index)
        return self.now < self.stop

    def get_time(self) -> datetime.datetime:
        return self.now

    def get_ts_time(self):
        return self.ts.from_datetime(self.get_time())


class Scenario:
    def __init__(self, start: datetime.datetime, stop: datetime.datetime, step: int = 1) -> None:
        self.timer = Timer(start=start, stop=stop, step=step)
        self.managers: dict[str, Manager] = {}
        self.env = simpy.Environment()
        self.transfer_networks: dict[str, TransferNetwork] = {}
        self._run_started = False

    def add_manager(self, manager: Manager, *, transfer_options=None) -> None:
        """Register a manager and its transfer engine on the shared environment."""
        if manager.scenario is not self:
            raise ValueError("manager must belong to this scenario")
        if manager.name in self.managers:
            if self.managers[manager.name] is not manager:
                raise ValueError(f"Manager '{manager.name}' already exists")
            return
        if self._run_started or self.env.now != 0 or self.timer.index != 0:
            raise ValueError("cannot add managers after simulation starts")
        options = dict(transfer_options or {})
        if options.keys() - {"queue_limit_transfers", "hop_limit", "link_down_policy", "retry_interval_s"}:
            raise ValueError("unsupported transfer options")
        network = TransferNetwork(manager.link_manager, env=self.env, **options)
        self.managers[manager.name] = manager
        self.transfer_networks[manager.name] = network

    def _init_manager_cycle(self, manager: Manager) -> None:
        # Advance each node once even if it is registered in both collections.
        nodes = dict.fromkeys([*manager.get_satellites(), *manager.get_platforms()])
        for node in nodes:
            node.tick(self.timer.step)
            node.log()
        manager.link_manager.init_cycle()
        for platform in manager.get_platforms():
            if isinstance(platform, GroundStation):
                for satellite in manager.get_satellites():
                    platform.connect(satellite)

    def init_cycle(self) -> None:
        """Update geometry and links without advancing the transfer environment."""
        for manager in self.managers.values():
            self._init_manager_cycle(manager)

