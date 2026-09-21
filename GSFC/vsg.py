"""Fixed logical service containers, independent of physical links."""
from __future__ import annotations
from collections.abc import Iterable
from .models import Satellite, VNFType, validate_vnf


class VSG:
    """Logical switch whose availability derives from resident READY hosts."""

    def __init__(self, vsg_id: str, required_vnfs: Iterable[VNFType] = ()) -> None:
        if not vsg_id:
            raise ValueError("VSG ID cannot be empty")
        self.vsg_id = vsg_id
        self.required_vnfs = set(required_vnfs)
        for vnf in self.required_vnfs:
            validate_vnf(vnf)
        self.satellites: dict[str, Satellite] = {}
        self.neighbors: set[str] = set()

    def add_satellite(self, satellite: Satellite) -> None:
        satellite.enter_vsg(self)

    def remove_satellite(self, satellite: Satellite) -> None:
        if satellite.current_vsg is self:
            satellite.leave_vsg()

    def has_vnf(self, vnf: VNFType) -> bool:
        return bool(self.find_vnf_hosts(vnf))

    def find_vnf_hosts(self, vnf: VNFType) -> list[Satellite]:
        return [s for _, s in sorted(self.satellites.items()) if s.has_vnf(vnf)]

    def get_available_satellites(self) -> list[Satellite]:
        return [s for _, s in sorted(self.satellites.items()) if s.has_available_capacity()]
