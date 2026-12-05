from __future__ import annotations

import json
import os
import secrets
import time
from typing import Iterable

import httpx

from .agent_auth import signature
from uuid import UUID

from .scenarios import ScenarioConflict, ScenarioProfile, ScenarioStart
from .models import CommandAction, TopologyConfig
from .network import ApplyError, ApplyOutcome, CommandRunner, NetworkAgent


class RemoteNetworkAgent:
    """NetworkAgent-compatible client for the privileged host service."""

    # Aplicar, revertir o verificar cientos de VLAN/reglas puede tardar más de 35 s; si el cliente abandona
    # antes que el agente, el host queda a medias y el agente rechaza el rollback porque sigue ocupado.
    LONG_OPERATION_TIMEOUT = 300.0

    # Guarda el socket, la credencial y el plazo de espera para las solicitudes al agente.
    def __init__(self, socket_path: str, token: str, timeout: float = 35.0):
        if len(token) < 32:
            raise ValueError("WANSIM_V2_AGENT_TOKEN debe contener al menos 32 caracteres.")
        self.socket_path = socket_path
        self.token = token
        self.client = httpx.Client(
            transport=httpx.HTTPTransport(uds=socket_path),
            base_url="http://wansim-agent",
            timeout=timeout,
        )

    # Devuelve el modo efectivo de ejecución del agente.
    @property
    def execution_mode(self) -> str:
        return self._request("GET", "/v1/health")["execution_mode"]

    # Envía una petición firmada al agente y decodifica su respuesta JSON.
    def _request(self, method: str, path: str, payload: dict | None = None, *, timeout: float | None = None) -> dict | list:
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        headers = {
            "X-WAN-SIM-Timestamp": timestamp,
            "X-WAN-SIM-Nonce": nonce,
            "X-WAN-SIM-Signature": signature(self.token, timestamp, nonce, method, path, body),
        }
        if body:
            headers["Content-Type"] = "application/json"
        try:
            options = {"timeout": timeout} if timeout is not None else {}
            response = self.client.request(method, path, content=body, headers=headers, **options)
        except httpx.HTTPError as error:
            raise RuntimeError(f"No se pudo contactar al agente por {self.socket_path}: {error}") from error
        if response.status_code == 409 and isinstance(response.json().get("detail"), dict):
            detail = response.json()["detail"]
            outcome = ApplyOutcome(
                detail.get("outcome", {}).get("results", []),
                [CommandAction.model_validate(item) for item in detail.get("outcome", {}).get("applied_actions", [])],
            )
            raise ApplyError(detail.get("message", "El agente rechazó la aplicación."), outcome)
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            if response.status_code == 423:
                raise ScenarioConflict(f"Agente HTTP 423: {detail}")
            raise RuntimeError(f"Agente HTTP {response.status_code}: {detail}")
        return response.json()

    def _scenario_request(self, method: str, path: str, payload: dict | None = None):
        """Traduce los errores del agente para los endpoints de escenarios."""
        try:
            return self._request(method, path, payload)
        except RuntimeError as error:
            if str(error).startswith("Agente HTTP 404:"):
                raise LookupError("Ejecución no encontrada.") from error
            if str(error).startswith("Agente HTTP 423:"):
                raise ScenarioConflict(str(error).split(": ", 1)[1]) from error
            raise

    def ensure_scenario_idle(self) -> None:
        """Comprueba la reserva antes de comenzar una transacción de topología."""
        if self._scenario_request("GET", "/v1/scenario-runs/active")["active"]:
            raise ScenarioConflict("Hay un escenario con la red reservada.")

    def list_scenario_runs(self) -> list[dict]:
        """Consulta el historial de ejecuciones en el agente."""
        return self._scenario_request("GET", "/v1/scenario-runs")

    def get_scenario_run(self, run_id: UUID) -> dict:
        """Busca una ejecución en el agente por su identificador."""
        return self._scenario_request("GET", f"/v1/scenario-runs/{run_id}")

    def start_scenario_run(self, profile_id: UUID, profile: ScenarioProfile, actor: str, client_ip: str | None) -> dict:
        """Envía al agente el perfil validado y el contexto de administración."""
        return self._scenario_request("POST", f"/v1/scenario-runs/{profile_id}", {
            "profile": profile.model_dump(), "actor": actor, "client_ip": client_ip,
        })

    def start_inline_scenario(self, payload: ScenarioStart) -> dict:
        """Envía al agente el perfil de CI y su modo esperado."""
        return self._scenario_request("POST", "/v1/scenario-runs", payload.model_dump(mode="json"))

    def scenario_capabilities(self, interface: str, client_ip: str | None) -> dict:
        """Consulta el soporte de salida, entrada (IFB), caudal y ráfagas de la interfaz."""
        return self._scenario_request("POST", "/v1/scenario-capabilities", {"interface": interface, "client_ip": client_ip})

    def cancel_scenario_run(self, run_id: UUID) -> dict:
        """Pide al agente restaurar la cola que reservó la ejecución."""
        return self._scenario_request("POST", f"/v1/scenario-runs/{run_id}/cancel")


    # Solicita un archivo al agente y devuelve su nombre y contenido binario.
    def _request_bytes(self, path: str) -> tuple[str, bytes]:
        timestamp = str(int(time.time()))
        nonce = secrets.token_hex(16)
        headers = {
            "X-WAN-SIM-Timestamp": timestamp,
            "X-WAN-SIM-Nonce": nonce,
            "X-WAN-SIM-Signature": signature(self.token, timestamp, nonce, "GET", path, b""),
        }
        response = self.client.get(path, headers=headers)
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            if response.status_code == 404:
                raise FileNotFoundError(str(detail))
            raise RuntimeError(f"Agente HTTP {response.status_code}: {detail}")
        disposition = response.headers.get("content-disposition", "")
        name = disposition.split('filename="', 1)[-1].rstrip('"') if 'filename="' in disposition else f"{path.rsplit('/', 2)[-2]}.pcap"
        return name, response.content

    # Serializa las acciones del plan para enviarlas al agente.
    @staticmethod
    def _actions(actions: Iterable[CommandAction]) -> list[dict]:
        return [action.model_dump(mode="json") for action in actions]

    # Enumera las interfaces disponibles y su estado.
    def interfaces(self) -> list[dict]:
        return self._request("GET", "/v1/interfaces")  # type: ignore[return-value]

    # Captura el estado de red que permitirá volver al punto anterior al despliegue.
    def snapshot(self) -> dict:
        return self._request("GET", "/v1/snapshot")  # type: ignore[return-value]

    # Prepara el plan de cambios para la configuración seleccionada.
    def plan(self, config: TopologyConfig) -> list[CommandAction]:
        result = self._request("POST", "/v1/plan", {"config": config.model_dump(mode="json", by_alias=True)})
        return [CommandAction.model_validate(item) for item in result]  # type: ignore[arg-type]

    # Inspecciona interfaces y conectividad de administración antes de aplicar el plan.
    def preflight(self, config: TopologyConfig, client_ip: str | None = None) -> dict:
        return self._request("POST", "/v1/preflight", {
            "config": config.model_dump(mode="json", by_alias=True), "client_ip": client_ip,
        })  # type: ignore[return-value]

    # Aplica las acciones del plan y registra cuáles llegaron a ejecutarse.
    def apply(self, actions: Iterable[CommandAction], config: TopologyConfig | None = None) -> ApplyOutcome:
        result = self._request("POST", "/v1/apply", {
            "actions": self._actions(actions),
            "config": config.model_dump(mode="json", by_alias=True) if config else None,
        }, timeout=self.LONG_OPERATION_TIMEOUT)
        return ApplyOutcome(result["results"], [CommandAction.model_validate(item) for item in result["applied_actions"]])  # type: ignore[index]

    # Comprueba la topología aplicada y comunica las diferencias con el estado esperado.
    def verify(self, config: TopologyConfig, management: dict | None = None) -> dict:
        return self._request("POST", "/v1/verify", {
            "config": config.model_dump(mode="json", by_alias=True), "management": management or {},
        }, timeout=self.LONG_OPERATION_TIMEOUT)  # type: ignore[return-value]

    # Compara la configuración deseada con el host y repara las diferencias si se solicita.
    def reconcile(self, config: TopologyConfig, approved: list[str], repair: bool, *, client_ip: str | None = None) -> dict:
        return self._request("POST", "/v1/reconcile", {
            "config": config.model_dump(mode="json", by_alias=True),
            "approved": approved, "repair": repair, "client_ip": client_ip,
        }, timeout=self.LONG_OPERATION_TIMEOUT)  # type: ignore[return-value]

    # Retira enlaces gestionados cuyo nombre se reutiliza con otra definición.
    def cleanup_conflicts(self, previous: Iterable[CommandAction], current: Iterable[CommandAction]) -> list[dict]:
        return self._request("POST", "/v1/cleanup-conflicts", {"previous": self._actions(previous), "current": self._actions(current)}, timeout=self.LONG_OPERATION_TIMEOUT)  # type: ignore[return-value]

    # Retira los recursos del plan anterior que dejan de formar parte de la topología.
    def cleanup_obsolete(self, previous: Iterable[CommandAction], current: Iterable[CommandAction]) -> list[dict]:
        return self._request("POST", "/v1/cleanup-obsolete", {"previous": self._actions(previous), "current": self._actions(current)}, timeout=self.LONG_OPERATION_TIMEOUT)  # type: ignore[return-value]

    # Revierte el despliegue al estado guardado antes de aplicarlo.
    def rollback(self, actions: Iterable[CommandAction], snapshot: dict, restore_actions: Iterable[CommandAction] | None = None) -> list[dict]:
        return self._request("POST", "/v1/rollback", {
            "actions": self._actions(actions), "snapshot": snapshot,
            "restore_actions": self._actions(restore_actions or []),
        }, timeout=self.LONG_OPERATION_TIMEOUT)  # type: ignore[return-value]

    # Reúne los indicadores de red y servicios que muestra el panel de operaciones.
    def overview(self) -> dict:
        return self._request("GET", "/v1/overview")  # type: ignore[return-value]

    # Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
    def apply_netem(self, interface: str, delay_ms: float, jitter_ms: float, loss_percent: float) -> dict:
        return self._request("POST", "/v1/netem", {
            "interface": interface, "delay_ms": delay_ms, "jitter_ms": jitter_ms, "loss_percent": loss_percent,
        })  # type: ignore[return-value]

    # Inicia una captura de tráfico con los límites y filtros solicitados.
    def start_capture(self, payload: dict) -> dict:
        return self._request("POST", "/v1/captures", payload)  # type: ignore[return-value]

    # Enumera las capturas de tráfico disponibles.
    def list_captures(self) -> list[dict]:
        return self._request("GET", "/v1/captures")  # type: ignore[return-value]

    # Detiene la captura identificada y conserva su archivo.
    def stop_capture(self, capture_id: str) -> dict:
        return self._request("POST", f"/v1/captures/{capture_id}/stop")  # type: ignore[return-value]

    # Elimina la captura seleccionada y sus datos asociados.
    def delete_capture(self, capture_id: str) -> dict:
        return self._request("DELETE", f"/v1/captures/{capture_id}")  # type: ignore[return-value]

    # Recupera el archivo de captura para descargarlo.
    def capture_content(self, capture_id: str) -> tuple[str, bytes]:
        return self._request_bytes(f"/v1/captures/{capture_id}/download")

    # Solicita el reinicio del servicio seleccionado.
    def restart_service(self, service: str) -> dict:
        return self._request("POST", "/v1/restart-service", {"service": service})  # type: ignore[return-value]

    # Aplica la operación solicitada a la interfaz indicada.
    def interface_action(self, interface: str, action: str) -> dict:
        return self._request("POST", "/v1/interface-action", {"interface": interface, "action": action})  # type: ignore[return-value]

    # Consulta la versión instalada y las publicaciones disponibles.
    def release_status(self) -> dict:
        return self._request("GET", "/v1/releases")  # type: ignore[return-value]

    # Consulta si hay una credencial de GitHub configurada para las actualizaciones.
    def github_token_status(self) -> dict:
        return self._request("GET", "/v1/github-token")  # type: ignore[return-value]

    # Guarda o retira la credencial utilizada para consultar el repositorio.
    def configure_github_token(self, token: str | None) -> dict:
        if token is None:
            return self._request("DELETE", "/v1/github-token")  # type: ignore[return-value]
        return self._request("PUT", "/v1/github-token", {"token": token})  # type: ignore[return-value]

    # Programa la instalación de la versión solicitada.
    def schedule_update(self, version: str) -> dict:
        return self._request("POST", "/v1/update", {"version": version})  # type: ignore[return-value]

    # Consulta la configuración y el estado de HTTPS.
    def tls_status(self) -> dict:
        return self._request("GET", "/v1/tls")  # type: ignore[return-value]

    # Valida e instala el material TLS que usará el servicio HTTPS.
    def install_tls(self, payload: dict) -> dict:
        return self._request("POST", "/v1/tls", payload)  # type: ignore[return-value]

    # Enumera los respaldos del host con su tamaño, fecha e integridad.
    def backup_catalog(self) -> list[dict]:
        return self._request("GET", "/v1/backups")  # type: ignore[return-value]

    # Verifica el respaldo elegido y programa su restauración mediante systemd.
    def schedule_backup_restore(self, name: str) -> dict:
        return self._request("POST", "/v1/restore-backup", {"name": name})  # type: ignore[return-value]


# Selecciona un agente local o un cliente del agente remoto según el entorno.
def network_agent_from_environment() -> NetworkAgent | RemoteNetworkAgent:
    socket_path = os.getenv("WANSIM_V2_AGENT_SOCKET", "")
    token = os.getenv("WANSIM_V2_AGENT_TOKEN", "")
    if socket_path:
        return RemoteNetworkAgent(socket_path, token)
    return NetworkAgent(CommandRunner())
