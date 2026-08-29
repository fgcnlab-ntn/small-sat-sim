import datetime
from typing import Iterable


class Logger:
    def __init__(self) -> None:
        pass


class ObjectLogger(Logger):
    def __init__(self, reference) -> None:
        self.reference = reference
        self.logs = {}

        self._highlight = False

    def highlight(self) -> None:
        self._highlight = True

    def record(self, t: datetime.datetime, data) -> None:
        ts = t.timestamp()
        self.logs[ts] = data


class RelationLogger(Logger):
    def __init__(self, reference, t: datetime.datetime) -> None:
        self.reference = reference
        self.init = t
        self.start = t
        self.stop = None

        self._highlight = False

    def highlight(self) -> None:
        self._highlight = True

    def begin(self, t: datetime.datetime) -> None:
        self.start = t

    def end(self, t: datetime.datetime) -> None:
        self.stop = t
