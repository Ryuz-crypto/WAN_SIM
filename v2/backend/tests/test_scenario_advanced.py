from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from wansim_v2.api import create_app
from wansim_v2.network import CommandResult, CommandRunner, NetworkAgent
from wansim_v2.scenarios import ScenarioConflict, ScenarioPhase, ScenarioProfile, ScenarioRunner, gilbert_parameters

NOQUEUE = "qdisc noqueue 0: root refcnt 2"
INGRESS_LINE = "qdisc ingress ffff: parent ffff:fff1 ----------------"
KEY = "scenario-test-key-longer-than-24"
PROFILE = {
    "name": "Bidireccional", "interface": "bench0",
    "phases": [
        {"name": "Salida limitada", "duration_seconds": 10, "rate_kbit": 2000},
        {"name": "Entrada degradada", "duration_seconds": 10,
         "ingress": {"delay_ms": 50, "loss_percent": 20, "burst_length": 4, "rate_kbit": 1000}},
    ],
}


class SimulatedHost(CommandRunner):
    """Simula enlaces, colas raíz e ingress para seguir los recursos que crea cada ejecución."""

    def __init__(self):
        self.mode = "host"
        self.links = {"mgmt0": {"ifindex": 1, "kind": None}, "bench0": {"ifindex": 41, "kind": "veth"}}
        self.qdisc = {"bench0": NOQUEUE}
        self.ingress: set[str] = set()
        self.filters: dict[str, str] = {}
        self.commands: list[list[str]] = []
        self.fail_on: str | None = None

    def probe(self, command, **_):
        if command[:4] == ["tc", "qdisc", "show", "dev"]:
            device = command[4]
            lines = [self.qdisc.get(device, NOQUEUE)] + ([INGRESS_LINE] if device in self.ingress else [])
            return CommandResult(True, command, "\n".join(lines))
        if command == ["ip", "-j", "link", "show"]:
            return CommandResult(True, command, json.dumps([{"ifname": n, "ifindex": v["ifindex"]} for n, v in self.links.items()]))
        if command[:2] == ["ip", "-j"] and command[-2] == "dev":
            name = command[-1]
            if name not in self.links:
                return CommandResult(False, command, "Device does not exist")
            link = self.links[name]
            return CommandResult(True, command, json.dumps([{
                "ifname": name, "ifindex": link["ifindex"], "linkinfo": {"info_kind": link["kind"]},
            }]))
        return CommandResult(True, command, json.dumps([{"dev": "mgmt0"}]))

    def run(self, command, **_):
        self.commands.append(command)
        if self.fail_on and self.fail_on in " ".join(command):
            return CommandResult(False, command, f"fallo simulado: {self.fail_on}")
        if command[:3] == ["ip", "link", "add"]:
            self.links[command[3]] = {"ifindex": 100 + len(self.links), "kind": command[-1]}
        elif command[:3] == ["ip", "link", "del"]:
            self.links.pop(command[3])
            self.qdisc.pop(command[3], None)
        elif command[:3] == ["tc", "qdisc", "add"] and command[-1] == "ingress":
            self.ingress.add(command[4])
        elif command[:3] == ["tc", "qdisc", "del"] and command[-1] == "ingress":
            self.ingress.discard(command[4])
            self.filters.pop(command[4], None)
        elif command[:3] == ["tc", "filter", "add"]:
            self.filters[command[4]] = command[-1]
        elif command[:3] == ["tc", "qdisc", "replace"]:
            netem = command[command.index("netem") + 1:]
            previous = self.qdisc.get(command[4], "")
            # Igual que el kernel: replace conserva `rate` si la nueva cola no lo indica.
            if "rate" not in netem and " rate " in previous and previous.startswith("qdisc netem 7a51:"):
                kept = previous.split(" rate ", 1)[1].split()[0]
                netem = [*netem, "rate", kept]
            self.qdisc[command[4]] = " ".join(["qdisc netem 7a51: root refcnt 2 limit 1000", *netem]).strip()
        elif command[:3] == ["tc", "qdisc", "del"]:
            self.qdisc[command[4]] = NOQUEUE
        return CommandResult(True, command, "")

    def ifbs(self) -> list[str]:
        return [name for name, link in self.links.items() if link["kind"] == "ifb"]


