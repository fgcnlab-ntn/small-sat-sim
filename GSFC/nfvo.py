class NFVO:
    """Instantaneous VNF deployment using simulation-relative seconds."""

    def __init__(self, migration_threshold=0):
        if migration_threshold < 0:
            raise ValueError("migration_threshold must be non-negative")
        self.vsgs = {}
        self.sdn_controllers = []
        self.deployment_count = 0
        self.migration_count = 0
        self.migration_threshold = migration_threshold
        self.countdown_table = {}
        self.now = 0
        self._advertised_hosts = {}

    def register_vsg(self, vsg):
        self.vsgs[vsg.id] = vsg
        for controller in self.sdn_controllers:
            if hasattr(controller, "register_vsg"):
                controller.register_vsg(vsg)

    def register_sdn_controller(self, controller):
        if controller in self.sdn_controllers:
            return
        self.sdn_controllers.append(controller)
        if hasattr(controller, "register_vsg"):
            for vsg in self.vsgs.values():
                controller.register_vsg(vsg)
        for (vsg_id, vnf_type), host in self._advertised_hosts.items():
            controller.on_vnf_location_changed(
                vsg_id=vsg_id, vnf_type=vnf_type, old_host=None, new_host=host
            )

    def _record(self, vsg, vnf_type, status):
        host = vsg.get_vnf_host(vnf_type)
        leave_time = vsg.get_leave_time(host)
        self.countdown_table[vsg.id, vnf_type] = {
            "host": host,
            "leave_time": leave_time,
            "remaining": None if leave_time is None else max(0, leave_time - self.now),
            "status": status,
        }

    def update(self, *, now):
        if now < self.now:
            raise ValueError("simulation time must not move backwards")
        self.now = now
        for vsg in self.vsgs.values():
            for vnf_type in sorted(vsg.required_vnfs, key=repr):
                host = vsg.get_vnf_host(vnf_type)
                leave_time = vsg.get_leave_time(host)
                if host is not None and leave_time is not None and leave_time <= now:
                    vsg.remove_vnf(vnf_type)
                    host = None
                if host is not None and leave_time is not None and leave_time - now > self.migration_threshold:
                    self._record(vsg, vnf_type, "active")
                    self._notify(vsg.id, vnf_type, host)
                    continue
                candidates = [
                    sat for sat in vsg.satellites
                    if sat != host and vsg.get_leave_time(sat) is not None
                    and vsg.get_leave_time(sat) - now > self.migration_threshold
                ]
                if candidates:
                    # Stable tie-breaking for named/id-addressable satellites.
                    candidates.sort(key=lambda sat: str(getattr(sat, "id", getattr(sat, "name", repr(sat)))))
                    next_host = max(candidates, key=vsg.get_leave_time)
                    if host is None:
                        self.deploy_vnf(vsg.id, vnf_type, next_host)
                    else:
                        self.migrate_vnf(vsg.id, vnf_type, next_host)
                else:
                    self._record(vsg, vnf_type, "unavailable")
                    # Withdraw even a still-running instance when replacement fails,
                    # so SDN diverts traffic before its departure.
                    self._notify(vsg.id, vnf_type, None)
        # Also retry blocked flows after physical topology changes.
        for controller in self.sdn_controllers:
            if hasattr(controller, "refresh_flows"):
                controller.refresh_flows()

    def deploy_vnf(self, vsg_id, vnf_type, satellite):
        vsg = self.vsgs[vsg_id]
        leave_time = vsg.get_leave_time(satellite)
        if leave_time is None or leave_time <= self.now:
            raise ValueError("host must have a known future leave time")
        vsg.deploy_vnf(vnf_type, satellite)
        self.deployment_count += 1
        self._record(vsg, vnf_type, "active")
        self._notify(vsg_id, vnf_type, satellite)

    def migrate_vnf(self, vsg_id, vnf_type, new_satellite):
        vsg = self.vsgs[vsg_id]
        if vsg.get_vnf_host(vnf_type) == new_satellite:
            return
        self.deploy_vnf(vsg_id, vnf_type, new_satellite)
        self.migration_count += 1

    def _notify(self, vsg_id, vnf_type, new_host):
        key = (vsg_id, vnf_type)
        old_host = self._advertised_hosts.get(key)
        if key in self._advertised_hosts and old_host == new_host:
            return
        self._advertised_hosts[key] = new_host
        for controller in self.sdn_controllers:
            controller.on_vnf_location_changed(
                vsg_id=vsg_id, vnf_type=vnf_type,
                old_host=old_host, new_host=new_host,
            )
