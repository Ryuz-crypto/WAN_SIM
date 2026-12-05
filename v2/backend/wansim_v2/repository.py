from __future__ import annotations

import json
import sqlite3
from hashlib import sha256
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .models import ConfigurationRecord, DeploymentRecord, TelegramBotRecord, TelegramBotUpdate, TopologyConfig
from .security import SecretBox
from .scenario_reports import ReportConflict


# Devuelve la fecha y hora UTC en formato ISO para los registros persistentes.
def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConfigRepository:
    """SQLite state store; transactions use a new connection per operation."""

    # Prepara el directorio de estado, el cifrado y el esquema de SQLite.
    def __init__(self, database: Path):
        self.database = database
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.secrets = SecretBox(database.parent)
        self._initialize()

    # Abre una conexión por operación y confirma o revierte la transacción al salir.
    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    # Crea las tablas y actualiza los registros de instalaciones anteriores.
    def _initialize(self) -> None:
        with self.connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS configurations (
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL,
                  payload TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                  id TEXT PRIMARY KEY, configuration_id TEXT NOT NULL, host_state TEXT NOT NULL,
                  config_payload TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deployments (
                  id TEXT PRIMARY KEY, configuration_id TEXT NOT NULL, snapshot_id TEXT,
                  status TEXT NOT NULL, plan TEXT NOT NULL, result TEXT NOT NULL,
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS telegram_bots (
                  id TEXT PRIMARY KEY, name TEXT NOT NULL, token_ciphertext TEXT NOT NULL,
                  webhook_secret TEXT NOT NULL, allowed_chat_ids TEXT NOT NULL,
                  permission TEXT NOT NULL, enabled INTEGER NOT NULL,
                  webhook_url TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                  id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                  role TEXT NOT NULL, enabled INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                  expires_at TEXT NOT NULL, created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                  id TEXT PRIMARY KEY, actor TEXT NOT NULL, role TEXT NOT NULL, action TEXT NOT NULL,
                  target TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenario_profiles (
                  id TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenario_collectors (
                  run_id TEXT PRIMARY KEY, collector_id TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenario_samples (
                  run_id TEXT NOT NULL, sequence INTEGER NOT NULL, payload TEXT NOT NULL,
                  PRIMARY KEY (run_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS settings (
                  key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                """
            )
            configuration_columns = {row["name"] for row in connection.execute("PRAGMA table_info(configurations)")}
            if "hidden" not in configuration_columns:
                connection.execute("ALTER TABLE configurations ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(telegram_bots)")}
            if "webhook_url" not in columns:
                connection.execute("ALTER TABLE telegram_bots ADD COLUMN webhook_url TEXT")
            snapshot_columns = {row["name"] for row in connection.execute("PRAGMA table_info(snapshots)")}
            if "version" not in snapshot_columns:
                connection.execute("ALTER TABLE snapshots ADD COLUMN version TEXT NOT NULL DEFAULT 'legacy'")
            if "checksum" not in snapshot_columns:
                connection.execute("ALTER TABLE snapshots ADD COLUMN checksum TEXT NOT NULL DEFAULT ''")
            for row in connection.execute("SELECT id, host_state, config_payload FROM snapshots WHERE checksum = ''"):
                connection.execute(
                    "UPDATE snapshots SET checksum=? WHERE id=?",
                    (self._snapshot_checksum(row["host_state"], row["config_payload"]), row["id"]),
                )
            for row in connection.execute("SELECT id, webhook_secret FROM telegram_bots"):
                if row["webhook_secret"] and not self.secrets.is_sealed(row["webhook_secret"]):
                    connection.execute(
                        "UPDATE telegram_bots SET webhook_secret=? WHERE id=?",
                        (self.secrets.seal(row["webhook_secret"]), row["id"]),
                    )

    # Guarda la topología recibida como un nuevo borrador.
    def create_configuration(self, name: str, config: TopologyConfig) -> ConfigurationRecord:
        config_id, timestamp = str(uuid4()), now()
        payload = json.dumps(config.model_dump(mode="json", by_alias=True), sort_keys=True)
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO configurations (id, name, state, payload, created_at, updated_at, hidden) VALUES (?, ?, 'DRAFT', ?, ?, ?, 0)",
                (config_id, name, payload, timestamp, timestamp),
            )
        return ConfigurationRecord(id=config_id, name=name, state="DRAFT", config=config, created_at=timestamp, updated_at=timestamp)

    # Recupera una configuración por su identificador.
    def get_configuration(self, config_id: str) -> ConfigurationRecord | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM configurations WHERE id = ?", (config_id,)).fetchone()
        return self._to_configuration(row) if row else None

    # Consulta la configuración marcada como activa.
    def active_configuration(self) -> ConfigurationRecord | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM configurations WHERE state = 'ACTIVE' ORDER BY updated_at DESC LIMIT 1").fetchone()
        return self._to_configuration(row) if row else None

    # Enumera las configuraciones guardadas para el operador.
    def list_configurations(self, limit: int = 100) -> list[ConfigurationRecord]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM configurations ORDER BY CASE state WHEN 'ACTIVE' THEN 0 ELSE 1 END, updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._to_configuration(row) for row in rows]

    # Cambia la visibilidad de una configuración inactiva en el panel.
    def set_configuration_hidden(self, config_id: str, hidden: bool) -> ConfigurationRecord | None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE configurations SET hidden=?, updated_at=? WHERE id=? AND state != 'ACTIVE'",
                (int(hidden), now(), config_id),
            )
        return self.get_configuration(config_id)

    # Cuenta los snapshots y despliegues asociados a una configuración.
    def configuration_references(self, config_id: str) -> int:
        with self.connection() as connection:
            deployments = connection.execute("SELECT COUNT(*) FROM deployments WHERE configuration_id=?", (config_id,)).fetchone()[0]
            snapshots = connection.execute("SELECT COUNT(*) FROM snapshots WHERE configuration_id=?", (config_id,)).fetchone()[0]
        return int(deployments) + int(snapshots)

    # Elimina la configuración inactiva seleccionada.
    def delete_configuration(self, config_id: str) -> bool:
        with self.connection() as connection:
            result = connection.execute("DELETE FROM configurations WHERE id=? AND state != 'ACTIVE'", (config_id,))
        return result.rowcount == 1

    def purge_configuration(self, config_id: str) -> dict:
        """Remove an inactive configuration and its recovery history atomically."""
        with self.connection() as connection:
            current = connection.execute("SELECT state FROM configurations WHERE id=?", (config_id,)).fetchone()
            if not current:
                return {"ok": False, "deployments": 0, "snapshots": 0}
            if current["state"] == "ACTIVE":
                raise ValueError("La configuración activa no puede purgarse.")
            deployments = connection.execute("SELECT COUNT(*) FROM deployments WHERE configuration_id=?", (config_id,)).fetchone()[0]
            snapshots = connection.execute("SELECT COUNT(*) FROM snapshots WHERE configuration_id=?", (config_id,)).fetchone()[0]
            snapshot_ids = [row["id"] for row in connection.execute("SELECT id FROM snapshots WHERE configuration_id=?", (config_id,))]
            for snapshot_id in snapshot_ids:
                connection.execute("UPDATE deployments SET snapshot_id=NULL WHERE snapshot_id=?", (snapshot_id,))
            connection.execute("DELETE FROM deployments WHERE configuration_id=?", (config_id,))
            connection.execute("DELETE FROM snapshots WHERE configuration_id=?", (config_id,))
            result = connection.execute("DELETE FROM configurations WHERE id=?", (config_id,))
        return {"ok": result.rowcount == 1, "deployments": int(deployments), "snapshots": int(snapshots)}

    # Convierte una fila SQLite y su carga JSON en un registro de configuración.
    def _to_configuration(self, row: sqlite3.Row) -> ConfigurationRecord:
        return ConfigurationRecord(
            id=row["id"], name=row["name"], state=row["state"],
            hidden=bool(row["hidden"]) if "hidden" in row.keys() else False,
            config=TopologyConfig.model_validate_json(row["payload"]),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    # Guarda el estado del host y de la configuración con su suma de integridad.
    def create_snapshot(self, previous_configuration_id: str | None, config: TopologyConfig | None, host_state: dict, version: str = "unknown") -> str:
        snapshot_id = str(uuid4())
        host_payload = json.dumps(host_state, sort_keys=True)
        config_payload = json.dumps(config.model_dump(mode="json", by_alias=True) if config else None, sort_keys=True)
        checksum = self._snapshot_checksum(host_payload, config_payload)
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO snapshots (id, configuration_id, host_state, config_payload, created_at, version, checksum) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (snapshot_id, previous_configuration_id or "", host_payload, config_payload, now(), version, checksum),
            )
        return snapshot_id

    # Busca por identificador el contenido persistido de un snapshot.
    def get_snapshot(self, snapshot_id: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        return dict(row) if row else None

    # Calcula un único SHA-256 sobre las representaciones guardadas del host y la configuración.
    @staticmethod
    def _snapshot_checksum(host_state: str, config_payload: str) -> str:
        return sha256(f"{host_state}\n{config_payload}".encode()).hexdigest()

    # Compara el checksum guardado con el calculado sobre el contenido actual.
    def snapshot_integrity(self, snapshot: dict) -> bool:
        return bool(snapshot.get("checksum")) and snapshot["checksum"] == self._snapshot_checksum(snapshot["host_state"], snapshot["config_payload"])

    # Enumera los puntos de recuperación y comprueba su integridad.
    def list_snapshots(self, limit: int = 50) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM snapshots ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            try:
                payload = json.loads(item["config_payload"])
                # JSON null representa el estado inicial guardado antes del primer despliegue.
                if payload is None:
                    topology = "none"
                elif isinstance(payload, dict):
                    topology = payload.get("topology", "none")
                else:
                    topology = "invalid"
            except (TypeError, ValueError):
                topology = "invalid"
            output.append({
                "id": item["id"], "configuration_id": item["configuration_id"], "created_at": item["created_at"],
                "version": item.get("version", "legacy"), "checksum": item.get("checksum", ""),
                "integrity": self.snapshot_integrity(item), "topology": topology,
            })
        return output

    def delete_snapshot(self, snapshot_id: str) -> dict:
        """Detach a recovery point from history before deleting its payload."""
        with self.connection() as connection:
            references = connection.execute("SELECT COUNT(*) FROM deployments WHERE snapshot_id=?", (snapshot_id,)).fetchone()[0]
            connection.execute("UPDATE deployments SET snapshot_id=NULL WHERE snapshot_id=?", (snapshot_id,))
            result = connection.execute("DELETE FROM snapshots WHERE id=?", (snapshot_id,))
        return {"ok": result.rowcount == 1, "detached_deployments": int(references)}

    # Registra el plan pendiente y el snapshot al que se podrá volver.
    def create_deployment(self, configuration_id: str, snapshot_id: str | None, plan: list[dict]) -> DeploymentRecord:
        deployment_id, timestamp = str(uuid4()), now()
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO deployments VALUES (?, ?, ?, 'PLANNED', ?, '{}', ?, ?)",
                (deployment_id, configuration_id, snapshot_id, json.dumps(plan), timestamp, timestamp),
            )
        return self.get_deployment(deployment_id)

    # Recupera el estado y los resultados de un despliegue por su identificador.
    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM deployments WHERE id = ?", (deployment_id,)).fetchone()
        return self._to_deployment(row) if row else None

    # Reconstruye el modelo de despliegue a partir de la fila y sus campos JSON.
    @staticmethod
    def _to_deployment(row: sqlite3.Row) -> DeploymentRecord:
        return DeploymentRecord(
            id=row["id"], configuration_id=row["configuration_id"], status=row["status"],
            plan=json.loads(row["plan"]), result=json.loads(row["result"]),
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    # Persiste el nuevo estado del despliegue y el resultado de sus operaciones.
    def update_deployment(self, deployment_id: str, status: str, result: dict) -> DeploymentRecord:
        with self.connection() as connection:
            connection.execute("UPDATE deployments SET status=?, result=?, updated_at=? WHERE id=?", (status, json.dumps(result), now(), deployment_id))
        return self.get_deployment(deployment_id)

    # Enumera los despliegues registrados y sus estados.
    def list_deployments(self, limit: int = 50) -> list[DeploymentRecord]:
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM deployments ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._to_deployment(row) for row in rows]

    # Busca todos los despliegues pendientes de confirmación para reconstruir sus temporizadores al arrancar.
    def pending_confirmations(self) -> list[DeploymentRecord]:
        with self.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM deployments WHERE status='AWAITING_CONFIRMATION' ORDER BY created_at"
            ).fetchall()
        return [self._to_deployment(row) for row in rows]

    # Busca el despliegue de activación más reciente de la configuración.
    def latest_activation(self, configuration_id: str) -> DeploymentRecord | None:
        with self.connection() as connection:
            row = connection.execute(
                """SELECT * FROM deployments WHERE configuration_id=?
                   AND status IN ('APPLIED', 'RESTORED', 'AWAITING_CONFIRMATION')
                   ORDER BY created_at DESC LIMIT 1""",
                (configuration_id,),
            ).fetchone()
        return self._to_deployment(row) if row else None

    # Ejecuta la comprobación interna de integridad de SQLite.
    def sqlite_integrity(self) -> str:
        with self.connection() as connection:
            return str(connection.execute("PRAGMA integrity_check").fetchone()[0])

    # Archiva la configuración activa y marca la seleccionada como activa en una transacción.
    def activate(self, configuration_id: str) -> None:
        with self.connection() as connection:
            timestamp = now()
            connection.execute("UPDATE configurations SET state='ARCHIVED', updated_at=? WHERE state='ACTIVE'", (timestamp,))
            connection.execute("UPDATE configurations SET state='ACTIVE', updated_at=? WHERE id=?", (timestamp, configuration_id))

    # Pasa la configuración indicada al estado archivado.
    def deactivate(self, configuration_id: str) -> None:
        with self.connection() as connection:
            connection.execute("UPDATE configurations SET state='ARCHIVED', updated_at=? WHERE id=?", (now(), configuration_id))

    # Registra el bot con sus credenciales, permisos y chats autorizados.
    def create_telegram_bot(self, name: str, token: str, webhook_secret: str, allowed_chat_ids: list[int], permission: str) -> TelegramBotRecord:
        bot_id, timestamp = str(uuid4()), now()
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO telegram_bots (id, name, token_ciphertext, webhook_secret, allowed_chat_ids, permission, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (bot_id, name, self.secrets.seal(token), self.secrets.seal(webhook_secret), json.dumps(allowed_chat_ids), permission, timestamp, timestamp),
            )
        return self.get_telegram_bot(bot_id)  # type: ignore[return-value]

    # Recupera los datos públicos del bot seleccionado.
    def get_telegram_bot(self, bot_id: str) -> TelegramBotRecord | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM telegram_bots WHERE id=?", (bot_id,)).fetchone()
        return self._to_telegram_bot(row) if row else None

    # Enumera los bots configurados con sus permisos y estado.
    def list_telegram_bots(self) -> list[TelegramBotRecord]:
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM telegram_bots ORDER BY created_at DESC").fetchall()
        return [self._to_telegram_bot(row) for row in rows]

    # Actualiza los permisos, chats autorizados o estado del bot.
    def update_telegram_bot(self, bot_id: str, update: TelegramBotUpdate) -> TelegramBotRecord | None:
        current = self.get_telegram_bot(bot_id)
        if not current:
            return None
        enabled = current.enabled if update.enabled is None else update.enabled
        allowed = current.allowed_chat_ids if update.allowed_chat_ids is None else update.allowed_chat_ids
        permission = current.permission.value if update.permission is None else update.permission.value
        with self.connection() as connection:
            connection.execute(
                "UPDATE telegram_bots SET enabled=?, allowed_chat_ids=?, permission=?, updated_at=? WHERE id=?",
                (int(enabled), json.dumps(allowed), permission, now(), bot_id),
            )
        return self.get_telegram_bot(bot_id)

    # Recupera y descifra las credenciales necesarias para operar el bot.
    def get_telegram_bot_secret(self, bot_id: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM telegram_bots WHERE id=?", (bot_id,)).fetchone()
        if not row:
            return None
        return {
            "id": row["id"], "token": self.secrets.open(row["token_ciphertext"]), "webhook_secret": self.secrets.open(row["webhook_secret"]),
            "allowed_chat_ids": json.loads(row["allowed_chat_ids"]), "permission": row["permission"], "enabled": bool(row["enabled"]),
        }

    # Guarda la URL del webhook asociado al bot.
    def set_telegram_webhook(self, bot_id: str, webhook_url: str | None) -> TelegramBotRecord | None:
        with self.connection() as connection:
            connection.execute("UPDATE telegram_bots SET webhook_url=?, updated_at=? WHERE id=?", (webhook_url, now(), bot_id))
        return self.get_telegram_bot(bot_id)

    # Registra una cuenta de usuario con su rol y credenciales.
    def create_user(self, username: str, encoded_password: str, role: str) -> dict:
        user_id, timestamp = str(uuid4()), now()
        try:
            with self.connection() as connection:
                connection.execute(
                    "INSERT INTO users VALUES (?, ?, ?, ?, 1, ?, ?)",
                    (user_id, username.lower(), encoded_password, role, timestamp, timestamp),
                )
        except sqlite3.IntegrityError as error:
            raise ValueError("El nombre de usuario ya existe.") from error
        return self.public_user(self.get_user(user_id))

    # Recupera el registro interno de usuario por su identificador.
    def get_user(self, user_id: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    # Busca la cuenta por su nombre normalizado para autenticarla.
    def get_user_by_username(self, username: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT * FROM users WHERE username=?", (username.lower(),)).fetchone()
        return dict(row) if row else None

    # Enumera las cuentas de usuario visibles para administración.
    def list_users(self) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM users ORDER BY username").fetchall()
        return [self.public_user(dict(row)) for row in rows]

    # Comprueba si ya hay alguna cuenta creada.
    def has_users(self) -> bool:
        with self.connection() as connection:
            return bool(connection.execute("SELECT 1 FROM users LIMIT 1").fetchone())

    # Proyecta los campos de cuenta que se pueden devolver al cliente.
    @staticmethod
    def public_user(user: dict | None) -> dict:
        if not user:
            raise ValueError("Usuario no encontrado.")
        result = {key: user[key] for key in ("id", "username", "role", "enabled", "created_at", "updated_at")}
        result["enabled"] = bool(result["enabled"])
        return result

    # Actualiza los atributos de acceso de la cuenta seleccionada.
    def update_user(self, user_id: str, role: str | None, enabled: bool | None, encoded_password: str | None) -> dict | None:
        current = self.get_user(user_id)
        if not current:
            return None
        values = {
            "role": role or current["role"],
            "enabled": int(current["enabled"] if enabled is None else enabled),
            "password_hash": encoded_password or current["password_hash"],
        }
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET role=?, enabled=?, password_hash=?, updated_at=? WHERE id=?",
                (values["role"], values["enabled"], values["password_hash"], now(), user_id),
            )
        if encoded_password or enabled is False:
            self.revoke_user_sessions(user_id)
        return self.public_user(self.get_user(user_id))

    # Elimina la cuenta seleccionada y revoca sus sesiones.
    def delete_user(self, user_id: str) -> bool:
        with self.connection() as connection:
            connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            result = connection.execute("DELETE FROM users WHERE id=?", (user_id,))
        return result.rowcount == 1

    # Recupera un ajuste por su clave y decodifica su valor JSON.
    def get_setting(self, key: str) -> dict | None:
        with self.connection() as connection:
            row = connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    # Inserta o actualiza el valor JSON de un ajuste.
    def set_setting(self, key: str, value: dict) -> dict:
        payload, timestamp = json.dumps(value, sort_keys=True), now()
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, payload, timestamp),
            )
        return value

    # Guarda el resumen del token y la caducidad de una nueva sesión.
    def create_session(self, user_id: str, hashed_token: str, expires_at: str) -> None:
        timestamp = now()
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid4()), user_id, hashed_token, expires_at, timestamp, timestamp),
            )

    # Resuelve el token de una sesión vigente y registra su uso.
    def session_identity(self, hashed_token: str) -> dict | None:
        timestamp = now()
        with self.connection() as connection:
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (timestamp,))
            row = connection.execute(
                "SELECT users.*, sessions.id AS session_id, sessions.expires_at FROM sessions "
                "JOIN users ON users.id=sessions.user_id WHERE sessions.token_hash=? AND users.enabled=1",
                (hashed_token,),
            ).fetchone()
            if row:
                connection.execute("UPDATE sessions SET last_seen_at=? WHERE id=?", (timestamp, row["session_id"]))
        if not row:
            return None
        return {"id": row["id"], "username": row["username"], "role": row["role"], "auth": "session", "session_id": row["session_id"], "expires_at": row["expires_at"]}

    # Elimina la sesión asociada al resumen del token.
    def revoke_session(self, hashed_token: str) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash=?", (hashed_token,))

    # Invalida todas las sesiones del usuario indicado.
    def revoke_user_sessions(self, user_id: str) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    # Registra quién realizó la operación, su destino y los detalles asociados.
    def audit(self, actor: str, role: str, action: str, target: str, detail: dict | None = None) -> None:
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(uuid4()), actor, role, action, target, json.dumps(detail or {}, sort_keys=True), now()),
            )

    # Consulta los eventos del registro de auditoría.
    def list_audit_events(self, limit: int = 200) -> list[dict]:
        with self.connection() as connection:
            rows = connection.execute("SELECT * FROM audit_events ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    # Convierte la fila del bot en el modelo público para la API.
    @staticmethod
    def _to_telegram_bot(row: sqlite3.Row) -> TelegramBotRecord:
        return TelegramBotRecord(
            id=row["id"], name=row["name"], token_hint="cifrado",
            allowed_chat_ids=json.loads(row["allowed_chat_ids"]), permission=row["permission"], enabled=bool(row["enabled"]), webhook_url=row["webhook_url"],
            created_at=row["created_at"], updated_at=row["updated_at"],
        )


    def list_scenario_profiles(self) -> list[dict]:
        """Enumera los perfiles guardados en orden de edición."""
        with self.connection() as connection:
            rows = connection.execute("SELECT id, payload FROM scenario_profiles ORDER BY updated_at DESC").fetchall()
        return [{"id": row["id"], **json.loads(row["payload"])} for row in rows]

    def get_scenario_profile(self, profile_id: str) -> dict | None:
        """Devuelve el perfil actual para copiarlo al iniciar una ejecución."""
        with self.connection() as connection:
            row = connection.execute("SELECT payload FROM scenario_profiles WHERE id=?", (profile_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def save_scenario_profile(self, payload: dict, profile_id: str | None = None) -> dict:
        """Crea un perfil o reemplaza sus parámetros sin alterar ejecuciones previas."""
        encoded = json.dumps(payload)
        with self.connection() as connection:
            if profile_id is None:
                profile_id = str(uuid4())
                connection.execute("INSERT INTO scenario_profiles VALUES (?, ?, ?)", (profile_id, encoded, now()))
            else:
                updated = connection.execute(
                    "UPDATE scenario_profiles SET payload=?, updated_at=? WHERE id=?", (encoded, now(), profile_id),
                )
                if updated.rowcount != 1:
                    raise LookupError("Perfil no encontrado.")
        return {"id": profile_id, **payload}


    def register_scenario_collector(self, run_id: str, collector_id: str, payload: dict) -> None:
        """Reserva la ejecución para un colector y acepta reintentos idénticos."""
        encoded = json.dumps(payload, sort_keys=True)
        with self.connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO scenario_collectors VALUES (?, ?, ?)",
                (run_id, collector_id, encoded),
            )
            row = connection.execute("SELECT * FROM scenario_collectors WHERE run_id=?", (run_id,)).fetchone()
            if row["collector_id"] != collector_id or row["payload"] != encoded:
                raise ReportConflict("Ya existe un colector con otra configuración para esta ejecución.")

    def add_scenario_samples(self, run_id: str, collector_id: str, samples: list[dict]) -> None:
        """Guarda el lote en una transacción y verifica los reintentos por secuencia."""
        with self.connection() as connection:
            row = connection.execute("SELECT collector_id FROM scenario_collectors WHERE run_id=?", (run_id,)).fetchone()
            if not row or row["collector_id"] != collector_id:
                raise ReportConflict("El colector no está registrado para esta ejecución.")
            for sample in samples:
                key = (run_id, sample["sequence"])
                encoded = json.dumps(sample, sort_keys=True)
                result = connection.execute("INSERT OR IGNORE INTO scenario_samples VALUES (?, ?, ?)", (*key, encoded))
                if result.rowcount == 0:
                    row = connection.execute("SELECT payload FROM scenario_samples WHERE run_id=? AND sequence=?", key).fetchone()
                    if row["payload"] != encoded:
                        raise ReportConflict("Ya se recibió una muestra distinta con la misma secuencia.")

    def scenario_measurements(self, run_id: str) -> tuple[dict | None, list[dict]]:
        """Lee la configuración de evaluación y las muestras en el orden del colector."""
        with self.connection() as connection:
            settings = connection.execute("SELECT payload FROM scenario_collectors WHERE run_id=?", (run_id,)).fetchone()
            rows = connection.execute("SELECT payload FROM scenario_samples WHERE run_id=? ORDER BY sequence", (run_id,)).fetchall()
        return (json.loads(settings["payload"]) if settings else None, [json.loads(row["payload"]) for row in rows])
