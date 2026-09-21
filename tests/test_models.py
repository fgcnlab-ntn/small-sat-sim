import subprocess
import sys
from types import SimpleNamespace
import pytest
from GSFC.models import Satellite
from GSFC.vsg import VSG


def test_membership_and_service():
    a, b = VSG('A', ['NAT']), VSG('B')
    s = Satellite('S')
    a.add_satellite(s)
    assert s.current_vsg is a and a.satellites['S'] is s
    s.reserve_vnf('NAT')
    assert not a.has_vnf('NAT') and not s.has_available_capacity()
    s.deploy_vnf('NAT')
    assert a.has_vnf('NAT') and a.find_vnf_hosts('NAT') == [s]
    s.enter_vsg(b)
    assert not a.satellites and b.has_vnf('NAT')
    b.remove_satellite(s)
    assert s.current_vsg is None and s.has_vnf('NAT')
    s.remove_vnf('NAT')
    assert s.has_available_capacity()


def test_capacity_validation():
    s = Satellite('S')
    s.reserve_vnf('FW')
    with pytest.raises(ValueError):
        s.reserve_vnf('NAT')
    with pytest.raises(ValueError):
        s.deploy_vnf('bad')
    with pytest.raises(ValueError):
        Satellite('S', -1)


def test_import_is_orbit_free():
    subprocess.run([sys.executable, '-c',
        "import GSFC.models; import sys; assert 'skyfield' not in sys.modules"], check=True)


def test_orbital_constructor_compatibility():
    pytest.importorskip("skyfield", reason="Optional legacy orbital dependency")
    from sim.platforms import PrecomputedSatellite
    manager = SimpleNamespace(satellites=[])
    s = PrecomputedSatellite(manager, dataset=None, dataset_id=3, layer=2, link_limit=6)
    assert isinstance(s, Satellite)
    assert s.id == 0 and s.get_name() == 'sat_0'
    assert s.get_layer() == 2 and s.get_link_limit() == 6
    s.deploy_vnf('NAT')
    assert s.has_vnf('NAT')
