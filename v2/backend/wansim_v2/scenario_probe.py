from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from ipaddress import IPv4Address
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Mide el endpoint elegido y devuelve su respuesta 3xx sin seguirla."""
        return None


class ScenarioHTTPError(RuntimeError):
    def __init__(self, status: int, message: object):
        """Conserva el estado HTTP para que la CLI decida si puede reintentar."""
        super().__init__(f"WAN_SIM HTTP {status} · {message}")
        self.status = status


class ScenarioAPI:
    def __init__(self, base: str, key: str):
        """Guarda las credenciales para solicitudes al plano de control."""
        self.base = validate_url(base).rstrip("/")
        self.key = key
        self.opener = build_opener(NoRedirect())

    def request(self, path: str, method: str = "GET", payload: dict | None = None):
        """Intercambia JSON y conserva la validación TLS del sistema."""
        body = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.base + "/api/v2" + path, data=body, method=method, headers={
            "X-WAN-SIM-API-Key": self.key, "Content-Type": "application/json",
        })
        try:
            with self.opener.open(request, timeout=10) as response:
                return None if response.status == 204 else json.load(response)
        except HTTPError as error:
            try:
                message = json.load(error).get("detail", error.reason)
            except ValueError:
                message = error.reason
            raise ScenarioHTTPError(error.code, message) from error


def validate_url(url: str) -> str:
    """Valida la URL de control o medición antes de abrir la conexión."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Indica una URL HTTP(S) sin credenciales ni fragmentos.")
    return url


def ping_rtt(target: str) -> float | None:
    """Envía una sonda ICMP IPv4 y extrae el RTT informado por ping."""
    try:
        result = subprocess.run(
            ["ping", "-n", "-c", "1", "-W", "1", target],
            capture_output=True, text=True, timeout=2, env={**os.environ, "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired:
        return None
    if result.returncode > 1:
        raise RuntimeError(result.stderr.strip() or "El cliente no pudo ejecutar ping.")
    match = re.search(r"\btime[=<]([\d.]+)\s*ms", result.stdout)
    return float(match[1]) if match else None


def http_available(target: str) -> bool:
    """Comprueba si la aplicación responde con un estado 2xx dentro del plazo."""
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(target, timeout=1) as response:
            return 200 <= response.status < 300
    except (OSError, URLError):
        return False


def measure(api: ScenarioAPI, run_id: UUID, icmp: str, http: str, thresholds: dict, recovery_phase: int | None = None) -> dict:
    """Adjunta el colector y descarta la atribución de sondas que cruzan una fase."""
    if not shutil.which("ping"):
        raise RuntimeError("Instala ping en el cliente de medición.")
    target = str(IPv4Address(icmp))
    validate_url(http)
    path = f"/scenario-runs/{run_id}"
    collector_id = str(uuid4())
    api.request(path + "/collector", "PUT", {
        "collector_id": collector_id, "thresholds": thresholds, "recovery_phase_index": recovery_phase,
    })
    with ThreadPoolExecutor(max_workers=2) as pool:
        before = api.request(path)
        sequence = 0
        while before["status"] == "RUNNING":
            started = time.monotonic()
            icmp_probe = pool.submit(ping_rtt, target)
            http_probe = pool.submit(http_available, http)
            rtt = icmp_probe.result()
            available = http_probe.result()
            after = api.request(path)
            phase = before["phase_index"]
            elapsed = None
            if phase is not None and after["status"] == "RUNNING" and after["phase_index"] == phase:
                observed = datetime.fromisoformat(after["observed_at"])
                phase_start = datetime.fromisoformat(after["phases"][phase]["started_at"])
                offset = (observed - phase_start).total_seconds()
                if 0 <= offset <= after["profile"]["phases"][phase]["duration_seconds"]:
                    elapsed = offset
            api.request(path + "/samples", "POST", {"collector_id": collector_id, "samples": [{
                "sequence": sequence, "phase_index": phase if elapsed is not None else None,
                "phase_elapsed_seconds": elapsed, "rtt_ms": rtt, "http_ok": available,
            }]})
            sequence += 1
            if after["status"] == "RUNNING":
                time.sleep(max(0.0, 1.0 - (time.monotonic() - started)))
            before = api.request(path)
    return api.request(path + "/report")


def main() -> int:
    """Ejecuta el colector desde un cliente que atraviese el enlace de laboratorio."""
    parser = argparse.ArgumentParser(description="Mide una ejecución WAN_SIM ya iniciada.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--run-id", type=UUID, required=True)
    parser.add_argument("--icmp", required=True)
    parser.add_argument("--http", required=True)
    parser.add_argument("--recovery-phase", type=int, help="Índice de fase, empezando en cero")
    parser.add_argument("--max-rtt-p95-ms", type=float)
    parser.add_argument("--max-loss-percent", type=float)
    parser.add_argument("--min-http-availability-percent", type=float)
    parser.add_argument("--max-recovery-seconds", type=float)
    args = parser.parse_args()
    key = os.getenv("WANSIM_API_KEY")
    if not key:
        parser.error("Define WANSIM_API_KEY.")
    thresholds = {key: getattr(args, key) for key in (
        "max_rtt_p95_ms", "max_loss_percent", "min_http_availability_percent", "max_recovery_seconds",
    ) if getattr(args, key) is not None}
    try:
        report = measure(ScenarioAPI(args.url, key), args.run_id, args.icmp, args.http, thresholds, args.recovery_phase)
    except (OSError, ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["result"] in {"MEASURED", "PASS"} else 1


if __name__ == "__main__":
    sys.exit(main())
