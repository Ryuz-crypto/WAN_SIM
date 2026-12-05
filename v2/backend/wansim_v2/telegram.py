from __future__ import annotations

import json
import logging
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hmac import compare_digest
from typing import Any

from .models import TelegramPermission
from .operations import OperationsService
from .repository import ConfigRepository

LOGGER = logging.getLogger(__name__)


class TelegramGateway:
    """Small Bot API client kept behind an interface for deterministic tests."""

    # Envía un mensaje al chat indicado mediante la API del bot.
    def send_message(self, token: str, chat_id: int, text: str, keyboard: list[list[dict[str, str]]] | None = None) -> dict:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return {"ok": True, "response": json.loads(response.read().decode())}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}

    # Registra en Telegram la URL que recibirá las actualizaciones.
    def set_webhook(self, token: str, url: str, secret: str) -> dict:
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/setWebhook",
            data=json.dumps({"url": url, "secret_token": secret, "allowed_updates": ["message", "callback_query"]}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode())
                return {"ok": bool(payload.get("ok")), "response": payload}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}

    # Retira el webhook registrado en Telegram.
    def delete_webhook(self, token: str) -> dict:
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/deleteWebhook",
            data=json.dumps({"drop_pending_updates": False}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode())
                return {"ok": bool(payload.get("ok")), "response": payload}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}

    # Consulta la identidad que Telegram asocia al token del bot.
    def get_me(self, token: str) -> dict:
        return self._get(token, "getMe")

    # Recupera las actualizaciones pendientes del bot mediante sondeo.
    def get_updates(self, token: str, offset: int | None = None, timeout: int = 0) -> dict:
        parameters: dict[str, str | int] = {
            "limit": 100,
            "timeout": timeout,
            "allowed_updates": json.dumps(["message", "callback_query"]),
        }
        if offset is not None:
            parameters["offset"] = offset
        return self._get(token, f"getUpdates?{urllib.parse.urlencode(parameters)}", timeout=max(12, timeout + 5))

    # Acusa recibo de la pulsación de un botón ante Telegram.
    def answer_callback(self, token: str, callback_id: str) -> dict:
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/answerCallbackQuery",
            data=json.dumps({"callback_query_id": callback_id}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                return {"ok": True, "response": json.loads(response.read().decode())}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}

    # Consulta un método de Telegram y traduce la respuesta o el error al formato del servicio.
    @staticmethod
    def _get(token: str, method: str, timeout: int = 12) -> dict:
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", timeout=timeout) as response:
                payload = json.loads(response.read().decode())
                return {"ok": bool(payload.get("ok")), "response": payload}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}


