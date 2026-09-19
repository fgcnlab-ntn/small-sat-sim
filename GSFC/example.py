"""Run with: python -m GSFC.example (no orbital dataset required)."""

from GSFC.nfvo import NFVO
from GSFC.sdn import SDNController
from GSFC.vsg import VSG


class DemoSatellite:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


class DemoLinks:
    """A fully connected physical topology for this control-plane example."""

    def route(self, source, destination):
        return [source, destination]


def main():
    nfvo = NFVO(migration_threshold=20)
    sdn = SDNController(link_manager=DemoLinks())
    nfvo.register_sdn_controller(sdn)
    vsg1, vsg2 = VSG(1, required_vnfs=[1, 3]), VSG(2, required_vnfs=[2, 3])
    for vsg, name, leave_time in [(vsg1, "sat-1", 100), (vsg2, "sat-2", 300)]:
        satellite = DemoSatellite(name)
        vsg.add_satellite(satellite)
        vsg.set_leave_time(satellite, leave_time)
        nfvo.register_vsg(vsg)
    nfvo.update(now=0)
    sdn.install_flow("service", [(2, 2), (1, 3)])
    print("Initial:", sdn.flow_rules["service"])
    nfvo.update(now=80)
    print("Diverted:", sdn.flow_rules["service"])
    replacement = DemoSatellite("sat-3")
    vsg1.add_satellite(replacement)
    vsg1.set_leave_time(replacement, 400)
    nfvo.update(now=81)
    print("Recovered:", sdn.flow_rules["service"])
    print("Countdown:", nfvo.countdown_table)
    print("Satellite directory:", replacement.vnf_resolution_table)


if __name__ == "__main__":
    main()
