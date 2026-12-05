from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Timer
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .network import NetworkAgent


LOGGER = logging.getLogger(__name__)
OWNED_HANDLE = "7a51:"
DURATION = r"[0-9]+(?:\.[0-9]+)?(?:ns|us|ms|s)"
SIMPLE_NETEM = re.compile(
    rf"qdisc netem ([0-9a-f]+:) root(?: refcnt \d+)? limit (\d+)"
    rf"(?: delay ({DURATION})(?:\s+({DURATION}))?)?(?: loss ([0-9]+(?:\.[0-9]+)?%))?"
    r"(?: seed (\d+))?"
)


class ScenarioPhase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    duration_seconds: int = Field(ge=1, le=3600)
    delay_ms: float = Field(default=0, ge=0, le=60000)
    jitter_ms: float = Field(default=0, ge=0, le=60000)
    loss_percent: float = Field(default=0, ge=0, le=100)

    @model_validator(mode="after")
    def validate_jitter(self) -> ScenarioPhase:
        """El comando netem requiere una latencia base para añadir jitter."""
        if self.jitter_ms and not self.delay_ms:
            raise ValueError("El jitter requiere una latencia mayor que cero.")
        return self


class ScenarioProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    interface: str = Field(min_length=1, max_length=15, pattern=r"^[a-zA-Z0-9_.-]+$")
    phases: list[ScenarioPhase] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_duration(self) -> ScenarioProfile:
        """Acota el tiempo durante el que una ejecución puede reservar la red."""
        if sum(phase.duration_seconds for phase in self.phases) > 3600:
            raise ValueError("La duración total no puede exceder una hora.")
        return self


class ScenarioRunRequest(BaseModel):
    profile: ScenarioProfile
    run_id: UUID
    expected_mode: Literal["dry-run", "host"]


class ScenarioStart(BaseModel):
    profile: ScenarioProfile
    actor: str
    client_ip: str | None = None
    run_id: UUID | None = None
    expected_mode: Literal["dry-run", "host"] | None = None


class ScenarioConflict(RuntimeError):
    pass


def timestamp() -> str:
    """Devuelve la hora UTC usada en el historial de la ejecución."""
    return datetime.now(timezone.utc).isoformat()


