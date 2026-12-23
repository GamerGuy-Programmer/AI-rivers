from __future__ import annotations

import json
from typing import Protocol
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from .crypto import canonical_json


class RelayTransport(Protocol):
    def send(self, envelope: dict) -> None:
        ...

    def poll(self, device_id: str) -> list[dict]:
        ...


class HttpsRelayClient:
    def __init__(self, base_url: str, token: str, device_id: str, timeout: float = 15.0):
        parsed = urlparse(base_url)
        if parsed.scheme != "https" or parsed.username is not None or parsed.password is not None:
            raise ValueError("Relay URL must use HTTPS without embedded credentials")
        if not parsed.hostname or parsed.query or parsed.fragment:
            raise ValueError("Invalid relay URL")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.device_id = device_id
        self.timeout = timeout

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        body = canonical_json(payload) if payload is not None else None
        request = Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-Device-ID": self.device_id,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def send(self, envelope: dict) -> None:
        recipient = envelope.get("recipient")
        if not isinstance(recipient, str) or not recipient:
            raise ValueError("Message recipient is required")
        self._request("POST", "/v1/messages", {"recipient": recipient, "message": envelope})

    def poll(self, device_id: str) -> list[dict]:
        if device_id != self.device_id:
            raise ValueError("Polling device does not match relay identity")
        response = self._request("GET", f"/v1/messages?device_id={quote(device_id, safe='')}")
        messages = response.get("messages", [])
        if not isinstance(messages, list):
            raise ValueError("Relay returned an invalid message list")
        return messages


class MemoryRelay:
    def __init__(self):
        self.queues: dict[str, list[dict]] = {}

    def send(self, envelope: dict) -> None:
        self.queues.setdefault(envelope["recipient"], []).append(envelope)

    def poll(self, device_id: str) -> list[dict]:
        return self.queues.pop(device_id, [])
