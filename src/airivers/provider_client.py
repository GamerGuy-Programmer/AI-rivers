from __future__ import annotations

import json
from typing import Protocol
from urllib.request import Request, urlopen

from .providers import ProviderManager


class ProviderTransport(Protocol):
    def request(self, method: str, url: str, headers: dict, body: dict) -> dict:
        ...


class HttpsProviderTransport:
    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout

    def request(self, method: str, url: str, headers: dict, body: dict) -> dict:
        if not url.startswith("https://"):
            raise ValueError("Provider requests must use HTTPS")
        request = Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            method=method,
            headers={**headers, "Content-Type": "application/json"},
        )
        with urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))


class ProviderClient:
    def __init__(self, providers: ProviderManager, transport: ProviderTransport | None = None):
        self.providers = providers
        self.transport = transport or HttpsProviderTransport()

    def chat(self, account_id: str, prompt: str) -> str:
        account = self.providers.get_account(account_id)
        secret = self.providers.get_secret(account_id)
        provider = account["provider"]
        if provider in {"openai", "mistral"}:
            url = (
                "https://api.openai.com/v1/chat/completions"
                if provider == "openai"
                else "https://api.mistral.ai/v1/chat/completions"
            )
            if account["auth_type"] == "oauth":
                headers = {"Authorization": f"Bearer {secret['access_token']}"}
            else:
                headers = {"Authorization": f"Bearer {secret}"}
            body = {
                "model": account["model"],
                "messages": [{"role": "user", "content": prompt}],
            }
        elif provider == "anthropic":
            url = "https://api.anthropic.com/v1/messages"
            if account["auth_type"] == "oauth":
                headers = {"Authorization": f"Bearer {secret['access_token']}"}
            else:
                headers = {"x-api-key": secret}
            body = {
                "model": account["model"],
                "max_tokens": 1024,
                "messages": [{"role": "user", "content": prompt}],
            }
        else:
            raise ValueError("Unsupported provider")
        response = self.transport.request("POST", url, headers, body)
        if provider in {"openai", "mistral"}:
            return response["choices"][0]["message"]["content"]
        content = response.get("content", [])
        return "\n".join(item.get("text", "") for item in content if item.get("type") == "text")
