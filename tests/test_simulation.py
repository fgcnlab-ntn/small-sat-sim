from GSFC.models import Satellite, Flow
from GSFC.vsg import VSG
from GSFC.sdn import SDNController
from GSFC.movement import CSVMovement
from GSFC.simulation import Simulation


def test_reactive_loop_and_half_open_measurement():
    s = Satellite('S')
    c = SDNController()
    c.add_vsg(VSG('V', ['NAT']))
    m = CSVMovement([(0,'S','V')], ['S'], ['V'])
    sim = Simulation({'S':s}, c, m, duration=6, proactive=False,
                     flows=[Flow('f','V','V',['NAT'])])
    result = sim.run()
    assert result.metrics()['total_service_interruption_time'] == 3
    assert result.metrics()['total_flow_interruption_time'] == 3
    assert sim.nfvo.deployments[0].deployment_complete_time == 3


def test_outage_closed_at_end():
    c = SDNController()
    c.add_vsg(VSG('V', ['NAT']))
    sim = Simulation({}, c, CSVMovement([], [], ['V']), duration=4)
    result = sim.run()
    assert result.interruptions[0].duration == 4
    assert result.metrics()['nfvo_to_sdn_notifications'] == 1


def test_same_timestamp_completion_and_departure_no_false_outage():
    a,b = Satellite('A'), Satellite('B')
    a.deploy_vnf('NAT')
    c = SDNController()
    c.add_vsg(VSG('V',['NAT']))
    m = CSVMovement([(0,'A','V'), (0,'B','V'), (100,'A',None)], ['A','B'], ['V'])
    sim = Simulation({'A':a,'B':b},c,m,duration=110,vnf_deployment_latency=5,
                     flows=[Flow('f','V','V',['NAT'])])
    result = sim.run()
    assert result.metrics()['total_service_interruption_time'] == 0
    assert result.metrics()['sdn_reroutes'] == 0
    assert result.metrics()['nfvo_to_sdn_notifications'] == 0
    assert sim.nfvo.deployments[0].deployment_complete_time == 100
    assert [e.event_type for e in sim.events.events if e.timestamp == 100] == [
        'SATELLITE_LEAVE_VSG', 'VNF_DEPLOYMENT_COMPLETE']


def test_same_timestamp_ingress_and_departure_no_deployment():
    a,b = Satellite('A'), Satellite('B')
    a.deploy_vnf('NAT')
    b.deploy_vnf('NAT')
    c = SDNController()
    c.add_vsg(VSG('V',['NAT']))
    m = CSVMovement([(0,'A','V'), (100,'A',None), (100,'B','V')], ['A','B'], ['V'])
    sim = Simulation({'A':a,'B':b},c,m,duration=110,flows=[Flow('f','V','V',['NAT'])])
    metrics = sim.run().metrics()
    assert metrics['total_vnf_deployments'] == metrics['sdn_reroutes'] == 0
    assert metrics['total_service_interruption_time'] == 0


def test_reactive_experiment_start_is_departure():
    from GSFC.experiment import build_experiment
    sim = build_experiment('A')
    sim.nfvo.proactive = False
    metrics = sim.run().metrics()
    assert sim.nfvo.deployments[0].deployment_start_time == 100
    assert metrics['reactive_vnf_deployments'] == 1
    assert metrics['total_service_interruption_time'] == 3


def test_batch_membership_leaves_precede_enters():
    c = SDNController()
    c.add_vsg(VSG('V1'))
    c.add_vsg(VSG('V2'))
    satellites = {s: Satellite(s) for s in ['A','B']}
    m = CSVMovement([(0,'A','V1'), (0,'B','V2'), (1,'A','V2'), (1,'B','V1')], satellites, c.vsgs)
    sim = Simulation(satellites,c,m,duration=2)
    sim.run()
    events = [e.event_type for e in sim.events.events if e.timestamp == 1]
    assert events == ['SATELLITE_LEAVE_VSG'] * 2 + ['SATELLITE_ENTER_VSG'] * 2
