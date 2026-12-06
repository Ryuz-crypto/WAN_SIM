from __future__ import annotations

import hmac
import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .agent_auth import signature
from .models import CommandAction, TopologyConfig
from .network import ApplyError, CommandRunner, NetworkAgent
from .scenarios import ScenarioCapabilityQuery, ScenarioConflict, ScenarioRunner, ScenarioStart


TOKEN = os.getenv("WANSIM_V2_AGENT_TOKEN", "")
if len(TOKEN) < 32:
    raise RuntimeError("WANSIM_V2_AGENT_TOKEN debe contener al menos 32 caracteres.")

agent = NetworkAgent(CommandRunner(os.getenv("WANSIM_V2_EXECUTION_MODE", "dry-run")))
_nonces: dict[str, int] = {}
_nonce_lock = threading.Lock()
_operation_lock = threading.Lock()


scenario_runs = ScenarioRunner(
    agent, Path(os.getenv("STATE_DIRECTORY", "/var/lib/wansim-agent")) / "scenario-runs",
    _operation_lock, allow_host=True,
)


@contextmanager
def scenario_errors():
    """Traduce los conflictos y ausencias a respuestas del agente."""
    try:
        yield
    except ScenarioConflict as error:
        raise HTTPException(status_code=423, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error



@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Restablece una ejecución interrumpida antes de exponer el socket."""
    scenario_runs.recover()
    try:
        yield
    finally:
        scenario_runs.stop()


app = FastAPI(title="WAN_SIM 2 Host Agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


# Comprueba la firma de la petición al agente y su vigencia antes de despacharla.
@app.middleware("http")
async def authenticate_request(request: Request, call_next):
    timestamp = request.headers.get("X-WAN-SIM-Timestamp", "")
    nonce = request.headers.get("X-WAN-SIM-Nonce", "")
    supplied = request.headers.get("X-WAN-SIM-Signature", "")
    try:
        request_time = int(timestamp)
    except ValueError:
        return JSONResponse(status_code=401, content={"detail": "Firma del agente incompleta."})
    now = int(time.time())
    if abs(now - request_time) > 30 or len(nonce) < 16:
        return JSONResponse(status_code=401, content={"detail": "Firma vencida o nonce inválido."})
    body = await request.body()
    expected = signature(TOKEN, timestamp, nonce, request.method, request.url.path, body)
    if not hmac.compare_digest(supplied, expected):
        return JSONResponse(status_code=401, content={"detail": "Firma del agente inválida."})
    with _nonce_lock:
        expired = [value for value, seen_at in _nonces.items() if now - seen_at > 60]
        for value in expired:
            _nonces.pop(value, None)
        if nonce in _nonces:
            return JSONResponse(status_code=409, content={"detail": "Solicitud repetida."})
        _nonces[nonce] = now
    return await call_next(request)


# Convierte la configuración recibida en un modelo de topología validado.
def config_from(payload: dict) -> TopologyConfig:
    return TopologyConfig.model_validate(payload["config"])


# Valida y convierte los pasos recibidos en acciones del plan.
def actions_from(payload: dict, key: str = "actions") -> list[CommandAction]:
    return [CommandAction.model_validate(item) for item in payload.get(key, [])]


# Reserva el agente durante una operación que puede modificar el host.
@contextmanager
def exclusive_operation() -> Iterator[None]:
    if not _operation_lock.acquire(blocking=False):
        raise HTTPException(status_code=423, detail="Otra operación de red está en curso.")
    try:
        with scenario_errors():
            scenario_runs.ensure_idle()
            yield
    finally:
        _operation_lock.release()


# Informa de la disponibilidad del servicio y su modo de ejecución.
@app.get("/v1/health")
def health() -> dict:
    return {"ok": True, "execution_mode": agent.execution_mode}


# Enumera las interfaces disponibles y su estado.
@app.get("/v1/interfaces")
def interfaces() -> list[dict]:
    return agent.interfaces()


# Captura el estado de red que permitirá volver al punto anterior al despliegue.
@app.get("/v1/snapshot")
def snapshot() -> dict:
    return agent.snapshot()


# Prepara el plan de cambios para la configuración seleccionada.
@app.post("/v1/plan")
def plan(payload: dict) -> list[dict]:
    return [item.model_dump(mode="json") for item in agent.plan(config_from(payload))]


# Inspecciona interfaces y conectividad de administración antes de aplicar el plan.
@app.post("/v1/preflight")
def preflight(payload: dict) -> dict:
    return agent.preflight(config_from(payload), payload.get("client_ip"))


# Aplica las acciones del plan y registra cuáles llegaron a ejecutarse.
@app.post("/v1/apply")
def apply(payload: dict) -> dict:
    config = TopologyConfig.model_validate(payload["config"]) if payload.get("config") else None
    with exclusive_operation():
        try:
            outcome = agent.apply(actions_from(payload), config)
        except ApplyError as error:
            raise HTTPException(status_code=409, detail={
                "message": str(error),
                "outcome": {
                    "results": error.outcome.results,
                    "applied_actions": [item.model_dump(mode="json") for item in error.outcome.applied_actions],
                },
            }) from error
    return {"results": outcome.results, "applied_actions": [item.model_dump(mode="json") for item in outcome.applied_actions]}


# Comprueba la topología aplicada y comunica las diferencias con el estado esperado.
@app.post("/v1/verify")
def verify(payload: dict) -> dict:
    return agent.verify(config_from(payload), payload.get("management"))


# Compara la configuración deseada con el host y repara las diferencias si se solicita.
@app.post("/v1/reconcile")
def reconcile(payload: dict) -> dict:
    with exclusive_operation():
        return agent.reconcile(
            config_from(payload), payload["approved"], payload["repair"] is True, client_ip=payload.get("client_ip"),
        )


# Retira enlaces gestionados cuyo nombre se reutiliza con otra definición.
@app.post("/v1/cleanup-conflicts")
def cleanup_conflicts(payload: dict) -> list[dict]:
    with exclusive_operation():
        return agent.cleanup_conflicts(actions_from(payload, "previous"), actions_from(payload, "current"))


# Retira los recursos del plan anterior que dejan de formar parte de la topología.
@app.post("/v1/cleanup-obsolete")
def cleanup_obsolete(payload: dict) -> list[dict]:
    with exclusive_operation():
        return agent.cleanup_obsolete(actions_from(payload, "previous"), actions_from(payload, "current"))


# Revierte el despliegue al estado guardado antes de aplicarlo.
@app.post("/v1/rollback")
def rollback(payload: dict) -> list[dict]:
    with exclusive_operation():
        return agent.rollback(actions_from(payload), payload["snapshot"], actions_from(payload, "restore_actions"))


# Reúne los indicadores de red y servicios que muestra el panel de operaciones.
@app.get("/v1/overview")
def overview() -> dict:
    return agent.overview()


# Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
@app.post("/v1/netem")
def netem(payload: dict) -> dict:
    with exclusive_operation():
        return agent.apply_netem(payload["interface"], payload["delay_ms"], payload["jitter_ms"], payload["loss_percent"])


@app.get("/v1/scenario-runs")
def list_scenario_runs() -> list[dict]:
    """Devuelve el historial de escenarios desde el agente."""
    return scenario_runs.list()


@app.get("/v1/scenario-runs/active")
def active_scenario_run() -> dict:
    """Indica si el agente mantiene reservada la red."""
    with _operation_lock:
        return {"active": scenario_runs.active is not None}


@app.get("/v1/scenario-runs/{run_id}")
def get_scenario_run(run_id: UUID) -> dict:
    """Devuelve el estado actual de una ejecución."""
    with scenario_errors():
        return scenario_runs.get(run_id)


@app.post("/v1/scenario-runs")
def start_inline_scenario(payload: ScenarioStart) -> dict:
    """Ejecuta el escenario de CI sin guardar un perfil editable."""
    with scenario_errors():
        return scenario_runs.start(
            None, payload.profile, payload.actor, payload.client_ip,
            run_id=payload.run_id, expected_mode=payload.expected_mode,
        )


@app.post("/v1/scenario-runs/{profile_id}")
def start_scenario_run(profile_id: UUID, payload: ScenarioStart) -> dict:
    """Inicia una ejecución con la copia validada del perfil."""
    with scenario_errors():
        return scenario_runs.start(profile_id, payload.profile, payload.actor, payload.client_ip)


@app.post("/v1/scenario-capabilities")
def scenario_capabilities(payload: ScenarioCapabilityQuery) -> dict:
    """Informa qué sentidos y parámetros admite la interfaz antes de iniciar."""
    with scenario_errors():
        return scenario_runs.capabilities(payload.interface, payload.client_ip)


@app.post("/v1/scenario-runs/{run_id}/cancel")
def cancel_scenario_run(run_id: UUID) -> dict:
    """Cancela una ejecución o reintenta recuperar su cola."""
    with scenario_errors():
        return scenario_runs.cancel(run_id)


# Enumera las capturas de tráfico disponibles.
@app.get("/v1/captures")
def captures() -> list[dict]:
    return agent.list_captures()


# Inicia una captura de tráfico con los límites y filtros solicitados.
@app.post("/v1/captures")
def start_capture(payload: dict) -> dict:
    with exclusive_operation():
        return agent.start_capture(payload)


# Detiene la captura identificada y conserva su archivo.
@app.post("/v1/captures/{capture_id}/stop")
def stop_capture(capture_id: str) -> dict:
    with exclusive_operation():
        return agent.stop_capture(capture_id)


# Elimina la captura seleccionada y sus datos asociados.
@app.delete("/v1/captures/{capture_id}")
def delete_capture(capture_id: str) -> dict:
    with exclusive_operation():
        return agent.delete_capture(capture_id)


# Recupera el archivo de captura para descargarlo.
@app.get("/v1/captures/{capture_id}/download")
def download_capture(capture_id: str) -> Response:
    try:
        name, content = agent.capture_content(capture_id)
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return Response(content, media_type="application/vnd.tcpdump.pcap", headers={"Content-Disposition": f'attachment; filename="{name}"'})


# Solicita el reinicio del servicio seleccionado.
@app.post("/v1/restart-service")
def restart_service(payload: dict) -> dict:
    with exclusive_operation():
        return agent.restart_service(payload["service"])


# Aplica la operación solicitada a la interfaz indicada.
@app.post("/v1/interface-action")
def interface_action(payload: dict) -> dict:
    with exclusive_operation():
        return agent.interface_action(str(payload.get("interface", "")), str(payload.get("action", "")))


# Consulta la versión instalada y las publicaciones disponibles.
@app.get("/v1/releases")
def releases() -> dict:
    return agent.release_status()


# Consulta si hay una credencial de GitHub configurada para las actualizaciones.
@app.get("/v1/github-token")
def github_token_status() -> dict:
    return agent.github_token_status()


# Guarda el token de GitHub para futuras consultas de versiones.
@app.put("/v1/github-token")
def set_github_token(payload: dict) -> dict:
    token = payload.get("token")
    if not isinstance(token, str):
        return {"ok": False, "error": "El formato del token de GitHub no es válido."}
    with exclusive_operation():
        return agent.configure_github_token(token)


# Elimina el token guardado para las actualizaciones desde GitHub.
@app.delete("/v1/github-token")
def clear_github_token() -> dict:
    with exclusive_operation():
        return agent.configure_github_token(None)


# Programa la instalación de la versión solicitada.
@app.post("/v1/update")
def update(payload: dict) -> dict:
    with exclusive_operation():
        return agent.schedule_update(str(payload.get("version", "")))


# Consulta la configuración y el estado de HTTPS.
@app.get("/v1/tls")
def tls_status() -> dict:
    return agent.tls_status()


# Valida e instala el material TLS que usará el servicio HTTPS.
@app.post("/v1/tls")
def install_tls(payload: dict) -> dict:
    with exclusive_operation():
        return agent.install_tls(payload)


# Enumera los respaldos del host con su tamaño, fecha e integridad.
@app.get("/v1/backups")
def backups() -> list[dict]:
    return agent.backup_catalog()


# Inicia la recuperación del host a partir del respaldo seleccionado.
@app.post("/v1/restore-backup")
def restore_backup(payload: dict) -> dict:
    with exclusive_operation():
        return agent.schedule_backup_restore(str(payload.get("name", "")))
