from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from wansim_v2.api import create_app
from wansim_v2.models import TopologyConfig
from wansim_v2.network import CommandRunner, NetworkAgent
from wansim_v2.repository import ConfigRepository
from wansim_v2.service import DeploymentService


BRIDGE = TopologyConfig.model_validate({
    "topology": "bridge", "bridge": {"pairs": [{"input": "wan0", "output": "lan0"}]},
})


class TopologyRecoveryTests(unittest.TestCase):
    # Prepara las dependencias y el estado inicial de cada caso de prueba.
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repository = ConfigRepository(self.root / "state.db")

    # Crea una configuración activa con un despliegue en el modo y estado indicados.
    def activation(self, status: str, mode: str):
        config = self.repository.create_configuration("Bridge", BRIDGE)
        deployment = self.repository.create_deployment(config.id, None, [])
        self.repository.update_deployment(deployment.id, status, {"mode": mode})
        self.repository.activate(config.id)
        return config

    # Compara el criterio de reparación al arrancar con la detección de deriva posterior.
    def test_first_check_after_a_restart_repairs_immediately_then_requires_two_checks(self):
        active = self.activation("APPLIED", "host")
        agent = Mock(spec=NetworkAgent)
        agent.execution_mode = "host"
        agent.reconcile.side_effect = [
            {"status": "recovered", "errors": ["bridge missing"]},
            {"status": "healthy"},
            {"status": "drift", "errors": ["bridge missing"]},
            {"status": "recovered", "errors": ["bridge missing"]},
        ]
        service = DeploymentService(ConfigRepository(self.root / "state.db"), agent)

        # Arranque del plano de control: la topología se perdió con el reinicio, repara sin esperar.
        self.assertEqual(service.reconcile_active()["status"], "recovered")
        agent.reconcile.assert_called_with(active.config, [], True, client_ip=None)
        self.assertEqual(service.reconcile_active()["status"], "healthy")
        agent.reconcile.assert_called_with(active.config, [], False, client_ip=None)
        # En operación normal una deriva debe confirmarse en dos chequeos consecutivos.
        self.assertEqual(service.reconcile_active()["status"], "drift")
        agent.reconcile.assert_called_with(active.config, [], False, client_ip=None)
        self.assertEqual(service.reconcile_active()["status"], "recovered")
        agent.reconcile.assert_called_with(active.config, [], True, client_ip=None)
        self.assertEqual(self.repository.active_configuration().id, active.id)
        self.assertEqual(len(self.repository.list_deployments()), 1)

    # Comprueba que la reconciliación respete los despliegues simulados o pendientes.
    def test_dry_run_and_unconfirmed_deployments_are_never_replayed(self):
        agent = Mock(spec=NetworkAgent)
        agent.execution_mode = "host"
        service = DeploymentService(self.repository, agent)
        self.activation("APPLIED", "dry-run")
        self.assertEqual(service.reconcile_active()["status"], "skipped")
        self.activation("AWAITING_CONFIRMATION", "host")
        self.assertEqual(service.reconcile_active()["status"], "skipped")
        agent.reconcile.assert_not_called()

    # Verifica que la recuperación conserve los puertos asignados a otros puentes.
    def test_recovery_refuses_to_take_a_port_from_another_bridge(self):
        runner = CommandRunner()
        runner.mode = "host"
        agent = NetworkAgent(runner)
        snapshot = {"network": {
            "links": json.dumps([{"ifname": "wan0", "master": "other_bridge"}, {"ifname": "lan0"}]),
            "addresses": "[]",
        }}
        with (
            patch.object(agent, "verify", return_value={"ok": False, "errors": ["bridge missing"]}),
            patch.object(agent, "preflight", return_value={"ok": True, "protected_interfaces": []}),
            patch.object(agent, "snapshot", return_value=snapshot),
            patch.object(agent, "apply") as apply,
        ):
            self.assertEqual(agent.reconcile(BRIDGE, [], True)["status"], "blocked")
            apply.assert_not_called()

    # Simula la aparición tardía del agente y verifica la respuesta de salud.
    def test_api_waits_for_the_agent_socket_after_boot(self):
        with patch.dict(os.environ, {
            "WANSIM_V2_AGENT_SOCKET": str(self.root / "agent.sock"),
            "WANSIM_V2_AGENT_TOKEN": "fixture-token-with-at-least-32-characters",
        }):
            app = create_app(self.root / "api", api_key="fixture-api-key-with-24-characters")
        client = TestClient(app)
        self.assertEqual(client.get("/health").status_code, 503)
        with patch.object(app.state.service.agent, "_request", return_value={"execution_mode": "dry-run"}):
            self.assertEqual(client.get("/health").status_code, 200)
