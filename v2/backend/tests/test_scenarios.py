from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from wansim_v2.api import create_app
from wansim_v2.network import CommandResult, CommandRunner, NetworkAgent
from wansim_v2.scenarios import ScenarioConflict, ScenarioProfile, ScenarioRunner


EXAMPLE = {
    "name": "Prueba por fases", "interface": "bench0",
    "phases": [
        {"name": "Normal", "duration_seconds": 15},
        {"name": "Degradación", "duration_seconds": 30, "delay_ms": 200, "loss_percent": 5},
    ],
}
KEY = "scenario-test-key-longer-than-24"
BASELINE = "qdisc netem 8001: root refcnt 2 limit 1000 delay 40ms 5ms loss 1%"


class SimulatedTC(CommandRunner):
    """Simula la cola raíz y permite provocar un fallo de restauración."""

    def __init__(self):
        self.mode = "host"
        self.qdisc = BASELINE
        self.fail_restore = False
        self.restore_command = None
        self.links = [{"ifname": "mgmt0", "ifindex": 1}, {"ifname": "bench0", "ifindex": 41}]

    def probe(self, command, **_):
        if command[0] == "tc":
            return CommandResult(True, command, self.qdisc)
        if command == ["ip", "-j", "link", "show"]:
            return CommandResult(True, command, json.dumps(self.links))
        if command[:4] == ["ip", "-j", "link", "show"]:
            return CommandResult(True, command, '[{"ifindex": 41}]')
        return CommandResult(True, command, json.dumps([{"dev": "mgmt0"}]))

    def run(self, command, **_):
        if "8001:" in command and self.fail_restore:
            return CommandResult(False, command, "restoration failed")
        if "8001:" in command:
            self.restore_command = command
            self.qdisc = BASELINE
            if "seed" in command:
                self.qdisc += f" seed {command[-1]}"
        else:
            self.qdisc = "qdisc netem 7a51: root limit 1000"
        return CommandResult(True, command, "")


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.tc = SimulatedTC()
        self.manager = ScenarioRunner(NetworkAgent(self.tc), self.root, Lock(), allow_host=True)
        timer = patch("wansim_v2.scenarios.Timer")
        timer.start()
        self.addCleanup(timer.stop)

    def start(self):
        """Inicia un perfil de referencia en la interfaz virtual de la prueba."""
        return self.manager.start(uuid4(), ScenarioProfile.model_validate(EXAMPLE), "operador", None)

    def test_runs_in_order_and_restores_exact_baseline(self):
        run = self.start()
        self.assertEqual(run["phase_index"], 0)
        self.manager._on_timeout(run["id"])
        self.assertEqual(self.manager.get(UUID(run["id"]))["phase_index"], 1)
        self.manager._on_timeout(run["id"])
        self.assertEqual(self.manager.get(UUID(run["id"]))["status"], "COMPLETED")
        self.assertEqual(self.tc.qdisc, BASELINE)

    def test_restores_seed_reported_by_recent_iproute2(self):
        self.tc.qdisc = BASELINE + " seed 18446744073709551615"
        run = self.start()
        self.assertEqual(self.manager.cancel(UUID(run["id"]))["status"], "CANCELLED")
        self.assertEqual(self.tc.restore_command[-2:], ["seed", "18446744073709551615"])
        self.assertEqual(self.tc.qdisc, BASELINE + " seed 18446744073709551615")

    def test_interrupt_restores_and_does_not_resume_the_next_phase(self):
        run = self.start()
        self.manager._on_timeout(run["id"])
        reopened = ScenarioRunner(NetworkAgent(self.tc), self.root, Lock(), allow_host=True)
        reopened.recover()
        found = reopened.get(UUID(run["id"]))
        self.assertEqual(found["status"], "INTERRUPTED")
        self.assertEqual(len(found["phases"]), 2)
        self.assertEqual(self.tc.qdisc, BASELINE)

    def test_failed_restore_blocks_new_runs_until_retry_succeeds(self):
        run_id = UUID(self.start()["id"])
        self.tc.fail_restore = True
        self.assertEqual(self.manager.cancel(run_id)["status"], "RECOVERY_PENDING")
        with self.assertRaises(ScenarioConflict):
            self.start()
        self.tc.fail_restore = False
        self.assertEqual(self.manager.cancel(run_id)["status"], "CANCELLED")
        self.assertEqual(self.tc.qdisc, BASELINE)

    def test_rejects_custom_qdisc_and_management_interface(self):
        self.tc.qdisc = "qdisc fq_codel 0: root limit 10240p"
        with self.assertRaisesRegex(ScenarioConflict, "íntegramente"):
            self.start()
        profile = ScenarioProfile.model_validate({**EXAMPLE, "interface": "mgmt0"})
        with self.assertRaisesRegex(ScenarioConflict, "administración"):
            self.manager.start(uuid4(), profile, "operador", None)

    def test_protects_bridge_port_under_a_management_vlan(self):
        self.tc.links = [
            {"ifname": "mgmt0", "ifindex": 1, "link": "bridge0"},
            {"ifname": "bridge0", "ifindex": 2},
            {"ifname": "bench0", "ifindex": 41, "master": "bridge0"},
        ]
        with self.assertRaisesRegex(ScenarioConflict, "administración"):
            self.start()

    def test_inline_run_requires_the_expected_agent_mode_and_is_idempotent(self):
        app = create_app(self.root, NetworkAgent(CommandRunner("dry-run")), api_key=KEY)
        client = TestClient(app, headers={"X-WAN-SIM-API-Key": KEY})
        payload = {"profile": EXAMPLE, "run_id": str(uuid4()), "expected_mode": "host"}
        self.assertEqual(client.post("/api/v2/scenario-runs", json=payload).status_code, 423)
        self.assertEqual(client.get("/api/v2/scenario-runs").json(), [])
        payload["expected_mode"] = "dry-run"
        first = client.post("/api/v2/scenario-runs", json=payload)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.json()["id"], payload["run_id"])
        self.assertEqual(client.post("/api/v2/scenario-runs", json=payload).json()["id"], payload["run_id"])
        self.assertEqual(client.get("/api/v2/scenarios").json(), [])
        self.assertEqual(len(client.get("/api/v2/scenario-runs").json()), 1)

    def test_api_auth_copy_edit_conflict_and_cancel(self):
        app = create_app(self.root, NetworkAgent(CommandRunner("dry-run")), api_key=KEY)
        client = TestClient(app, headers={"X-WAN-SIM-API-Key": KEY})
        self.assertEqual(TestClient(app).get("/api/v2/scenarios").status_code, 401)
        created = client.post("/api/v2/scenarios", json=EXAMPLE)
        self.assertEqual(created.status_code, 201, created.text)
        profile_id = created.json()["id"]
        run = client.post(f"/api/v2/scenario-runs/{profile_id}").json()
        self.assertEqual(run["mode"], "dry-run")
        self.assertEqual(client.post(f"/api/v2/scenario-runs/{profile_id}").status_code, 423)
        self.assertEqual(client.post("/api/v2/operations/netem", json={"interface": "bench0"}).status_code, 423)
        updated = client.put(f"/api/v2/scenarios/{profile_id}", json={**EXAMPLE, "name": "Revisado"})
        self.assertEqual(updated.status_code, 200, updated.text)
        endpoint = f"/api/v2/scenario-runs/{run['id']}"
        self.assertEqual(client.get(endpoint).json()["profile"]["name"], EXAMPLE["name"])
        self.assertEqual(client.post(f"{endpoint}/cancel").json()["status"], "CANCELLED")
        self.assertEqual(client.post("/api/v2/operations/netem", json={"interface": "bench0"}).status_code, 200)
        actions = {item["action"] for item in app.state.repository.list_audit_events()}
        self.assertTrue({"scenario.create", "scenario.update", "scenario.start", "scenario.cancel"} <= actions)