class ImpairmentModelTests(unittest.TestCase):
    def test_existing_profiles_keep_egress_behaviour(self):
        phase = ScenarioPhase.model_validate({"name": "Legado", "duration_seconds": 5, "delay_ms": 200, "loss_percent": 5})
        self.assertIsNone(phase.ingress)
        self.assertEqual(phase.netem_args(), ["delay", "200.0ms", "loss", "5.0%"])

    def test_rate_and_gilbert_burst_loss(self):
        enter, leave = gilbert_parameters(20, 4)
        self.assertAlmostEqual(leave, 25)
        self.assertAlmostEqual(enter, 6.25)
        self.assertAlmostEqual(enter / (enter + leave), 0.20)
        phase = ScenarioPhase.model_validate({"name": "R", "duration_seconds": 5, "loss_percent": 20,
                                              "burst_length": 4, "rate_kbit": 2000})
        self.assertEqual(phase.netem_args(), ["loss", "gemodel", "6.2500%", "25.0000%", "rate", "2000kbit"])

    def test_rejects_incompatible_parameters(self):
        for invalid in (
            {"burst_length": 4},  # ráfagas sin pérdida
            {"loss_percent": 99, "burst_length": 2},  # p > 100 %
            {"rate_kbit": 1},
            {"ingress": {"jitter_ms": 5}},
            {"ingress": {"unknown": 1}},
        ):
            with self.assertRaises(ValidationError, msg=invalid):
                ScenarioPhase.model_validate({"name": "X", "duration_seconds": 1, **invalid})


class IngressRunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.host = SimulatedHost()
        self.runner = self.make_runner()
        for target, value in (("wansim_v2.scenarios.Timer", None),
                              ("wansim_v2.scenarios.ScenarioRunner._ifb_support", (True, "ok"))):
            patcher = patch(target, return_value=value) if value else patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_runner(self):
        return ScenarioRunner(NetworkAgent(self.host), self.root, Lock(), allow_host=True)

    def start(self, profile=PROFILE):
        return self.runner.start(uuid4(), ScenarioProfile.model_validate(profile), "operador", None)

    def assert_clean(self):
        self.assertEqual(self.host.ifbs(), [])
        self.assertEqual(self.host.ingress, set())
        self.assertEqual(self.host.qdisc["bench0"], NOQUEUE)

    def test_directions_are_applied_independently_and_resources_released(self):
        run = self.start()
        ifb = self.host.ifbs()
        self.assertEqual(len(ifb), 1)
        self.assertEqual(self.host.filters["bench0"], ifb[0])
        self.assertIn("rate 2000kbit", self.host.qdisc["bench0"])
        self.assertEqual(self.host.qdisc[ifb[0]], "qdisc netem 7a51: root refcnt 2 limit 1000")
        self.runner._on_timeout(run["id"])
        # La fase de entrada no debe heredar el límite de caudal de la salida.
        self.assertNotIn("rate", self.host.qdisc["bench0"])
        self.assertIn(["tc", "qdisc", "del", "dev", "bench0", "root"], self.host.commands)
        self.assertIn("gemodel", self.host.qdisc[ifb[0]])
        self.assertIn("rate 1000kbit", self.host.qdisc[ifb[0]])
        self.runner._on_timeout(run["id"])
        finished = self.runner.get(UUID(run["id"]))
        self.assertEqual(finished["status"], "COMPLETED")
        self.assertTrue(finished["ingress_resources"]["released"])
        self.assert_clean()

    def test_cancel_and_agent_restart_remove_the_ifb(self):
        run = self.start()
        self.assertEqual(self.runner.cancel(UUID(run["id"]))["status"], "CANCELLED")
        self.assert_clean()

        run = self.start()
        reopened = self.make_runner()
        reopened.recover()
        self.assertEqual(reopened.get(UUID(run["id"]))["status"], "INTERRUPTED")
        self.assert_clean()

    def test_only_resources_created_by_the_run_are_removed(self):
        run_id = uuid4()
        foreign = f"wsifb{run_id.hex[:8]}"
        self.host.links[foreign] = {"ifindex": 90, "kind": "ifb"}
        run = self.runner.start(None, ScenarioProfile.model_validate(PROFILE), "ci", None, run_id=run_id)
        self.assertEqual(run["status"], "FAILED")
        self.assertIn("no pertenece", run["error"])
        self.assertIn(foreign, self.host.links)
        self.assertNotIn(["ip", "link", "del", foreign], self.host.commands)
        self.assertEqual(self.host.ingress, set())

    def test_failed_redirect_rolls_back_partial_setup(self):
        self.host.fail_on = "mirred"
        run = self.start()
        self.assertEqual(run["status"], "FAILED")
        self.assert_clean()

    def test_rejects_foreign_ingress_and_missing_ifb_before_starting(self):
        self.host.ingress.add("bench0")
        with self.assertRaisesRegex(ScenarioConflict, "ingress o clsact"):
            self.start()
        caps = self.runner.capabilities("bench0", None)
        self.assertFalse(caps["egress"]["supported"])
        self.assertFalse(caps["ingress"]["supported"])
        self.host.ingress.clear()
        with patch.object(ScenarioRunner, "_ifb_support", return_value=(False, "El kernel no ofrece el módulo IFB.")):
            with self.assertRaisesRegex(ScenarioConflict, "IFB"):
                self.start()
            self.assertFalse(self.runner.capabilities("bench0", None)["ingress"]["supported"])
        self.assertEqual(self.runner.list(), [])
        self.assertEqual(self.host.commands, [])

    def test_egress_only_profiles_do_not_create_an_ifb(self):
        run = self.start({**PROFILE, "phases": [PROFILE["phases"][0]]})
        self.assertNotIn("ingress_resources", run)
        self.assertEqual(self.host.ifbs(), [])
        self.runner._on_timeout(run["id"])
        self.assert_clean()

    def test_capabilities_report_management_interface(self):
        caps = self.runner.capabilities("mgmt0", None)
        self.assertFalse(caps["egress"]["supported"])
        self.assertIn("administración", caps["egress"]["reason"])
        self.assertTrue(self.runner.capabilities("bench0", None)["ingress"]["supported"])


