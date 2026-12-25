from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .audit import AuditLog, redact
from .crypto import (
    SecureChannel,
    b64decode,
    b64encode,
    derive_channel_keys,
    make_pairing_ack,
    verify_pairing_hello,
)
from .identity import load_or_create_identity
from .provider_client import ProviderClient
from .providers import ProviderManager
from .relay import HttpsRelayClient, RelayTransport
from .secure_storage import SecureStorage
from .subscriptions import SubscriptionRunner
from .tasks import TaskManager


class Agent:
    def __init__(
        self,
        storage: SecureStorage,
        data_dir: Path,
        task_config: Path,
        relay: RelayTransport | None = None,
        approval_callback=None,
    ):
        self.storage = storage
        self.data_dir = data_dir
        self.identity = load_or_create_identity(storage, "agent")
        self.relay = relay
        self.providers = ProviderManager(storage)
        self.audit = AuditLog(data_dir / "audit.jsonl", self.providers.redact_text)
        self.provider_client = ProviderClient(self.providers, subscriptions=SubscriptionRunner(data_dir / "workspace"))
        self.tasks = TaskManager.from_file(task_config, self.provider_client, self.providers.redact_text)
        self.approval_callback = approval_callback or (lambda details: False)
        self.channel: SecureChannel | None = None
        self.pending_channel: SecureChannel | None = None
        self._stop = threading.Event()
        self._load_channels()

    @property
    def device_id(self) -> str:
        return self.identity.device_id

    def _load_channels(self) -> None:
        raw = self.storage.get_text("channel.state")
        if raw:
            self.channel = SecureChannel.import_state(json.loads(raw))
        raw = self.storage.get_text("pairing.pending_channel")
        if raw:
            self.pending_channel = SecureChannel.import_state(json.loads(raw))

    def _save_channel(self) -> None:
        if self.channel is not None:
            self.storage.set_text("channel.state", json.dumps(self.channel.export_state()))
        if self.pending_channel is not None:
            self.storage.set_text("pairing.pending_channel", json.dumps(self.pending_channel.export_state()))

    def pairing_status(self) -> dict:
        return {
            "agent_id": self.device_id,
            "paired": self.channel is not None,
            "peer_id": self.channel.peer_id if self.channel else None,
            "pairing_pending": self.pending_channel is not None,
            "relay_configured": self.relay is not None,
        }

    def begin_pairing(self) -> str:
        code = b64encode(os.urandom(32))
        self.channel = None
        self.pending_channel = None
        self.storage.delete("channel.state")
        self.storage.delete("pairing.pending_channel")
        self.storage.delete("pairing.complete")
        self.storage.set_text("pairing.pending_code", json.dumps({"code": code, "created_at": time.time()}))
        self.audit.record("pairing.started", "local")
        return code

    def _pending_code(self) -> str:
        raw = self.storage.get_text("pairing.pending_code")
        if not raw:
            raise ValueError("No pairing is pending")
        value = json.loads(raw)
        if time.time() - float(value.get("created_at", 0)) > 300:
            self.storage.delete("pairing.pending_code")
            raise ValueError("Pairing code expired")
        return value["code"]

    def configure_relay(self, base_url: str, token: str) -> None:
        relay = HttpsRelayClient(base_url, token, self.device_id)
        self.storage.set_text("relay.url", base_url)
        self.storage.set_text("relay.token", token)
        self.relay = relay
        self.audit.record("relay.configured", "local", {"url": base_url})

    def _handle_pairing_hello(self, message: dict) -> None:
        payload = verify_pairing_hello(message, self.device_id, self._pending_code())
        phone_id = payload["phone_id"]
        phone_public_key = b64decode(payload["phone_public_key"])
        agent_to_phone, phone_to_agent = derive_channel_keys(
            self.identity.private_key,
            phone_public_key,
            self.device_id,
            phone_id,
            payload["nonce"],
        )
        self.pending_channel = SecureChannel(agent_to_phone, phone_to_agent, self.device_id, phone_id)
        self._save_channel()
        ack = make_pairing_ack(
            self.identity.public_key,
            phone_id,
            self.device_id,
            self._pending_code(),
            payload["nonce"],
        )
        if self.relay is None:
            raise ValueError("Relay is not configured")
        self.relay.send(ack)
        self.audit.record("pairing.hello", "remote", {"phone_id": phone_id})

    def _handle_secure(self, message: dict) -> None:
        channel = self.pending_channel or self.channel
        if channel is None:
            raise ValueError("No secure channel")
        command = channel.open(message)
        self._save_channel()
        if self.pending_channel is channel and command.get("type") == "pairing.complete":
            self.channel = channel
            self.pending_channel = None
            self.storage.delete("pairing.pending_channel")
            self.storage.delete("pairing.pending_code")
            self.storage.set_text("pairing.complete", "1")
            self._save_channel()
            self.audit.record("pairing.completed", "remote", {"phone_id": channel.peer_id})
            response = {"type": "response", "request_id": command.get("request_id"), "ok": True, "result": {"paired": True}}
        elif self.channel is channel and self.pending_channel is None:
            try:
                result = self._dispatch_remote(command)
                response = {
                    "type": "response",
                    "request_id": command.get("request_id"),
                    "ok": True,
                    "result": result,
                }
            except Exception as error:
                response = {
                    "type": "response",
                    "request_id": command.get("request_id"),
                    "ok": False,
                    "error": redact(str(error)),
                }
        else:
            raise ValueError("Pairing is not complete")
        if self.relay is not None and command.get("request_id"):
            self.relay.send(channel.seal(response))
            self._save_channel()

    def _approve(self, details: dict, actor: str) -> None:
        if not self.approval_callback(details):
            self.audit.record("approval.denied", actor, details)
            raise PermissionError("Action was not approved")
        self.audit.record("approval.granted", actor, details)

    def _dispatch_remote(self, command: dict) -> dict:
        command_type = command.get("type")
        if command_type == "status.get":
            return self.status()
        if command_type == "logs.get":
            return {"entries": self.audit.recent(int(command.get("limit", 100)))}
        if command_type == "task.list":
            return {"templates": self.tasks.list_templates(), "tasks": self.tasks.list_records()}
        if command_type == "provider.list":
            return {"accounts": self.providers.list_accounts()}
        if command_type == "task.start":
            template_id = str(command.get("template_id", ""))
            template = self.tasks.templates.get(template_id)
            if template is None:
                raise KeyError("Unknown task template")
            details = {
                "action": "task.start",
                "template_id": template_id,
                "provider_account_id": command.get("provider_account_id"),
                "command": template.command,
                "prompt": command.get("prompt", ""),
            }
            self._approve(details, "remote")
            return self.tasks.start(
                template_id,
                command.get("provider_account_id"),
                str(command.get("prompt", "")),
            )
        if command_type == "task.stop":
            details = {"action": "task.stop", "task_id": command.get("task_id")}
            self._approve(details, "remote")
            return self.tasks.stop(str(command.get("task_id", "")))
        if command_type == "provider.select":
            account_id = str(command.get("account_id", ""))
            self.providers.get_account(account_id)
            self._approve({"action": "provider.select", "account_id": account_id}, "remote")
            self.storage.set_text("provider.default_account", account_id)
            return {"account_id": account_id}
        raise ValueError("Unknown remote command")

    def handle_local(self, command: dict) -> dict:
        command_type = command.get("type")
        if command_type == "pairing.begin":
            return {"code": self.begin_pairing(), "agent_id": self.device_id}
        if command_type == "pairing.status":
            return self.pairing_status()
        if command_type == "relay.configure":
            self.configure_relay(str(command["url"]), str(command["token"]))
            return {"configured": True}
        if command_type == "provider.add_api_key":
            self._approve({
                "action": "provider.add_api_key",
                "provider": command.get("provider"),
                "account_id": command.get("account_id"),
            }, "local")
            return self.providers.add_api_key(
                str(command["provider"]), str(command["account_id"]), str(command.get("label", "")),
                str(command.get("model", "")), str(command["api_key"]),
            )
        if command_type == "provider.add_oauth_account":
            self._approve({
                "action": "provider.add_oauth_account",
                "provider": command.get("provider"),
                "account_id": command.get("account_id"),
            }, "local")
            return self.providers.add_oauth_account(
                str(command["provider"]), str(command["account_id"]), str(command.get("label", "")),
                str(command.get("model", "")), command["token"],
            )
        if command_type == "provider.remove":
            account_id = str(command["account_id"])
            self._approve({"action": "provider.remove", "account_id": account_id}, "local")
            self.providers.remove_account(account_id)
            return {"removed": account_id}
        if command_type == "provider.list":
            return {"accounts": self.providers.list_accounts()}
        if command_type == "task.list":
            return {"templates": self.tasks.list_templates(), "tasks": self.tasks.list_records()}
        if command_type == "task.start":
            template_id = str(command.get("template_id", ""))
            template = self.tasks.templates.get(template_id)
            if template is None:
                raise KeyError("Unknown task template")
            if template.requires_approval:
                self._approve({
                    "action": "task.start",
                    "template_id": template_id,
                    "provider_account_id": command.get("provider_account_id"),
                    "command": template.command,
                    "prompt": command.get("prompt", ""),
                }, "local")
            return self.tasks.start(
                template_id, command.get("provider_account_id"), str(command.get("prompt", "")),
            )
        if command_type == "task.stop":
            self._approve({"action": "task.stop", "task_id": command.get("task_id")}, "local")
            return self.tasks.stop(str(command["task_id"]))
        if command_type == "status.get":
            return self.status()
        if command_type == "logs.get":
            return {"entries": self.audit.recent(int(command.get("limit", 100)))}
        raise ValueError("Unknown local command")

    def status(self) -> dict:
        return {
            **self.pairing_status(),
            "tasks": self.tasks.list_records(),
            "providers": self.providers.list_accounts(),
        }

    def handle_message(self, message: dict) -> None:
        kind = message.get("kind")
        if kind == "pairing_hello":
            self._handle_pairing_hello(message)
        elif kind == "secure":
            self._handle_secure(message)
        else:
            raise ValueError("Unknown relay message kind")

    def poll_once(self) -> int:
        if self.relay is None:
            return 0
        messages = self.relay.poll(self.device_id)
        for message in messages:
            try:
                self.handle_message(message)
            except Exception as error:
                self.audit.record("message.rejected", "remote", {"error": redact(str(error))})
        return len(messages)

    def run_forever(self, poll_interval: float = 2.0) -> None:
        self._stop.clear()
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(poll_interval)

    def stop(self) -> None:
        self._stop.set()
