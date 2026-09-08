from typing import TYPE_CHECKING
from skyfield.framelib import itrs
from skyfield.sgp4lib import EarthSatellite
from skyfield.toposlib import GeographicPosition
from .utils import is_line_of_sight, is_line_of_sight_for_gs, distance, great_cycle_distance
from .link import Link, LinkMode
from .logger import ObjectLogger
from .antenna import Antenna, Terminal, TerminalStatus
from .dataset import Dataset
from .coordinate import Coordinate
import datetime
import uuid
import abc

if TYPE_CHECKING:
    from manager import Manager


class Platform(metaclass=abc.ABCMeta):
    def __init__(
        self, manager: "Manager", id: int, link_limit: dict[LinkMode, int] = {}, terminal_rotate_speed: int = 10
    ) -> None:
        self.uuid = uuid.uuid4()
        self.id = id

        self.manager = manager
        self.logger = ObjectLogger(self)
        self.links: dict["Platform", Link] = {}
        self.link_terminals: dict[Link, Terminal] = {}

        if isinstance(link_limit, int):
            self.link_limit: dict[LinkMode, int] = {LinkMode.OPTICAL_MODE: link_limit}
        elif isinstance(link_limit, dict):
            self.link_limit: dict[LinkMode, int] = link_limit.copy()
        else:
            raise

        self.terminals: dict[LinkMode, list[Terminal]] = {
            LinkMode.OPTICAL_MODE: [
                Terminal(self, LinkMode.OPTICAL_MODE, rotate_speed=terminal_rotate_speed, index=i)
                for i in range(self.link_limit.get(LinkMode.OPTICAL_MODE, 0))
            ],
            LinkMode.RADIO_MODE: [
                Terminal(
                    self,
                    LinkMode.RADIO_MODE,
                    rotate_speed=-1,
                    index=(self.link_limit.get(LinkMode.OPTICAL_MODE, 0) + i),
                )
                for i in range(self.link_limit.get(LinkMode.RADIO_MODE, 0))
            ],
        }

        self.link_remain: dict[LinkMode, int] = self.link_limit.copy()

    def __hash__(self):
        return hash(self.uuid)

    def __lt__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() < other.__hash__()
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() <= other.__hash__()
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() > other.__hash__()
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() >= other.__hash__()
        return NotImplemented

    def __eq__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() == other.__hash__()
        return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Platform):
            return self.__hash__() != other.__hash__()
        return NotImplemented

    @abc.abstractmethod
    def get_name(self) -> str:
        return NotImplemented

    @abc.abstractmethod
    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        return NotImplemented

    def get_distance(self, peer: "Platform") -> float:
        return distance(self.get_position(), peer.get_position())

    def get_great_cycle_distance(self, peer: "Platform") -> float:
        return great_cycle_distance(self.get_position(), peer.get_position())

    def is_visible(self, peer: "Platform", **kwargs) -> bool:
        if isinstance(self, GroundStation):
            return is_line_of_sight_for_gs(self.get_position(), peer.get_position(), **kwargs)[0] == 1
        if isinstance(peer, GroundStation):
            return is_line_of_sight_for_gs(peer.get_position(), self.get_position(), **kwargs)[0] == 1
        return is_line_of_sight(self.get_position(), peer.get_position(), **kwargs)[0] == 1

    def sort_by_distance(self, peers: list["Platform"], ascending: bool = True) -> list["Platform"]:
        distances = [self.get_distance(peer) for peer in peers]
        sorted_peers = [x for _, x in sorted(zip(distances, peers), reverse=not ascending)]
        return sorted_peers

    def get_link_limit(self, mode: LinkMode = LinkMode.OPTICAL_MODE) -> int:
        return self.link_limit.get(mode, 0)

    def get_link_remain(self, mode: LinkMode = LinkMode.OPTICAL_MODE) -> int:
        return self.link_remain.get(mode, 0)

    def tick(self, step: float = 1) -> None:
        for lg in self.terminals.values():
            for g in lg:
                g.tick(step)

    def is_connected(self, peer: "Platform") -> bool:
        return self.manager.link_manager.exist_link_between_platforms(self, peer)

    def log(self):
        self.logger.record(self.manager.scenario.timer.get_time(), self.get_position(Coordinate.ECEF))


class GroundStation(Platform, metaclass=abc.ABCMeta):
    def __init__(
        self, manager: "Manager", id: int, link_limit: int = None, TXAntennaModel=None, RXAntennaModel=None
    ) -> None:
        if link_limit is None:
            link_limit = len(manager.get_satellites())
        super().__init__(manager, 100000 + id, link_limit)
        from .antenna import Antenna

        self.antenna = Antenna(self, TXAntennaModel, RXAntennaModel)


