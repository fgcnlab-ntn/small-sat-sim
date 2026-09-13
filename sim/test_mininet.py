"""Conversion checks using real Mininet Topo objects, without root."""

import importlib.util
import unittest

import networkx as nx

from sim.link import LinkManager


@unittest.skipUnless(importlib.util.find_spec("mininet"), "Mininet unavailable")
class MininetConversionTests(unittest.TestCase):
    def test_manager_snapshot_and_metrics(self):
        manager = LinkManager(None)
        host, switch, isolated = object(), object(), object()
        graph = manager.satellites_graph
        graph.add_node(host, mininet_type="host", mininet={"ip": "10.0.0.1/24"})
        graph.add_nodes_from([switch, isolated])
        graph.add_edge(host, switch, bandwidth_bps=25e6,
                       propagation_delay_ms=2.5, loss_rate=0.02)
        topo = manager.to_mininet_topo()
        self.assertEqual(len(topo.nodes()), 3)
        self.assertEqual(topo.hosts(), [topo.node_names[host]])
        info = topo.linkInfo(topo.node_names[host], topo.node_names[switch])
        self.assertEqual((info["bw"], info["delay"], info["loss"]), (25, "2.5ms", 2))
        graph.remove_edge(host, switch)
        self.assertEqual(len(topo.links()), 1)
        self.assertEqual(manager.to_mininet_topo(nx.Graph()).nodes(), [])

    def test_external_multigraph_and_options(self):
        graph = nx.MultiGraph()
        graph.add_edge(1, "1", bandwidth_mbps=10, delay_ms=3, loss_pct=4,
                       mininet={"bw": 20, "params1": {"ip": "10.0.0.1/30"}})
        graph.add_edge(1, "1", bandwidth_mbps=5)
        topo = LinkManager(None).to_mininet_topo(graph, default_node_type="host")
        self.assertEqual(len(topo.hosts()), 2)
        self.assertEqual(len(topo.links()), 2)
        infos = [info for _, _, info in topo.links(withInfo=True)]
        first = next(info for info in infos if info["bw"] == 20)
        self.assertEqual((first["delay"], first["loss"]), ("3ms", 4))
        first["params1"]["ip"] = "changed"
        self.assertEqual(graph[1]["1"][0]["mininet"]["params1"]["ip"], "10.0.0.1/30")
        self.assertEqual(len({info["port1"] for info in infos}), 2)

    def test_invalid_inputs(self):
        for graph in [nx.DiGraph([(1, 2)]), nx.Graph([(1, 1)])]:
            with self.subTest(graph=graph), self.assertRaises(ValueError):
                LinkManager.networkx_to_mininet(graph)
        for attrs in [{"bandwidth_bps": 0}, {"delay_ms": -1},
                      {"loss_rate": 1.1}, {"loss_pct": float("nan")}]:
            graph = nx.Graph()
            graph.add_edge(1, 2, **attrs)
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                LinkManager.networkx_to_mininet(graph)
        with self.assertRaises(ValueError):
            LinkManager.networkx_to_mininet(nx.Graph(), default_node_type="router")


if __name__ == "__main__":
    unittest.main()
