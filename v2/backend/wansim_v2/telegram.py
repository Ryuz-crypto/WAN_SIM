from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
from dataclasses import dataclass
from hmac import compare_digest
from typing import Any

from .models import TelegramPermission
from .operations import OperationsService
from .repository import ConfigRepository


class TelegramGateway:
    """Small Bot API client kept behind an interface for deterministic tests."""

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

    def get_me(self, token: str) -> dict:
        return self._get(token, "getMe")

    def get_updates(self, token: str) -> dict:
        return self._get(token, "getUpdates?limit=100&timeout=0&allowed_updates=%5B%22message%22%2C%22callback_query%22%5D")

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

    @staticmethod
    def _get(token: str, method: str) -> dict:
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", timeout=12) as response:
                payload = json.loads(response.read().decode())
                return {"ok": bool(payload.get("ok")), "response": payload}
        except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as error:
            return {"ok": False, "error": str(error)}


@dataclass
class TelegramService:
    repository: ConfigRepository
    operations: OperationsService
    gateway: TelegramGateway

    def discover(self, token: str) -> dict:
        identity = self.gateway.get_me(token)
        if not identity.get("ok"):
            raise RuntimeError(identity.get("error", "Telegram rechazó el token."))
        profile = identity.get("response", {}).get("result", {})
        updates = self.gateway.get_updates(token)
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

    def create(self, name: str, token: str, allowed_chat_ids: list[int], permission: TelegramPermission, webhook_secret: str | None) -> dict:
        discovery = self.discover(token) if not allowed_chat_ids or not name.strip() else {"name": name, "chat_ids": allowed_chat_ids}
        chats = allowed_chat_ids or discovery["chat_ids"]
        if not chats:
            raise ValueError("No se detectó ningún Chat ID. Envía /start al bot desde Telegram y vuelve a intentar.")
        secret = webhook_secret or secrets.token_urlsafe(32)
        record = self.repository.create_telegram_bot(name.strip() or discovery["name"], token, secret, chats, permission.value)
        return {"bot": record, "webhook_secret": secret}

    def test_delivery(self, bot_id: str, chat_id: int) -> dict:
        bot = self.repository.get_telegram_bot_secret(bot_id)
        if not bot:
            raise LookupError("Bot no encontrado.")
        if chat_id not in bot["allowed_chat_ids"]:
            raise PermissionError("El chat no está autorizado para este bot.")
        menu = self._main_menu(bot["permission"])
        result = self.gateway.send_message(bot["token"], chat_id, "RYUZ WAN SIM: conexión validada. El menú operativo está listo.", menu)
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "Telegram rechazó el mensaje de prueba."))
        return result

    def synchronize(self, bot_id: str, public_base_url: str) -> dict:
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
        return {"ok": True, "webhook_url": webhook_url}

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
        result = self._dispatch(bot["permission"], data)
        if callback.get("id"):
            self.gateway.answer_callback(bot["token"], str(callback["id"]))
        delivery = self.gateway.send_message(bot["token"], chat_id, result["text"], result.get("keyboard"))
        if not delivery.get("ok"):
            raise RuntimeError(delivery.get("error", "Telegram rechazó la respuesta."))
        return {"ok": True, "action": result["action"], "delivery": delivery}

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

    @staticmethod
    def _main_menu(permission: str) -> list[list[dict[str, str]]]:
        rows = [
            [{"text": "Estado general", "callback_data": "menu|status"}, {"text": "Interfaces", "callback_data": "menu|interfaces"}],
        ]
        if permission in (TelegramPermission.OPERATE.value, TelegramPermission.ADMIN.value):
            rows.append([{"text": "Degradación Netem", "callback_data": "menu|degradation"}])
        rows.append([{"text": "Actualizar menú", "callback_data": "menu|main"}])
        return rows

    @staticmethod
    def _require(permission: str, minimum: TelegramPermission) -> None:
        levels = {TelegramPermission.READ.value: 0, TelegramPermission.OPERATE.value: 1, TelegramPermission.ADMIN.value: 2}
        if levels.get(permission, -1) < levels[minimum.value]:
            raise PermissionError("El bot no tiene permiso para esta operación.")
