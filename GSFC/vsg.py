from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sim.platforms import Satellite


class VSG:
    """Logical node with independently tracked service requirements and hosts."""

    def __init__(self, vsg_id, required_vnfs=()):
        self.id = vsg_id
        self.satellites = set()
        self.required_vnfs = set(required_vnfs)
        self.vnf_hosts = {}
        self.leave_times = {}
        self.resolution_table = {}

    def add_satellite(self, satellite: "Satellite"):
        self.satellites.add(satellite)
        # Each satellite owns a separate snapshot of the controller's directory.
        satellite.vnf_resolution_table = dict(self.resolution_table)

    def remove_satellite(self, satellite: "Satellite"):
        self.satellites.discard(satellite)
        self.leave_times.pop(satellite, None)
        satellite.vnf_resolution_table = {}
        for vnf_type, host in list(self.vnf_hosts.items()):
            if host == satellite:
                del self.vnf_hosts[vnf_type]

    def set_leave_time(self, satellite: "Satellite", leave_time):
        if satellite not in self.satellites:
            raise ValueError(f"{satellite} does not belong to VSG {self.id}")
        self.leave_times[satellite] = leave_time

    def get_leave_time(self, satellite):
        return self.leave_times.get(satellite)

    def contains(self, satellite):
        return satellite in self.satellites

    def deploy_vnf(self, vnf_type, satellite):
        if satellite not in self.satellites:
            raise ValueError(f"{satellite} does not belong to VSG {self.id}")
        self.required_vnfs.add(vnf_type)
        self.vnf_hosts[vnf_type] = satellite

    def remove_vnf(self, vnf_type):
        """Remove an instance, preserving its requirement for NFVO recovery."""
        self.vnf_hosts.pop(vnf_type, None)

    def get_vnf_host(self, vnf_type):
        return self.vnf_hosts.get(vnf_type)

    def has_vnf(self, vnf_type):
        return vnf_type in self.vnf_hosts

    def available_vnfs(self):
        return set(self.vnf_hosts)

    def publish_resolution_table(self, table):
        self.resolution_table = dict(table)
        for satellite in self.satellites:
            satellite.vnf_resolution_table = dict(table)

    def __repr__(self):
        return f"VSG(id={self.id})"
