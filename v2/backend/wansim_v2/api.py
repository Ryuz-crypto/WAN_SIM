from __future__ import annotations

import csv
import io
import os
from datetime import datetime
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from typing import Optional
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from . import __version__
from .auth import AuthService
from .models import (AppearanceSettings, ConfigurationCreate, ConfigurationPurgeRequest, ConfigurationRecord, ConfigurationVisibilityRequest, DeploymentRecord, DeploymentRequest, InterfaceActionRequest, NetemRequest,
                     LoginRequest, PacketCaptureRequest, PasswordChange, RecoveryRequest, ServiceRestartRequest, SnapshotDeleteRequest, TelegramBotCreate, TelegramDiscoveryRequest,
                     TelegramBotCreated, TelegramBotRecord, TelegramBotUpdate, TelegramDeliveryRequest,
                     TelegramWebhookSyncRequest, TlsInstallRequest, UpdateApplyRequest, UserCreate, UserRole, UserUpdate)
from .agent_client import RemoteNetworkAgent, network_agent_from_environment
from .network import NetworkAgent
from .operations import OperationsService
from .repository import ConfigRepository
from .security import ApiKeyGuard
from .service import DeploymentService
from .scenario_reports import CollectorRegistration, ReportConflict, SampleBatch, build_report
from .scenarios import ScenarioCapabilityQuery, ScenarioConflict, ScenarioProfile, ScenarioRunner, ScenarioRunRequest, ScenarioStart
from .telegram import TelegramGateway, TelegramService

SESSION_COOKIE = "wansim_session"
SESSION_COOKIE_PATH = "/api/v2"


# Obtiene la IPv4 del cliente utilizada al calcular la ruta de administración.
def request_client_ip(request: Request) -> str | None:
    candidate = request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
    candidate = candidate or request.headers.get("X-Real-IP", "").strip()
    try:
        parsed = ip_address(candidate)
    except ValueError:
        return None
    return str(parsed) if parsed.version == 4 else None


# Comprueba si la solicitud del token llega por el canal HTTPS admitido.
def github_token_https(request: Request) -> bool:
    behind_managed_tls = os.getenv("WANSIM_HTTPS_MODE") in {"self-signed", "pem", "pfx", "der"}
    return request.url.scheme == "https" or (
        behind_managed_tls and request.headers.get("X-Forwarded-Proto") == "https"
    )


