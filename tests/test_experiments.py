from dataclasses import asdict
import csv
import json
import pytest
from GSFC.experiment import build_experiment, run_experiments


@pytest.mark.parametrize('name,interruption,flow_interruption,reroutes', [
    ('A',0,0,0), ('B',3,3,0), ('failure',15,0,1)])
def test_experiment_results(name, interruption, flow_interruption, reroutes):
    sim = build_experiment(name)
    metrics = sim.run().metrics()
    assert metrics['total_service_interruption_time'] == interruption
    assert metrics['total_flow_interruption_time'] == flow_interruption
    assert metrics['sdn_reroutes'] == metrics['flow_path_changes'] == reroutes
    assert metrics['nfvo_to_sdn_notifications'] == (0 if name == 'A' else 1)
    if name != 'failure':
        job, = sim.nfvo.deployments
        assert job.detection_time == job.deployment_start_time == 95
        assert job.deployment_complete_time == (98 if name == 'A' else 103)
        assert job.satellite_leave_time == 100
        assert metrics['proactive_vnf_deployments'] == 1
    else:
        assert metrics['failed_vnf_deployments'] == 1
        assert sim.sdn.flows['flow-1'].path == ['VSG1','VSG5','VSG3','VSG4']
        assert next(e.timestamp for e in sim.events.events if e.event_type == 'SDN_REROUTE') == 95


def test_experiments_repeat_exactly():
    for name in ['A','B','failure']:
        a,b = build_experiment(name), build_experiment(name)
        assert a.run().metrics() == b.run().metrics()
        assert [asdict(e) for e in a.events.events] == [asdict(e) for e in b.events.events]


def test_export(tmp_path):
    run_experiments(['A','B','failure'], tmp_path)
    with (tmp_path / 'comparison.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    assert [r['total_service_interruption_time'] for r in rows] == ['0','3','15']
    assert json.loads((tmp_path/'B'/'metrics.json').read_text())['flow_interruptions'] == 1
    with (tmp_path/'B'/'deployments.csv').open() as stream:
        job, = list(csv.DictReader(stream))
    assert job['deployment_complete_time'] == '103'
    assert '[t=95]' in (tmp_path/'A'/'simulation.log').read_text()
