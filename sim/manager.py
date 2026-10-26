from typing import TYPE_CHECKING, List
from .constellations import *
from .platforms import *
from .link import LinkManager
from .routing import *

if TYPE_CHECKING:
    from simulation import Scenario


class Manager:
    def __init__(
        self,
        scenario: "Scenario",
        name: str = "DefaultManager",
        routing_policy: RoutingPolicy = DijkstraRoutingPolicy(),
        link_config: dict | None = None,
    ) -> None:
        self.scenario = scenario
        self.name = name
        self.constellations: list[Constellation] = []
        self.satellites: list[Satellite] = []
        self.platforms = {}
        self.link_manager: LinkManager = LinkManager(self, routing_policy=routing_policy, link_config=link_config)

        self.datasets: list[Dataset] = []

    def get_name(self) -> str:
        return self.name

    def add_platform(self, label: str, platform: Platform) -> None:
        if label not in self.platforms:
            self.platforms[label] = platform
        else:
            raise

    def add_platforms(self, platforms: List[Platform]) -> None:
        for platform in platforms:
            label = platform.get_name()
            self.add_platform(label, platform)

    def load_gs_from_csv(
        self, file: str, platnum, start: datetime, step: int, **kwargs
    ) -> list[PrecomputedGroundStation]:
        dataset = build_dataset(file, platnum, start, step, identifier="gsid")
        new_gs = [PrecomputedGroundStation(self, gsid, dataset, gsid, **kwargs) for gsid in range(dataset.get_count())]
        self.add_platforms(new_gs)
        return new_gs

    def get_platform(self, label: str) -> Platform:
        return self.platforms[label]

    def get_platforms(self):
        return self.platforms.values()

    def add_constellation(self, constellation: Constellation) -> None:
        self.constellations.append(constellation)

    def get_satellites(self) -> List[Satellite]:
        return self.satellites
