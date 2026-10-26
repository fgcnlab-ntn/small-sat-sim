"""Experiment contract and LLM packet/inference lifecycle regressions."""

import unittest
from datetime import datetime, timedelta

from sim.experiment import Experiment, LLMRun
from sim.manager import Manager
from sim.simulation import Scenario
from sim.topology import SnapshotNode


class DelayExperiment(Experiment):
    def submit(self, duration_s):
        row = {"status": "pending"}
        self.rows.append(row)
        self.env.process(self._complete(row, duration_s))

    def _complete(self, row, duration_s):
        yield self.env.timeout(duration_s)
        row.update(status="success", finished_at_s=self.env.now)

    def sync_topology(self):
        pass

    def finish(self):
        for row in self.rows:
            if row["status"] == "pending":
                row["status"] = "incomplete"


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        start = datetime(2026, 12, 1)
        self.manager = Manager(Scenario(start, start + timedelta(seconds=10)))

    def test_abstract_methods_are_required(self):
        with self.assertRaises(TypeError):
            Experiment(self.manager, "abstract")

        class MissingFinish(Experiment):
            def submit(self):
                pass

            def sync_topology(self):
                pass

        with self.assertRaises(TypeError):
            MissingFinish(self.manager, "incomplete")

    def test_custom_experiments_have_independent_clocks_and_records(self):
        first = DelayExperiment(self.manager, "first")
        second = DelayExperiment(self.manager, "second")
        first.submit(1)
        second.submit(0.5)
        first.run_until(1)
        self.assertEqual(first.rows[0]["status"], "pending")
        self.assertEqual(second.env.now, 0)
        first.run_until(2)
        first.finish()
        second.finish()
        self.assertEqual(first.rows[0]["finished_at_s"], 1)
        self.assertEqual(second.rows[0]["status"], "incomplete")
        self.assertIs(first.manager, second.manager)
        self.assertEqual(first.experiment_name, "first")

    def llm_run(self):
        user = SnapshotNode(self.manager, 0, "user", None)
        target = SnapshotNode(self.manager, 1, "target", None)
        data = dict(distance_m=29979.2458, propagation_delay_ms=0.1,
                    bandwidth_bps=1_000_000, queue_delay_ms=0, loss_rate=0)
        self.manager.link_manager.apply_snapshot([(user, target, data), (target, user, data)])
        settings = dict(queue_limit_packets=1000, seed=0, request_bytes=1000,
                        response_bytes=100, packet_bytes=100)
        return LLMRun(self.manager, user, target, "ground", 10, settings)

    def test_llm_completes_transfer_and_inference_through_base_interface(self):
        run = self.llm_run()
        self.assertIsInstance(run, Experiment)
        self.assertIs(run.network.env, run.env)
        run.sync_topology()
        run.submit(0, (0, 10), None)
        run.run_until(2)
        run.finish()
        row = run.rows[0]
        self.assertEqual(row["status"], "success")
        self.assertAlmostEqual(row["total_delay_ms"], 1009)
        self.assertAlmostEqual(row["total_delay_ms"], sum(row[key] for key in (
            "propagation_ms", "transmission_ms", "network_queue_ms", "fixed_delay_ms",
            "inference_queue_ms", "inference_ms")))

    def test_llm_finish_marks_pending_without_advancing_clock(self):
        run = self.llm_run()
        run.submit(0, (0, 10), None)
        run.run_until(0.5)
        run.finish()
        run.finish()
        self.assertEqual(run.env.now, 0.5)
        self.assertEqual(run.rows[0]["status"], "incomplete")
        self.assertEqual(run.rows[0]["failure_reason"], "simulation_end")

    def test_llm_sync_topology_handles_removed_links(self):
        run = self.llm_run()
        self.manager.link_manager.apply_snapshot([])
        run.sync_topology()
        self.assertFalse(run.network.ports)
        run.submit(0, (0, 10), None)
        run.run_until(1)
        run.finish()
        self.assertEqual(run.rows[0]["status"], "failed")
