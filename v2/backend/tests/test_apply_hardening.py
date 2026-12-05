from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import httpx

from wansim_v2.agent_client import RemoteNetworkAgent
from wansim_v2.models import CommandAction, TopologyConfig
from wansim_v2.network import ApplyOutcome, CommandRunner, NetworkAgent
from wansim_v2.repository import ConfigRepository
from wansim_v2.service import DeploymentService


BRIDGE = TopologyConfig.model_validate({
    "topology": "bridge", "dhcpEnabled": False,
    "bridge": {"pairs": [{"input": "wan0", "output": "lan0"}]},
})
TOKEN = "fixture-token-with-at-least-32-characters"


class IptablesLockTests(unittest.TestCase):
    # Verifica la espera de iptables cuando Docker mantiene el bloqueo de xtables.
    def test_iptables_waits_for_the_xtables_lock_held_by_docker(self):
        wait = CommandRunner._with_lock_wait
        self.assertEqual(
            wait(["iptables", "-t", "nat", "-C", "POSTROUTING", "-j", "X"]),
            ["iptables", "-w", "10", "-t", "nat", "-C", "POSTROUTING", "-j", "X"],
        )
        self.assertEqual(wait(["iptables", "-w", "3", "-S"]), ["iptables", "-w", "3", "-S"])
        for untouched in (["ip", "link", "show"], ["iptables-save", "-t", "nat"], ["iptables-restore"]):
            self.assertEqual(wait(untouched), untouched)


class BridgeForwardingTests(unittest.TestCase):
    # Comprueba las reglas que permiten el tráfico L2 con la política de Docker.
    def test_bridge_plan_accepts_bridged_frames_that_docker_would_drop(self):
        actions = {item.id: item for item in NetworkAgent(CommandRunner("dry-run")).plan(BRIDGE)}
        self.assertEqual(actions["nat-prepare"].command, ["wansim-agent", "nat", "prepare"])
        ids = list(actions)
        for role, member in (("in", "wan0"), ("out", "lan0")):
            action = actions[f"bridge-forward-{role}-1"]
            self.assertEqual(action.command, [
                "iptables", "-t", "filter", "-A", "WANSIM_FORWARD", "-m", "physdev",
                "--physdev-is-bridged", "--physdev-in", member, "-j", "ACCEPT",
            ])
            self.assertIn("-D", action.undo)
            self.assertLess(ids.index("nat-prepare"), ids.index(action.id))


class BridgeNetfilterGatingTests(unittest.TestCase):
    """La regla physdev carga br_netfilter como efecto secundario; sólo debe aplicarse si ya está activo."""

    # Construye un agente que simula el valor de br_netfilter indicado.
    def agent(self, sysctl_value: str | None):
        class Runner(CommandRunner):
            # Inicializa el estado del doble de prueba que registra las operaciones.
            def __init__(self):
                self.mode = "host"
                self.commands: list[list[str]] = []

            # Simula el resultado del comando según el escenario de red de la prueba.
            def run(self, command, **_):
                from wansim_v2.network import CommandResult
                self.commands.append(command)
                return CommandResult(True, command, "ok")

            # Responde a las consultas de estado utilizando los datos del host simulado.
            def probe(self, command, **_):
                from wansim_v2.network import CommandResult
                self.commands.append(command)
                return CommandResult(False, command, "missing")

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        sysctl = Path(directory.name) / "bridge-nf-call-iptables"
        if sysctl_value is not None:
            sysctl.write_text(sysctl_value + "\n")
        agent = NetworkAgent(Runner())
        agent.BRIDGE_NF_SYSCTL = sysctl
        return agent

    # Selecciona los comandos de la prueba que usan physdev.
    def physdev_commands(self, agent):
        return [command for command in agent.runner.commands if "physdev" in command]

    # Verifica que el agente omita las reglas physdev cuando br_netfilter está inactivo.
    def test_physdev_rules_are_skipped_without_br_netfilter(self):
        for value in (None, "0"):
            agent = self.agent(value)
            rule = next(item for item in agent.plan(BRIDGE) if item.id == "bridge-forward-in-1")
            result, changed = agent._execute_action(rule, BRIDGE)
            self.assertTrue(result.ok)
            self.assertFalse(changed)
            self.assertEqual(result.output, "skipped:br_netfilter-inactive")
            agent.cleanup_obsolete([rule], [])
            agent.rollback([rule], {})
            self.assertEqual(self.physdev_commands(agent), [], f"br_netfilter={value}")

    # Comprueba que physdev se aplique cuando el tráfico L2 pasa por FORWARD.
    def test_physdev_rules_are_applied_when_bridged_frames_traverse_forward(self):
        agent = self.agent("1")
        rule = next(item for item in agent.plan(BRIDGE) if item.id == "bridge-forward-in-1")
        result, changed = agent._execute_action(rule, BRIDGE)
        self.assertTrue(result.ok and changed)
        self.assertIn(rule.command, agent.runner.commands)


