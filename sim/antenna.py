from typing import TYPE_CHECKING
import datetime
import abc
import enum
import uuid
import numpy as np
import numpy.typing as npt
from .utils import normalize, vector_angle, rotate_towards, rotated_normal
from .coordinate import Coordinate
from .link import LinkMode

if TYPE_CHECKING:
    from platforms import Platform
    from link import Link


class AntennaModel(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    def gain(self, psi: float) -> float:
        return NotImplemented


class Antenna:
    def __init__(self, platform: "Platform", TXModel: AntennaModel, RXModel: AntennaModel) -> None:
        self.TXModel: AntennaModel = TXModel
        self.RXModel: AntennaModel = RXModel
        self.carrier: "Platform" = platform
        self.normal = np.array([0.0, 0.0, 0.0])

    def point_at(self, point: npt.NDArray[3]) -> None:
        self.normal = point - self.carrier.get_position()

    def tx_gain(self, point: npt.NDArray[3]) -> float:
        u = self.normal
        v = point - self.carrier.get_position()

        psi = vector_angle(u, v)
        return self.TXModel.gain(psi)

    def rx_gain(self, point: npt.NDArray[3]) -> float:
        u = self.normal
        v = point - self.carrier.get_position()

        psi = vector_angle(u, v)
        return self.RXModel.gain(psi)

    def get_tx_model(self) -> AntennaModel:
        return self.TXModel

    def get_rx_model(self) -> AntennaModel:
        return self.RXModel


class TerminalStatus(enum.Enum):
    IDLE = enum.auto()
    BUSY = enum.auto()
    ESTABLISHED = enum.auto()


class Terminal:
    def __init__(
        self, platform: "Platform", mode: LinkMode, index=-1, normal: npt.NDArray[3] = None, rotate_speed: float = -1.0
    ) -> None:
        self.carrier: "Platform" = platform
        self.mode: LinkMode = mode
        self.uuid = uuid.uuid4()

        self.id = (platform.id, index)
        # self.tracked: 'Platform' = None

        if normal is not None:
            self.normal: npt.NDArray[3] = normalize(normal)
        else:
            self.normal: npt.NDArray[3] = normalize(np.array([0.0, 0.0, 0.0]) - self.carrier.get_position())

        self.rotate_speed: float = rotate_speed
        self.setup_remain_time: float = 0.0
        self.peer: Terminal = None
        self.status: TerminalStatus = TerminalStatus.IDLE

        self.target_normal = self.normal

        self.antenna: Antenna = None

    def __hash__(self):
        return hash(self.uuid)

    def __lt__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() < other.__hash__()
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() <= other.__hash__()
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() > other.__hash__()
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() >= other.__hash__()
        return NotImplemented

    def __eq__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() == other.__hash__()
        return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Terminal):
            return self.__hash__() != other.__hash__()
        return NotImplemented

    def is_idle(self) -> bool:
        return self.status == TerminalStatus.IDLE

    def is_ready(self) -> bool:
        return self.status == TerminalStatus.ESTABLISHED

    def _connect(self, peer: "Terminal", link: "Link"):
        self.status = TerminalStatus.BUSY
        self.peer = peer

        self.point_at(peer.get_position())

    def connect(self, peer: "Terminal", force=False, **kwargs) -> bool:
        if not force and (not self.is_idle() or not peer.is_idle()):
            print(f"Reject establish link between {self.id}({self.status}) and {peer.id}({peer.status}).")
            return False

        return self.carrier.manager.link_manager.add_link(self, peer, **kwargs)

    def _disconnect(self):
        self.status = TerminalStatus.IDLE
        self.peer = None

    def disconnect(self) -> bool:
        if self.status == TerminalStatus.IDLE or self.peer is None:
            return True
        return self.carrier.manager.link_manager.remove_link(self, self.peer)

    def get_position(self, coordinate: Coordinate = Coordinate.ECI):
        return self.carrier.get_position(coordinate)

    def tick(self, step: float = 1.0) -> None:
        if self.status != TerminalStatus.IDLE:
            try:
                v_prev = self.carrier.get_velocity_by_timedelta(timedelta=datetime.timedelta(seconds=-step))
                v = self.carrier.get_velocity()

                self.normal = rotated_normal(self.normal, v_prev, v)
                self.target_normal = rotated_normal(self.target_normal, v_prev, v)
            except:
                # print(f"Error between {self.id} and {self.peer.id}")
                pass

            if not np.allclose(self.normal, self.target_normal):
                # print(self.normal,  self.target_normal)
                self.normal = rotate_towards(self.normal, self.target_normal, self.rotate_speed * step)

            if self.status == TerminalStatus.BUSY and np.allclose(self.normal, self.target_normal):
                self.status = TerminalStatus.ESTABLISHED

        # if self.setup_remain_time > 0:
        #     self.setup_remain_time = max(self.setup_remain_time - step, 0)

        # if self.status == TerminalStatus.BUSY and self.setup_remain_time == 0:
        #     self.status = TerminalStatus.ESTABLISHED

    def get_angle(self, point: npt.NDArray[3]) -> None:
        v = point - self.carrier.get_position()
        return vector_angle(self.normal, v)

    def get_rotate_time(self, point: npt.NDArray[3]):
        old_normal = self.normal
        new_normal = normalize(point - self.carrier.get_position())
        if np.all(new_normal == 0):
            return 0

        if self.rotate_speed > 0:
            return vector_angle(old_normal, new_normal) / self.rotate_speed
        return 0

    def point_at(self, point: npt.NDArray[3], reset: bool = False) -> None:
        new_normal = normalize(point - self.carrier.get_position())
        if np.all(new_normal == 0):
            self.setup_remain_time = 0
            self.status = TerminalStatus.ESTABLISHED
            return

        if self.rotate_speed > 0 and not reset:
            # print(vector_angle(old_normal, new_normal))
            self.setup_remain_time = self.get_rotate_time(point)
            if self.setup_remain_time > 0:
                self.status = TerminalStatus.BUSY
            else:
                self.status = TerminalStatus.ESTABLISHED
        else:
            self.setup_remain_time = 0
            self.status = TerminalStatus.ESTABLISHED

            self.normal = new_normal

        self.target_normal = new_normal
