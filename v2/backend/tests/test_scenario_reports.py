from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from wansim_v2.repository import ConfigRepository
from wansim_v2.scenario_reports import ReportConflict, build_report


def sample(sequence, phase, elapsed, rtt, ok):
    """Construye una muestra de colector para las pruebas de agregación."""
    return {"sequence": sequence, "phase_index": phase, "phase_elapsed_seconds": elapsed, "rtt_ms": rtt, "http_ok": ok}


class ScenarioReportTests(unittest.TestCase):
    def test_report_distinguishes_transitions_and_measures_recovery(self):
        run = {"id": "run", "status": "COMPLETED", "profile": {"phases": [{"name": s} for s in ["Normal", "Pérdida", "Recuperación"]]}}
        settings = {"thresholds": {"max_recovery_seconds": 5, "max_rtt_p95_ms": 60}}
        records = [
            sample(0, 0, 1, 10, True), sample(1, 0, 2, 12, True),
            sample(2, 1, 1, None, False), sample(3, None, None, 1000, False),
            sample(4, 2, 1, 50, True), sample(5, 2, 2, 10, True),
        ]
        report = build_report(run, settings, records)
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(report["metrics"]["rtt_p95_ms"], 50)
        self.assertEqual(report["unattributed_samples"], 1)
        self.assertEqual(report["phases"][1]["loss_percent"], 100)
        self.assertEqual(report["phases"][1]["rtt_p95_ms"], None)
        self.assertEqual(report["recovery_seconds"], 1)
        self.assertEqual(build_report(run, settings, records[:4])["result"], "INSUFFICIENT_DATA")

    def test_registered_collector_and_sequence_are_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            repository = ConfigRepository(Path(directory) / "state.db")
            run_id, collector = str(uuid4()), str(uuid4())
            params = {"thresholds": {}}
            repository.register_scenario_collector(run_id, collector, params)
            repository.register_scenario_collector(run_id, collector, params)
            with self.assertRaises(ReportConflict):
                repository.register_scenario_collector(run_id, str(uuid4()), params)
            original = sample(0, 0, 1, 12, True)
            repository.add_scenario_samples(run_id, collector, [original, original])
            with self.assertRaises(ReportConflict):
                repository.add_scenario_samples(run_id, collector, [sample(1, 0, 2, 16, True), {**original, "rtt_ms": 10}])
            self.assertEqual(repository.scenario_measurements(run_id), (params, [original]))
