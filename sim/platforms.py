from typing import TYPE_CHECKING
from skyfield.framelib import itrs
from skyfield.sgp4lib import EarthSatellite
from skyfield.toposlib import GeographicPosition
from .utils import is_line_of_sight, is_line_of_sight_for_gs, distance, great_cycle_distance
from .link import Link
from .logger import ObjectLogger
from .dataset import Dataset
from .coordinate import Coordinate
import datetime
import uuid
import abc

if TYPE_CHECKING:
    from manager import Manager


class Platform(metaclass=abc.ABCMeta):
    def __init__(self, manager: "Manager", id: int, link_limit: int | None = None) -> None:
        self.uuid = uuid.uuid4()
        self.id = id

        self.manager = manager
        self.logger = ObjectLogger(self)
        self.links: dict["Platform", Link] = {}  # Outgoing links.
        self.incoming_links: dict["Platform", Link] = {}
        if link_limit is not None and (not isinstance(link_limit, int) or link_limit < 0):
            raise ValueError("link_limit must be a non-negative integer or None")
        self.link_limit = link_limit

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
        if isinstance(self, GroundStation) or isinstance(peer, GroundStation):
            kwargs.setdefault("deg", self.manager.link_manager.min_elevation_deg)
        if isinstance(self, GroundStation):
            return is_line_of_sight_for_gs(self.get_position(), peer.get_position(), **kwargs)[0] == 1
        if isinstance(peer, GroundStation):
            return is_line_of_sight_for_gs(peer.get_position(), self.get_position(), **kwargs)[0] == 1
        return is_line_of_sight(self.get_position(), peer.get_position(), **kwargs)[0] == 1

    def sort_by_distance(self, peers: list["Platform"], ascending: bool = True) -> list["Platform"]:
        distances = [self.get_distance(peer) for peer in peers]
        sorted_peers = [x for _, x in sorted(zip(distances, peers), reverse=not ascending)]
        return sorted_peers

    def get_link_limit(self) -> int | None:
        """Maximum number of neighbors, or None for unlimited connections."""
        return self.link_limit

    def get_link_remain(self) -> int | None:
        if self.link_limit is None:
            return None
        return max(0, self.link_limit - len(self.links.keys() | self.incoming_links.keys()))

    def connect(self, peer: "Platform", reverse_kwargs=None, **kwargs) -> bool:
        """Create independent links in both directions; preserve existing links."""
        return self.manager.link_manager.connect_pair(self, peer, reverse_kwargs=reverse_kwargs, **kwargs)

    def disconnect(self, peer: "Platform") -> bool:
        manager = self.manager.link_manager
        forward = manager.remove_link(self, peer)
        reverse = manager.remove_link(peer, self)
        return forward or reverse

    def tick(self, step: float = 1) -> None:
        """Hook for subclasses that advance node state each simulation step."""

    def is_connected(self, peer: "Platform") -> bool:
        return self.manager.link_manager.exist_link(self, peer)

    def log(self):
        self.logger.record(self.manager.scenario.timer.get_time(), self.get_position(Coordinate.ECEF))


class GroundStation(Platform, metaclass=abc.ABCMeta):
    def __init__(self, manager: "Manager", id: int, link_limit: int = None) -> None:
        super().__init__(manager, 100000 + id, link_limit)


class Wgs84GroundStation(GroundStation):
    def __init__(
        self,
        manager: "Manager",
        id: int,
        pos: GeographicPosition,
        name: str = "",
        link_limit: int = None,
    ) -> None:
        super().__init__(manager, id, link_limit)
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
    ) -> None:
        self.dataset = dataset
        self.dataset_id = dataset_id
        self.name = f"gs_{id}"

        super().__init__(manager, id, link_limit)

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
    ) -> None:
        manager.satellites.append(self)
        id = len(manager.satellites) - 1

        super().__init__(manager, id, link_limit)
        self.layer: int = layer

    def get_layer(self) -> int:
        return self.layer


class Sgp4Satellite(Satellite):
    def __init__(
        self,
        manager: "Manager",
        sat: EarthSatellite,
        layer: int = 0,
        link_limit: int = 4,
    ) -> None:
        self.instance = sat

        super().__init__(manager, layer, link_limit)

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
    ) -> None:
        self.dataset = dataset
        self.dataset_id = dataset_id

        super().__init__(manager, layer, link_limit)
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
