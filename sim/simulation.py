from skyfield.api import load
from .manager import *
from .constellations import *
from .platforms import *
from .antenna import *
from .model import *
from .visualizer import Visualizer
import datetime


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

    def add_manager(self, manager: Manager) -> None:
        if manager.name in self.managers:
            if self.managers[manager.name] != manager:
                raise f"Manager '{manager.name}' already exists."
            return

        self.managers[manager.name] = manager

    def init_cycle(self) -> None:
        for manager in self.managers.values():
            for sat in manager.get_satellites():
                sat.tick(self.timer.step)
                sat.log()
            for plat in manager.platforms.values():
                plat.tick(self.timer.step)
                plat.log()

            manager.link_manager.init_cycle()

    def play(self) -> None:
        v = Visualizer(self)
        v.play()
