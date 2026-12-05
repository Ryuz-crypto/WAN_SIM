from __future__ import annotations

import hashlib
import base64
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from wansim_v2.api import create_app
from wansim_v2.github_updates import GitHubUpdates
from wansim_v2.models import UpdateApplyRequest
from wansim_v2.network import CommandRunner, NetworkAgent
from wansim_v2.telegram import TelegramGateway

API_KEY = "test-operator-api-key-1234567890"
AUTH_HEADERS = {"X-WAN-SIM-API-Key": API_KEY}


class FailingRunner(CommandRunner):
    # Inicializa el estado del doble de prueba que registra las operaciones.
    def __init__(self) -> None:
        self.mode = "host"
        self.commands: list[list[str]] = []

    # Simula el resultado del comando según el escenario de red de la prueba.
    def run(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if command[:3] == ["ip", "addr", "replace"]:
            return CommandResult(False, command, "forced address failure")
        return CommandResult(True, command, "ok")

    # Responde a las consultas de estado utilizando los datos del host simulado.
    def probe(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if command == ["ip", "-j", "-s", "link", "show"]:
            return CommandResult(True, command, '[{"ifname":"wan0"},{"ifname":"lan0"}]')
        if command == ["ip", "-j", "addr", "show"]:
            return CommandResult(True, command, '[]')
        if command == ["ip", "-j", "route", "show"]:
            return CommandResult(True, command, '[]')
        if command[:2] == ["systemctl", "is-active"]:
            return CommandResult(False, command, "inactive")
        return CommandResult(True, command, "ok")


class RollbackFailingRunner(FailingRunner):
    # Simula el resultado del comando según el escenario de red de la prueba.
    def run(self, command: list[str], **kwargs: object):
        from wansim_v2.network import CommandResult

        if command == ["iptables-restore"]:
            self.commands.append(command)
            return CommandResult(False, command, "forced rollback failure")
        return super().run(command, **kwargs)


class ManagementRunner(CommandRunner):
    # Inicializa el estado del doble de prueba que registra las operaciones.
    def __init__(self) -> None:
        self.mode = "host"
        self.commands: list[list[str]] = []
        self.addresses = {"wan0": {"192.0.2.2"}, "lan0": set()}
        self.routes = [{"dst": "default", "gateway": "192.0.2.1", "dev": "wan0", "metric": 100}]
        self.forwarding = "0"

    # Simula el resultado del comando según el escenario de red de la prueba.
    def run(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if command[:3] == ["ip", "addr", "replace"]:
            self.addresses.setdefault(command[-1], set()).add(command[3].split("/")[0])
        elif command[:3] == ["ip", "addr", "del"]:
            self.addresses.setdefault(command[-1], set()).discard(command[3].split("/")[0])
        elif command[:4] == ["ip", "route", "replace", "default"]:
            self.routes = [{"dst": "default", "gateway": command[5], "dev": command[7], "metric": int(command[9])}]
        elif command[:2] == ["sysctl", "-w"]:
            self.forwarding = command[2].split("=")[1]
        return CommandResult(True, command, "ok")

    # Responde a las consultas de estado utilizando los datos del host simulado.
    def probe(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if command == ["ip", "-j", "-s", "link", "show"]:
            links = [{"ifname": name, "operstate": "UP", "address": f"00:00:00:00:00:0{index}", "stats64": {}} for index, name in enumerate(("wan0", "lan0"), start=1)]
            return CommandResult(True, command, json.dumps(links))
        if command == ["ip", "-j", "addr", "show"]:
            payload = [{"ifname": name, "addr_info": [{"family": "inet", "local": address} for address in addresses]} for name, addresses in self.addresses.items()]
            return CommandResult(True, command, json.dumps(payload))
        if command[:5] == ["ip", "-j", "route", "get", command[-1]]:
            return CommandResult(True, command, json.dumps([{"dst": command[-1], "gateway": "192.0.2.1", "dev": "wan0"}]))
        if command in (["ip", "-j", "route", "show"], ["ip", "-j", "route", "show", "default"]):
            return CommandResult(True, command, json.dumps(self.routes))
        if command[:4] == ["ip", "link", "show", command[-1]]:
            return CommandResult(command[-1] in self.addresses, command, "present")
        if command[0:1] == ["iptables"] and "-C" in command:
            return CommandResult(True, command, "present")
        if command[0:1] == ["iptables-save"]:
            output = f"*{command[-1]}\nCOMMIT\n" if "-t" in command else ""
            return CommandResult(True, command, output)
        if command[:2] == ["systemctl", "is-active"]:
            return CommandResult(False, command, "inactive")
        if command[:3] == ["sysctl", "-n", "net.ipv4.ip_forward"]:
            return CommandResult(True, command, self.forwarding)
        if command[:2] == ["tc", "qdisc"]:
            return CommandResult(True, command, "")
        return CommandResult(False, command, "missing")


class StickyNftChainRunner(CommandRunner):
    # Inicializa el estado del doble de prueba que registra las operaciones.
    def __init__(self) -> None:
        self.mode = "host"
        self.commands: list[list[str]] = []
        self.chains = {"WANSIM_POSTROUTING", "WANSIM_FORWARD"}

    # Simula el resultado del comando según el escenario de red de la prueba.
    def run(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if "-X" in command:
            self.chains.discard(command[-1])
        return CommandResult(True, command, "ok")

    # Responde a las consultas de estado utilizando los datos del host simulado.
    def probe(self, command: list[str], **_: object):
        from wansim_v2.network import CommandResult

        self.commands.append(command)
        if command[:2] == ["iptables-save", "-t"]:
            table = command[-1]
            chain = "WANSIM_POSTROUTING" if table == "nat" else "WANSIM_FORWARD"
            definition = f":{chain} - [0:0]\n" if chain in self.chains else ""
            return CommandResult(True, command, f"*{table}\n{definition}COMMIT\n")
        if command in (["ip", "-j", "addr", "show"], ["ip", "-j", "route", "show"]):
            return CommandResult(True, command, "[]")
        return CommandResult(False, command, "missing")



class RecordingTelegramGateway(TelegramGateway):
    # Inicializa el estado del doble de prueba que registra las operaciones.
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.webhooks: list[dict] = []
        self.deleted_webhooks: list[str] = []
        self.answered_callbacks: list[str] = []
        self.updates: list[dict] = [
            {"update_id": 1, "message": {"chat": {"id": 1001, "first_name": "Emilio", "type": "private"}, "text": "/start"}},
        ]
        self.fail_delivery = False

    # Registra el mensaje solicitado para verificarlo sin contactar con Telegram.
    def send_message(self, token: str, chat_id: int, text: str, keyboard=None) -> dict:
        if self.fail_delivery:
            return {"ok": False, "error": "forced Telegram failure"}
        self.messages.append({"token": token, "chat_id": chat_id, "text": text, "keyboard": keyboard})
        return {"ok": True}

    # Guarda el webhook de prueba con el que se sincronizó el bot.
    def set_webhook(self, token: str, url: str, secret: str) -> dict:
        self.webhooks.append({"token": token, "url": url, "secret": secret})
        return {"ok": True}

    # Registra la retirada del webhook en el servicio simulado.
    def delete_webhook(self, token: str) -> dict:
        self.deleted_webhooks.append(token)
        return {"ok": True}

    # Devuelve una identidad de bot reproducible.
    def get_me(self, token: str) -> dict:
        return {"ok": True, "response": {"ok": True, "result": {"first_name": "RYUZ NOC", "username": "ryuz_noc_bot"}}}

    # Devuelve las actualizaciones preparadas para la prueba del bot.
    def get_updates(self, token: str, offset: int | None = None, timeout: int = 0) -> dict:
        del token, timeout
        updates = [item for item in self.updates if offset is None or item.get("update_id", 0) >= offset]
        return {"ok": True, "response": {"ok": True, "result": updates}}

    # Simula la confirmación de un botón ante Telegram.
    def answer_callback(self, token: str, callback_id: str) -> dict:
        del token
        self.answered_callbacks.append(callback_id)
        return {"ok": True}


class ApiTests(unittest.TestCase):
    # Prepara las dependencias y el estado inicial de cada caso de prueba.
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.directory.name), NetworkAgent(CommandRunner("dry-run")), api_key=API_KEY)
        self.client = TestClient(self.app, headers=AUTH_HEADERS)

    # Libera el directorio temporal utilizado por el caso de prueba.
    def tearDown(self) -> None:
        self.directory.cleanup()

    # Construye el cuerpo de una solicitud de topología NAT para las pruebas de API.
    def nat_payload(self, *, lan_mode: str = "access") -> dict:
        return {
            "name": "Laboratorio doble WAN",
            "config": {
                "topology": "nat",
                "dhcpEnabled": True,
                "l3": {"segment": "10.254", "links": [{
                    "wan": "wan0", "lan": "lan0", "lanMode": lan_mode,
                    "vlans": 2, "startVlan": 100, "baseOctet": 10,
                    "wanMode": "manual", "wanCidr": "192.0.2.2/24", "wanGateway": "192.0.2.1",
                }]},
            },
        }

    # Consulta la salud de la API y comprueba el modo simulado inicial.
    def test_health_is_dry_run_by_default(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["execution_mode"], "dry-run")

    # Comprueba que las rutas operativas requieran autenticación.
    def test_operational_api_requires_operator_key(self) -> None:
        response = self.client.get("/api/v2/operations/overview", headers={"X-WAN-SIM-API-Key": ""})
        self.assertEqual(response.status_code, 401)

    # Envía un formulario con ambas secciones y valida la topología seleccionada.
    def test_wizard_payload_with_inactive_section_is_accepted(self) -> None:
        payload = self.nat_payload()
        payload["config"]["bridge"] = {"pairs": [{"input": "", "output": ""}]}
        response = self.client.post("/api/v2/configurations", json=payload)
        self.assertEqual(response.status_code, 201)
        config = response.json()["config"]
        self.assertEqual(config["topology"], "nat")
        self.assertIsNotNone(config["l3"])
        self.assertIsNone(config["bridge"])

    # Verifica que el modelo ignore la sección L3 de un borrador de puente.
    def test_bridge_payload_discards_inactive_l3_section(self) -> None:
        payload = {
            "name": "Laboratorio Bridge",
            "config": {
                "topology": "bridge", "dhcpEnabled": False,
                "bridge": {"pairs": [{"input": "wan0", "output": "lan0"}]},
                "l3": {"segment": "10.254", "links": [{"wan": "", "lan": ""}]},
            },
        }
        response = self.client.post("/api/v2/configurations", json=payload)
        self.assertEqual(response.status_code, 201)
        config = response.json()["config"]
        self.assertEqual(config["topology"], "bridge")
        self.assertIsNotNone(config["bridge"])
        self.assertIsNone(config["l3"])

    # Inspecciona el plan de acceso y comprueba que use el enlace físico.
    def test_access_plan_has_no_vlan_creation(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        plan = self.client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        commands = [item["command"] for item in plan["actions"]]
        self.assertIn(["ip", "addr", "replace", "10.254.10.1/24", "dev", "lan0"], commands)
        self.assertFalse(any("vlan" in command for command in commands))

    # Inspecciona los comandos de creación de VLAN en el plan etiquetado.
    def test_tagged_plan_creates_vlan_interfaces(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload(lan_mode="vlan")).json()
        plan = self.client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        self.assertTrue(any(item["command"][:3] == ["ip", "link", "add"] for item in plan["actions"]))

    # Comprueba STP y la conservación del reenvío en el plan de puente.
    def test_bridge_plan_enables_stp_and_never_disables_forwarding(self) -> None:
        payload = {
            "name": "Bridge con STP",
            "config": {
                "topology": "bridge", "dhcpEnabled": False,
                "bridge": {"pairs": [{"input": "wan0", "output": "lan0"}]},
            },
        }
        created = self.client.post("/api/v2/configurations", json=payload).json()
        plan = self.client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        commands = [item["command"] for item in plan["actions"]]
        self.assertIn(["ip", "link", "set", "br_wan1", "type", "bridge", "stp_state", "1"], commands)
        self.assertFalse(
            any("net.ipv4.ip_forward" in " ".join(command) and "ip_forward=0" in " ".join(command) for command in commands),
            "El plan Bridge no debe deshabilitar el forwarding global: rompe el plano de control Docker.",
        )

    # Compara la caducidad de una sesión normal y una sesión recordada.
    def test_remember_me_extends_session_expiry(self) -> None:
        self.client.post("/api/v2/auth/users", json={
            "username": "remember-user", "password": "remember-password-1234", "role": "operator",
        })
        anonymous = TestClient(self.app)
        normal = anonymous.post("/api/v2/auth/login", json={"username": "remember-user", "password": "remember-password-1234"}).json()
        remembered = anonymous.post("/api/v2/auth/login", json={"username": "remember-user", "password": "remember-password-1234", "remember": True}).json()
        self.assertFalse(normal["remember"])
        self.assertTrue(remembered["remember"])
        normal_expiry = datetime.fromisoformat(normal["expires_at"])
        remembered_expiry = datetime.fromisoformat(remembered["expires_at"])
        self.assertGreater(remembered_expiry - normal_expiry, timedelta(days=20))

    # Prueba la cabecera de sesión recordada y su revocación.
    def test_remembered_browser_session_requires_header_and_can_be_revoked(self) -> None:
        self.client.post("/api/v2/auth/users", json={
            "username": "browser-user", "password": "browser-password-1234", "role": "operator",
        })
        browser = TestClient(self.app, base_url="https://testserver")
        credentials = {"username": "browser-user", "password": "browser-password-1234"}
        browser_header = {"X-WAN-SIM-Session": "cookie"}
        normal = browser.post("/api/v2/auth/login", headers=browser_header, json=credentials)
        self.assertNotIn("set-cookie", normal.headers)

        login = browser.post("/api/v2/auth/login", headers=browser_header, json={**credentials, "remember": True})
        self.assertEqual(login.status_code, 200)
        cookie = login.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=strict", "expires="):
            self.assertIn(attribute, cookie)
        self.assertEqual(browser.get("/api/v2/auth/me").status_code, 401)
        self.assertEqual(browser.get("/api/v2/auth/me", headers=browser_header).json()["username"], "browser-user")

        self.assertEqual(browser.post("/api/v2/auth/logout", headers=browser_header).status_code, 200)
        self.assertEqual(browser.get("/api/v2/auth/me", headers=browser_header).status_code, 401)
        bearer = {"Authorization": f"Bearer {login.json()['token']}"}
        self.assertEqual(browser.get("/api/v2/auth/me", headers=bearer).status_code, 401)

    # Reabre el plano de control sobre el mismo directorio y comprueba el estado recuperado.
    def test_state_survives_app_restart_with_same_data_dir(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True})
        active = self.client.get("/api/v2/configurations/active/current").json()
        self.assertEqual(active["id"], created["id"])
        restarted = create_app(Path(self.directory.name), NetworkAgent(CommandRunner("dry-run")), api_key=API_KEY)
        restarted_client = TestClient(restarted, headers=AUTH_HEADERS)
        active_after = restarted_client.get("/api/v2/configurations/active/current").json()
        self.assertIsNotNone(active_after)
        self.assertEqual(active_after["id"], created["id"])
        listed = restarted_client.get("/api/v2/configurations").json()
        self.assertTrue(any(item["id"] == created["id"] for item in listed))

    # Comprueba que Doctor incluya el diagnóstico de persistencia.
    def test_doctor_reports_persistence_component(self) -> None:
        report = self.client.get("/api/v2/operations/doctor").json()
        self.assertTrue(any(item["component"] == "persistence" for item in report["checks"]))

    # Verifica que el plan de puente conserve el reenvío requerido por los puertos web.
    def test_bridge_plan_preserves_host_forwarding_for_published_web_ports(self) -> None:
        payload = {
            "name": "Bridge sin interrumpir Docker",
            "config": {
                "topology": "bridge", "dhcpEnabled": False,
                "bridge": {"pairs": [{"input": "wan0", "output": "lan0"}]},
            },
        }
        created = self.client.post("/api/v2/configurations", json=payload).json()
        plan = self.client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        self.assertTrue(any(action["id"] == "bridge-create-1" for action in plan["actions"]))
        self.assertFalse(any(action["command"] == ["sysctl", "-w", "net.ipv4.ip_forward=0"] for action in plan["actions"]))

    # Comprueba la activación lógica del borrador durante un despliegue simulado.
    def test_dry_run_deploy_activates_draft_without_host_changes(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployed = self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True})
        self.assertEqual(deployed.status_code, 200)
        self.assertEqual(deployed.json()["status"], "APPLIED")
        self.assertEqual(deployed.json()["result"]["mode"], "dry-run")
        active = self.client.get("/api/v2/configurations/active/current")
        self.assertEqual(active.json()["id"], created["id"])

    # Verifica que previsualizar el plan conserve la configuración activa.
    def test_plan_only_does_not_activate_configuration(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployed = self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": False}).json()
        self.assertEqual(deployed["status"], "PLANNED")
        self.assertIsNone(self.client.get("/api/v2/configurations/active/current").json())

    # Prueba el rechazo de una dirección WAN manual inválida.
    def test_invalid_manual_wan_is_rejected(self) -> None:
        payload = self.nat_payload()
        payload["config"]["l3"]["links"][0]["wanGateway"] = "not-an-ip"
        self.assertEqual(self.client.post("/api/v2/configurations", json=payload).status_code, 422)

    # Comprueba que la puerta de enlace manual pertenezca a la red WAN.
    def test_manual_gateway_must_be_inside_wan_network(self) -> None:
        payload = self.nat_payload()
        payload["config"]["l3"]["links"][0]["wanGateway"] = "198.51.100.1"
        response = self.client.post("/api/v2/configurations", json=payload)
        self.assertEqual(response.status_code, 422)

    # Revierte el despliegue y comprueba el rechazo de otra solicitud con el estado anterior.
    def test_rollback_marks_deployment(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployment = self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True}).json()
        before_rollback = self.app.state.repository.get_deployment(deployment["id"])
        result = self.client.post(f"/api/v2/deployments/{deployment['id']}/rollback")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["status"], "ROLLED_BACK")
        with self.assertRaises(ValueError):
            self.app.state.service.rollback(before_rollback)

    # Altera el snapshot y comprueba que la reversión preserve la configuración activa.
    def test_rollback_rejects_damaged_snapshot_before_changing_active_configuration(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployment = self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True}).json()
        with self.app.state.repository.connection() as connection:
            connection.execute("UPDATE snapshots SET host_state='{}' WHERE id=(SELECT snapshot_id FROM deployments WHERE id=?)", (deployment["id"],))
        result = self.client.post(f"/api/v2/deployments/{deployment['id']}/rollback")
        self.assertEqual(result.status_code, 409)
        self.assertIn("checksum", result.json()["detail"])
        self.assertEqual(self.app.state.repository.active_configuration().id, created["id"])

    # Aplica dos configuraciones y verifica que revertir la segunda reactive la primera.
    def test_rollback_restores_previous_active_configuration(self) -> None:
        first = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{first['id']}/deploy", json={"apply": True})
        second_payload = self.nat_payload(lan_mode="vlan")
        second_payload["name"] = "Siguiente topologia"
        second_payload["config"]["l3"]["links"][0]["baseOctet"] = 20
        second = self.client.post("/api/v2/configurations", json=second_payload).json()
        deployment = self.client.post(f"/api/v2/configurations/{second['id']}/deploy", json={"apply": True}).json()
        self.client.post(f"/api/v2/deployments/{deployment['id']}/rollback")
        active = self.client.get("/api/v2/configurations/active/current").json()
        self.assertEqual(active["id"], first["id"])

    # Fuerza un fallo al aplicar el plan y verifica la reversión del borrador.
    def test_failed_host_apply_rolls_back_and_never_activates_draft(self) -> None:
        runner = FailingRunner()
        app = create_app(Path(self.directory.name) / "failure", NetworkAgent(runner), api_key=API_KEY)
        client = TestClient(app, headers=AUTH_HEADERS)
        created = client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployment = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True, "confirmation": f"APLICAR {created['id']}"}).json()
        self.assertEqual(deployment["status"], "ROLLED_BACK")
        self.assertIn("forced address failure", deployment["result"]["error"])
        self.assertIsNone(client.get("/api/v2/configurations/active/current").json())
        self.assertFalse(any(command[:3] == ["ip", "addr", "del"] for command in runner.commands))

    # Fuerza un fallo al revertir y comprueba el diagnóstico del despliegue.
    def test_failed_host_rollback_is_reported_and_never_activates_draft(self) -> None:
        runner = RollbackFailingRunner()
        app = create_app(Path(self.directory.name) / "rollback-failure", NetworkAgent(runner), api_key=API_KEY)
        client = TestClient(app, headers=AUTH_HEADERS)
        created = client.post("/api/v2/configurations", json=self.nat_payload()).json()
        deployment = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True, "confirmation": f"APLICAR {created['id']}"}).json()
        self.assertEqual(deployment["status"], "ROLLBACK_FAILED")
        self.assertTrue(any(item["output"] == "forced rollback failure" for item in deployment["result"]["rollback"]))
        self.assertIsNone(client.get("/api/v2/configurations/active/current").json())

    # Verifica la frase de confirmación requerida para aplicar cambios al host.
    def test_host_apply_requires_exact_reactui_confirmation(self) -> None:
        runner = FailingRunner()
        client = TestClient(create_app(Path(self.directory.name) / "host-confirmation", NetworkAgent(runner), api_key=API_KEY), headers=AUTH_HEADERS)
        created = client.post("/api/v2/configurations", json=self.nat_payload()).json()
        denied = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True})
        self.assertEqual(denied.status_code, 409)
        self.assertFalse(any(command[:3] == ["ip", "addr", "replace"] for command in runner.commands))

    # Comprueba que la revisión muestre la interfaz de administración y el cambio propuesto.
    def test_review_identifies_management_interface_and_compares_change(self) -> None:
        runner = ManagementRunner()
        client = TestClient(create_app(Path(self.directory.name) / "management-review", NetworkAgent(runner), api_key=API_KEY), headers=AUTH_HEADERS)
        payload = self.nat_payload()
        payload["config"]["dhcpEnabled"] = False
        created = client.post("/api/v2/configurations", json=payload).json()
        review = client.post(f"/api/v2/configurations/{created['id']}/plan", headers={**AUTH_HEADERS, "X-Forwarded-For": "203.0.113.20"}).json()
        self.assertTrue(review["preflight"]["can_apply"])
        self.assertEqual(review["preflight"]["protected_interfaces"], ["wan0"])
        self.assertTrue(any(item["code"] == "management_interface" for item in review["preflight"]["issues"]))
        self.assertIn("RIESGO wan0", review["management_confirmation_phrase"])
        self.assertTrue(review["comparison"]["changes"])

    # Prueba el paso de pendiente a aplicado tras confirmar la conectividad.
    def test_management_change_waits_for_connectivity_confirmation(self) -> None:
        runner = ManagementRunner()
        app = create_app(Path(self.directory.name) / "management-confirm", NetworkAgent(runner), api_key=API_KEY)
        client = TestClient(app, headers={**AUTH_HEADERS, "X-Forwarded-For": "203.0.113.20"})
        payload = self.nat_payload()
        payload["config"]["dhcpEnabled"] = False
        created = client.post("/api/v2/configurations", json=payload).json()
        review = client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        denied = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True, "confirmation": f"APLICAR {created['id']}"})
        self.assertEqual(denied.status_code, 409)
        pending = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={
            "apply": True,
            "confirmation": f"APLICAR {created['id']}",
            "managementConfirmation": review["management_confirmation_phrase"],
        }).json()
        self.assertEqual(pending["status"], "AWAITING_CONFIRMATION")
        confirmed = client.post(f"/api/v2/deployments/{pending['id']}/confirm")
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["status"], "APPLIED")

    # Simula el vencimiento del plazo y comprueba la reversión automática.
    def test_management_confirmation_timeout_rolls_back(self) -> None:
        runner = ManagementRunner()
        app = create_app(Path(self.directory.name) / "management-timeout", NetworkAgent(runner), api_key=API_KEY)
        client = TestClient(app, headers={**AUTH_HEADERS, "X-Forwarded-For": "203.0.113.20"})
        payload = self.nat_payload()
        payload["config"]["dhcpEnabled"] = False
        created = client.post("/api/v2/configurations", json=payload).json()
        review = client.post(f"/api/v2/configurations/{created['id']}/plan").json()
        pending = client.post(f"/api/v2/configurations/{created['id']}/deploy", json={
            "apply": True,
            "confirmation": f"APLICAR {created['id']}",
            "managementConfirmation": review["management_confirmation_phrase"],
        }).json()
        app.state.service._expire_confirmation(pending["id"])
        rolled_back = client.get(f"/api/v2/deployments/{pending['id']}").json()
        self.assertEqual(rolled_back["status"], "ROLLED_BACK")
        self.assertEqual(rolled_back["result"]["reason"], "management-confirmation-timeout")

    # Comprueba la retirada de cadenas creadas después del snapshot.
    def test_rollback_removes_nft_chains_absent_from_snapshot(self) -> None:
        runner = StickyNftChainRunner()
        snapshot = {
            "iptables": "",
            "network": {"addresses": "[]", "routes": "[]"},
            "dhcp_config": {"exists": False, "content": ""},
            "dhcp_active": "",
        }
        results = NetworkAgent(runner).rollback([], snapshot, [])
        self.assertFalse(runner.chains)
        self.assertTrue(all(item["ok"] for item in results))
        self.assertIn(["iptables", "-t", "nat", "-X", "WANSIM_POSTROUTING"], runner.commands)
        self.assertIn(["iptables", "-t", "filter", "-X", "WANSIM_FORWARD"], runner.commands)

    # Ejercita las rutas operativas con el agente en simulación.
    def test_operations_endpoints_are_safe_in_dry_run(self) -> None:
        overview = self.client.get("/api/v2/operations/overview")
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.json()["execution_mode"], "dry-run")
        netem = self.client.post("/api/v2/operations/netem", json={"interface": "lan0", "delayMs": 80, "jitterMs": 5, "lossPercent": 1})
        self.assertEqual(netem.status_code, 200)
        self.assertEqual(netem.json()["mode"], "dry-run")
        restart = self.client.post("/api/v2/operations/services/restart", json={"service": "wansim.service"})
        self.assertEqual(restart.status_code, 200)
        blocked = self.client.post("/api/v2/operations/services/restart", json={"service": "ssh"})
        self.assertEqual(blocked.status_code, 400)

    # Comprueba autorizaciones por rol y su registro de auditoría.
    def test_sessions_roles_and_audit_enforce_least_privilege(self) -> None:
        admin = self.client.post("/api/v2/auth/users", json={
            "username": "admin", "password": "correct-horse-battery-staple", "role": "admin",
        })
        self.assertEqual(admin.status_code, 201)
        viewer = self.client.post("/api/v2/auth/users", json={
            "username": "observer", "password": "viewer-password-1234", "role": "viewer",
        })
        self.assertEqual(viewer.status_code, 201)

        anonymous = TestClient(self.app)
        login = anonymous.post("/api/v2/auth/login", json={"username": "observer", "password": "viewer-password-1234"})
        self.assertEqual(login.status_code, 200)
        session = {"Authorization": f"Bearer {login.json()['token']}"}
        self.assertEqual(anonymous.get("/api/v2/operations/doctor", headers=session).status_code, 200)
        denied = anonymous.post("/api/v2/configurations", headers=session, json=self.nat_payload())
        self.assertEqual(denied.status_code, 403)
        me = anonymous.get("/api/v2/auth/me", headers=session).json()
        self.assertEqual(me["role"], "viewer")
        events = self.client.get("/api/v2/audit/events").json()
        self.assertTrue(any(item["action"] == "auth.login" and item["actor"] == "observer" for item in events))

    # Prueba los límites para borrar la cuenta propia o el último administrador.
    def test_admin_can_delete_user_but_not_current_or_last_admin(self) -> None:
        admin = self.client.post("/api/v2/auth/users", json={
            "username": "primary-admin", "password": "primary-password-1234", "role": "admin",
        }).json()
        viewer = self.client.post("/api/v2/auth/users", json={
            "username": "temporary-viewer", "password": "temporary-password-1234", "role": "viewer",
        }).json()
        login = TestClient(self.app).post("/api/v2/auth/login", json={"username": "primary-admin", "password": "primary-password-1234"}).json()
        session = TestClient(self.app, headers={"Authorization": f"Bearer {login['token']}"})
        self.assertEqual(session.delete(f"/api/v2/auth/users/{viewer['id']}").status_code, 200)
        self.assertEqual(session.delete(f"/api/v2/auth/users/{admin['id']}").status_code, 409)
        self.assertFalse(any(item["id"] == viewer["id"] for item in self.client.get("/api/v2/auth/users").json()))
        events = self.client.get("/api/v2/audit/events").json()
        self.assertTrue(any(item["action"] == "user.delete" and item["target"] == viewer["id"] for item in events))

    # Consulta el catálogo y comprueba los datos disponibles para editar.
    def test_configurations_can_be_listed_for_editing(self) -> None:
        first = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        listed = self.client.get("/api/v2/configurations")
        self.assertEqual(listed.status_code, 200)
        self.assertTrue(any(item["id"] == first["id"] for item in listed.json()))

    # Recorre la ocultación, recuperación de visibilidad y eliminación de un borrador.
    def test_draft_configurations_can_be_hidden_restored_and_deleted(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        hidden = self.client.patch(f"/api/v2/configurations/{created['id']}/visibility", json={"hidden": True})
        self.assertEqual(hidden.status_code, 200)
        self.assertTrue(hidden.json()["hidden"])
        visible = self.client.patch(f"/api/v2/configurations/{created['id']}/visibility", json={"hidden": False})
        self.assertFalse(visible.json()["hidden"])
        deleted = self.client.delete(f"/api/v2/configurations/{created['id']}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get(f"/api/v2/configurations/{created['id']}").status_code, 404)

    # Verifica las restricciones de visibilidad y borrado para configuraciones en uso.
    def test_active_or_referenced_configuration_cannot_be_hidden_or_deleted(self) -> None:
        created = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{created['id']}/deploy", json={"apply": True})
        self.assertEqual(self.client.patch(f"/api/v2/configurations/{created['id']}/visibility", json={"hidden": True}).status_code, 409)
        self.assertEqual(self.client.delete(f"/api/v2/configurations/{created['id']}").status_code, 409)

    # Comprueba que purgar una configuración referenciada exija la frase correcta.
    def test_referenced_configuration_can_be_purged_with_exact_confirmation(self) -> None:
        first = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{first['id']}/deploy", json={"apply": True})
        second_payload = self.nat_payload(lan_mode="vlan")
        second_payload["config"]["l3"]["links"][0]["baseOctet"] = 40
        second = self.client.post("/api/v2/configurations", json=second_payload).json()
        self.client.post(f"/api/v2/configurations/{second['id']}/deploy", json={"apply": True})
        self.assertEqual(self.client.delete(f"/api/v2/configurations/{first['id']}").status_code, 409)
        rejected = self.client.post(f"/api/v2/configurations/{first['id']}/purge", json={"confirmation": "incorrecta"})
        self.assertEqual(rejected.status_code, 409)
        purged = self.client.post(f"/api/v2/configurations/{first['id']}/purge", json={"confirmation": f"PURGAR {first['id']}"})
        self.assertEqual(purged.status_code, 200)
        self.assertGreaterEqual(purged.json()["deployments"], 1)
        self.assertEqual(self.client.get(f"/api/v2/configurations/{first['id']}").status_code, 404)

    # Verifica la persistencia del tema y la validación de la carga TLS.
    def test_appearance_is_persisted_and_tls_upload_is_validated(self) -> None:
        appearance = {"primary": "#00aa88", "secondary": "#11bbdd", "header": "#123456", "icon": "network", "panel_name": "WAN Lab", "login_message": "Acceso del laboratorio"}
        saved = self.client.put("/api/v2/preferences/appearance", json=appearance)
        self.assertEqual(saved.status_code, 200)
        stored = self.client.get("/api/v2/preferences/appearance").json()
        for key, value in appearance.items():
            self.assertEqual(stored[key], value)
        self.assertEqual(stored["font"], "system")
        self.assertEqual(TestClient(self.app).get("/api/v2/preferences/appearance").status_code, 200)
        invalid_image = {**appearance, "brand_image": "data:text/html;base64,PHNjcmlwdD4="}
        self.assertEqual(self.client.put("/api/v2/preferences/appearance", json=invalid_image).status_code, 422)
        rejected = self.client.post("/api/v2/system/tls", json={
            "mode": "pem-bundle", "certificateData": base64.b64encode(b"test bundle").decode(),
            "confirmation": "incorrecta",
        })
        self.assertEqual(rejected.status_code, 409)
        accepted = self.client.post("/api/v2/system/tls", json={
            "mode": "pem-bundle", "certificateData": base64.b64encode(b"test bundle").decode(),
            "confirmation": "INSTALAR CERTIFICADO",
        })
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(accepted.json()["mode"], "dry-run")

    # Comprueba que las operaciones sobre interfaces protejan la conexión de administración.
    def test_interface_actions_protect_management_path(self) -> None:
        runner = ManagementRunner()
        client = TestClient(create_app(Path(self.directory.name) / "interface-actions", NetworkAgent(runner), api_key=API_KEY), headers=AUTH_HEADERS)
        blocked = client.post("/api/v2/operations/interfaces/action", json={"interface": "wan0", "action": "down"})
        self.assertEqual(blocked.status_code, 409)
        applied = client.post("/api/v2/operations/interfaces/action", json={"interface": "lan0", "action": "up"})
        self.assertEqual(applied.status_code, 200)
        self.assertIn(["ip", "link", "set", "lan0", "up"], runner.commands)

    # Prueba la creación, consulta y gestión de capturas a través del agente.
    def test_packet_capture_lifecycle_uses_structured_host_agent(self) -> None:
        runner = ManagementRunner()
        with tempfile.TemporaryDirectory() as capture_dir, patch.dict(os.environ, {"WANSIM_PCAP_DIR": capture_dir}):
            client = TestClient(create_app(Path(self.directory.name) / "pcap", NetworkAgent(runner), api_key=API_KEY), headers=AUTH_HEADERS)
            started = client.post("/api/v2/operations/captures", json={
                "interface": "lan0", "filterMode": "host", "host": "192.0.2.50", "durationSeconds": 30, "maxSizeMb": 16,
            })
            self.assertEqual(started.status_code, 202)
            capture_id = started.json()["id"]
            command = next(item for item in runner.commands if item[:1] == ["systemd-run"] and "tcpdump" in item)
            self.assertIn("192.0.2.50", command)
            self.assertIn("--property=LimitFSIZE=16M", command)
            self.assertTrue(command[command.index("-w") + 1].endswith(".pcap"))
            self.assertTrue(client.get("/api/v2/operations/captures").json())
            self.assertEqual(client.post(f"/api/v2/operations/captures/{capture_id}/stop").status_code, 200)
            self.assertEqual(client.delete(f"/api/v2/operations/captures/{capture_id}").status_code, 200)

    # Consulta una publicación oficial y comprueba la programación de su actualización.
    def test_official_v4_update_can_be_checked_and_scheduled(self) -> None:
        runner = ManagementRunner()
        agent = NetworkAgent(runner)
        client = TestClient(create_app(Path(self.directory.name) / "release-update", agent, api_key=API_KEY), headers=AUTH_HEADERS)
        tags = "\n".join(["abc\trefs/tags/v3.0.0-stable", "def\trefs/tags/v4.0.0-beta.2", "ghi\trefs/tags/v5.0.0"])
        with patch.object(agent.github_updates, "tags", return_value=tags):
            releases = client.get("/api/v2/system/releases").json()
            self.assertEqual(releases["latest"], "v5.0.0")
            self.assertEqual(releases["latest_stable"], "v3.0.0-stable")
            rejected = client.post("/api/v2/system/update", json={"version": "v4.0.0-beta.2", "confirmation": "incorrecta"})
            self.assertEqual(rejected.status_code, 409)
            accepted = client.post("/api/v2/system/update", json={"version": "v4.0.0-beta.2", "confirmation": "ACTUALIZAR v4.0.0-beta.2"})
            self.assertEqual(accepted.status_code, 202)
        self.assertTrue(any(command[:1] == ["systemd-run"] for command in runner.commands))

    # Verifica los permisos y el transporte exigidos para guardar el token.
    def test_github_token_is_admin_only_and_requires_https_to_save(self) -> None:
        agent = NetworkAgent()
        agent.github_updates = GitHubUpdates(Path(self.directory.name) / "installer" / "github-token")
        app = create_app(Path(self.directory.name) / "private-updates", agent, api_key=API_KEY)
        path = "/api/v2/system/github-token"
        token = "fixture_github_pat_read_only"
        https = TestClient(app, base_url="https://testserver", headers=AUTH_HEADERS)
        anonymous = TestClient(app, base_url="https://testserver")
        with patch.dict(os.environ, {"WANSIM_HTTPS_MODE": "off"}):
            http = TestClient(app, headers=AUTH_HEADERS)
            self.assertEqual(http.get(path).json(), {"configured": False, "can_set": False})
            self.assertEqual(http.put(path, json={"token": token}).status_code, 403)
            self.assertEqual(http.get(path, headers={"X-Forwarded-Proto": "https"}).json()["can_set"], False)
            self.assertEqual(anonymous.put(path, json={"token": token}).status_code, 401)
        with patch.dict(os.environ, {"WANSIM_HTTPS_MODE": "self-signed"}):
            self.assertTrue(http.get(path, headers={"X-Forwarded-Proto": "https"}).json()["can_set"])
            self.assertFalse(http.get(path).json()["can_set"])
        https.post("/api/v2/auth/users", json={
            "username": "viewer", "password": "viewer-password-1234", "role": "viewer",
        })
        login = anonymous.post("/api/v2/auth/login", json={
            "username": "viewer", "password": "viewer-password-1234",
        }).json()
        self.assertEqual(anonymous.put(path, headers={"Authorization": f"Bearer {login['token']}"}, json={"token": token}).status_code, 403)

        with patch.object(agent.github_updates, "_git", return_value="abc\tHEAD") as git:
            response = https.put(path, json={"token": token})
            self.assertEqual(response.json(), {"configured": True, "can_set": True})
            self.assertEqual(git.call_args.kwargs["token"], token)
        invalid = https.put(path, json={"token": token + "\n"})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(token, invalid.text)
        self.assertEqual(https.get(path).json(), {"configured": True, "can_set": True})
        self.assertNotIn(token, https.get("/api/v2/audit/events").text)
        self.assertEqual(https.delete(path).json(), {"configured": False, "can_set": True})

    # Valida etiquetas de versiones mayores posteriores con el modelo de actualización.
    def test_update_contract_accepts_future_major_versions(self) -> None:
        payload = UpdateApplyRequest(version="v10.2.3-rc.4", confirmation="ACTUALIZAR v10.2.3-rc.4")
        self.assertEqual(payload.version, "v10.2.3-rc.4")

    # Cambia la contraseña y comprueba la invalidación de la sesión anterior.
    def test_password_rotation_revokes_existing_session(self) -> None:
        self.client.post("/api/v2/auth/users", json={
            "username": "operator", "password": "operator-password-123", "role": "operator",
        })
        anonymous = TestClient(self.app)
        login = anonymous.post("/api/v2/auth/login", json={"username": "operator", "password": "operator-password-123"}).json()
        session = {"Authorization": f"Bearer {login['token']}"}
        changed = anonymous.post("/api/v2/auth/password", headers=session, json={
            "currentPassword": "operator-password-123", "newPassword": "operator-password-456",
        })
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(anonymous.get("/api/v2/auth/me", headers=session).status_code, 401)
        relogin = anonymous.post("/api/v2/auth/login", json={"username": "operator", "password": "operator-password-456"})
        self.assertEqual(relogin.status_code, 200)

    # Recorre la verificación de integridad y la restauración desde la API.
    def test_recovery_center_verifies_checksum_and_restores_snapshot(self) -> None:
        first = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{first['id']}/deploy", json={"apply": True})
        second_payload = self.nat_payload(lan_mode="vlan")
        second_payload["name"] = "Cambio posterior"
        second_payload["config"]["l3"]["links"][0]["baseOctet"] = 30
        second = self.client.post("/api/v2/configurations", json=second_payload).json()
        self.client.post(f"/api/v2/configurations/{second['id']}/deploy", json={"apply": True})
        snapshots = self.client.get("/api/v2/recovery/snapshots").json()
        target = next(item for item in snapshots if item["configuration_id"] == first["id"])
        self.assertTrue(target["integrity"])
        restored = self.client.post(
            f"/api/v2/recovery/snapshots/{target['id']}/restore",
            json={"confirmation": f"RESTAURAR {target['id']}"},
        )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["status"], "RESTORED")
        self.assertEqual(self.client.get("/api/v2/configurations/active/current").json()["id"], first["id"])

        with self.app.state.repository.connection() as connection:
            connection.execute("UPDATE snapshots SET checksum='alterado' WHERE id=?", (target["id"],))
        rejected = self.client.post(
            f"/api/v2/recovery/snapshots/{target['id']}/restore",
            json={"confirmation": f"RESTAURAR {target['id']}"},
        )
        self.assertEqual(rejected.status_code, 409)

    # Verifica la confirmación y auditoría al borrar un punto de recuperación.
    def test_snapshot_can_be_deleted_with_audited_confirmation(self) -> None:
        first = self.client.post("/api/v2/configurations", json=self.nat_payload()).json()
        self.client.post(f"/api/v2/configurations/{first['id']}/deploy", json={"apply": True})
        second_payload = self.nat_payload(lan_mode="vlan")
        second_payload["config"]["l3"]["links"][0]["baseOctet"] = 50
        second = self.client.post("/api/v2/configurations", json=second_payload).json()
        self.client.post(f"/api/v2/configurations/{second['id']}/deploy", json={"apply": True})
        target = next(item for item in self.client.get("/api/v2/recovery/snapshots").json() if item["configuration_id"] == first["id"])
        deleted = self.client.request("DELETE", f"/api/v2/recovery/snapshots/{target['id']}", json={"confirmation": f"BORRAR SNAPSHOT {target['id']}"})
        self.assertEqual(deleted.status_code, 200)
        self.assertFalse(any(item["id"] == target["id"] for item in self.client.get("/api/v2/recovery/snapshots").json()))

    # Comprueba los requisitos de integridad y autorización para restaurar el host.
    def test_host_backups_require_integrity_and_admin_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as backup_dir, patch.dict(os.environ, {"WANSIM_BACKUP_DIR": backup_dir}):
            archive = Path(backup_dir) / "wansim-2.0.8-prestable.tar.gz"
            archive.write_bytes(b"host backup")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            Path(f"{archive}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")

            listed = self.client.get("/api/v2/recovery/backups")
            self.assertEqual(listed.status_code, 200)
            self.assertTrue(listed.json()[0]["integrity"])
            rejected = self.client.post(
                f"/api/v2/recovery/backups/{archive.name}/restore",
                json={"confirmation": "incorrecta"},
            )
            self.assertEqual(rejected.status_code, 409)
            restored = self.client.post(
                f"/api/v2/recovery/backups/{archive.name}/restore",
                json={"confirmation": f"RESTAURAR BACKUP {archive.name}"},
            )
            self.assertEqual(restored.status_code, 200)
            self.assertTrue(restored.json()["ok"])

    # Inspecciona las acciones correctivas y los datos expuestos por Doctor.
    def test_doctor_returns_structured_remediation_without_secrets(self) -> None:
        report = self.client.get("/api/v2/operations/doctor")
        self.assertEqual(report.status_code, 200)
        body = report.json()
        self.assertIn(body["status"], ("ok", "warning", "error"))
        self.assertTrue(any(item["component"] == "database" for item in body["checks"]))
        self.assertNotIn(API_KEY, json.dumps(body))

    # Verifica el enmascaramiento de credenciales y los permisos de operación del bot.
    def test_telegram_bots_mask_tokens_and_enforce_permissions(self) -> None:
        gateway = RecordingTelegramGateway()
        client = TestClient(create_app(Path(self.directory.name) / "telegram", NetworkAgent(CommandRunner("dry-run")), gateway, API_KEY), headers=AUTH_HEADERS)
        created = client.post("/api/v2/telegram/bots", json={
            "name": "Monitor", "token": "123456:telegram-token-for-tests", "allowedChatIds": [1001], "permission": "read",
        })
        self.assertEqual(created.status_code, 201)
        body = created.json()
        self.assertNotIn("token", body["bot"])
        self.assertTrue(body["webhook_secret"])
        bot_id = body["bot"]["id"]
        with client.app.state.repository.connection() as connection:
            stored = connection.execute(
                "SELECT token_ciphertext, webhook_secret FROM telegram_bots WHERE id=?", (bot_id,),
            ).fetchone()
        self.assertNotIn("telegram-token-for-tests", stored["token_ciphertext"])
        self.assertNotEqual(stored["webhook_secret"], body["webhook_secret"])
        denied = client.post(f"/api/v2/telegram/bots/{bot_id}/webhook", json={"message": {"chat": {"id": 1001}, "text": "/status"}})
        self.assertEqual(denied.status_code, 403)
        status = client.post(
            f"/api/v2/telegram/bots/{bot_id}/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": body["webhook_secret"]},
            json={"message": {"chat": {"id": 1001}, "text": "/status"}},
        )
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()["action"], "status")
        self.assertEqual(gateway.messages[-1]["chat_id"], 1001)
        synced = client.post(f"/api/v2/telegram/bots/{bot_id}/sync", json={"publicBaseUrl": "https://wansim.example.test"})
        self.assertEqual(synced.status_code, 200)
        self.assertEqual(gateway.webhooks[-1]["url"], f"https://wansim.example.test/api/v2/telegram/bots/{bot_id}/webhook")
        denied_netem = client.post(
            f"/api/v2/telegram/bots/{bot_id}/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": body["webhook_secret"]},
            json={"callback_query": {"data": "netem|lan0|40|5|0", "message": {"chat": {"id": 1001}}}},
        )
        self.assertEqual(denied_netem.status_code, 403)
        listed = client.get("/api/v2/telegram/bots")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()[0]["permission"], "read")
        self.assertTrue(listed.json()[0]["webhook_url"].startswith("https://"))
        polling = client.post(f"/api/v2/telegram/bots/{bot_id}/polling")
        self.assertEqual(polling.status_code, 200)
        self.assertEqual(polling.json()["transport"], "polling")
        self.assertIsNone(client.get("/api/v2/telegram/bots").json()[0]["webhook_url"])

    # Comprueba la detección del chat y los botones ofrecidos por el bot.
    def test_telegram_autodetects_chat_id_and_exposes_professional_menu(self) -> None:
        gateway = RecordingTelegramGateway()
        client = TestClient(create_app(Path(self.directory.name) / "telegram-auto", NetworkAgent(CommandRunner("dry-run")), gateway, API_KEY), headers=AUTH_HEADERS)
        discovery = client.post("/api/v2/telegram/discover", json={"token": "123456:auto-detection-token"})
        self.assertEqual(discovery.json()["chat_ids"], [1001])
        created = client.post("/api/v2/telegram/bots", json={"token": "123456:auto-detection-token", "permission": "operate"})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["bot"]["allowed_chat_ids"], [1001])
        bot_id, secret = created.json()["bot"]["id"], created.json()["webhook_secret"]
        menu = client.post(f"/api/v2/telegram/bots/{bot_id}/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": secret}, json={"message": {"chat": {"id": 1001}, "text": "/menu"}})
        self.assertEqual(menu.status_code, 200)
        callbacks = json.dumps(gateway.messages[-1]["keyboard"])
        self.assertIn("menu|interfaces", callbacks)
        self.assertIn("menu|degradation", callbacks)
        self.assertIn("menu|language", callbacks)
        language = client.post(
            f"/api/v2/telegram/bots/{bot_id}/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": secret},
            json={"callback_query": {"id": "language-en", "data": "lang|en", "message": {"chat": {"id": 1001}}}},
        )
        self.assertEqual(language.status_code, 200)
        self.assertIn("Language updated", gateway.messages[-1]["text"])
        self.assertIn("General status", json.dumps(gateway.messages[-1]["keyboard"]))
        self.assertEqual(client.app.state.repository.get_setting(f"telegram.locale.{bot_id}.1001"), "en")

    # Ejercita la recepción de botones mediante sondeo de Telegram.
    def test_telegram_polling_processes_buttons_without_public_webhook(self) -> None:
        gateway = RecordingTelegramGateway()
        app = create_app(Path(self.directory.name) / "telegram-polling", NetworkAgent(CommandRunner("dry-run")), gateway, API_KEY)
        client = TestClient(app, headers=AUTH_HEADERS)
        created = client.post("/api/v2/telegram/bots", json={
            "name": "Ubuntu local", "token": "123456:polling-token-for-tests", "allowedChatIds": [1001], "permission": "operate",
        })
        self.assertEqual(created.status_code, 201)
        gateway.updates = [{
            "update_id": 20,
            "callback_query": {"id": "callback-20", "data": "menu|status", "message": {"chat": {"id": 1001}}},
        }]

        self.assertEqual(app.state.telegram.poll_once(), 1)
        self.assertEqual(gateway.deleted_webhooks, ["123456:polling-token-for-tests"])
        self.assertEqual(gateway.answered_callbacks, ["callback-20"])
        self.assertIn("Estado general", gateway.messages[-1]["text"])
        self.assertEqual(app.state.telegram.poll_once(), 0)
        self.assertEqual(len(gateway.messages), 1)

    # Reabre un registro antiguo y verifica el cifrado de su secreto de webhook.
    def test_plaintext_webhook_secret_is_migrated_to_encryption(self) -> None:
        gateway = RecordingTelegramGateway()
        root = Path(self.directory.name) / "telegram-migration"
        client = TestClient(create_app(root, NetworkAgent(CommandRunner("dry-run")), gateway, API_KEY), headers=AUTH_HEADERS)
        created = client.post("/api/v2/telegram/bots", json={
            "name": "Legacy", "token": "123456:legacy-telegram-token", "allowedChatIds": [1001], "permission": "read",
        }).json()
        bot_id, secret = created["bot"]["id"], created["webhook_secret"]
        with client.app.state.repository.connection() as connection:
            connection.execute("UPDATE telegram_bots SET webhook_secret=? WHERE id=?", (secret, bot_id))
        migrated = create_app(root, NetworkAgent(CommandRunner("dry-run")), gateway, API_KEY)
        with migrated.state.repository.connection() as connection:
            stored = connection.execute("SELECT webhook_secret FROM telegram_bots WHERE id=?", (bot_id,)).fetchone()[0]
        self.assertNotEqual(stored, secret)
        self.assertEqual(migrated.state.repository.get_telegram_bot_secret(bot_id)["webhook_secret"], secret)
        gateway.fail_delivery = True
        failed_delivery = client.post(f"/api/v2/telegram/bots/{bot_id}/test", json={"chatId": 1001})
        self.assertEqual(failed_delivery.status_code, 502)


