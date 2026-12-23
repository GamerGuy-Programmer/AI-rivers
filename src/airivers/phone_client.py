from __future__ import annotations

import json
import uuid

from .crypto import (
    SecureChannel,
    b64decode,
    derive_phone_channel_keys,
    make_pairing_hello,
    verify_pairing_ack,
)
from .identity import load_or_create_identity
from .relay import RelayTransport
from .secure_storage import SecureStorage


class PhoneClient:
    def __init__(self, storage: SecureStorage, relay: RelayTransport):
        self.storage = storage
        self.relay = relay
        self.identity = load_or_create_identity(storage, "phone")
        self.agent_id = storage.get_text("phone.agent_id")
        self.pairing_code = storage.get_text("phone.pairing_code")
        self.hello_nonce = storage.get_text("phone.hello_nonce")
        self.channel: SecureChannel | None = None
        raw = storage.get_text("phone.channel")
        if raw:
            self.channel = SecureChannel.import_state(json.loads(raw))

    @property
    def device_id(self) -> str:
        return self.identity.device_id

    def _save_channel(self) -> None:
        if self.channel is not None:
            self.storage.set_text("phone.channel", json.dumps(self.channel.export_state()))

    def pair(self, code: str, agent_id: str) -> None:
        self.agent_id = agent_id
        self.pairing_code = code
        self.storage.set_text("phone.agent_id", agent_id)
        self.storage.set_text("phone.pairing_code", code)
        hello = make_pairing_hello(self.identity, agent_id, code)
        self.hello_nonce = hello["payload"]["nonce"]
        self.storage.set_text("phone.hello_nonce", self.hello_nonce)
        self.relay.send(hello)

    def poll(self) -> list[dict]:
        responses = []
        for message in self.relay.poll(self.device_id):
            if message.get("kind") == "pairing_ack":
                payload = verify_pairing_ack(message, self.identity, self.agent_id, self.pairing_code)
                if payload["nonce"] != self.hello_nonce:
                    raise ValueError("Pairing nonce mismatch")
                agent_to_phone, phone_to_agent = derive_phone_channel_keys(
                    self.identity.private_key,
                    b64decode(payload["agent_public_key"]),
                    self.agent_id,
                    self.device_id,
                    payload["nonce"],
                )
                self.channel = SecureChannel(phone_to_agent, agent_to_phone, self.device_id, self.agent_id)
                self._save_channel()
                complete = self.channel.seal({"type": "pairing.complete", "request_id": str(uuid.uuid4())})
                self.relay.send(complete)
                self._save_channel()
                self.storage.delete("phone.pairing_code")
            elif message.get("kind") == "secure" and self.channel is not None:
                command = self.channel.open(message)
                self._save_channel()
                if command.get("type") == "response":
                    responses.append(command)
        return responses

    def send_command(self, command: dict) -> str:
        if self.channel is None:
            raise ValueError("Phone is not paired")
        request_id = str(uuid.uuid4())
        envelope = self.channel.seal({**command, "request_id": request_id})
        self.relay.send(envelope)
        self._save_channel()
        return request_id