@dataclass
class TelegramService:
    repository: ConfigRepository
    operations: OperationsService
    gateway: TelegramGateway
    _polling_stop: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _polling_thread: threading.Thread | None = field(default=None, init=False, repr=False)
    _offsets: dict[str, int] = field(default_factory=dict, init=False, repr=False)
    _polling_prepared: set[str] = field(default_factory=set, init=False, repr=False)
    _transport_lock: Any = field(default_factory=threading.RLock, init=False, repr=False)
    _polling_errors: int = field(default=0, init=False, repr=False)
    _polling_started_at: str | None = field(default=None, init=False, repr=False)

    def start_polling(self) -> None:
        """Receive Telegram updates when no public HTTPS webhook is configured."""
        if self._polling_thread and self._polling_thread.is_alive():
            return
        self._polling_stop.clear()
        self._polling_started_at = datetime.now(timezone.utc).isoformat()
        self._polling_thread = threading.Thread(target=self._polling_supervisor, name="wansim-telegram-poller", daemon=True)
        self._polling_thread.start()

    # Señala el cierre del proceso de sondeo del bot.
    def stop_polling(self) -> None:
        self._polling_stop.set()
        if self._polling_thread and self._polling_thread.is_alive():
            self._polling_thread.join(timeout=8)

    # Devuelve el estado del sondeo para supervisarlo desde el panel.
    def polling_status(self) -> dict:
        thread = self._polling_thread
        return {
            "enabled": bool(thread),
            "alive": bool(thread and thread.is_alive()),
            "errors": self._polling_errors,
            "started_at": self._polling_started_at,
        }

    def _polling_supervisor(self) -> None:
        """Keep the polling loop alive: restart it with backoff if it ever dies."""
        while not self._polling_stop.is_set():
            try:
                self._polling_loop()
            except Exception:  # pragma: no cover - defensive boundary for the daemon
                self._polling_errors += 1
                LOGGER.exception("Telegram polling loop crashed; reiniciando")
                self._polling_stop.wait(5)

    # Repite la recepción de actualizaciones mientras el sondeo siga activo.
    def _polling_loop(self) -> None:
        while not self._polling_stop.is_set():
            try:
                processed = self.poll_once(timeout=2)
            except Exception:  # pragma: no cover - defensive boundary for the daemon
                self._polling_errors += 1
                LOGGER.exception("Telegram polling cycle failed")
                processed = 0
            if not processed:
                self._polling_stop.wait(1)

    # Recibe un lote de actualizaciones y avanza la posición de lectura.
    def poll_once(self, timeout: int = 0) -> int:
        processed = 0
        for record in self.repository.list_telegram_bots():
            with self._transport_lock:
                current = self.repository.get_telegram_bot(record.id)
                if not current or not current.enabled or current.webhook_url:
                    continue
                bot = self.repository.get_telegram_bot_secret(record.id)
                if not bot:
                    continue
                if record.id not in self._polling_prepared:
                    prepared = self.gateway.delete_webhook(bot["token"])
                    if not prepared.get("ok"):
                        LOGGER.warning("Could not activate Telegram polling for bot %s: %s", record.id, prepared.get("error", "unknown error"))
                        continue
                    self._polling_prepared.add(record.id)
                response = self.gateway.get_updates(bot["token"], self._offsets.get(record.id), timeout)
            if not response.get("ok"):
                LOGGER.warning("Telegram polling failed for bot %s: %s", record.id, response.get("error", "unknown error"))
                continue
            for update in response.get("response", {}).get("result", []):
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    self._offsets[record.id] = max(self._offsets.get(record.id, update_id + 1), update_id + 1)
                try:
                    self.process_update(record.id, bot["webhook_secret"], update)
                except (LookupError, PermissionError, ValueError, RuntimeError) as error:
                    LOGGER.warning("Telegram update rejected for bot %s: %s", record.id, error)
                processed += 1
        return processed

    # Consulta la identidad del bot y los chats detectables mediante Telegram.
    def discover(self, token: str) -> dict:
        identity = self.gateway.get_me(token)
        if not identity.get("ok"):
            raise RuntimeError(identity.get("error", "Telegram rechazó el token."))
        profile = identity.get("response", {}).get("result", {})
        updates = self.gateway.get_updates(token, timeout=0)
        if not updates.get("ok"):
            raise RuntimeError(updates.get("error", "No se pudieron consultar las conversaciones del bot."))
        chats: dict[int, dict] = {}
        for update in updates.get("response", {}).get("result", []):
            message = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            if isinstance(chat_id, int):
                chats[chat_id] = {
                    "id": chat_id,
                    "title": chat.get("title") or chat.get("username") or chat.get("first_name") or str(chat_id),
                    "type": chat.get("type", "unknown"),
                }
        return {
            "name": profile.get("first_name") or profile.get("username") or "WAN_SIM Bot",
            "username": profile.get("username", ""),
            "chat_ids": sorted(chats),
            "chats": list(chats.values()),
        }

    # Registra el bot con sus credenciales, permisos y chats autorizados.
    def create(self, name: str, token: str, allowed_chat_ids: list[int], permission: TelegramPermission, webhook_secret: str | None) -> dict:
        discovery = self.discover(token) if not allowed_chat_ids or not name.strip() else {"name": name, "chat_ids": allowed_chat_ids}
        chats = allowed_chat_ids or discovery["chat_ids"]
        if not chats:
            raise ValueError("No se detectó ningún Chat ID. Envía /start al bot desde Telegram y vuelve a intentar.")
        secret = webhook_secret or secrets.token_urlsafe(32)
        record = self.repository.create_telegram_bot(name.strip() or discovery["name"], token, secret, chats, permission.value)
        return {"bot": record, "webhook_secret": secret}

    # Solicita un envío de prueba al chat autorizado del bot.
    def test_delivery(self, bot_id: str, chat_id: int) -> dict:
        bot = self.repository.get_telegram_bot_secret(bot_id)
        if not bot:
            raise LookupError("Bot no encontrado.")
        if chat_id not in bot["allowed_chat_ids"]:
            raise PermissionError("El chat no está autorizado para este bot.")
        locale = self._chat_locale(bot_id, chat_id)
        menu = self._localize_result({"text": "RYUZ WAN SIM: conexión validada. El menú operativo está listo.", "keyboard": self._main_menu(bot["permission"])}, locale)
        result = self.gateway.send_message(bot["token"], chat_id, menu["text"], menu["keyboard"])
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "Telegram rechazó el mensaje de prueba."))
        return result

    # Sincroniza la configuración del webhook del bot con Telegram.
    def synchronize(self, bot_id: str, public_base_url: str) -> dict:
        with self._transport_lock:
            bot = self.repository.get_telegram_bot_secret(bot_id)
            if not bot:
                raise LookupError("Bot no encontrado.")
            base = public_base_url.rstrip("/")
            if not base.startswith("https://"):
                raise ValueError("La URL pública de Telegram debe usar HTTPS.")
            webhook_url = f"{base}/api/v2/telegram/bots/{bot_id}/webhook"
            result = self.gateway.set_webhook(bot["token"], webhook_url, bot["webhook_secret"])
            if not result.get("ok"):
                raise RuntimeError(result.get("error", "Telegram rechazó el webhook."))
            self.repository.set_telegram_webhook(bot_id, webhook_url)
            self._polling_prepared.discard(bot_id)
        return {"ok": True, "webhook_url": webhook_url}

    # Prepara el bot para recibir actualizaciones por sondeo.
    def enable_polling(self, bot_id: str) -> dict:
        with self._transport_lock:
            bot = self.repository.get_telegram_bot_secret(bot_id)
            if not bot:
                raise LookupError("Bot no encontrado.")
            result = self.gateway.delete_webhook(bot["token"])
            if not result.get("ok"):
                raise RuntimeError(result.get("error", "Telegram no permitió desactivar el webhook."))
            self.repository.set_telegram_webhook(bot_id, None)
            self._polling_prepared.add(bot_id)
            self._offsets.pop(bot_id, None)
        return {"ok": True, "transport": "polling"}

    # Valida el origen, interpreta el mensaje o botón y prepara la respuesta del bot.
    def process_update(self, bot_id: str, provided_secret: str | None, update: dict) -> dict:
        bot = self.repository.get_telegram_bot_secret(bot_id)
        if not bot or not bot["enabled"]:
            raise LookupError("Bot no disponible.")
        if not provided_secret or not compare_digest(bot["webhook_secret"], provided_secret):
            raise PermissionError("Secreto de webhook inválido.")

        callback = update.get("callback_query") or {}
        message = callback.get("message") or update.get("message") or {}
        chat_id = ((message.get("chat") or {}).get("id"))
        if not isinstance(chat_id, int) or chat_id not in bot["allowed_chat_ids"]:
            raise PermissionError("Chat no autorizado.")
        data = callback.get("data") or ((message.get("text") or "").strip())
        if callback.get("id"):
            self.gateway.answer_callback(bot["token"], str(callback["id"]))
        locale = self._chat_locale(bot_id, chat_id)
        if data == "menu|language":
            result = {"action": "language", "text": "Selecciona el idioma del bot.", "keyboard": [
                [{"text": "Español", "callback_data": "lang|es"}, {"text": "English", "callback_data": "lang|en"}, {"text": "Português", "callback_data": "lang|pt"}],
                [{"text": "Menú", "callback_data": "menu|main"}],
            ]}
        elif data.startswith("lang|"):
            selected = data.split("|", 1)[1]
            if selected not in {"es", "en", "pt"}:
                raise ValueError("Idioma no admitido.")
            self.repository.set_setting(self._locale_key(bot_id, chat_id), selected)
            locale = selected
            result = {"action": "language", "text": "Idioma actualizado.\nRYUZ WAN SIM · Centro de operación\nSelecciona una vista o acción.", "keyboard": self._main_menu(bot["permission"])}
        else:
            result = self._dispatch(bot["permission"], data)
        result = self._localize_result(result, locale)
        delivery = self.gateway.send_message(bot["token"], chat_id, result["text"], result.get("keyboard"))
        if not delivery.get("ok"):
            raise RuntimeError(delivery.get("error", "Telegram rechazó la respuesta."))
        return {"ok": True, "action": result["action"], "delivery": delivery}

    # Asocia el comando o botón recibido con la operación permitida para ese bot.
    def _dispatch(self, permission: str, data: str) -> dict:
        if data in ("/start", "/menu", "menu", "menu|main"):
            return {"action": "menu", "text": "RYUZ WAN SIM · Centro de operación\nSelecciona una vista o acción.", "keyboard": self._main_menu(permission)}
        if data in ("/status", "status", "menu|status"):
            overview = self.operations.overview()
            active = overview.get("active_configuration")
            affected = sum(1 for item in overview["interfaces"] if (item.get("netem") or {}).get("active"))
            return {
                "action": "status",
                "text": "Estado general\n"
                        f"Modo: {overview['execution_mode']}\n"
                        f"Topología: {active.config.topology.value if active else 'sin configuración activa'}\n"
                        f"Interfaces: {len(overview['interfaces'])}\nDHCP leases: {len(overview['leases'])}\nEnlaces degradados: {affected}",
                "keyboard": [[{"text": "Actualizar", "callback_data": "menu|status"}, {"text": "Menú", "callback_data": "menu|main"}]],
            }
        if data == "menu|interfaces":
            overview = self.operations.overview()
            lines = ["Interfaces y tráfico"]
            buttons = []
            for item in overview["interfaces"][:8]:
                netem = item.get("netem") or {}
                marker = "DEGRADADA" if netem.get("active") else "normal"
                lines.append(f"{item['name']}: {item.get('state', '?')} · {item.get('total_mbps', 0):.2f} Mbps · {marker}")
                buttons.append([{"text": f"Ver {item['name']}", "callback_data": f"iface|{item['name']}"}])
            buttons.append([{"text": "Menú", "callback_data": "menu|main"}])
            return {"action": "interfaces", "text": "\n".join(lines), "keyboard": buttons}
        if data.startswith("iface|"):
            name = data.split("|", 1)[1]
            item = next((value for value in self.operations.overview()["interfaces"] if value["name"] == name), None)
            if not item:
                raise ValueError("La interfaz ya no está disponible.")
            netem = item.get("netem") or {}
            text = (f"Interfaz {name}\nEstado: {item.get('state')}\nIPs: {', '.join(item.get('ips', [])) or '-'}\n"
                    f"MAC: {item.get('mac') or '-'}\nTráfico: {item.get('total_mbps', 0):.2f} Mbps\n"
                    f"Netem: {netem.get('delay_ms', 0)} ms / jitter {netem.get('jitter_ms', 0)} ms / pérdida {netem.get('loss_percent', 0)}%")
            return {"action": "interface", "text": text, "keyboard": [[{"text": "Interfaces", "callback_data": "menu|interfaces"}, {"text": "Menú", "callback_data": "menu|main"}]]}
        if data == "menu|degradation":
            self._require(permission, TelegramPermission.OPERATE)
            buttons = [[{"text": item["name"], "callback_data": f"degrade|{item['name']}"}] for item in self.operations.overview()["interfaces"][:8]]
            buttons.append([{"text": "Menú", "callback_data": "menu|main"}])
            return {"action": "degradation", "text": "Degradación de enlaces\nSelecciona una interfaz para aplicar un perfil.", "keyboard": buttons}
        if data.startswith("degrade|"):
            self._require(permission, TelegramPermission.OPERATE)
            name = data.split("|", 1)[1]
            return {"action": "degradation_profiles", "text": f"Perfiles para {name}", "keyboard": [
                [{"text": "Latencia 40 ms", "callback_data": f"netem|{name}|40|5|0"}, {"text": "Jitter 25 ms", "callback_data": f"netem|{name}|40|25|0"}],
                [{"text": "Pérdida 2%", "callback_data": f"netem|{name}|0|0|2"}, {"text": "Limpiar perfil", "callback_data": f"netem|{name}|0|0|0"}],
                [{"text": "Volver", "callback_data": "menu|degradation"}, {"text": "Menú", "callback_data": "menu|main"}],
            ]}
        if data.startswith("netem|"):
            self._require(permission, TelegramPermission.OPERATE)
            _, interface, delay, jitter, loss = data.split("|", 4)
            result = self.operations.netem(interface, float(delay), float(jitter), float(loss))
            if not result.get("ok"):
                raise RuntimeError(result.get("error", result.get("output", "No se pudo aplicar netem.")))
            return {"action": "netem", "text": f"Perfil aplicado en {interface}: {delay} ms, jitter {jitter} ms, pérdida {loss}%.", "keyboard": [[{"text": "Otro perfil", "callback_data": f"degrade|{interface}"}, {"text": "Menú", "callback_data": "menu|main"}]]}
        if data.startswith("restart|"):
            self._require(permission, TelegramPermission.ADMIN)
            service = data.split("|", 1)[1]
            result = self.operations.restart(service)
            if not result.get("ok"):
                raise RuntimeError(result.get("error", result.get("output", "No se pudo reiniciar servicio.")))
            return {"action": "restart", "text": f"Reinicio solicitado para {service}."}
        raise ValueError("Acción Telegram no admitida.")

    # Construye los botones del menú según los permisos del bot.
    @staticmethod
    def _main_menu(permission: str) -> list[list[dict[str, str]]]:
        rows = [
            [{"text": "Estado general", "callback_data": "menu|status"}, {"text": "Interfaces", "callback_data": "menu|interfaces"}],
        ]
        if permission in (TelegramPermission.OPERATE.value, TelegramPermission.ADMIN.value):
            rows.append([{"text": "Degradación Netem", "callback_data": "menu|degradation"}])
        rows.append([{"text": "Idioma / Language", "callback_data": "menu|language"}, {"text": "Actualizar menú", "callback_data": "menu|main"}])
        return rows

    # Forma la clave persistente de idioma para la pareja de bot y chat.
    @staticmethod
    def _locale_key(bot_id: str, chat_id: int) -> str:
        return f"telegram.locale.{bot_id}.{chat_id}"

    # Recupera el idioma del chat y usa español si falta una preferencia reconocida.
    def _chat_locale(self, bot_id: str, chat_id: int) -> str:
        value = self.repository.get_setting(self._locale_key(bot_id, chat_id))
        return value if value in {"es", "en", "pt"} else "es"

    # Traduce el texto y los botones de la respuesta al idioma del chat.
    @staticmethod
    def _localize_result(result: dict, locale: str) -> dict:
        if locale == "es":
            return result
        translations = {
            "en": {
                "Idioma actualizado.": "Language updated.", "Selecciona el idioma del bot.": "Select the bot language.",
                "conexión validada. El menú operativo está listo.": "connection validated. The operations menu is ready.",
                "Centro de operación": "Operations center", "Selecciona una vista o acción.": "Select a view or action.",
                "Estado general": "General status", "Interfaces y tráfico": "Interfaces and traffic", "Interfaces": "Interfaces",
                "Degradación Netem": "Netem degradation", "Actualizar menú": "Refresh menu", "Actualizar": "Refresh", "Menú": "Menu",
                "Modo:": "Mode:", "Topología:": "Topology:", "sin configuración activa": "no active configuration",
                "Enlaces degradados:": "Degraded links:", "DEGRADADA": "DEGRADED", "normal": "normal", "Tráfico:": "Traffic:",
                "Estado:": "Status:", "Pérdida": "Loss", "Latencia": "Latency", "Limpiar perfil": "Clear profile",
                "Otro perfil": "Another profile", "Perfiles para": "Profiles for", "Selecciona una interfaz para aplicar un perfil.": "Select an interface to apply a profile.",
                "Perfil aplicado en": "Profile applied on", "pérdida": "loss", "Volver": "Back",
            },
            "pt": {
                "Idioma actualizado.": "Idioma atualizado.", "Selecciona el idioma del bot.": "Selecione o idioma do bot.",
                "conexión validada. El menú operativo está listo.": "conexão validada. O menu operacional está pronto.",
                "Centro de operación": "Centro de operação", "Selecciona una vista o acción.": "Selecione uma visualização ou ação.",
                "Estado general": "Estado geral", "Interfaces y tráfico": "Interfaces e tráfego", "Interfaces": "Interfaces",
                "Degradación Netem": "Degradação Netem", "Actualizar menú": "Atualizar menu", "Actualizar": "Atualizar", "Menú": "Menu",
                "Modo:": "Modo:", "Topología:": "Topologia:", "sin configuración activa": "sem configuração ativa",
                "Enlaces degradados:": "Links degradados:", "DEGRADADA": "DEGRADADA", "normal": "normal", "Tráfico:": "Tráfego:",
                "Estado:": "Estado:", "Pérdida": "Perda", "Latencia": "Latência", "Limpiar perfil": "Limpar perfil",
                "Otro perfil": "Outro perfil", "Perfiles para": "Perfis para", "Selecciona una interfaz para aplicar un perfil.": "Selecione uma interface para aplicar um perfil.",
                "Perfil aplicado en": "Perfil aplicado em", "pérdida": "perda", "Volver": "Voltar",
            },
        }[locale]
        # Sustituye los textos conocidos usando el diccionario del idioma seleccionado.
        def translated(value: str) -> str:
            for source, target in translations.items():
                value = value.replace(source, target)
            return value
        return {
            **result,
            "text": translated(result["text"]),
            "keyboard": [[{**button, "text": translated(button["text"])} for button in row] for row in result.get("keyboard", [])],
        }

    # Rechaza operaciones que excedan el nivel de permiso configurado para el bot.
    @staticmethod
    def _require(permission: str, minimum: TelegramPermission) -> None:
        levels = {TelegramPermission.READ.value: 0, TelegramPermission.OPERATE.value: 1, TelegramPermission.ADMIN.value: 2}
        if levels.get(permission, -1) < levels[minimum.value]:
            raise PermissionError("El bot no tiene permiso para esta operación.")