class StorageMountTests(unittest.TestCase):
    # Identifica un sistema de archivos temporal bajo el directorio de estado.
    def test_detects_ephemeral_filesystem_for_data_dir(self) -> None:
        from wansim_v2.operations import EPHEMERAL_FILESYSTEMS, storage_mount_info

        mounts = "tmpfs /run tmpfs rw 0 0\n/dev/sda1 / ext4 rw 0 0\ntmpfs /var/lib/wansim tmpfs rw 0 0\n"
        info = storage_mount_info(Path("/var/lib/wansim"), mounts)
        self.assertEqual(info, {"mountpoint": "/var/lib/wansim", "fstype": "tmpfs"})
        self.assertIn(info["fstype"], EPHEMERAL_FILESYSTEMS)
        nested = storage_mount_info(Path("/var/lib/wansim/state.db"), mounts)
        self.assertEqual(nested["fstype"], "tmpfs")
        persistent = storage_mount_info(Path("/home/user/.wansim-v2"), mounts)
        self.assertEqual(persistent, {"mountpoint": "/", "fstype": "ext4"})
        self.assertNotIn(persistent["fstype"], EPHEMERAL_FILESYSTEMS)

    # Comprueba el resultado de consultar una tabla de montajes vacía.
    def test_empty_mount_table_returns_none(self) -> None:
        from wansim_v2.operations import storage_mount_info

        self.assertIsNone(storage_mount_info(Path("/any/path"), ""))


if __name__ == "__main__":
    unittest.main()
