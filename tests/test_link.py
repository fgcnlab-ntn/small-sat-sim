from datetime import datetime, timezone
from types import SimpleNamespace
import gzip
import pickle

import numpy as np
import pytest

from sim.link import Link, LinkManager
from sim.platforms import Platform
from sim.traffic import NetworkModel


class StaticPlatform(Platform):
    def __init__(self, manager, id, link_limit=None):
        super().__init__(manager, id, link_limit=link_limit)
        self.visible = True
        self.position = np.array([7_000_000.0, id * 1000.0, 0.0])

    def get_name(self):
        return str(self.id)

    def get_position(self, coordinate=None):
        return self.position

    def is_visible(self, peer):
        return self.visible and peer.visible


@pytest.fixture
def manager():
    timer = SimpleNamespace(get_time=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    manager = SimpleNamespace(scenario=SimpleNamespace(timer=timer))
    manager.link_manager = LinkManager(manager)
    return manager


def test_node_link_lifecycle(manager, tmp_path):
    links = manager.link_manager
    a, b, c = [StaticPlatform(manager, i) for i in range(3)]
    assert a.connect(b, bandwidth_bps=8_000_000, propagation_delay_ms=5, queue_delay_ms=2)
    link = links.get_link(b, a)
    assert set(link.peers) == {a, b}
    assert a.links[b] is b.links[a] is link
    assert a.is_connected(b) and b.is_connected(a)
    assert link.latency_ms(1000) == pytest.approx(8)
    assert b.connect(a)
    assert len(links.links) == len(links.loggers) == 1
    assert links.new_established_link_count == 1
    assert a.connect(c)
    assert links.route(b, c) == [b, a, c]
    network = NetworkModel.from_link_manager(links)
    assert network.graph is links.satellites_graph
    assert network.graph[a][b]['bandwidth_bps'] == 8_000_000

    path = tmp_path / 'links.gz'
    snapshot = links.dump(path)
    with gzip.open(path, 'rb') as f:
        assert pickle.load(f) == snapshot
    assert set(snapshot['links']) == {(0, 1), (0, 2)}

    assert a.disconnect(b)
    assert not b.is_connected(a)
    assert b not in a.links and not b.links
    assert link.logger.stop is not None
    assert links.route(b, c) is None
    assert not a.disconnect(b)
    assert a.connect(b)
    b.visible = False
    links.init_cycle()
    assert not b.links and not a.is_connected(b)
    assert a.is_connected(c)
    assert not a.connect(b)


def test_node_limits_and_invalid_links(manager):
    a, b, c = [StaticPlatform(manager, i, link_limit=1) for i in range(3)]
    assert not a.connect(a)
    assert a.connect(b)
    assert a.get_link_remain() == b.get_link_remain() == 0
    assert not c.connect(a)
    assert not a.connect(c)
    assert a.disconnect(b)
    assert a.get_link_remain() == b.get_link_remain() == 1
    assert a.connect(c)
    foreign = StaticPlatform(SimpleNamespace(), 10)
    assert not b.connect(foreign)
    with pytest.raises(ValueError):
        Link(manager.scenario, [a, a])
    with pytest.raises(ValueError):
        b.connect(StaticPlatform(manager, 4), bandwidth_bps=0)
    assert not b.links


def test_distance_updates_refresh_routes(manager):
    a, b, c = [StaticPlatform(manager, i) for i in range(3)]
    assert a.connect(b)
    assert b.connect(c)
    assert manager.link_manager.get_routing_table()[a][0][c] == pytest.approx(2000)
    b.position[1] = 4000
    manager.link_manager.init_cycle()
    assert manager.link_manager.get_routing_table()[a][0][c] == pytest.approx(6000)
