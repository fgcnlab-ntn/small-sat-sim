"""Ground VNF orchestration with capacity reservations and delayed readiness."""
from __future__ import annotations
from dataclasses import dataclass
import math
from .events import EventLog
from .models import Satellite, VNFType
from .movement import MovementInput, require_time
from .vsg import VSG

ServiceKey = tuple[str, VNFType]


@dataclass
class Deployment:
    """One reservation lifecycle; timestamps are absolute simulation seconds."""
    deployment_id: int
    related_vsg: str
    related_satellite: str
    related_vnf: VNFType
    mode: str
    detection_time: int
    deployment_start_time: int
    scheduled_complete_time: int
    satellite_leave_time: float
    deployment_complete_time: int | None = None
    status: str = 'pending'
    failure_reason: str | None = None


class NFVOServer:
    """Orchestrate physical instances while advertising logical service risks."""
    def __init__(self, vsgs: dict[str, VSG], satellites: dict[str, Satellite],
                 movement: MovementInput, events: EventLog | None = None,
                 vnf_deployment_latency: int = 3, proactive: bool = False,
                 prediction_window: int = 5, step: int = 1) -> None:
        require_time(step, 'step', positive=True)
        require_time(vnf_deployment_latency, 'deployment latency', step, positive=True)
        require_time(prediction_window, 'prediction window', step)
        self.vsgs, self.satellites, self.movement = vsgs, satellites, movement
        self.events = events if events is not None else EventLog()
        self.vnf_deployment_latency = vnf_deployment_latency
        self.proactive = proactive
        self.prediction_window = prediction_window
        self.pending: dict[ServiceKey, Deployment] = {}
        self.deployments: list[Deployment] = []
        self.countdown_table: dict[ServiceKey, dict[str, float]] = {}
        self.notifications: list[ServiceKey] = []
        self.restored: set[ServiceKey] = set()
        self._notified: set[ServiceKey] = set()
        self._failed: set[ServiceKey] = set()
        self._detected: dict[ServiceKey, int] = {}

    def _notify(self, key: ServiceKey, now: int, reason: str) -> None:
        if key not in self._notified:
            self._notified.add(key)
            self.notifications.append(key)
            self.events.emit(now, 'NFVO_NOTIFY_SDN', key[0], related_vnf=key[1], reason=reason)

    def process_pending_vnf_deployments(self, now: int) -> None:
        """Cancel invalid reservations before completing any same-time work."""
        for key, job in sorted(list(self.pending.items())):
            satellite = self.satellites[job.related_satellite]
            if satellite.current_vsg is not self.vsgs[key[0]] or key[1] not in satellite.reservations:
                satellite.reservations.discard(key[1])
                job.status, job.failure_reason = 'failed', 'candidate_left_or_reservation_lost'
                self.events.emit(now, 'VNF_DEPLOYMENT_FAILED', key[0], satellite.sat_id, key[1],
                                 reason=job.failure_reason, deployment_id=job.deployment_id)
                del self.pending[key]
        for key, job in sorted(list(self.pending.items())):
            if job.scheduled_complete_time <= now:
                satellite = self.satellites[job.related_satellite]
                satellite.deploy_vnf(key[1])
                job.status, job.deployment_complete_time = 'ready', now
                self.events.emit(now, 'VNF_DEPLOYMENT_COMPLETE', key[0], satellite.sat_id, key[1],
                                 deployment_id=job.deployment_id)
                del self.pending[key]

    def _timing(self, vsg: VSG, vnf: VNFType, now: int) -> tuple[float, float]:
        hosts = vsg.find_vnf_hosts(vnf)
        remaining = max((self.movement.next_leave(s.sat_id, vsg.vsg_id, now) - now
                         for s in hosts), default=0)
        ingress = min((time - now for sat in self.satellites.values() if sat.has_vnf(vnf)
                       for time in self.movement.ingress_times(sat.sat_id, vsg.vsg_id, now)),
                      default=math.inf)
        return remaining, ingress

    def select_replacement(self, vsg: VSG, vnf: VNFType, now: int,
                           preserve_until: float = 0) -> Satellite | None:
        """Prefer longest residence, then ID; reserve only feasible local hosts."""
        candidates = [s for s in vsg.get_available_satellites()
                      if not s.has_vnf(vnf) and vnf not in s.reservations
                      and self.movement.next_leave(s.sat_id, vsg.vsg_id, now)
                      > max(now + self.vnf_deployment_latency, preserve_until)]
        candidates.sort(key=lambda s: (-self.movement.next_leave(s.sat_id, vsg.vsg_id, now), s.sat_id))
        return candidates[0] if candidates else None

    def monitor(self, now: int) -> None:
        """Recover missing services or preserve those entering the warning window."""
        for vsg_id, vsg in sorted(self.vsgs.items()):
            for vnf in sorted(vsg.required_vnfs):
                key = (vsg_id, vnf)
                remaining, ingress = self._timing(vsg, vnf, now)
                self.countdown_table[key] = {'vnf_remaining_time': remaining,
                                            'earliest_ingress_time_with_same_vnf': ingress}
                available = vsg.has_vnf(vnf)
                risk = (self.proactive and math.isfinite(remaining)
                        and remaining <= self.prediction_window and remaining < ingress)
                if available and not risk:
                    if key in self._notified:
                        self.restored.add(key)
                    self._notified.discard(key)
                    self._failed.discard(key)
                    self._detected.pop(key, None)
                    continue
                if key not in self._detected:
                    self._detected[key] = now
                    self.events.emit(now, 'VNF_VACUUM_DETECTED', vsg_id, related_vnf=vnf,
                                     remaining_time=remaining, next_ingress=ingress,
                                     satellite_leave_time=now + remaining)
                if key in self.pending:
                    job = self.pending[key]
                    if not available or job.scheduled_complete_time > now + remaining:
                        self._notify(key, now, 'deployment_late')
                    continue
                candidate = self.select_replacement(vsg, vnf, now, now + remaining if available else 0)
                if candidate is None:
                    if key not in self._failed:
                        self._failed.add(key)
                        self.events.emit(now, 'VNF_DEPLOYMENT_FAILED', vsg_id, related_vnf=vnf,
                                         reason='no_candidate', detection_time=self._detected[key])
                    self._notify(key, now, 'no_candidate')
                    continue
                candidate.reserve_vnf(vnf)
                mode = 'proactive' if available else 'reactive'
                job = Deployment(len(self.deployments), vsg_id, candidate.sat_id, vnf, mode,
                                 self._detected[key], now, now + self.vnf_deployment_latency,
                                 now + remaining)
                self.pending[key] = job
                self.deployments.append(job)
                self._failed.discard(key)
                self.events.emit(now, 'VNF_DEPLOYMENT_START', vsg_id, candidate.sat_id, vnf,
                                 mode=mode, deployment_id=job.deployment_id,
                                 ready_at=job.scheduled_complete_time)
                if not available or job.scheduled_complete_time > now + remaining:
                    self._notify(key, now, 'deployment_late')
