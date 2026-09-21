from GSFC.models import Satellite
from GSFC.vsg import VSG
from GSFC.movement import CSVMovement
from GSFC.nfvo import NFVOServer


def setup_nfvo(capacity=1, proactive=False, latency=3):
    v = VSG('V', ['NAT'])
    a,b = Satellite('A'), Satellite('B', capacity)
    a.deploy_vnf('NAT')
    v.add_satellite(a)
    v.add_satellite(b)
    m = CSVMovement([(0,'A','V'), (0,'B','V'), (100,'A',None), (115,'A','V')], ['A','B'], ['V'])
    n = NFVOServer({'V':v}, {'A':a,'B':b}, m, proactive=proactive, vnf_deployment_latency=latency)
    return n,v,a,b


def test_reactive_latency_and_reservation():
    n,v,a,b = setup_nfvo()
    n.monitor(95)
    assert not n.deployments
    a.leave_vsg()
    n.monitor(100)
    assert n.deployments[0].mode == 'reactive'
    assert b.reservations == {'NAT'} and not v.has_vnf('NAT')
    n.monitor(101)
    n.process_pending_vnf_deployments(102)
    assert not b.has_vnf('NAT') and len(n.deployments) == 1
    n.process_pending_vnf_deployments(103)
    assert b.has_vnf('NAT')


def test_no_capacity_notifies_once():
    n,v,a,b = setup_nfvo(capacity=0)
    a.leave_vsg()
    for now in range(100,110):
        n.monitor(now)
    assert n.notifications == [('V','NAT')]
    assert len([e for e in n.events.events if e.event_type == 'VNF_DEPLOYMENT_FAILED']) == 1


def test_cancel_releases_capacity():
    n,v,a,b = setup_nfvo()
    a.leave_vsg()
    n.monitor(100)
    b.leave_vsg()
    n.process_pending_vnf_deployments(101)
    assert not b.reservations and n.deployments[0].status == 'failed'
    n.process_pending_vnf_deployments(103)
    assert not b.has_vnf('NAT')


def test_proactive_window_prediction_and_replacement():
    n,v,a,b = setup_nfvo(proactive=True)
    n.monitor(94)
    assert not n.deployments
    n.monitor(95)
    assert n.countdown_table[('V','NAT')] == {
        'vnf_remaining_time': 5, 'earliest_ingress_time_with_same_vnf': 20}
    assert n.deployments[0].related_satellite == 'B'
    assert n.deployments[0].mode == 'proactive'
    assert not n.notifications
    n.process_pending_vnf_deployments(98)
    a.leave_vsg()
    n.monitor(100)
    assert v.has_vnf('NAT') and not n.notifications


def test_late_deployment_notifies_at_detection():
    n,v,a,b = setup_nfvo(proactive=True, latency=8)
    n.monitor(95)
    assert n.notifications == [('V','NAT')]
    n.monitor(96)
    assert len(n.notifications) == 1
    n.process_pending_vnf_deployments(103)
    n.monitor(103)
    assert ('V','NAT') in n.restored


def test_multiple_hosts_last_departure_and_timely_ingress():
    n,v,a,b = setup_nfvo(proactive=True)
    b.deploy_vnf('NAT')
    n.monitor(95)
    assert n.countdown_table[('V','NAT')]['vnf_remaining_time'] == float('inf')
    assert not n.deployments
    b.remove_vnf('NAT')
    n.movement = CSVMovement([(0,'A','V'), (100,'A',None), (100,'B','V')], ['A','B'], ['V'])
    b.leave_vsg()
    b.deploy_vnf('NAT')
    n.monitor(95)
    assert not n.deployments  # ingress exactly at last host departure


def test_candidate_must_outlive_completion_and_original_service():
    n,v,a,b = setup_nfvo(proactive=True)
    n.movement = CSVMovement([(0,'A','V'), (0,'B','V'), (100,'A',None), (98,'B',None)], ['A','B'], ['V'])
    n.monitor(95)
    assert not n.deployments and n.notifications == [('V','NAT')]


def test_candidate_longest_residence_then_id():
    n,v,a,b = setup_nfvo(proactive=True)
    c = Satellite('C')
    v.add_satellite(c)
    n.satellites['C'] = c
    n.movement = CSVMovement([(0,'A','V'), (0,'B','V'), (0,'C','V'),
                             (100,'A',None), (110,'B',None), (120,'C',None)], n.satellites, ['V'])
    assert n.select_replacement(v,'NAT',95,100) is c
    n.movement = CSVMovement([(0,'A','V'), (0,'B','V'), (0,'C','V'),
                             (100,'A',None)], n.satellites, ['V'])
    assert n.select_replacement(v,'NAT',95,100) is b


def test_recovery_retries_when_capacity_becomes_available():
    n,v,a,b = setup_nfvo(capacity=1)
    b.deploy_vnf('FW')
    a.leave_vsg()
    n.monitor(100)
    assert not n.deployments
    b.remove_vnf('FW')
    n.monitor(101)
    assert len(n.deployments) == 1
    assert len(n.notifications) == 1


def test_multiple_required_vnfs_cannot_overbook():
    v = VSG('V', ['FW','NAT'])
    s = Satellite('S')
    v.add_satellite(s)
    n = NFVOServer({'V':v}, {'S':s}, CSVMovement([(0,'S','V')], ['S'], ['V']))
    n.monitor(0)
    assert len(n.deployments) == 1
    assert len(s.reservations) == 1
    assert len(n.pending) == 1
