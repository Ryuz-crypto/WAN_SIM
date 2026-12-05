from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from ipaddress import IPv4Address
from pathlib import Path
from shutil import which
from uuid import UUID, uuid4

from .scenario_probe import ScenarioAPI, ScenarioHTTPError, measure, validate_url


def cancel_and_wait(api: ScenarioAPI, run_id: UUID, *, initial_request_uncertain: bool = False) -> dict:
    """Solicita la cancelación y espera una confirmación explícita de restauración."""
    path = f"/scenario-runs/{run_id}"
    deadline = time.monotonic() + 45
    last_error = "La restauración sigue pendiente."
    while time.monotonic() < deadline:
        try:
            run = api.request(path + "/cancel", "POST")
            if run["status"] not in {"RUNNING", "RECOVERY_PENDING"}:
                return run
            last_error = run.get("recovery_error") or last_error
        except ScenarioHTTPError as error:
            if error.status < 500 and not (initial_request_uncertain and error.status == 404):
                raise
            last_error = str(error)
        except OSError as error:
            last_error = str(error)
        time.sleep(1)
    raise RuntimeError(f"No se confirmó la restauración de {run_id}. {last_error}")


def wait_for_run(api: ScenarioAPI, run: dict, duration: int) -> dict:
    """Sigue una ejecución simulada hasta que el agente publique su resultado."""
    path = f"/scenario-runs/{run['id']}"
    deadline = time.monotonic() + duration + 45
    while run["status"] == "RUNNING" and time.monotonic() < deadline:
        time.sleep(1)
        run = api.request(path)
    if run["status"] == "RUNNING":
        raise TimeoutError("Se agotó el plazo de ejecución.")
    return run


def run_scenario(api: ScenarioAPI, args: argparse.Namespace) -> tuple[dict, int]:
    """Importa el escenario, exige autorización host y genera el resultado de CI."""
    profile = json.loads(args.file.read_text(encoding="utf-8"))
    if not isinstance(profile, dict):
        raise ValueError("El escenario debe ser un objeto JSON.")
    if args.apply:
        if not args.icmp or not args.http or not which("ping"):
            raise ValueError("Para aplicar en modo host se requieren --icmp, --http y ping.")
        IPv4Address(args.icmp)
        validate_url(args.http)
    threshold_names = ("max_rtt_p95_ms", "max_loss_percent", "min_http_availability_percent", "max_recovery_seconds")
    thresholds = {name: getattr(args, name) for name in threshold_names if getattr(args, name) is not None}
    if thresholds and not args.apply:
        raise ValueError("Los criterios de medición requieren --apply.")
    for name in thresholds:
        if not 0 <= thresholds[name] < float("inf") or name.endswith("percent") and thresholds[name] > 100:
            raise ValueError(f"Umbral fuera de rango: {name}.")
    phases = profile.get("phases")
    if not isinstance(phases, list) or not phases:
        raise ValueError("El escenario debe incluir una lista de fases.")
    recovery = args.recovery_phase
    if recovery is not None and not 0 <= recovery < len(phases):
        raise ValueError("La fase de recuperación no existe.")

    run_id = uuid4()
    run = None
    try:
        run = api.request("/scenario-runs", "POST", {
            "profile": profile, "run_id": str(run_id), "expected_mode": "host" if args.apply else "dry-run",
        })
        if not args.apply:
            final = wait_for_run(api, run, sum(phase["duration_seconds"] for phase in run["profile"]["phases"]))
            return final, 0 if final["status"] == "COMPLETED" else 2
        if run["status"] != "RUNNING":
            return run, 2
        report = measure(api, run_id, args.icmp, args.http, thresholds, recovery)
        if report["result"] == "INCOMPLETE":
            return report, 2
        return report, 0 if report["result"] in {"PASS", "MEASURED"} else 1
    except (KeyboardInterrupt, Exception) as error:
        # Cualquier fallo tras iniciar la prueba debe restaurar la cola antes de salir con 2.
        # El ID se conoce incluso si se perdió la respuesta de inicio.
        if run is not None or isinstance(error, (KeyboardInterrupt, OSError)) or getattr(error, "status", 0) == 503:
            restored = cancel_and_wait(api, run_id, initial_request_uncertain=run is None)
            return {"run": restored, "error": str(error) or "Ejecución interrumpida."}, 2
        raise


def interrupt(_signal, _frame):
    """Trata SIGTERM como una interrupción que debe cancelar la prueba."""
    raise KeyboardInterrupt


def main() -> int:
    """Expone los subcomandos de ejecución, estado y cancelación a la consola."""
    parser = argparse.ArgumentParser(description="Controla escenarios WAN_SIM.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    run = subcommands.add_parser("run")
    run.add_argument("file", type=Path)
    run.add_argument("--apply", action="store_true", help="Autoriza ejecutar el escenario en un agente en modo host.")
    run.add_argument("--icmp")
    run.add_argument("--http")
    run.add_argument("--recovery-phase", type=int)
    for option in ("--max-rtt-p95-ms", "--max-loss-percent", "--min-http-availability-percent", "--max-recovery-seconds"):
        run.add_argument(option, type=float)
    for command in ("status", "cancel"):
        subcommands.add_parser(command).add_argument("run_id", type=UUID)
    for subcommand in subcommands.choices.values():
        subcommand.add_argument("--url", default=os.getenv("WANSIM_URL"))
    args = parser.parse_args()
    key = os.getenv("WANSIM_API_KEY")
    if not args.url or not key:
        parser.error("Indica --url o WANSIM_URL y define WANSIM_API_KEY.")
    signal.signal(signal.SIGTERM, interrupt)
    try:
        api = ScenarioAPI(args.url, key)
        if args.command == "run":
            payload, code = run_scenario(api, args)
        elif args.command == "status":
            payload, code = api.request(f"/scenario-runs/{args.run_id}"), 0
        else:
            payload, code = cancel_and_wait(api, args.run_id), 0
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return code
    except (KeyboardInterrupt, Exception) as error:
        # Un error inesperado nunca debe confundirse con un umbral incumplido (código 1).
        print(str(error) or type(error).__name__ or "Operación interrumpida.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
