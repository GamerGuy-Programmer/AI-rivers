from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


def b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def new_device_id(prefix: str) -> str:
    return f"{prefix}-{b64encode(os.urandom(18))}"


@dataclass(frozen=True)
class IdentityKeys:
    device_id: str
    private_key: bytes
    public_key: bytes


def generate_identity(prefix: str) -> IdentityKeys:
    private_key = ec.generate_private_key(ec.SECP256R1())
    private_bytes = private_key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_bytes = private_key.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return IdentityKeys(new_device_id(prefix), private_bytes, public_bytes)


def load_private_key(value: bytes):
    return serialization.load_der_private_key(value, password=None)


def load_public_key(value: bytes):
    return serialization.load_der_public_key(value)


def derive_pairing_key(code: str, agent_id: str, phone_id: str) -> bytes:
    salt = hashlib.sha256(f"{agent_id}|{phone_id}".encode("utf-8")).digest()
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"airivers-pairing-v1"
    ).derive(code.encode("utf-8"))


def pairing_mac(key: bytes, message: bytes) -> str:
    return b64encode(hmac.new(key, message, hashlib.sha256).digest())


def make_pairing_hello(phone: IdentityKeys, agent_id: str, code: str) -> dict:
    payload = {
        "phone_id": phone.device_id,
        "agent_id": agent_id,
        "phone_public_key": b64encode(phone.public_key),
        "nonce": b64encode(os.urandom(16)),
        "timestamp": int(time.time()),
    }
    key = derive_pairing_key(code, agent_id, phone.device_id)
    mac = pairing_mac(key, canonical_json(payload))
    return {
        "v": 1,
        "kind": "pairing_hello",
        "sender": phone.device_id,
        "recipient": agent_id,
        "payload": payload,
        "mac": mac,
    }


def verify_pairing_hello(message: dict, agent_id: str, code: str) -> dict:
    if message.get("kind") != "pairing_hello" or message.get("recipient") != agent_id:
        raise ValueError("Invalid pairing hello")
    payload = message.get("payload")
    if not isinstance(payload, dict) or payload.get("agent_id") != agent_id:
        raise ValueError("Invalid pairing hello payload")
    if abs(int(time.time()) - int(payload.get("timestamp", 0))) > 300:
        raise ValueError("Pairing hello expired")
    phone_id = str(payload.get("phone_id", ""))
    if not phone_id or message.get("sender") != phone_id:
        raise ValueError("Invalid pairing sender")
    key = derive_pairing_key(code, agent_id, phone_id)
    expected = pairing_mac(key, canonical_json(payload))
    if not hmac.compare_digest(expected, str(message.get("mac", ""))):
        raise ValueError("Pairing authentication failed")
    load_public_key(b64decode(str(payload.get("phone_public_key", ""))))
    return payload


def make_pairing_ack(agent_public_key: bytes, phone_id: str, agent_id: str, code: str, nonce: str) -> dict:
    payload = {
        "agent_id": agent_id,
        "phone_id": phone_id,
        "agent_public_key": b64encode(agent_public_key),
        "nonce": nonce,
        "timestamp": int(time.time()),
    }
    key = derive_pairing_key(code, agent_id, phone_id)
    return {
        "v": 1,
        "kind": "pairing_ack",
        "sender": agent_id,
        "recipient": phone_id,
        "payload": payload,
        "mac": pairing_mac(key, canonical_json(payload)),
    }


def verify_pairing_ack(message: dict, phone: IdentityKeys, agent_id: str, code: str) -> dict:
    if message.get("kind") != "pairing_ack" or message.get("sender") != agent_id:
        raise ValueError("Invalid pairing acknowledgement")
    if message.get("recipient") != phone.device_id:
        raise ValueError("Invalid pairing recipient")
    payload = message.get("payload")
    if not isinstance(payload, dict) or payload.get("phone_id") != phone.device_id:
        raise ValueError("Invalid pairing acknowledgement payload")
    if payload.get("agent_id") != agent_id or payload.get("nonce") is None:
        raise ValueError("Invalid pairing acknowledgement")
    if abs(int(time.time()) - int(payload.get("timestamp", 0))) > 300:
        raise ValueError("Pairing acknowledgement expired")
    key = derive_pairing_key(code, agent_id, phone.device_id)
    expected = pairing_mac(key, canonical_json(payload))
    if not hmac.compare_digest(expected, str(message.get("mac", ""))):
        raise ValueError("Pairing acknowledgement authentication failed")
    load_public_key(b64decode(str(payload.get("agent_public_key", ""))))
    return payload


