from typing import TYPE_CHECKING
from io import BytesIO
from typing_extensions import Self
from .platforms import Satellite, Sgp4Satellite, PrecomputedSatellite
from .dataset import build_dataset
from .utils import generate_tle
from sgp4.api import Satrec, WGS72
from skyfield.api import load
from skyfield.iokit import parse_tle_file
from skyfield.sgp4lib import EarthSatellite
from datetime import datetime, timezone
import numpy as np

ts = load.timescale()

if TYPE_CHECKING:
    from .manager import Manager


def orbit_period(radius) -> float:
    return 2 * np.pi * np.sqrt(np.power(radius / 1000, 3) / 398600.4418)


def satgen(
    satnum,
    eccentricity=0,
    inclination=0,
    rightAscensionOfAscendingNode=0,
    argumentOfPeriapsis=0,
    trueAnomaly=0,
    period=2 * 60 * 60,
    time=datetime.now(timezone.utc),
) -> EarthSatellite:

    epoch = (time - datetime(1949, 12, 31, 0, 0, 0, tzinfo=timezone.utc)).days

    satrec = Satrec()
    satrec.sgp4init(
        WGS72,  # gravity model
        "i",  # 'a' = old AFSPC mode, 'i' = improved mode
        satnum,  # satnum: Satellite number
        epoch,  # epoch: days since 1949 December 31 00:00 UT
        0.0,  # bstar: drag coefficient (/earth radii)
        0.0,  # ndot: ballistic coefficient (radians/minute^2)
        0.0,  # nddot: second derivative of mean motion (radians/minute^3)
        eccentricity,  # ecco: eccentricity
        np.deg2rad(argumentOfPeriapsis),  # argpo: argument of perigee (radians)
        np.deg2rad(inclination),  # inclo: inclination (radians)
        np.deg2rad(trueAnomaly),  # mo: mean anomaly (radians)
        2 * np.pi / (period / 60),  # no_kozai: mean motion (radians/minute)
        np.deg2rad(rightAscensionOfAscendingNode),  # nodeo: right ascension of ascending node (radians)
    )
    return EarthSatellite.from_satrec(satrec, ts)


class Constellation:
    def __init__(self, manager: "Manager") -> None:
        self.manager = manager
        self.satellites: list[Satellite] = []

    def load_earth_satellite(self, sats: list[EarthSatellite], **kwargs) -> Self:
        new_sats = [Sgp4Satellite(self.manager, sat, **kwargs) for sat in sats]
        self.satellites.extend(new_sats)
        print("Loaded", len(new_sats), "satellites.")

        return self

    def load_from_tle(self, file: str, **kwargs) -> Self:
        """Generate TLEs from a constellation config at the simulation start time."""
        timer = self.manager.scenario.timer
        tle = generate_tle(file, epoch=timer.start)
        with BytesIO(tle.encode("ascii")) as f:
            sats = list(parse_tle_file(f, timer.ts))
        self.load_earth_satellite(sats, **kwargs)
        self.manager.add_constellation(self)
        return self

    def load_from_csv(self, file: str, satnum, start: datetime, step: int, **kwargs) -> Self:
        self.dataset = build_dataset(file, satnum, start, step)
        self.manager.add_constellation(self)
        new_sats = [
            PrecomputedSatellite(self.manager, self.dataset, satid, **kwargs)
            for satid in range(self.dataset.get_count())
        ]
        self.satellites.extend(new_sats)
        self.manager.datasets.append(self.dataset)

        return self

    def load_from_tle_file(self, file: str, **kwargs) -> Self:
        """Read an existing TLE file without generating or modifying orbital data."""
        with open(file, "rb") as stream:
            sats = list(parse_tle_file(stream, self.manager.scenario.timer.ts))
        if not sats:
            raise ValueError(f"No satellites found in TLE file: {file}")
        self.load_earth_satellite(sats, **kwargs)
        self.manager.add_constellation(self)
        return self

    def get_satellites(self) -> list[Satellite]:
        return self.satellites


class WalkerDelta(Constellation):
    def __init__(
        self,
        manager: "Manager",
        radius,
        inclination,
        totalSatellites,
        geometryPlanes,
        phasing,
        argumentOfLatitude=0,
        **kwargs
    ) -> None:
        super().__init__(manager)

        self.radius = radius
        self.inclination = inclination
        self.totalSatellites = totalSatellites
        self.geometryPlanes = geometryPlanes
        self.phasing = phasing
        self.argumentOfLatitude = argumentOfLatitude

        period = orbit_period(radius)  # in second

        if totalSatellites % geometryPlanes != 0:
            raise
        satellitesPerPlane = int(totalSatellites / geometryPlanes)

        sats = []
        satnum = 0
        for plane in range(geometryPlanes):
            for i in range(satellitesPerPlane):
                sat = satgen(
                    satnum=satnum,
                    eccentricity=0,
                    inclination=inclination,
                    rightAscensionOfAscendingNode=plane * (360 / geometryPlanes),
                    argumentOfPeriapsis=0,
                    trueAnomaly=i * (360 / satellitesPerPlane) + argumentOfLatitude,
                    period=period,
                )
                sats.append(sat)
                satnum += 1

        self.load_earth_satellite(sats, **kwargs)

    def build_grid_links(self):
        satellitesPerPlane = int(self.totalSatellites / self.geometryPlanes)

        # intra-plane isl
        for plane in range(self.geometryPlanes):
            for i in range(satellitesPerPlane):
                if i == satellitesPerPlane - 1:
                    self.satellites[plane * satellitesPerPlane + i].connect(
                        self.satellites[plane * satellitesPerPlane]
                    )
                else:
                    self.satellites[plane * satellitesPerPlane + i].connect(
                        self.satellites[plane * satellitesPerPlane + i + 1]
                    )

        # inter-plane isl
        for plane in range(self.geometryPlanes):
            for i in range(satellitesPerPlane):
                if plane == self.geometryPlanes - 1:
                    if i == satellitesPerPlane - 1:
                        self.satellites[plane * satellitesPerPlane + i].connect(
                            self.satellites[0]
                        )
                    else:
                        self.satellites[plane * satellitesPerPlane + i].connect(
                            self.satellites[i + 1]
                        )
                else:
                    self.satellites[plane * satellitesPerPlane + i].connect(
                        self.satellites[(plane + 1) * satellitesPerPlane + i]
                    )