# Conecta el repositorio, el agente y los servicios con las rutas de la API.
def create_app(data_dir: Path | None = None, agent: NetworkAgent | None = None, telegram_gateway: TelegramGateway | None = None, api_key: str | None = None) -> FastAPI:
    root = data_dir or Path(os.getenv("WANSIM_V2_DATA_DIR", "~/.wansim-v2")).expanduser()
    repository = ConfigRepository(root / "state.db")
    service = DeploymentService(repository, agent or network_agent_from_environment())
    operations = OperationsService(repository, service.agent)
    telegram = TelegramService(repository, operations, telegram_gateway or TelegramGateway())
    auth = AuthService(repository)
    api_guard = ApiKeyGuard(root, api_key)
    app = FastAPI(title="WAN_SIM Control Plane API", version=__version__)
    app.state.repository = repository
    app.state.service = service
    app.state.operations = operations
    app.state.telegram = telegram
    app.state.auth = auth

    remote = service.agent if isinstance(service.agent, RemoteNetworkAgent) else None
    local_runs = None if remote else ScenarioRunner(service.agent, root / "local-scenario-runs", Lock())
    if remote:
        service.scenario_idle = remote.ensure_scenario_idle
    else:
        service.scenario_idle = local_runs.ensure_idle
        operations.local_scenarios = local_runs

    @app.exception_handler(ScenarioConflict)
    async def scenario_conflict(_request: Request, error: ScenarioConflict) -> JSONResponse:
        """Devuelve el conflicto de reserva al operador."""
        return JSONResponse(status_code=423, content={"detail": str(error)})

    # Arranca las tareas de reconciliación y de recepción de mensajes.
    @app.on_event("startup")
    def start_background_services() -> None:
        if remote:
            service.start_reconciliation()
        else:
            local_runs.recover()
        if os.getenv("WANSIM_TELEGRAM_POLLING", "1") != "0":
            telegram.start_polling()

    # Detiene las tareas en segundo plano durante el cierre de la aplicación.
    @app.on_event("shutdown")
    def stop_background_services() -> None:
        service.stop_reconciliation()
        telegram.stop_polling()
        if local_runs:
            local_runs.stop()

    # Extrae la credencial de sesión de la solicitud entrante.
    def session_token(request: Request) -> str | None:
        value = request.headers.get("Authorization", "")
        if value.lower().startswith("bearer "):
            return value[7:].strip()
        # Exigir una cabecera explícita para evitar peticiones autenticadas con
        # la cookie desde formularios u otros sitios.
        if request.headers.get("X-WAN-SIM-Session") == "cookie":
            return request.cookies.get(SESSION_COOKIE)
        return None

    # Exige el rol mínimo de la operación y devuelve la identidad autorizada.
    def require_role(request: Request, minimum: UserRole) -> dict:
        identity = getattr(request.state, "identity", None)
        if not identity or not auth.allowed(identity, minimum):
            raise HTTPException(status_code=403, detail=f"Esta operación requiere rol {minimum.value}.")
        return identity

    # Registra quién realizó la operación, su destino y los detalles asociados.
    def audit(request: Request, action: str, target: str, detail: dict | None = None) -> None:
        identity = getattr(request.state, "identity", {"username": "system", "role": "system"})
        repository.audit(identity["username"], identity["role"], action, target, detail)

    # Autentica las solicitudes protegidas mediante clave de operador o sesión.
    @app.middleware("http")
    async def require_api_key(request: Request, call_next):
        path = request.url.path
        is_webhook = path.startswith("/api/v2/telegram/bots/") and path.endswith("/webhook")
        is_login = path == "/api/v2/auth/login"
        is_public_appearance = path == "/api/v2/preferences/appearance" and request.method == "GET"
        if path.startswith("/api/v2/") and not is_webhook and not is_login and not is_public_appearance:
            if api_guard.valid(request.headers.get("X-WAN-SIM-API-Key")):
                request.state.identity = {"id": "legacy-api-key", "username": "legacy-api-key", "role": "admin", "auth": "api_key"}
            else:
                identity = auth.identity(session_token(request))
                if not identity:
                    return JSONResponse(status_code=401, content={"detail": "Sesión o clave de API inválida."})
                request.state.identity = identity
        return await call_next(request)

    # Informa de la disponibilidad del servicio y su modo de ejecución.
    @app.get("/health")
    def health() -> dict:
        try:
            execution_mode = service.agent.execution_mode
        except RuntimeError:
            raise HTTPException(status_code=503, detail="El agente de WAN_SIM aún no está disponible.") from None
        return {"ok": True, "version": app.version, "execution_mode": execution_mode, "users_configured": repository.has_users()}

    # Comprueba las credenciales e inicia una sesión para el usuario.
    @app.post("/api/v2/auth/login")
    def login(payload: LoginRequest, request: Request, response: Response) -> dict:
        try:
            result = auth.login(payload.username, payload.password, payload.remember)
        except PermissionError as error:
            repository.audit(payload.username.lower(), "unknown", "auth.login_failed", "session")
            raise HTTPException(status_code=401, detail=str(error)) from error
        if request.headers.get("X-WAN-SIM-Session") == "cookie":
            previous = request.cookies.get(SESSION_COOKIE)
            if previous:
                auth.logout(previous)
            if payload.remember:
                secure = request.url.scheme == "https" or os.getenv("WANSIM_HTTPS_MODE", "off") != "off"
                response.set_cookie(
                    SESSION_COOKIE, result["token"], path=SESSION_COOKIE_PATH,
                    expires=datetime.fromisoformat(result["expires_at"]),
                    httponly=True, secure=secure, samesite="strict",
                )
            elif previous:
                response.delete_cookie(SESSION_COOKIE, path=SESSION_COOKIE_PATH)
        repository.audit(result["user"]["username"], result["user"]["role"], "auth.login", "session")
        return result

    # Cierra la sesión identificada por la credencial actual.
    @app.post("/api/v2/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        identity = require_role(request, UserRole.VIEWER)
        auth.logout(session_token(request))
        if request.headers.get("X-WAN-SIM-Session") == "cookie":
            response.delete_cookie(SESSION_COOKIE, path=SESSION_COOKIE_PATH)
        repository.audit(identity["username"], identity["role"], "auth.logout", "session")
        return {"ok": True}

    # Obtiene la identidad y el rol asociados a la sesión.
    @app.get("/api/v2/auth/me")
    def current_identity(request: Request) -> dict:
        return require_role(request, UserRole.VIEWER)

    # Enumera las cuentas de usuario visibles para administración.
    @app.get("/api/v2/auth/users")
    def list_users(request: Request) -> list[dict]:
        require_role(request, UserRole.ADMIN)
        return repository.list_users()

    # Registra una cuenta de usuario con su rol y credenciales.
    @app.post("/api/v2/auth/users", status_code=status.HTTP_201_CREATED)
    def create_user(payload: UserCreate, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        try:
            user = auth.create_user(payload)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "user.create", user["id"], {"username": user["username"], "role": user["role"]})
        return user

    # Actualiza los atributos de acceso de la cuenta seleccionada.
    @app.patch("/api/v2/auth/users/{user_id}")
    def update_user(user_id: str, payload: UserUpdate, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        current = repository.get_user(user_id)
        if not current:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")
        removes_admin = current["role"] == "admin" and (payload.enabled is False or payload.role not in (None, UserRole.ADMIN))
        active_admins = [item for item in repository.list_users() if item["role"] == "admin" and item["enabled"]]
        if removes_admin and len(active_admins) <= 1:
            raise HTTPException(status_code=409, detail="No se puede retirar el último administrador habilitado.")
        user = auth.update_user(user_id, payload)
        audit(request, "user.update", user_id, {"role": user["role"], "enabled": bool(user["enabled"]), "password_rotated": bool(payload.password)})
        return user

    # Elimina la cuenta seleccionada y revoca sus sesiones.
    @app.delete("/api/v2/auth/users/{user_id}")
    def delete_user(user_id: str, request: Request) -> dict:
        identity = require_role(request, UserRole.ADMIN)
        current = repository.get_user(user_id)
        if not current:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")
        if identity.get("id") == user_id:
            raise HTTPException(status_code=409, detail="No puedes eliminar tu propia cuenta durante una sesión activa.")
        active_admins = [item for item in repository.list_users() if item["role"] == "admin" and item["enabled"]]
        if current["role"] == "admin" and current["enabled"] and len(active_admins) <= 1:
            raise HTTPException(status_code=409, detail="No se puede eliminar el último administrador habilitado.")
        auth.delete_user(user_id)
        audit(request, "user.delete", user_id, {"username": current["username"], "role": current["role"]})
        return {"ok": True}

    # Verifica la contraseña actual y la sustituye por la nueva.
    @app.post("/api/v2/auth/password")
    def change_password(payload: PasswordChange, request: Request) -> dict:
        identity = require_role(request, UserRole.VIEWER)
        if identity.get("auth") != "session":
            raise HTTPException(status_code=409, detail="La clave API heredada se rota desde /etc/wansim/wansim.env.")
        try:
            auth.change_password(identity["id"], payload.current_password, payload.new_password)
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        audit(request, "user.password_rotate", identity["id"])
        return {"ok": True, "reauthenticate": True}

    # Enumera las interfaces disponibles y su estado.
    @app.get("/api/v2/interfaces")
    def interfaces() -> dict:
        return {"items": service.agent.interfaces(), "execution_mode": service.agent.execution_mode}

    # Reúne los indicadores de red y servicios que muestra el panel de operaciones.
    @app.get("/api/v2/operations/overview")
    def operations_overview() -> dict:
        return operations.overview()

    # Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
    @app.post("/api/v2/operations/netem")
    def apply_netem(payload: NetemRequest, request: Request) -> dict:
        require_role(request, UserRole.OPERATOR)
        result = operations.netem(payload.interface, payload.delay_ms, payload.jitter_ms, payload.loss_percent)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error", result.get("output", "No se pudo aplicar netem.")))
        audit(request, "netem.apply", payload.interface, {"delay_ms": payload.delay_ms, "jitter_ms": payload.jitter_ms, "loss_percent": payload.loss_percent})
        return result

    @app.get("/api/v2/scenarios")
    def list_scenarios(request: Request) -> list[dict]:
        """Lista los perfiles disponibles para la vista de escenarios."""
        require_role(request, UserRole.VIEWER)
        return repository.list_scenario_profiles()

    @app.post("/api/v2/scenarios", status_code=201)
    def create_scenario(payload: ScenarioProfile, request: Request) -> dict:
        """Guarda un escenario nuevo y registra quién lo creó."""
        require_role(request, UserRole.OPERATOR)
        profile = repository.save_scenario_profile(payload.model_dump())
        audit(request, "scenario.create", profile["id"])
        return profile

    @app.put("/api/v2/scenarios/{profile_id}")
    def update_scenario(profile_id: UUID, payload: ScenarioProfile, request: Request) -> dict:
        """Actualiza el perfil usado en las próximas ejecuciones."""
        require_role(request, UserRole.OPERATOR)
        try:
            profile = repository.save_scenario_profile(payload.model_dump(), str(profile_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        audit(request, "scenario.update", str(profile_id))
        return profile

    @app.get("/api/v2/scenario-runs")
    def list_scenario_runs(request: Request) -> list[dict]:
        """Lista las últimas ejecuciones, incluida la que reserva la red."""
        require_role(request, UserRole.VIEWER)
        try:
            return remote.list_scenario_runs() if remote else local_runs.list()
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.get("/api/v2/scenario-capabilities/{interface}")
    def scenario_capabilities(interface: str, request: Request) -> dict:
        """Muestra en ReactUI qué parámetros admite la interfaz antes de iniciar."""
        require_role(request, UserRole.VIEWER)
        try:
            query = ScenarioCapabilityQuery(interface=interface, client_ip=request_client_ip(request))
        except ValueError as error:
            raise HTTPException(status_code=422, detail="Nombre de interfaz no válido.") from error
        try:
            if remote:
                return remote.scenario_capabilities(query.interface, query.client_ip)
            return local_runs.capabilities(query.interface, query.client_ip)
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.get("/api/v2/scenario-runs/{run_id}")
    def get_scenario_run(run_id: UUID, request: Request) -> dict:
        """Devuelve el estado y el historial de fases de una ejecución."""
        require_role(request, UserRole.VIEWER)
        try:
            return remote.get_scenario_run(run_id) if remote else local_runs.get(run_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.post("/api/v2/scenario-runs", status_code=201)
    def start_inline_scenario(payload: ScenarioRunRequest, request: Request) -> dict:
        """Ejecuta el perfil enviado por CI y exige que coincida con el modo del agente."""
        identity = require_role(request, UserRole.OPERATOR)
        start = ScenarioStart(
            profile=payload.profile, actor=identity["username"], client_ip=request_client_ip(request),
            run_id=payload.run_id, expected_mode=payload.expected_mode,
        )
        try:
            with service.scenario_start():
                if remote:
                    run = remote.start_inline_scenario(start)
                else:
                    run = local_runs.start(
                        None, start.profile, start.actor, start.client_ip,
                        run_id=start.run_id, expected_mode=start.expected_mode,
                    )
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        audit(request, "scenario.start", run["id"], {"source": "inline", "mode": run["mode"]})
        return run

    @app.post("/api/v2/scenario-runs/{profile_id}", status_code=201)
    def start_scenario_run(profile_id: UUID, request: Request) -> dict:
        """Copia el perfil e inicia una prueba sin solaparla con un despliegue."""
        identity = require_role(request, UserRole.OPERATOR)
        profile = repository.get_scenario_profile(str(profile_id))
        if profile is None:
            raise HTTPException(status_code=404, detail="Perfil no encontrado.")
        args = (profile_id, ScenarioProfile.model_validate(profile), identity["username"], request_client_ip(request))
        try:
            with service.scenario_start():
                run = remote.start_scenario_run(*args) if remote else local_runs.start(*args)
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        audit(request, "scenario.start", run["id"], {"profile_id": str(profile_id), "mode": run["mode"]})
        return run

    @app.post("/api/v2/scenario-runs/{run_id}/cancel")
    def cancel_scenario_run(run_id: UUID, request: Request) -> dict:
        """Cancela la prueba o reintenta una recuperación pendiente."""
        require_role(request, UserRole.OPERATOR)
        try:
            run = remote.cancel_scenario_run(run_id) if remote else local_runs.cancel(run_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ScenarioConflict:
            raise
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        audit(request, "scenario.cancel", str(run_id), {"status": run["status"]})
        return run

    @app.put("/api/v2/scenario-runs/{run_id}/collector")
    def register_collector(run_id: UUID, payload: CollectorRegistration, request: Request) -> dict:
        """Asocia al escenario un colector y sus criterios de aprobación."""
        require_role(request, UserRole.OPERATOR)
        run = get_scenario_run(run_id, request)
        if run["mode"] != "host" or run["status"] != "RUNNING":
            raise HTTPException(status_code=409, detail="La medición requiere un escenario activo en modo host.")
        index = payload.recovery_phase_index
        if index is not None and index >= len(run["profile"]["phases"]):
            raise HTTPException(status_code=422, detail="La fase de recuperación no existe.")
        try:
            repository.register_scenario_collector(str(run_id), str(payload.collector_id), payload.model_dump(exclude={"collector_id"}))
        except ReportConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {"collector_id": str(payload.collector_id)}

    @app.post("/api/v2/scenario-runs/{run_id}/samples", status_code=204)
    def submit_scenario_samples(run_id: UUID, payload: SampleBatch, request: Request) -> Response:
        """Recibe muestras medidas por el cliente sin iniciar tráfico desde la API."""
        require_role(request, UserRole.OPERATOR)
        run = get_scenario_run(run_id, request)
        for item in payload.samples:
            if item.phase_index is None:
                continue
            if item.phase_index >= len(run["phases"]):
                raise HTTPException(status_code=422, detail="La fase indicada aún no se ha ejecutado.")
            if item.phase_elapsed_seconds > run["profile"]["phases"][item.phase_index]["duration_seconds"]:
                raise HTTPException(status_code=422, detail="La muestra está fuera del intervalo de su fase.")
        try:
            repository.add_scenario_samples(str(run_id), str(payload.collector_id), [item.model_dump() for item in payload.samples])
        except ReportConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return Response(status_code=204)

    @app.get("/api/v2/scenario-runs/{run_id}/report")
    def scenario_report(run_id: UUID, request: Request) -> dict:
        """Resume las métricas ICMP, HTTP y de recuperación de la ejecución."""
        run = get_scenario_run(run_id, request)
        registration, samples = repository.scenario_measurements(str(run_id))
        return build_report(run, registration, samples)

    @app.get("/api/v2/scenario-runs/{run_id}/report.json")
    def scenario_report_json(run_id: UUID, request: Request) -> JSONResponse:
        """Descarga una copia del informe completo en JSON."""
        return JSONResponse(scenario_report(run_id, request), headers={
            "Content-Disposition": f'attachment; filename="scenario-{run_id}.json"',
        })

    @app.get("/api/v2/scenario-runs/{run_id}/report.csv")
    def scenario_report_csv(run_id: UUID, request: Request) -> Response:
        """Exporta las métricas de cada fase y el resultado global en CSV."""
        report = scenario_report(run_id, request)
        fields = ["index", "name", "samples", "rtt_p95_ms", "loss_percent", "http_availability_percent", "recovery_seconds", "result"]
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fields)
        writer.writeheader()
        writer.writerow({"name": "Total", **report["metrics"], "recovery_seconds": report["recovery_seconds"], "result": report["result"]})
        for phase in report["phases"]:
            if phase["name"].lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
                phase["name"] = "'" + phase["name"]
            writer.writerow(phase)
        return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="scenario-{run_id}.csv"'})

    # Enumera las capturas de tráfico disponibles.
    @app.get("/api/v2/operations/captures")
    def list_packet_captures(request: Request) -> list[dict]:
        require_role(request, UserRole.VIEWER)
        return operations.captures()

    # Inicia una captura de tráfico con los límites y filtros solicitados.
    @app.post("/api/v2/operations/captures", status_code=status.HTTP_202_ACCEPTED)
    def start_packet_capture(payload: PacketCaptureRequest, request: Request) -> dict:
        require_role(request, UserRole.OPERATOR)
        result = operations.start_capture(payload.model_dump())
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error", "No se pudo iniciar la captura."))
        audit(request, "pcap.start", result["id"], {"interface": payload.interface, "filter": result.get("filter", "RAW")})
        return result

    # Detiene la captura identificada y conserva su archivo.
    @app.post("/api/v2/operations/captures/{capture_id}/stop")
    def stop_packet_capture(capture_id: str, request: Request) -> dict:
        require_role(request, UserRole.OPERATOR)
        result = operations.stop_capture(capture_id)
        if not result.get("ok"):
            raise HTTPException(status_code=404, detail=result.get("error", "Captura no encontrada."))
        audit(request, "pcap.stop", capture_id)
        return result

    # Elimina la captura seleccionada y sus datos asociados.
    @app.delete("/api/v2/operations/captures/{capture_id}")
    def delete_packet_capture(capture_id: str, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        result = operations.delete_capture(capture_id)
        if not result.get("ok"):
            raise HTTPException(status_code=404, detail=result.get("error", "Captura no encontrada."))
        audit(request, "pcap.delete", capture_id)
        return result

    # Recupera el archivo de captura para descargarlo.
    @app.get("/api/v2/operations/captures/{capture_id}/download")
    def download_packet_capture(capture_id: str, request: Request) -> Response:
        require_role(request, UserRole.VIEWER)
        try:
            name, content = operations.capture_content(capture_id)
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        audit(request, "pcap.download", capture_id, {"size": len(content)})
        return Response(content, media_type="application/vnd.tcpdump.pcap", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # Solicita el reinicio del servicio seleccionado.
    @app.post("/api/v2/operations/services/restart")
    def restart_service(payload: ServiceRestartRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        result = operations.restart(payload.service)
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error", result.get("output", "No se pudo reiniciar servicio.")))
        audit(request, "service.restart", payload.service)
        return result

    # Aplica la operación solicitada a la interfaz indicada.
    @app.post("/api/v2/operations/interfaces/action")
    def interface_action(payload: InterfaceActionRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        result = operations.interface_action(payload.interface, payload.action)
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error", "No se pudo operar la interfaz."))
        audit(request, f"interface.{payload.action}", payload.interface)
        return result

    # Consulta la versión instalada y las publicaciones disponibles.
    @app.get("/api/v2/system/releases")
    def release_status(request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        return operations.release_status()

    # Consulta si hay una credencial de GitHub configurada para las actualizaciones.
    @app.get("/api/v2/system/github-token")
    def github_token_status(request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        return {**service.agent.github_token_status(), "can_set": github_token_https(request)}

    # Guarda el token de GitHub para futuras consultas de versiones.
    @app.put("/api/v2/system/github-token")
    async def set_github_token(request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        if not github_token_https(request):
            raise HTTPException(status_code=403, detail="Configura el token por HTTPS o con sudo wansim github-token set.")
        try:
            payload = await request.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("token"), str):
            raise HTTPException(status_code=422, detail="El formato del token de GitHub no es válido.")
        result = await run_in_threadpool(service.agent.configure_github_token, payload["token"])
        if not result.get("ok"):
            raise HTTPException(status_code=422, detail=result["error"])
        audit(request, "system.github_token_set", "github")
        return {"configured": True, "can_set": True}

    # Elimina el token guardado para las actualizaciones desde GitHub.
    @app.delete("/api/v2/system/github-token")
    def clear_github_token(request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        result = service.agent.configure_github_token(None)
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result["error"])
        audit(request, "system.github_token_clear", "github")
        return {"configured": False, "can_set": github_token_https(request)}

    # Programa la instalación de la versión solicitada.
    @app.post("/api/v2/system/update", status_code=status.HTTP_202_ACCEPTED)
    def apply_update(payload: UpdateApplyRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        if payload.confirmation != f"ACTUALIZAR {payload.version}":
            raise HTTPException(status_code=409, detail="Escribe la confirmación exacta de actualización.")
        result = operations.schedule_update(payload.version)
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error", result.get("output", "No se pudo programar la actualización.")))
        audit(request, "system.update", payload.version, {"unit": result.get("unit")})
        return result

    # Consulta la configuración y el estado de HTTPS.
    @app.get("/api/v2/system/tls")
    def tls_status(request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        return operations.tls_status()

    # Valida e instala el material TLS que usará el servicio HTTPS.
    @app.post("/api/v2/system/tls", status_code=status.HTTP_202_ACCEPTED)
    def install_tls(payload: TlsInstallRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        result = operations.install_tls(payload.model_dump())
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error", "No se pudo instalar el certificado."))
        audit(request, "system.tls_install", payload.mode, {"restart_scheduled": result.get("restart_scheduled", False)})
        return result

    # Recupera las preferencias visuales del panel.
    @app.get("/api/v2/preferences/appearance", response_model=AppearanceSettings)
    def appearance() -> AppearanceSettings:
        return AppearanceSettings.model_validate(repository.get_setting("appearance") or {})

    # Guarda los cambios de apariencia del panel.
    @app.put("/api/v2/preferences/appearance", response_model=AppearanceSettings)
    def update_appearance(payload: AppearanceSettings, request: Request) -> AppearanceSettings:
        require_role(request, UserRole.ADMIN)
        repository.set_setting("appearance", payload.model_dump())
        audit(request, "appearance.update", payload.icon, {"primary": payload.primary, "secondary": payload.secondary, "header": payload.header})
        return payload

    # Comprueba los componentes de WAN_SIM y reúne sus diagnósticos.
    @app.get("/api/v2/operations/doctor")
    def doctor(request: Request) -> dict:
        require_role(request, UserRole.VIEWER)
        report = operations.doctor()
        polling = telegram.polling_status()
        if any(item["component"] == "telegram" for item in report["checks"]):
            for item in report["checks"]:
                if item["component"] == "telegram":
                    item["detail"] = f"{item['detail']} Polling: {'activo' if polling['alive'] else 'inactivo'} (errores: {polling['errors']})."
                    if polling["enabled"] and not polling["alive"]:
                        item["status"] = "error"
                        item["remediation"] = "Reinicia wansim-control-plane.service para relanzar el polling de Telegram."
        else:
            report["checks"].append({
                "component": "telegram", "status": "ok" if polling["alive"] else "warning",
                "title": "Polling de Telegram",
                "detail": f"Hilo {'activo' if polling['alive'] else 'inactivo'}; errores: {polling['errors']}.",
                "remediation": "", "restart_service": "wansim-control-plane.service",
            })
        totals = {name: sum(1 for item in report["checks"] if item["status"] == name) for name in ("ok", "warning", "error")}
        report["summary"] = totals
        report["status"] = "error" if totals["error"] else "warning" if totals["warning"] else "ok"
        return report

    # Guarda la topología recibida como un nuevo borrador.
    @app.post("/api/v2/configurations", response_model=ConfigurationRecord, status_code=status.HTTP_201_CREATED)
    def create_configuration(payload: ConfigurationCreate, request: Request) -> ConfigurationRecord:
        require_role(request, UserRole.OPERATOR)
        created = repository.create_configuration(payload.name, payload.config)
        audit(request, "configuration.create", created.id, {"name": created.name, "topology": created.config.topology.value})
        return created

    # Enumera las configuraciones guardadas para el operador.
    @app.get("/api/v2/configurations", response_model=list[ConfigurationRecord])
    def list_configurations(request: Request) -> list[ConfigurationRecord]:
        require_role(request, UserRole.VIEWER)
        return repository.list_configurations()

    # Cambia la visibilidad de una configuración inactiva en el panel.
    @app.patch("/api/v2/configurations/{configuration_id}/visibility", response_model=ConfigurationRecord)
    def configuration_visibility(configuration_id: str, payload: ConfigurationVisibilityRequest, request: Request) -> ConfigurationRecord:
        require_role(request, UserRole.OPERATOR)
        current = repository.get_configuration(configuration_id)
        if not current:
            raise HTTPException(status_code=404, detail="Configuración no encontrada.")
        if current.state == "ACTIVE" and payload.hidden:
            raise HTTPException(status_code=409, detail="La configuración activa no puede ocultarse.")
        updated = repository.set_configuration_hidden(configuration_id, payload.hidden)
        audit(request, "configuration.hide" if payload.hidden else "configuration.show", configuration_id, {"name": current.name})
        return updated  # type: ignore[return-value]

    # Elimina la configuración inactiva seleccionada.
    @app.delete("/api/v2/configurations/{configuration_id}")
    def delete_configuration(configuration_id: str, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        current = repository.get_configuration(configuration_id)
        if not current:
            raise HTTPException(status_code=404, detail="Configuración no encontrada.")
        if current.state == "ACTIVE":
            raise HTTPException(status_code=409, detail="La configuración activa no puede eliminarse.")
        references = repository.configuration_references(configuration_id)
        if references:
            raise HTTPException(status_code=409, detail="Esta configuración tiene despliegues o snapshots asociados; puedes ocultarla, pero no eliminarla.")
        repository.delete_configuration(configuration_id)
        audit(request, "configuration.delete", configuration_id, {"name": current.name})
        return {"ok": True}

    # Elimina una configuración inactiva y su historial de recuperación.
    @app.post("/api/v2/configurations/{configuration_id}/purge")
    def purge_configuration(configuration_id: str, payload: ConfigurationPurgeRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        current = repository.get_configuration(configuration_id)
        if not current:
            raise HTTPException(status_code=404, detail="Configuración no encontrada.")
        if payload.confirmation != f"PURGAR {configuration_id}":
            raise HTTPException(status_code=409, detail="Escribe la confirmación exacta para borrar configuración, despliegues y snapshots.")
        try:
            result = repository.purge_configuration(configuration_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "configuration.purge", configuration_id, {"name": current.name, **result})
        return result

    # Recupera una configuración por su identificador.
    @app.get("/api/v2/configurations/{configuration_id}", response_model=ConfigurationRecord)
    def get_configuration(configuration_id: str) -> ConfigurationRecord:
        configuration = repository.get_configuration(configuration_id)
        if not configuration:
            raise HTTPException(status_code=404, detail="Configuración no encontrada.")
        return configuration

    # Consulta la configuración marcada como activa.
    @app.get("/api/v2/configurations/active/current", response_model=Optional[ConfigurationRecord])
    def active_configuration() -> ConfigurationRecord | None:
        return repository.active_configuration()

    # Prepara el plan de cambios para la configuración seleccionada.
    @app.post("/api/v2/configurations/{configuration_id}/plan")
    def plan_configuration(configuration_id: str, request: Request) -> dict:
        require_role(request, UserRole.OPERATOR)
        configuration = get_configuration(configuration_id)
        return service.review(configuration, request_client_ip(request))

    # Inicia el despliegue de la configuración elegida.
    @app.post("/api/v2/configurations/{configuration_id}/deploy", response_model=DeploymentRecord)
    def deploy_configuration(configuration_id: str, payload: DeploymentRequest, request: Request) -> DeploymentRecord:
        require_role(request, UserRole.OPERATOR)
        configuration = get_configuration(configuration_id)
        review = service.review(configuration, request_client_ip(request))
        if payload.apply and service.agent.execution_mode == "host" and payload.confirmation != f"APLICAR {configuration_id}":
            raise HTTPException(status_code=409, detail="El modo host requiere confirmar el identificador exacto desde ReactUI.")
        expected_risk = review["management_confirmation_phrase"]
        if payload.apply and service.agent.execution_mode == "host" and expected_risk and payload.management_confirmation != expected_risk:
            raise HTTPException(status_code=409, detail="La interfaz de administración requiere la confirmación de riesgo exacta.")
        result = service.deploy(configuration, payload.apply, request_client_ip(request))
        audit(request, "deployment.apply" if payload.apply else "deployment.plan", result.id, {"configuration_id": configuration_id, "status": result.status})
        return result

    # Recupera el estado y los resultados de un despliegue por su identificador.
    @app.get("/api/v2/deployments/{deployment_id}", response_model=DeploymentRecord)
    def get_deployment(deployment_id: str) -> DeploymentRecord:
        deployment = repository.get_deployment(deployment_id)
        if not deployment:
            raise HTTPException(status_code=404, detail="Despliegue no encontrado.")
        return deployment

    # Enumera los despliegues registrados y sus estados.
    @app.get("/api/v2/deployments", response_model=list[DeploymentRecord])
    def list_deployments() -> list[DeploymentRecord]:
        return repository.list_deployments()

    # Revierte el despliegue al estado guardado antes de aplicarlo.
    @app.post("/api/v2/deployments/{deployment_id}/rollback", response_model=DeploymentRecord)
    def rollback_deployment(deployment_id: str, request: Request) -> DeploymentRecord:
        require_role(request, UserRole.OPERATOR)
        deployment = get_deployment(deployment_id)
        try:
            result = service.rollback(deployment)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "deployment.rollback", deployment_id, {"status": result.status})
        return result

    # Confirma el acceso de administración y cierra el plazo de reversión automática.
    @app.post("/api/v2/deployments/{deployment_id}/confirm", response_model=DeploymentRecord)
    def confirm_management_connectivity(deployment_id: str, request: Request) -> DeploymentRecord:
        require_role(request, UserRole.OPERATOR)
        deployment = get_deployment(deployment_id)
        try:
            result = service.confirm_management(deployment)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "deployment.confirm", deployment_id)
        return result

    # Enumera los puntos de recuperación y comprueba su integridad.
    @app.get("/api/v2/recovery/snapshots")
    def list_recovery_snapshots(request: Request) -> list[dict]:
        require_role(request, UserRole.VIEWER)
        return repository.list_snapshots()

    # Elimina el snapshot y desvincula los despliegues que lo referenciaban.
    @app.delete("/api/v2/recovery/snapshots/{snapshot_id}")
    def delete_recovery_snapshot(snapshot_id: str, payload: SnapshotDeleteRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        if payload.confirmation != f"BORRAR SNAPSHOT {snapshot_id}":
            raise HTTPException(status_code=409, detail="Escribe la confirmación exacta del snapshot.")
        if not repository.get_snapshot(snapshot_id):
            raise HTTPException(status_code=404, detail="Snapshot no encontrado.")
        result = repository.delete_snapshot(snapshot_id)
        audit(request, "recovery.snapshot_delete", snapshot_id, result)
        return result

    # Comprueba la integridad del snapshot y recupera su estado de red.
    @app.post("/api/v2/recovery/snapshots/{snapshot_id}/restore", response_model=DeploymentRecord)
    def restore_snapshot(snapshot_id: str, payload: RecoveryRequest, request: Request) -> DeploymentRecord:
        require_role(request, UserRole.ADMIN)
        if payload.confirmation != f"RESTAURAR {snapshot_id}":
            raise HTTPException(status_code=409, detail="Escribe la confirmación exacta del snapshot.")
        try:
            result = service.restore_snapshot(snapshot_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "recovery.restore", snapshot_id, {"status": result.status})
        return result

    # Selecciona el snapshot íntegro más reciente para restaurarlo.
    @app.post("/api/v2/recovery/last-known-good", response_model=DeploymentRecord)
    def restore_last_known_good(payload: RecoveryRequest, request: Request) -> DeploymentRecord:
        require_role(request, UserRole.ADMIN)
        if payload.confirmation != "RECUPERAR ULTIMA FUNCIONAL":
            raise HTTPException(status_code=409, detail="Escribe RECUPERAR ULTIMA FUNCIONAL para continuar.")
        try:
            result = service.restore_last_known_good()
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        audit(request, "recovery.last_known_good", result.id, {"status": result.status})
        return result

    # Enumera los respaldos del host con su tamaño, fecha e integridad.
    @app.get("/api/v2/recovery/backups")
    def list_host_backups(request: Request) -> list[dict]:
        require_role(request, UserRole.VIEWER)
        return operations.backups()

    # Inicia la recuperación del host a partir del respaldo seleccionado.
    @app.post("/api/v2/recovery/backups/{backup_name}/restore")
    def restore_host_backup(backup_name: str, payload: RecoveryRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        if payload.confirmation != f"RESTAURAR BACKUP {backup_name}":
            raise HTTPException(status_code=409, detail="Escribe la confirmación exacta del respaldo.")
        result = operations.restore_backup(backup_name)
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error", result.get("output", "No se pudo programar la restauración.")))
        audit(request, "recovery.backup_restore", backup_name, {"unit": result.get("unit")})
        return result

    # Consulta los eventos del registro de auditoría.
    @app.get("/api/v2/audit/events")
    def audit_events(request: Request) -> list[dict]:
        require_role(request, UserRole.VIEWER)
        return repository.list_audit_events()

    # Enumera los bots configurados con sus permisos y estado.
    @app.get("/api/v2/telegram/bots", response_model=list[TelegramBotRecord])
    def list_telegram_bots() -> list[TelegramBotRecord]:
        return repository.list_telegram_bots()

    # Consulta la identidad del bot y los chats detectables mediante Telegram.
    @app.post("/api/v2/telegram/discover")
    def discover_telegram_bot(payload: TelegramDiscoveryRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        try:
            result = telegram.discover(payload.token)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        audit(request, "telegram.discover", result.get("username", "bot"), {"chat_count": len(result.get("chat_ids", []))})
        return result

    # Registra el bot con sus credenciales, permisos y chats autorizados.
    @app.post("/api/v2/telegram/bots", response_model=TelegramBotCreated, status_code=status.HTTP_201_CREATED)
    def create_telegram_bot(payload: TelegramBotCreate, request: Request) -> TelegramBotCreated:
        require_role(request, UserRole.ADMIN)
        try:
            created = telegram.create(payload.name, payload.token, payload.allowed_chat_ids, payload.permission, payload.webhook_secret)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        result = TelegramBotCreated.model_validate(created)
        audit(request, "telegram.create", result.bot.id, {"name": result.bot.name, "permission": result.bot.permission.value})
        return result

    # Actualiza los permisos, chats autorizados o estado del bot.
    @app.patch("/api/v2/telegram/bots/{bot_id}", response_model=TelegramBotRecord)
    def update_telegram_bot(bot_id: str, payload: TelegramBotUpdate, request: Request) -> TelegramBotRecord:
        require_role(request, UserRole.ADMIN)
        bot = repository.update_telegram_bot(bot_id, payload)
        if not bot:
            raise HTTPException(status_code=404, detail="Bot no encontrado.")
        audit(request, "telegram.update", bot_id, {"enabled": bot.enabled, "permission": bot.permission.value})
        return bot

    # Solicita un envío de prueba al chat autorizado del bot.
    @app.post("/api/v2/telegram/bots/{bot_id}/test")
    def test_telegram_bot(bot_id: str, payload: TelegramDeliveryRequest, request: Request) -> dict:
        require_role(request, UserRole.OPERATOR)
        try:
            result = telegram.test_delivery(bot_id, payload.chat_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        audit(request, "telegram.test", bot_id, {"chat_id": payload.chat_id})
        return result

    # Sincroniza la configuración del webhook del bot con Telegram.
    @app.post("/api/v2/telegram/bots/{bot_id}/sync")
    def sync_telegram_bot(bot_id: str, payload: TelegramWebhookSyncRequest, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        try:
            result = telegram.synchronize(bot_id, payload.public_base_url)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        audit(request, "telegram.sync", bot_id, {"webhook_url": result.get("webhook_url", "")})
        return result

    # Prepara el bot para recibir actualizaciones por sondeo.
    @app.post("/api/v2/telegram/bots/{bot_id}/polling")
    def enable_telegram_polling(bot_id: str, request: Request) -> dict:
        require_role(request, UserRole.ADMIN)
        try:
            result = telegram.enable_polling(bot_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        audit(request, "telegram.polling", bot_id, {"transport": "polling"})
        return result

    # Valida y procesa una actualización enviada por Telegram al webhook del bot.
    @app.post("/api/v2/telegram/bots/{bot_id}/webhook")
    def telegram_webhook(bot_id: str, update: dict, x_telegram_bot_api_secret_token: str | None = Header(default=None)) -> dict:
        try:
            return telegram.process_update(bot_id, x_telegram_bot_api_secret_token, update)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except PermissionError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    return app


app = create_app()