class IfbSupportTests(unittest.TestCase):
    def test_modprobe_failure_is_inconclusive_without_the_running_kernel_modules(self):
        host = SimulatedHost()
        runner = ScenarioRunner(NetworkAgent(host), Path(tempfile.gettempdir()), Lock(), allow_host=True)
        missing = CommandResult(False, ["modprobe"], "not found")
        real_exists, real_is_dir = Path.exists, Path.is_dir
        for has_modules, expected in ((True, False), (False, None)):
            with patch.object(Path, "exists", lambda path: False if str(path) == "/sys/module/ifb" else real_exists(path)), \
                    patch.object(Path, "is_dir", lambda path: has_modules if str(path).startswith("/lib/modules/") else real_is_dir(path)), \
                    patch("wansim_v2.scenarios.shutil.which", return_value="/usr/sbin/modprobe"), \
                    patch.object(host, "probe", return_value=missing):
                self.assertIs(runner._ifb_support()[0], expected, has_modules)


class CapabilityApiTests(unittest.TestCase):
    def test_dry_run_capabilities_and_validation(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = create_app(Path(directory.name), NetworkAgent(CommandRunner("dry-run")), api_key=KEY)
        client = TestClient(app, headers={"X-WAN-SIM-API-Key": KEY})
        caps = client.get("/api/v2/scenario-capabilities/bench0").json()
        self.assertTrue(caps["ingress"]["supported"] and caps["rate"] and caps["burst_loss"])
        self.assertEqual(client.get("/api/v2/scenario-capabilities/bad;name").status_code, 422)
        created = client.post("/api/v2/scenarios", json=PROFILE)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["phases"][1]["ingress"]["burst_length"], 4)


if __name__ == "__main__":
    unittest.main()
