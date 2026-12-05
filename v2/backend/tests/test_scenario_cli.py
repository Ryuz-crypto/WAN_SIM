from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wansim_v2 import scenario_cli


class FakeAPI:
    """Simula el plano de control y registra las cancelaciones solicitadas."""

    def __init__(self, fail_on: str | None = None):
        self.fail_on = fail_on
        self.calls: list[tuple[str, str]] = []

    def request(self, path, method="GET", payload=None):
        self.calls.append((method, path))
        if method == "POST" and path == "/scenario-runs":
            return {"id": payload["run_id"], "status": "RUNNING", "profile": payload["profile"]}
        if path.endswith("/cancel"):
            return {"id": path.split("/")[2], "status": "CANCELLED"}
        if self.fail_on and path.startswith(self.fail_on):
            return {"status": "RUNNING"}  # Respuesta incompleta: provoca KeyError.
        return {"status": "COMPLETED"}


class ScenarioCliTests(unittest.TestCase):
    def args(self, profile, **extra):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        file = Path(directory.name) / "perfil.json"
        file.write_text(json.dumps(profile))
        values = {"file": file, "apply": False, "icmp": None, "http": None, "recovery_phase": None,
                  "max_rtt_p95_ms": None, "max_loss_percent": None,
                  "min_http_availability_percent": None, "max_recovery_seconds": None}
        values.update(extra)
        return argparse.Namespace(**values)

    def test_malformed_phases_are_a_configuration_error(self):
        with self.assertRaisesRegex(ValueError, "lista de fases"):
            scenario_cli.run_scenario(FakeAPI(), self.args({"name": "x", "interface": "eth1", "phases": 3}))

    def test_unexpected_error_after_start_cancels_and_returns_two(self):
        api = FakeAPI()
        profile = {"name": "x", "interface": "eth1", "phases": [{"name": "a", "duration_seconds": 1}]}
        with patch.object(scenario_cli, "wait_for_run", side_effect=KeyError("status")):
            payload, code = scenario_cli.run_scenario(api, self.args(profile))
        self.assertEqual(code, 2)
        self.assertEqual(payload["run"]["status"], "CANCELLED")
        self.assertTrue(any(path.endswith("/cancel") for _, path in api.calls))

    def test_main_maps_unexpected_exceptions_to_exit_code_two(self):
        argv = ["wansim", "status", "00000000-0000-0000-0000-000000000001", "--url", "https://wansim.lab"]
        with patch.object(sys, "argv", argv), patch.dict("os.environ", {"WANSIM_API_KEY": "k"}), \
                patch.object(scenario_cli.ScenarioAPI, "request", side_effect=TypeError("respuesta inválida")), \
                patch("sys.stderr"):
            self.assertEqual(scenario_cli.main(), 2)


if __name__ == "__main__":
    unittest.main()