class Wgs84GroundStation(GroundStation):
    def __init__(
        self,
        manager: "Manager",
        id: int,
        pos: GeographicPosition,
        name: str = "",
        link_limit: int = None,
        TXAntennaModel=None,
        RXAntennaModel=None,
    ) -> None:
        super().__init__(manager, id, link_limit, TXAntennaModel, RXAntennaModel)
        self.name = name
        self.instance = pos

    def get_name(self) -> str:
        return self.name

    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        if coordinate is Coordinate.ECI:
            return self.instance.at(self.manager.scenario.timer.get_ts_time()).position.m
        elif coordinate is Coordinate.ECEF:
            return self.instance.at(self.manager.scenario.timer.get_ts_time()).frame_xyz(itrs).m


class PrecomputedGroundStation(GroundStation):
    def __init__(
        self,
        manager: "Manager",
        id: int,
        dataset: Dataset,
        dataset_id: int,
        link_limit: int = None,
        TXAntennaModel=None,
        RXAntennaModel=None,
    ) -> None:
        self.dataset = dataset
        self.dataset_id = dataset_id
        self.name = f"gs_{id}"

        super().__init__(manager, id, link_limit, TXAntennaModel, RXAntennaModel)

    def get_name(self) -> str:
        return self.name

    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        return self.dataset.get_position(self.dataset_id, self.manager.scenario.timer.get_time(), coordinate)


class Satellite(Platform, metaclass=abc.ABCMeta):
    def __init__(
        self,
        manager: "Manager",
        layer: int = 0,
        link_limit: int = 4,
        terminal_rotate_speed: int = 10,
        TXAntennaModel=None,
        RXAntennaModel=None,
    ) -> None:
        manager.satellites.append(self)
        id = len(manager.satellites) - 1

        super().__init__(manager, id, link_limit, terminal_rotate_speed)
        self.layer: int = layer

        self.antennas = {}
        self.antennas["default"] = Antenna(self, TXAntennaModel, RXAntennaModel)

    def get_layer(self) -> int:
        return self.layer

    def add_antenna(self, name, antenna: Antenna) -> bool:
        if name in self.antennas:
            if antenna == self.antennas[name]:
                return True
            else:
                raise

        self.antennas[name] = antenna
        return True


class Sgp4Satellite(Satellite):
    def __init__(
        self,
        manager: "Manager",
        sat: EarthSatellite,
        layer: int = 0,
        link_limit: int = 4,
        terminal_rotate_speed: int = 10,
        TXAntennaModel=None,
        RXAntennaModel=None,
    ) -> None:
        self.instance = sat

        super().__init__(manager, layer, link_limit, terminal_rotate_speed, TXAntennaModel, RXAntennaModel)

    def get_name(self) -> str:
        return self.instance.name

    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        if coordinate is Coordinate.ECI:
            return self.instance.at(self.manager.scenario.timer.get_ts_time()).position.m
        elif coordinate is Coordinate.ECEF:
            return self.instance.at(self.manager.scenario.timer.get_ts_time()).frame_xyz(itrs).m


class PrecomputedSatellite(Satellite):
    def __init__(
        self,
        manager: "Manager",
        dataset: Dataset,
        dataset_id: int,
        layer: int = 0,
        link_limit: int = 4,
        terminal_rotate_speed: int = 10,
        TXAntennaModel=None,
        RXAntennaModel=None,
    ) -> None:
        self.dataset = dataset
        self.dataset_id = dataset_id

        super().__init__(manager, layer, link_limit, terminal_rotate_speed, TXAntennaModel, RXAntennaModel)
        self.name = f"sat_{self.id}"

    def get_name(self) -> str:
        return self.name

    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        return self.dataset.get_position(self.dataset_id, self.manager.scenario.timer.get_time(), coordinate)

    def get_position_by_timedelta(self, coordinate: Coordinate = Coordinate.ECI, timedelta: datetime.timedelta = None):
        if time is None:
            time = self.manager.scenario.timer.get_time()
        else:
            time = self.manager.scenario.timer.get_time() + timedelta

        return self.dataset.get_position(self.dataset_id, time, coordinate)

    def get_velocity(self, coordinate: Coordinate = Coordinate.ECI):
        return self.dataset.get_velocity(self.dataset_id, self.manager.scenario.timer.get_time(), coordinate)

    def get_velocity_by_timedelta(self, coordinate: Coordinate = Coordinate.ECI, timedelta: datetime.timedelta = None):
        if timedelta is None:
            time = self.manager.scenario.timer.get_time()
        else:
            time = self.manager.scenario.timer.get_time() + timedelta
        return self.dataset.get_velocity(self.dataset_id, time, coordinate)
