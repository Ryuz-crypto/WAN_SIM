"""Comprueba el colector y las métricas a través de interfaces virtuales desechables."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from wansim_v2.scenario_probe import ScenarioAPI


KEY = "integration-scenario-report-api-key"
TOKEN = "integration-scenario-report-agent-token"
API = "http://198.19.10.1:18080"
TARGET = "http://198.19.20.1:18081"
NAMESPACE = "ws-scenario-probe"


def ip(*args: str, **options):
    """Configura únicamente los enlaces virtuales de esta prueba."""
    subprocess.run(["ip", *args], check=True, **options)


def wait_for_api(client: ScenarioAPI) -> None:
    """Espera al plano de control mientras arranca el agente por socket Unix."""
    deadline = time.monotonic() + 20
    last_error = None
    while time.monotonic() < deadline:
        try:
            client.request("/scenario-runs")
            return
        except (OSError, RuntimeError) as error:
            last_error = error
            time.sleep(0.2)
    raise RuntimeError(f"El plano de control no respondió: {last_error}")


def stop_process(process: subprocess.Popen) -> None:
    """Detiene el servidor antes de retirar sus archivos de prueba."""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def exercise_cli(client: ScenarioAPI, fixture: Path) -> None:
    """Verifica los códigos de aprobación, umbral incumplido y cancelación de la CLI."""
    profile = {
        "name": "Medición en namespace", "interface": "wsprobe-app",
        "phases": [
            {"name": "Normal", "duration_seconds": 4},
            {"name": "Interrupción", "duration_seconds": 4, "loss_percent": 100},
            {"name": "Recuperación", "duration_seconds": 4},
        ],
    }
    fixture.write_text(json.dumps(profile))
    base = ["ip", "netns", "exec", NAMESPACE, sys.executable, "-m", "wansim_v2.scenario_cli"]
    argv = [*base, "run", str(fixture), "--url", API, "--icmp", "198.19.20.1", "--http", TARGET]
    env = {**os.environ, "WANSIM_API_KEY": KEY, "NO_PROXY": "198.19.10.1,198.19.20.1"}

    blocked = subprocess.run(argv, env=env, text=True, capture_output=True, timeout=10)
    assert blocked.returncode == 2, blocked
    assert not client.request("/scenario-runs"), "La CLI inició una ejecución sin --apply"

    for expected, flags in ((0, ["--max-recovery-seconds", "4"]), (1, ["--min-http-availability-percent", "100"])):
        result = subprocess.run([*argv, "--apply", *flags], env=env, text=True, capture_output=True, timeout=30)
        assert result.returncode == expected, (result.stdout, result.stderr)
        report = json.loads(result.stdout)
        normal, interrupted, recovery = report["phases"]
        assert normal["samples"] and normal["http_availability_percent"] == 100, report
        assert interrupted["loss_percent"] == 100 and interrupted["http_availability_percent"] == 0, report
        assert recovery["http_availability_percent"] == 100 and report["recovery_status"] == "RECOVERED", report
        assert report["result"] == ("PASS" if expected == 0 else "FAIL"), report

    profile["name"] = "Cancelar desde CI"
    profile["phases"][0]["duration_seconds"] = 30
    fixture.write_text(json.dumps(profile))
    process = subprocess.Popen([*argv, "--apply"], env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        active = None
        while active is None and time.monotonic() < deadline:
            active = next((run for run in client.request("/scenario-runs") if run["status"] == "RUNNING"), None)
            if active is None:
                time.sleep(0.2)
        assert active and active["profile"]["name"] == profile["name"]
        process.terminate()
        out, err = process.communicate(timeout=15)
        assert process.returncode == 2, (out, err)
        status = subprocess.run([*base, "status", active["id"], "--url", API], env=env, check=True, text=True, capture_output=True, timeout=10)
        assert json.loads(status.stdout)["status"] == "CANCELLED", status.stdout
        root_qdisc = subprocess.check_output(["tc", "qdisc", "show", "dev", "wsprobe-app"], text=True)
        assert "qdisc noqueue" in root_qdisc and "netem" not in root_qdisc, root_qdisc
    finally:
        stop_process(process)


def main() -> None:
    """Simula una interrupción total por fases y confirma el informe del cliente aislado."""
    ip("netns", "add", NAMESPACE)
    try:
        for interface, peer, network in (
            ("wsprobe-control", "wscontrol-peer", "198.19.10"),
            ("wsprobe-app", "wsapp-peer", "198.19.20"),
        ):
            ip("link", "add", interface, "type", "veth", "peer", "name", peer, "netns", NAMESPACE)
            ip("addr", "add", network + ".1/24", "dev", interface)
            ip("link", "set", interface, "up")
            ip("-n", NAMESPACE, "addr", "add", network + ".2/24", "dev", peer)
            ip("-n", NAMESPACE, "link", "set", peer, "up")
        ip("-n", NAMESPACE, "link", "set", "lo", "up")
        with TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            socket = str(root / "agent.sock")
            env = {
                **os.environ, "WANSIM_V2_AGENT_TOKEN": TOKEN, "WANSIM_V2_API_KEY": KEY,
                "WANSIM_V2_EXECUTION_MODE": "host", "WANSIM_V2_ALLOW_HOST_APPLY": "1",
                "WANSIM_V2_DATA_DIR": str(root / "db"), "STATE_DIRECTORY": str(root / "agent"),
                "WANSIM_TELEGRAM_POLLING": "0",
            }
            cleanup.callback(stop_process, subprocess.Popen([
                sys.executable, "-m", "uvicorn", "wansim_v2.agent_server:app", "--uds", socket,
            ], env=env))
            cleanup.callback(stop_process, subprocess.Popen([
                sys.executable, "-m", "uvicorn", "wansim_v2.api:app", "--host", "198.19.10.1", "--port", "18080",
            ], env={**env, "WANSIM_V2_AGENT_SOCKET": socket}))
            cleanup.callback(stop_process, subprocess.Popen([
                sys.executable, "-m", "http.server", "18081", "--bind", "198.19.20.1", "--directory", directory,
            ]))
            client = ScenarioAPI(API, KEY)
            wait_for_api(client)
            exercise_cli(client, root / "scenario.json")
            print("Informe ICMP y HTTP verificado desde el cliente aislado.")
    finally:
        ip("netns", "delete", NAMESPACE)


if __name__ == "__main__":
    main()