def derive_channel_keys(
    agent_private_key: bytes,
    phone_public_key: bytes,
    agent_id: str,
    phone_id: str,
    nonce: str,
) -> tuple[bytes, bytes]:
    shared = load_private_key(agent_private_key).exchange(ec.ECDH(), load_public_key(phone_public_key))
    salt = hashlib.sha256(f"{agent_id}|{phone_id}|{nonce}".encode("utf-8")).digest()
    agent_to_phone = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"airivers-agent-to-phone-v1"
    ).derive(shared)
    phone_to_agent = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"airivers-phone-to-agent-v1"
    ).derive(shared)
    return agent_to_phone, phone_to_agent


def derive_phone_channel_keys(
    phone_private_key: bytes,
    agent_public_key: bytes,
    agent_id: str,
    phone_id: str,
    nonce: str,
) -> tuple[bytes, bytes]:
    shared = load_private_key(phone_private_key).exchange(ec.ECDH(), load_public_key(agent_public_key))
    salt = hashlib.sha256(f"{agent_id}|{phone_id}|{nonce}".encode("utf-8")).digest()
    agent_to_phone = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"airivers-agent-to-phone-v1"
    ).derive(shared)
    phone_to_agent = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt, info=b"airivers-phone-to-agent-v1"
    ).derive(shared)
    return agent_to_phone, phone_to_agent


class SecureChannel:
    def __init__(self, send_key: bytes, receive_key: bytes, device_id: str, peer_id: str):
        if len(send_key) != 32 or len(receive_key) != 32:
            raise ValueError("Channel keys must be 32 bytes")
        self.send_key = send_key
        self.receive_key = receive_key
        self.device_id = device_id
        self.peer_id = peer_id
        self.sequence = 1
        self.last_received = 0

    def seal(self, command: dict) -> dict:
        sequence = self.sequence
        self.sequence += 1
        nonce = os.urandom(12)
        plaintext = canonical_json({"sequence": sequence, "command": command})
        associated = canonical_json({
            "sender": self.device_id, "recipient": self.peer_id, "sequence": sequence,
        })
        ciphertext = AESGCM(self.send_key).encrypt(nonce, plaintext, associated)
        return {
            "v": 1,
            "kind": "secure",
            "sender": self.device_id,
            "recipient": self.peer_id,
            "sequence": sequence,
            "nonce": b64encode(nonce),
            "ciphertext": b64encode(ciphertext),
        }

    def open(self, message: dict) -> dict:
        if message.get("kind") != "secure" or message.get("sender") != self.peer_id:
            raise ValueError("Invalid secure message sender")
        if message.get("recipient") != self.device_id:
            raise ValueError("Invalid secure message recipient")
        sequence = int(message.get("sequence", 0))
        if sequence <= self.last_received:
            raise ValueError("Replayed secure message")
        associated = canonical_json({
            "sender": self.peer_id,
            "recipient": self.device_id,
            "sequence": sequence,
        })
        plaintext = AESGCM(self.receive_key).decrypt(
            b64decode(str(message.get("nonce", ""))),
            b64decode(str(message.get("ciphertext", ""))),
            associated,
        )
        payload = json.loads(plaintext.decode("utf-8"))
        if payload.get("sequence") != sequence or not isinstance(payload.get("command"), dict):
            raise ValueError("Invalid secure message payload")
        self.last_received = sequence
        return payload["command"]

    def export_state(self) -> dict:
        return {
            "send_key": b64encode(self.send_key),
            "receive_key": b64encode(self.receive_key),
            "device_id": self.device_id,
            "peer_id": self.peer_id,
            "sequence": self.sequence,
            "last_received": self.last_received,
        }

    @classmethod
    def import_state(cls, state: dict) -> "SecureChannel":
        channel = cls(
            b64decode(state["send_key"]), b64decode(state["receive_key"]),
            state["device_id"], state["peer_id"],
        )
        channel.sequence = int(state["sequence"])
        channel.last_received = int(state["last_received"])
        return channel