class DeploymentFailureTests(unittest.TestCase):
    # Prepara las dependencias y el estado inicial de cada caso de prueba.
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repository = ConfigRepository(Path(directory.name) / "state.db")

    # Simula un fallo del agente durante la reversión y verifica el estado final registrado.
    def test_unreachable_agent_during_rollback_still_leaves_a_final_deployment_state(self):
        agent = Mock(spec=NetworkAgent)
        agent.execution_mode = "host"
        agent.plan.return_value = [CommandAction(id="a", phase="apply", description="a", command=["true"], undo=["false"])]
        agent.preflight.return_value = {"ok": True, "management": {}}
        agent.snapshot.return_value = {"mode": "host"}
        agent.cleanup_conflicts.return_value = []
        agent.apply.side_effect = RuntimeError("No se pudo contactar al agente: ReadTimeout")
        agent.rollback.side_effect = RuntimeError("Agente HTTP 423: Otra operación de red está en curso.")
        service = DeploymentService(self.repository, agent)
        configuration = self.repository.create_configuration("Bridge", BRIDGE)

        deployment = service.deploy(configuration, apply=True)

        self.assertEqual(deployment.status, "ROLLBACK_FAILED")
        self.assertIn("ReadTimeout", deployment.result["error"])
        self.assertFalse(deployment.result["rollback"][0]["ok"])
        self.assertEqual(self.repository.get_deployment(deployment.id).status, "ROLLBACK_FAILED")
        self.assertIsNone(self.repository.active_configuration())

    # Comprueba el tratamiento de la configuración activa si falla una sustitución.
    def test_failed_rollback_of_a_replacement_deactivates_nothing_it_did_not_replace(self):
        agent = Mock(spec=NetworkAgent)
        agent.execution_mode = "host"
        agent.plan.return_value = []
        agent.preflight.return_value = {"ok": True, "management": {}}
        agent.snapshot.return_value = {}
        agent.cleanup_conflicts.return_value = []
        agent.apply.side_effect = [ApplyOutcome([], []), RuntimeError("timeout"), RuntimeError("timeout")]
        agent.verify.return_value = {"ok": True}
        agent.cleanup_obsolete.return_value = []
        agent.rollback.return_value = []
        service = DeploymentService(self.repository, agent)
        first = self.repository.create_configuration("Primera", BRIDGE)
        self.assertEqual(service.deploy(first, apply=True).status, "APPLIED")
        second = self.repository.create_configuration("Segunda", BRIDGE)

        deployment = service.deploy(second, apply=True)

        self.assertEqual(deployment.status, "ROLLBACK_FAILED")
        self.assertIn("timeout", deployment.result["recovery"][0]["output"])


class AgentClientTests(unittest.TestCase):
    # Construye un agente de prueba con el comportamiento indicado.
    def agent_with(self, handler):
        agent = RemoteNetworkAgent("/nonexistent.sock", TOKEN)
        agent.client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://wansim-agent", timeout=35.0)
        return agent

    # Verifica cómo comunica el cliente un rechazo del agente por nonce repetido.
    def test_replayed_nonce_is_reported_as_an_agent_error_not_a_crash(self):
        agent = self.agent_with(lambda request: httpx.Response(409, json={"detail": "Solicitud repetida."}))
        with self.assertRaisesRegex(RuntimeError, "Solicitud repetida"):
            agent.interfaces()

    # Inspecciona los plazos enviados por el cliente durante las operaciones largas.
    def test_long_operations_wait_longer_than_the_default_timeout(self):
        seen: dict[str, float] = {}

        # Registra el plazo de espera de cada consulta y devuelve la respuesta simulada.
        def handler(request: httpx.Request) -> httpx.Response:
            seen[request.url.path] = request.extensions["timeout"]["read"]
            return httpx.Response(200, json={"results": [], "applied_actions": []} if request.url.path == "/v1/apply" else [])

        agent = self.agent_with(handler)
        agent.apply([], BRIDGE)
        agent.rollback([], {}, [])
        agent.cleanup_obsolete([], [])
        agent.cleanup_conflicts([], [])
        agent.interfaces()
        for path in ("/v1/apply", "/v1/rollback", "/v1/cleanup-obsolete", "/v1/cleanup-conflicts"):
            self.assertGreaterEqual(seen[path], 300, path)
        self.assertEqual(seen["/v1/interfaces"], 35.0)


if __name__ == "__main__":
    unittest.main()
