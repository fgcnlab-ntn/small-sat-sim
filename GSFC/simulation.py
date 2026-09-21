"""Discrete-time runner with explicitly ordered, deterministic phases."""
from __future__ import annotations
from .events import EventLog
from .models import Flow, Satellite
from .movement import MovementInput, require_time
from .nfvo import NFVOServer
from .results import Results
from .sdn import SDNController


class Simulation:
    """Coordinate movement, completion, orchestration, control and measurement."""
    def __init__(self, satellites: dict[str, Satellite], controller: SDNController,
                 movement: MovementInput, duration: int = 120, step: int = 1,
                 vnf_deployment_latency: int = 3, proactive: bool = True,
                 prediction_window: int = 5, flows: list[Flow] | None = None) -> None:
        require_time(step, 'step', positive=True)
        require_time(duration, 'duration', step, positive=True)
        movement.validate_step(step)
        if any(key != sat.sat_id for key, sat in satellites.items()):
            raise ValueError('Satellite registry keys must match sat_id')
        self.satellites, self.sdn, self.movement = satellites, controller, movement
        self.duration, self.step = duration, step
        self.events: EventLog = controller.events
        self.nfvo = NFVOServer(controller.vsgs, satellites, movement, self.events,
                               vnf_deployment_latency, proactive, prediction_window, step)
        self.results = Results(self.events)
        self.initial_flows = flows or []
        self.now = 0
        self._ran = False

    def _update_membership(self, now: int) -> None:
        destinations = self.movement.membership_at(now)
        if set(destinations) != set(self.satellites):
            raise ValueError('Movement adapter must return every registered satellite')
        if any(v is not None and v not in self.sdn.vsgs for v in destinations.values()):
            raise ValueError('Movement adapter returned an unknown VSG')
        changed = []
        for sat_id, destination in sorted(destinations.items()):
            sat = self.satellites[sat_id]
            current = sat.current_vsg.vsg_id if sat.current_vsg else None
            if current != destination:
                changed.append((sat, destination))
                if current is not None:
                    sat.leave_vsg()
                    self.events.emit(now, 'SATELLITE_LEAVE_VSG', current, sat_id,
                                     ready_vnfs=sorted(sat.vnfs))
                    # Invalidate even when a custom movement adapter returns the
                    # host to this VSG before the completion-processing phase.
                    for job in self.nfvo.pending.values():
                        if job.related_satellite == sat_id:
                            sat.reservations.discard(job.related_vnf)
        for sat, destination in changed:
            if destination is not None:
                sat.enter_vsg(self.sdn.vsgs[destination])
                self.events.emit(now, 'SATELLITE_ENTER_VSG', destination, sat.sat_id,
                                 ready_vnfs=sorted(sat.vnfs))

    def run(self) -> Results:
        """Run once over [0, duration); final timestamp only closes intervals."""
        if self._ran:
            raise RuntimeError('Construct a fresh Simulation for each run')
        self._ran = True
        for now in range(0, self.duration, self.step):
            self.now = now
            self._update_membership(now)
            self.nfvo.process_pending_vnf_deployments(now)
            self.nfvo.monitor(now)
            if now == 0:
                for flow in self.initial_flows:
                    self.sdn.install_flow(flow, now)
            for key in sorted(self.nfvo.restored):
                self.sdn.excluded_services.discard(key)
            self.nfvo.restored.clear()
            self.sdn.excluded_services.update(self.nfvo.notifications)
            for vsg_id, vnf in self.nfvo.notifications:
                self.sdn.handle_vnf_unavailable(vsg_id, vnf, now)
            self.nfvo.notifications.clear()
            self.sdn.update_if_required(now)
            for vsg_id, vsg in sorted(self.sdn.vsgs.items()):
                for vnf in sorted(vsg.required_vnfs):
                    self.results.measure(now, 'service', vsg_id, vnf, vsg.has_vnf(vnf))
            for flow_id, flow in sorted(self.sdn.flows.items()):
                self.results.measure(now, 'flow', flow_id, None, flow.status == 'active')
        self.now = self.duration
        self.results.finish(self.duration)
        return self.results
