import math


class NFVO:
    """VNF lifecycle in simulation seconds; delayed deployment is opt-in."""

    def __init__(self, migration_threshold=0, migration_duration=0, distinct_hosts=False):
        if any(not math.isfinite(v) or v < 0 for v in (migration_threshold, migration_duration)):
            raise ValueError("migration times must be finite and non-negative")
        self.vsgs = {}
        self.sdn_controllers = []
        self.deployment_count = 0
        self.migration_count = 0
        self.migration_threshold = migration_threshold
        self.migration_duration = migration_duration
        self.distinct_hosts = distinct_hosts
        self.countdown_table = {}
        self.pending_deployments = {}
        self.instance_versions = {}
        self.events = []
        self.now = 0
        self._advertised_hosts = {}
        self._instances = {}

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

    def _event(self, kind, key, host=None, **details):
        self.events.append({"time_sec": self.now, "event": kind,
                            "vsg_id": key[0], "vnf_type": key[1],
                            "host": getattr(host, "id", getattr(host, "name", None)), **details})

    def _record(self, vsg, vnf_type, status):
        host = vsg.get_vnf_host(vnf_type)
        leave_time = vsg.get_leave_time(host)
        row = {
            "host": host, "leave_time": leave_time,
            "remaining": None if leave_time is None else max(0, leave_time - self.now),
            "status": status,
        }
        pending = self.pending_deployments.get((vsg.id, vnf_type))
        if pending:
            row.update(pending_host=pending["host"], ready_at=pending["ready_at"])
        self.countdown_table[vsg.id, vnf_type] = row

    def initialize(self, *, now=0):
        """Pre-establish initial instances; subsequent deployments take duration."""
        if self.countdown_table or self.pending_deployments:
            raise ValueError("initialize must precede lifecycle updates")
        self._update(now=now, initial=True)

    def update(self, *, now):
        self._update(now=now, initial=False)

    def _free_host(self, vsg, host, key):
        if not self.distinct_hosts:
            return True
        return (host not in vsg.vnf_hosts.values()
                and not any(p["host"] == host for k, p in self.pending_deployments.items() if k != key))

    def _update(self, *, now, initial):
        if not math.isfinite(now) or now < self.now:
            raise ValueError("simulation time must be finite and must not move backwards")
        self.now = now
        # Remove departed instances and cancel invalid reservations before any
        # VSG selects hosts, so results do not depend on domain iteration order.
        for key, host in list(self._instances.items()):
            vsg = self.vsgs[key[0]]
            leave = vsg.get_leave_time(host)
            if (vsg.get_vnf_host(key[1]) != host or host not in vsg.satellites
                    or leave is None or leave <= now):
                if vsg.get_vnf_host(key[1]) == host:
                    vsg.remove_vnf(key[1])
                del self._instances[key]
                self._event("instance_removed", key, host)
                self._notify(*key, None)
        for key, pending in list(self.pending_deployments.items()):
            vsg = self.vsgs[key[0]]
            host = pending["host"]
            leave = vsg.get_leave_time(host)
            if host not in vsg.satellites or leave is None or leave <= max(now, pending["ready_at"]):
                del self.pending_deployments[key]
                self._event("deployment_cancelled", key, host)
            elif pending["ready_at"] <= now:
                del self.pending_deployments[key]
                self._commit(*key, host, migration=pending["migration"])

        for vsg in self.vsgs.values():
            for vnf_type in sorted(vsg.required_vnfs, key=repr):
                key = (vsg.id, vnf_type)
                host = vsg.get_vnf_host(vnf_type)
                leave = vsg.get_leave_time(host)
                if host is not None and (host not in vsg.satellites or leave is None or leave <= now):
                    vsg.remove_vnf(vnf_type)
                    host = None
                if key in self.pending_deployments:
                    self._record(vsg, vnf_type, "migrating" if host is not None else "deploying")
                    self._notify(*key, host)
                    continue
                if host is not None and leave - now > self.migration_threshold:
                    self._record(vsg, vnf_type, "active")
                    self._notify(*key, host)
                    continue
                # Keep the old zero-duration candidate policy for compatibility.
                margin = 0 if initial else (self.migration_duration or self.migration_threshold)
                candidates = [sat for sat in vsg.satellites
                              if sat != host and vsg.get_leave_time(sat) is not None
                              and vsg.get_leave_time(sat) > now + margin
                              and self._free_host(vsg, sat, key)]
                candidates.sort(key=lambda sat: (getattr(sat, "id", 0), str(getattr(sat, "name", ""))))
                if candidates:
                    target = max(candidates, key=vsg.get_leave_time)
                    if initial or self.migration_duration == 0:
                        self._commit(*key, target, migration=host is not None)
                    else:
                        self.pending_deployments[key] = {
                            "host": target, "ready_at": now + self.migration_duration,
                            "migration": host is not None,
                        }
                        self._event("migration_started" if host is not None else "deployment_started",
                                    key, target, ready_at=now + self.migration_duration)
                        self._record(vsg, vnf_type, "migrating" if host is not None else "deploying")
                        self._notify(*key, host)
                else:
                    previous = self.countdown_table.get(key, {}).get("status")
                    self._record(vsg, vnf_type, "unavailable")
                    if previous != "unavailable":
                        self._event("unavailable", key, host)
                    self._notify(*key, None)
        for controller in self.sdn_controllers:
            if hasattr(controller, "refresh_flows"):
                controller.refresh_flows()

    def _commit(self, vsg_id, vnf_type, satellite, *, migration=False):
        vsg = self.vsgs[vsg_id]
        key = (vsg_id, vnf_type)
        leave = vsg.get_leave_time(satellite)
        if leave is None or leave <= self.now:
            raise ValueError("host must have a known future leave time")
        if self.distinct_hosts and any(host == satellite and kind != vnf_type for kind, host in vsg.vnf_hosts.items()):
            raise ValueError("different VNFs require distinct hosts")
        vsg.deploy_vnf(vnf_type, satellite)
        self._instances[key] = satellite
        self.instance_versions[key] = self.instance_versions.get(key, 0) + 1
        self.deployment_count += 1
        self.migration_count += int(migration)
        self._event("migration_completed" if migration else "deployment_completed", key, satellite)
        self._record(vsg, vnf_type, "active")
        self._notify(vsg_id, vnf_type, satellite)

    def deploy_vnf(self, vsg_id, vnf_type, satellite):
        """Explicit immediate placement, also used by small control-plane tests."""
        key = (vsg_id, vnf_type)
        if key in self.pending_deployments:
            raise ValueError("a deployment is already pending for this VNF")
        if not self._free_host(self.vsgs[vsg_id], satellite, key):
            raise ValueError("host already occupied or reserved")
        self._commit(vsg_id, vnf_type, satellite)

    def migrate_vnf(self, vsg_id, vnf_type, new_satellite):
        vsg = self.vsgs[vsg_id]
        key = (vsg_id, vnf_type)
        if vsg.get_vnf_host(vnf_type) == new_satellite:
            return
        if key in self.pending_deployments or not self._free_host(vsg, new_satellite, key):
            raise ValueError("deployment or host already reserved")
        leave = vsg.get_leave_time(new_satellite)
        if new_satellite not in vsg.satellites or leave is None or leave <= self.now + self.migration_duration:
            raise ValueError("replacement must remain in VSG beyond completion")
        if not self.migration_duration:
            self._commit(*key, new_satellite, migration=True)
            return
        self.pending_deployments[key] = {
            "host": new_satellite, "ready_at": self.now + self.migration_duration, "migration": True,
        }
        self._event("migration_started", key, new_satellite, ready_at=self.now + self.migration_duration)
        self._record(vsg, vnf_type, "migrating")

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