class ScenarioRunner:
    """Ejecuta las fases bajo el mismo bloqueo que las operaciones del agente."""

    def __init__(self, agent: NetworkAgent, directory: Path, lock: Lock, *, allow_host: bool = False):
        """Conserva el directorio y el bloqueo que comparte con las mutaciones de red."""
        self.agent = agent
        self.directory = directory
        self.lock = lock
        self.allow_host = allow_host
        self.active: dict | None = None
        self.timer: Timer | None = None

    def _save(self, run: dict) -> None:
        """Publica el estado de forma atómica antes de cada transición que toque la cola."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self.directory, mode="w", encoding="utf-8", delete=False) as stream:
            pending = Path(stream.name)
            try:
                json.dump(run, stream)
                stream.flush()
                os.fsync(stream.fileno())
                pending.replace(self.directory / f"{run['id']}.json")
                descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            finally:
                pending.unlink(missing_ok=True)

    @staticmethod
    def _public(run: dict) -> dict:
        """Oculta el estado interno de tc y la identidad del dispositivo."""
        return {**{key: value for key, value in run.items() if key != "baseline"}, "observed_at": timestamp()}

    def list(self) -> list[dict]:
        """Devuelve las últimas 50 ejecuciones guardadas en el agente."""
        paths = sorted(self.directory.glob("*.json"), key=lambda item: item.stat().st_mtime_ns, reverse=True)
        return [self._public(json.loads(path.read_text())) for path in paths[:50]]

    def get(self, run_id: UUID) -> dict:
        """Lee el registro completo escrito atómicamente para el ID solicitado."""
        try:
            return self._public(json.loads((self.directory / f"{run_id}.json").read_text()))
        except FileNotFoundError as error:
            raise LookupError("Ejecución no encontrada.") from error

    def ensure_idle(self) -> None:
        """Impide que las mutaciones externas interrumpan una fase o su restauración."""
        if self.active is not None:
            raise ScenarioConflict("Hay un escenario con la red reservada. Cancélalo o recupera su estado primero.")

    def _qdisc(self, interface: str) -> str:
        """Obtiene la única cola raíz de la interfaz para validar su formato."""
        result = self.agent.runner.probe(["tc", "qdisc", "show", "dev", interface])
        lines = [line.strip() for line in result.output.splitlines() if " root" in line]
        if not result.ok or len(lines) != 1 or any(" parent " in line for line in result.output.splitlines()):
            raise ScenarioConflict("No se pudo identificar una única cola raíz.")
        return lines[0]

    def _ifindex(self, interface: str) -> int:
        """Comprueba la identidad del enlace antes de modificar o restaurar su cola."""
        result = self.agent.runner.probe(["ip", "-j", "link", "show", "dev", interface])
        if not result.ok:
            raise ScenarioConflict("La interfaz ya no está disponible.")
        return json.loads(result.output)[0]["ifindex"]

    @staticmethod
    def _boot_id() -> str:
        """Identifica el arranque del kernel al que pertenece la cola guardada."""
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def _protected_interfaces(self, client_ip: str | None) -> set[str]:
        """Incluye los puertos y enlaces subyacentes de la ruta de administración."""
        protected = set(self.agent._management_path(client_ip)["interfaces"])
        result = self.agent.runner.probe(["ip", "-j", "link", "show"])
        if not result.ok or not protected:
            raise ScenarioConflict("No se pudo verificar la ruta de administración.")
        links = json.loads(result.output)
        names = {entry["ifindex"]: entry["ifname"] for entry in links}
        pending = list(protected)
        while pending:
            name = pending.pop()
            for entry in links:
                if entry.get("master") == name:
                    dependent = entry["ifname"]
                elif entry["ifname"] == name and "link_netnsid" not in entry:
                    dependent = entry.get("link") or names.get(entry.get("link_index"))
                else:
                    continue
                if dependent and dependent not in protected:
                    protected.add(dependent)
                    pending.append(dependent)
        return protected

    def _capture_baseline(self, interface: str, client_ip: str | None) -> dict | None:
        """Acepta únicamente colas que pueden reconstruirse con todos sus parámetros."""
        if self.agent.execution_mode == "dry-run":
            return None
        if not self.allow_host:
            raise ScenarioConflict("La ejecución real requiere el agente nativo.")
        if interface == "lo" or interface in self._protected_interfaces(client_ip):
            raise ScenarioConflict("La interfaz forma parte de la ruta de administración.")
        index = self._ifindex(interface)
        original = self._qdisc(interface)
        if re.fullmatch(r"qdisc noqueue 0: root(?: refcnt \d+)?", original):
            args = []
        else:
            match = SIMPLE_NETEM.fullmatch(original)
            if not match or match[1] == OWNED_HANDLE:
                raise ScenarioConflict("La cola previa tiene propiedades que WAN_SIM no puede restaurar íntegramente.")
            args = ["handle", match[1], "netem", "limit", match[2]]
            if match[3]:
                args.extend(["delay", match[3]])
            if match[4]:
                args.append(match[4])
            if match[5]:
                args.extend(["loss", match[5]])
            # Las versiones recientes de tc también muestran la semilla que asigna el kernel.
            if match[6]:
                args.extend(["seed", match[6]])
        return {"boot_id": self._boot_id(), "ifindex": index, "qdisc": original, "args": args}

    def start(
        self, profile_id: UUID | None, profile: ScenarioProfile, actor: str, client_ip: str | None,
        *, run_id: UUID | None = None, expected_mode: str | None = None,
    ) -> dict:
        """Reserva la interfaz y guarda el punto de recuperación antes de aplicar la primera fase."""
        with self.lock:
            mode = self.agent.execution_mode
            if expected_mode and mode != expected_mode:
                raise ScenarioConflict(f"El agente está en {mode}. La CLI solicitó {expected_mode}.")
            if run_id and (self.directory / f"{run_id}.json").exists():
                previous = self.get(run_id)
                if previous["profile"] != profile.model_dump() or previous["actor"] != actor or previous["mode"] != mode:
                    raise ScenarioConflict("El identificador ya pertenece a otra ejecución.")
                return previous
            self.ensure_idle()
            baseline = self._capture_baseline(profile.interface, client_ip)
            run = {
                "id": str(run_id or uuid4()), "profile_id": str(profile_id) if profile_id else None, "profile": profile.model_dump(),
                "actor": actor, "mode": mode, "status": "RUNNING",
                "created_at": timestamp(), "finished_at": None, "phase_index": None,
                "phases": [], "error": None, "baseline": baseline,
            }
            self._save(run)
            self.active = run
            self._advance()
            return self._public(run)

    def _on_timeout(self, run_id: str) -> None:
        """Avanza tras el tiempo transcurrido de la fase actual."""
        with self.lock:
            if self.active and self.active["id"] == run_id and self.active["status"] == "RUNNING":
                self.timer = None
                self._advance()

    def _advance(self) -> None:
        """Aplica una fase y registra el instante real en que comenzó."""
        run = self.active
        if run is None:
            return
        index = len(run["phases"])
        profile = ScenarioProfile.model_validate(run["profile"])
        if index == len(profile.phases):
            self._finish("COMPLETED")
            return
        phase = profile.phases[index]
        try:
            if run["baseline"]:
                if self._ifindex(profile.interface) != run["baseline"]["ifindex"]:
                    raise ScenarioConflict("La identidad de la interfaz cambió.")
                current = self._qdisc(profile.interface)
                if not self._is_owned(current) and self._normalize(current) != self._normalize(run["baseline"]["qdisc"]):
                    raise ScenarioConflict("La cola raíz cambió fuera de WAN_SIM.")
                command = ["tc", "qdisc", "replace", "dev", profile.interface, "root", "handle", OWNED_HANDLE, "netem"]
                if phase.delay_ms:
                    command.extend(["delay", f"{phase.delay_ms}ms"])
                    if phase.jitter_ms:
                        command.append(f"{phase.jitter_ms}ms")
                if phase.loss_percent:
                    command.extend(["loss", f"{phase.loss_percent}%"])
                result = self.agent.runner.run(command)
                if not result.ok:
                    raise ScenarioConflict(result.output or "No se pudo aplicar la fase.")
            run["phase_index"] = index
            run["phases"].append({"index": index, "started_at": timestamp()})
            self._save(run)
        except Exception as error:
            run["error"] = str(error)
            self._finish("FAILED")
            return
        self.timer = Timer(phase.duration_seconds, self._on_timeout, args=(run["id"],))
        self.timer.daemon = True
        self.timer.start()

    @staticmethod
    def _is_owned(qdisc: str) -> bool:
        """Reconoce la cola que este ejecutor puede retirar o reemplazar."""
        return qdisc.startswith(f"qdisc netem {OWNED_HANDLE} root")

    @staticmethod
    def _normalize(qdisc: str) -> str:
        """Omite el contador de referencias, que cambia sin alterar la cola."""
        return re.sub(r" refcnt \d+", "", qdisc)

    def _restore(self, run: dict) -> None:
        """Recupera la cola anterior sin sobrescribir una cola instalada por otro proceso."""
        baseline = run["baseline"]
        if baseline is None:
            return
        interface = run["profile"]["interface"]
        current = self._qdisc(interface)
        if self._boot_id() != baseline["boot_id"]:
            if self._is_owned(current):
                raise ScenarioConflict("La identidad de la cola cambió tras reiniciar el host.")
            return
        if self._ifindex(interface) != baseline["ifindex"]:
            raise ScenarioConflict("La interfaz original cambió. Se requiere intervención.")
        if self._normalize(current) == self._normalize(baseline["qdisc"]):
            return
        if not self._is_owned(current):
            raise ScenarioConflict("La cola ya no pertenece al escenario. Se requiere intervención.")
        if not self.allow_host or self.agent.execution_mode != "host":
            raise ScenarioConflict("Recupera la ejecución desde el agente en modo host.")
        command = ["tc", "qdisc", "replace" if baseline["args"] else "del", "dev", interface, "root"]
        result = self.agent.runner.run(command + baseline["args"])
        if not result.ok or self._normalize(self._qdisc(interface)) != self._normalize(baseline["qdisc"]):
            raise ScenarioConflict(result.output or "No se pudo comprobar la restauración de la cola anterior.")

    def _finish(self, status: str) -> None:
        """Persiste el resultado o conserva la reserva para volver a intentar la recuperación."""
        run = self.active
        if run is None:
            return
        if self.timer:
            self.timer.cancel()
            self.timer = None
        run["terminal_status"] = status
        try:
            self._restore(run)
        except Exception as error:
            LOGGER.warning("Recuperación pendiente del escenario %s: %s", run["id"], error)
            run.update(status="RECOVERY_PENDING", recovery_error=str(error))
            self._save(run)
            return
        run.pop("recovery_error", None)
        run.update(status=status, finished_at=timestamp())
        self._save(run)
        self.active = None

    def cancel(self, run_id: UUID) -> dict:
        """Cancela una fase activa o reintenta una restauración pendiente."""
        with self.lock:
            if self.active and self.active["id"] == str(run_id):
                self._finish(self.active.get("terminal_status", "CANCELLED"))
            return self.get(run_id)

    def recover(self) -> None:
        """Recupera el último estado activo al arrancar antes de aceptar mutaciones."""
        with self.lock:
            for path in self.directory.glob("*.json"):
                run = json.loads(path.read_text())
                if run["status"] in ("RUNNING", "RECOVERY_PENDING"):
                    self.active = run
                    self._finish(run.get("terminal_status", "INTERRUPTED"))
                    break

    def stop(self) -> None:
        """Detiene el temporizador y restablece la cola en un apagado ordenado."""
        with self.lock:
            self._finish("INTERRUPTED")
