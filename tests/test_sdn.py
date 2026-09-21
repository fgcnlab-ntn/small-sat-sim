import pytest
from GSFC.models import Satellite, Flow
from GSFC.vsg import VSG
from GSFC.sdn import SDNController


def controller():
    c = SDNController()
    for name, vnfs in [('A', ['FW']), ('B', ['NAT']), ('C', ['IDS']), ('D', ['NAT'])]:
        v = VSG(name)
        s = Satellite(name, 3)
        v.add_satellite(s)
        for vnf in vnfs:
            s.deploy_vnf(vnf)
        c.add_vsg(v)
    for a,b,w in [('A','B',1), ('B','C',1), ('A','D',2), ('D','C',2)]:
        c.add_link(a,b,w)
    return c


def test_logical_routing_and_alternative():
    c = controller()
    f = Flow('f', 'A', 'C', ['FW', 'NAT', 'IDS'])
    assert c.install_flow(f) and f.path == ['A','B','C']
    assert f.placement == [('FW','A'), ('NAT','B'), ('IDS','C')]
    c.handle_vnf_unavailable('B', 'NAT', 5)
    assert f.path == ['A','D','C']
    assert [e.event_type for e in c.events.events] == ['SDN_REROUTE','FLOW_PATH_CHANGE']
    c.update_if_required(6)
    assert len(c.events.events) == 2


def test_sfc_order_requires_revisit():
    c = controller()
    f = Flow('f', 'C', 'A', ['FW','NAT','IDS'])
    c.install_flow(f)
    assert f.placement == [('FW','A'), ('NAT','B'), ('IDS','C')]
    assert f.path == ['C','B','A','B','C','B','A']


def test_no_alternative_keeps_live_policy_then_blocks():
    c = controller()
    c.vsgs['D'].satellites['D'].remove_vnf('NAT')
    f = Flow('f', 'A', 'C', ['NAT'])
    c.install_flow(f)
    c.handle_vnf_unavailable('B','NAT')
    assert f.status == 'active'
    c.vsgs['B'].satellites['B'].remove_vnf('NAT')
    c.update_if_required()
    assert f.status == 'blocked'
    assert f.path == ['A','B','C']


def test_plain_path_and_link_removal():
    c = controller()
    f = Flow('f','A','C')
    c.install_flow(f)
    c.remove_link('A','B')
    c.update_if_required()
    assert f.path == ['A','D','C']
    assert 'B' not in c.vsgs['A'].neighbors
    with pytest.raises(ValueError):
        c.add_link('A','B',-1)


def test_excluded_service_vsg_still_usable_for_transit():
    c = controller()
    c.handle_vnf_unavailable('B','NAT')
    assert c.calculate_path('A','C') == ['A','B','C']


def test_ties_independent_of_insertion_order():
    paths = []
    for reverse in [False,True]:
        c = SDNController()
        names = ['A','B','C','D']
        for name in names[:: -1 if reverse else 1]:
            c.add_vsg(VSG(name))
        links = [('A','B'),('B','D'),('A','C'),('C','D')]
        for a,b in links[:: -1 if reverse else 1]:
            c.add_link(a,b)
        paths.append(c.calculate_path('A','D'))
    assert paths == [['A','B','D'],['A','B','D']]


def test_multiple_functions_at_same_vsg():
    c = SDNController()
    v = VSG('V')
    s = Satellite('S',3)
    v.add_satellite(s)
    for vnf in ['FW','NAT','IDS']:
        s.deploy_vnf(vnf)
    c.add_vsg(v)
    f = Flow('f','V','V',['FW','NAT','IDS'])
    assert c.install_flow(f)
    assert f.path == ['V'] and len(f.placement) == 3
