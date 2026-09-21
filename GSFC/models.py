"""Dependency-free physical satellite state shared with the orbital simulator."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .vsg import VSG

VNFType = Literal["FW", "NAT", "IDS"]
VNF_TYPES = frozenset({"FW", "NAT", "IDS"})


def validate_vnf(vnf: str) -> None:
    if vnf not in VNF_TYPES:
        raise ValueError(f"Unknown VNF: {vnf}")


class Satellite:
    """Physical host; READY instances and reserved slots travel separately."""

    def __init__(self, sat_id: str, vnf_capacity: int = 1) -> None:
        if not sat_id or type(vnf_capacity) is not int or vnf_capacity < 0:
            raise ValueError("Satellite needs an ID and non-negative integer capacity")
        self.sat_id = sat_id
        self.vnf_capacity = vnf_capacity
        self.current_vsg: VSG | None = None
        self.vnfs: set[VNFType] = set()
        self.reservations: set[VNFType] = set()
        self.position: tuple[float, float, float] | None = None

    def enter_vsg(self, vsg: VSG) -> None:
        """Atomically update both membership views."""
        if self.current_vsg is vsg:
            return
        existing = vsg.satellites.get(self.sat_id)
        if existing is not None and existing is not self:
            raise ValueError(f"Duplicate satellite ID: {self.sat_id}")
        self.leave_vsg()
        self.current_vsg = vsg
        vsg.satellites[self.sat_id] = self

    def leave_vsg(self) -> None:
        if self.current_vsg is not None:
            self.current_vsg.satellites.pop(self.sat_id)
            self.current_vsg = None

    def has_vnf(self, vnf: VNFType) -> bool:
        return vnf in self.vnfs

    def has_available_capacity(self) -> bool:
        return len(self.vnfs) + len(self.reservations) < self.vnf_capacity

    def reserve_vnf(self, vnf: VNFType) -> None:
        """Reserve deployment capacity without advertising a READY service."""
        validate_vnf(vnf)
        if vnf in self.vnfs or vnf in self.reservations or not self.has_available_capacity():
            raise ValueError("VNF already present/pending or capacity exhausted")
        self.reservations.add(vnf)

    def deploy_vnf(self, vnf: VNFType) -> None:
        """Mark an instance READY (bootstrap or scheduled completion only)."""
        validate_vnf(vnf)
        if vnf in self.vnfs:
            return
        if vnf not in self.reservations and not self.has_available_capacity():
            raise ValueError("VNF capacity exhausted")
        self.reservations.discard(vnf)
        self.vnfs.add(vnf)

    def remove_vnf(self, vnf: VNFType) -> None:
        self.vnfs.discard(vnf)
        self.reservations.discard(vnf)


@dataclass
class Flow:
    """Logical route and explicit ordered service execution locations."""
    flow_id: str
    src: str
    dst: str
    sfc: list[VNFType] = field(default_factory=list)
    path: list[str] = field(default_factory=list)
    placement: list[tuple[VNFType, str]] = field(default_factory=list)
    status: Literal["active", "blocked"] = "blocked"

    def __post_init__(self) -> None:
        for vnf in self.sfc:
            validate_vnf(vnf)
