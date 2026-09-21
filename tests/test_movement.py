import pytest
from GSFC.movement import CSVMovement
from GSFC.experiment import build_experiment
from GSFC.simulation import Simulation
from GSFC.sdn import SDNController


def test_sparse_csv_transitions_and_prediction(tmp_path):
    path = tmp_path/'movement.csv'
    path.write_text('time,satellite,vsg\n0,S,A\n1,S,A\n3,S,B\n5,S,\n8,S,A\n')
    m = CSVMovement.from_csv(path, ['S'], ['A','B'])
    assert m.membership_at(2) == {'S':'A'}
    assert m.membership_at(6) == {'S':None}
    assert m.membership_at(1000) == {'S':'A'}
    assert m.next_leave('S','A',0) == 3
    assert m.ingress_times('S','A',0) == [8]


@pytest.mark.parametrize('records', [
    [(0,'unknown','A')], [(0,'S','unknown')], [(-1,'S','A')],
    [(0,'S','A'),(0,'S','B')], [(0.5,'S','A')], [(True,'S','A')],
])
def test_invalid_records(records):
    with pytest.raises(ValueError):
        CSVMovement(records, ['S'], ['A','B'])


@pytest.mark.parametrize('contents', [
    'time,sat,vsg\n0,S,A\n', 'time,satellite,vsg\n0,S\n',
    'time,satellite,vsg\n0,S,A,extra\n', 'time,satellite,vsg\n0.5,S,A\n',
])
def test_invalid_csv(tmp_path, contents):
    path = tmp_path/'bad.csv'
    path.write_text(contents)
    with pytest.raises(ValueError):
        CSVMovement.from_csv(path,['S'],['A'])


def test_alignment_and_latency_validation():
    with pytest.raises(ValueError):
        CSVMovement([(3,'S','V')], ['S'], ['V'], step=2)
    m = CSVMovement([],[],[])
    for settings in [{'step':0}, {'duration':3,'step':2}, {'vnf_deployment_latency':0},
                     {'vnf_deployment_latency':3,'step':2}, {'prediction_window':-1}]:
        with pytest.raises(ValueError):
            Simulation({}, SDNController(), m, **settings)


def test_rerun_rejected():
    sim = build_experiment('A')
    sim.run()
    with pytest.raises(RuntimeError):
        sim.run()


def test_simulation_rejects_movement_with_different_alignment():
    m = CSVMovement([(1,'S',None)], ['S'], [])
    with pytest.raises(ValueError, match='movement time'):
        Simulation({}, SDNController(), m, duration=4, step=2,
                   vnf_deployment_latency=2, prediction_window=4)
