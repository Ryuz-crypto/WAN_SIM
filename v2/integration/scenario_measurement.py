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
from uuid import uuid4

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


THROUGHPUT = Path(__file__).with_name("throughput.py")
LIMIT_KBIT = 4000


def ifb_devices() -> list[str]:
    """Lista los IFB presentes para comprobar que la ejecución no deja recursos."""
    links = json.loads(subprocess.check_output(["ip", "-j", "link", "show", "type", "ifb"], text=True) or "[]")
    return [link["ifname"] for link in links]


def assert_clean(interface: str) -> None:
    """Confirma que la interfaz vuelve a su cola original y sin redirección de entrada."""
    qdiscs = subprocess.check_output(["tc", "qdisc", "show", "dev", interface], text=True)
    assert "netem" not in qdiscs and "ingress" not in qdiscs, qdiscs
    assert not [name for name in ifb_devices() if name.startswith("wsifb")], ifb_devices()


def measure_throughput(direction: str, port: int) -> float:
    """Mide kbit/s de salida (host → cliente) o de entrada (cliente → host) por la interfaz emulada."""
    in_namespace = ["ip", "netns", "exec", NAMESPACE]
    if direction == "salida":
        receiver = [*in_namespace, sys.executable, str(THROUGHPUT), "sink", "198.19.20.2", str(port), "3"]
        sender = [sys.executable, str(THROUGHPUT), "source", "198.19.20.2", str(port), "8"]
    else:
        receiver = [sys.executable, str(THROUGHPUT), "sink", "198.19.20.1", str(port), "3"]
        sender = [*in_namespace, sys.executable, str(THROUGHPUT), "source", "198.19.20.1", str(port), "8"]
    sink = subprocess.Popen(receiver, stdout=subprocess.PIPE, text=True)
    try:
        time.sleep(0.3)
        subprocess.run(sender, check=True, timeout=15)
        out, _ = sink.communicate(timeout=15)
    finally:
        stop_process(sink)
    return json.loads(out)["kbit_per_second"]


def burst_loss() -> tuple[float, float]:
    """Envía 400 ICMP a 100 pps y devuelve la pérdida y la longitud media de las rachas perdidas."""
    output = subprocess.run(
        ["ping", "-n", "-i", "0.01", "-c", "400", "-W", "1", "198.19.20.2"],
        text=True, capture_output=True, timeout=30,
    ).stdout
    received = {int(part.split("=")[1]) for part in output.split() if part.startswith("icmp_seq=")}
    lost = [seq not in received for seq in range(1, 401)]
    runs, current = [], 0
    for missing in lost:
        if missing:
            current += 1
        elif current:
            runs.append(current)
            current = 0
    if current:
        runs.append(current)
    return sum(lost) * 100 / len(lost), (sum(runs) / len(runs) if runs else 0.0)


def wait_phase(client: ScenarioAPI, run_id: str, index: int) -> None:
    """Sincroniza la medición con la fase publicada por el agente."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = client.request(f"/scenario-runs/{run_id}")
        assert run["status"] == "RUNNING", run
        if run["phase_index"] == index:
            return
        time.sleep(0.2)
    raise AssertionError(f"La ejecución no llegó a la fase {index}.")


def exercise_advanced(client: ScenarioAPI) -> dict:
    """Comprueba caudal por sentido, pérdida en ráfagas y limpieza del IFB al terminar y cancelar."""
    interface = "wsprobe-app"
    caps = client.request(f"/scenario-capabilities/{interface}")
    assert caps["egress"]["supported"] and caps["ingress"]["supported"] is not False, caps
    profile = {"name": "Emulación avanzada", "interface": interface, "phases": [
        {"name": "Salida limitada", "duration_seconds": 15, "rate_kbit": LIMIT_KBIT},
        {"name": "Entrada limitada", "duration_seconds": 15, "ingress": {"rate_kbit": LIMIT_KBIT}},
        {"name": "Ráfagas de salida", "duration_seconds": 12, "loss_percent": 20, "burst_length": 4},
    ]}
    run = client.request("/scenario-runs", "POST", {"profile": profile, "run_id": str(uuid4()), "expected_mode": "host"})
    assert run["status"] == "RUNNING", run
    measured: dict = {}
    wait_phase(client, run["id"], 0)
    assert any(name.startswith("wsifb") for name in ifb_devices()), "No se creó el IFB de entrada."
    measured["egress_limited"] = {"salida": measure_throughput("salida", 18091), "entrada": measure_throughput("entrada", 18092)}
    wait_phase(client, run["id"], 1)
    measured["ingress_limited"] = {"salida": measure_throughput("salida", 18093), "entrada": measure_throughput("entrada", 18094)}
    wait_phase(client, run["id"], 2)
    measured["burst_loss_percent"], measured["mean_burst_packets"] = burst_loss()
    for phase, limited, free in (("egress_limited", "salida", "entrada"), ("ingress_limited", "entrada", "salida")):
        values = measured[phase]
        # El sentido elegido respeta el límite; el opuesto conserva el caudal del veth.
        assert 0.5 * LIMIT_KBIT <= values[limited] <= 1.25 * LIMIT_KBIT, measured
        assert values[free] >= 5 * LIMIT_KBIT, measured
    assert 5 <= measured["burst_loss_percent"] <= 45, measured
    assert measured["mean_burst_packets"] >= 2, measured

    deadline = time.monotonic() + 30
    while client.request(f"/scenario-runs/{run['id']}")["status"] == "RUNNING" and time.monotonic() < deadline:
        time.sleep(0.5)
    finished = client.request(f"/scenario-runs/{run['id']}")
    assert finished["status"] == "COMPLETED" and finished["ingress_resources"]["released"], finished
    assert_clean(interface)

    profile = {"name": "Cancelar entrada", "interface": interface, "phases": [
        {"name": "Entrada", "duration_seconds": 60, "ingress": {"delay_ms": 100}},
    ]}
    run = client.request("/scenario-runs", "POST", {"profile": profile, "run_id": str(uuid4()), "expected_mode": "host"})
    assert ifb_devices(), "No se creó el IFB antes de cancelar."
    cancelled = client.request(f"/scenario-runs/{run['id']}/cancel", "POST")
    assert cancelled["status"] == "CANCELLED", cancelled
    assert_clean(interface)
    return measured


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
            print("Emulación avanzada:", json.dumps(exercise_advanced(client), ensure_ascii=False))
    finally:
        ip("netns", "delete", NAMESPACE)


if __name__ == "__main__":
    main()
