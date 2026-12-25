from __future__ import annotations

import json
from typing import Iterator, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .providers import ProviderManager
from .subscriptions import SubscriptionRunner


BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "mistral": "https://api.mistral.ai/v1",
}
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MAX_TOKENS = 8192
# OpenAI's model list also returns models that cannot chat.
NON_CHAT_MARKERS = (
    "embedding", "whisper", "tts", "dall-e", "moderation", "audio",
    "realtime", "image", "transcribe", "davinci", "babbage", "sora",
)


class ProviderError(RuntimeError):
    pass


class ProviderTransport(Protocol):
    def request(self, method: str, url: str, headers: dict, body: dict | None) -> dict:
        ...

    def stream(self, url: str, headers: dict, body: dict) -> Iterator[str]:
        ...


class HttpsProviderTransport:
    def __init__(self, timeout: float = 120.0):
        self.timeout = timeout

    def _open(self, method: str, url: str, headers: dict, body: dict | None):
        if not url.startswith("https://"):
            raise ValueError("Provider requests must use HTTPS")
        request = Request(
            url,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            method=method,
            headers={**headers, "Content-Type": "application/json"},
        )
        try:
            return urlopen(request, timeout=self.timeout)
        except HTTPError as error:
            raise ProviderError(f"Provider returned {error.code}: {error_message(error.read())}") from error
        except URLError as error:
            raise ProviderError(f"Could not reach the provider: {error.reason}") from error

    def request(self, method: str, url: str, headers: dict, body: dict | None) -> dict:
        with self._open(method, url, headers, body) as response:
            return json.loads(response.read().decode("utf-8"))

    def stream(self, url: str, headers: dict, body: dict) -> Iterator[str]:
        with self._open("POST", url, headers, body) as response:
            for line in response:
                yield line.decode("utf-8").rstrip("\r\n")


def error_message(raw: bytes) -> str:
    """Pull the human-readable part out of a provider's error body."""
    text = raw.decode("utf-8", errors="replace")
    try:
        value = json.loads(text)
        detail = value.get("error", value)
        if isinstance(detail, dict):
            detail = detail.get("message", detail)
        return str(detail)[:500]
    except (ValueError, AttributeError):
        return text[:500]


def auth_headers(provider: str, auth_type: str, secret) -> dict:
    if provider not in BASE_URLS:
        raise ValueError("Unsupported provider")
    if auth_type == "oauth":
        headers = {"Authorization": f"Bearer {secret['access_token']}"}
    elif provider == "anthropic":
        headers = {"x-api-key": secret}
    else:
        headers = {"Authorization": f"Bearer {secret}"}
    if provider == "anthropic":
        headers["anthropic-version"] = ANTHROPIC_VERSION
    return headers


class ProviderClient:
    def __init__(
        self,
        providers: ProviderManager,
        transport: ProviderTransport | None = None,
        subscriptions: SubscriptionRunner | None = None,
    ):
        self.providers = providers
        self.subscriptions = subscriptions
        self.transport = transport or HttpsProviderTransport()

    def _runner(self) -> SubscriptionRunner:
        if self.subscriptions is None:
            raise ValueError("Plan sign-in is not available here")
        return self.subscriptions

    def _prepare(self, account_id: str, messages: list[dict], model: str | None) -> tuple[str, str, dict, dict]:
        account = self.providers.get_account(account_id)
        secret = self.providers.get_secret(account_id)
        provider = account["provider"]
        headers = auth_headers(provider, account["auth_type"], secret)
        model = model or account["model"]
        if not model or model == "default":
            raise ValueError("No model is set for this account. Pick one in the hub, or re-add it with --model.")
        body: dict = {"model": model, "messages": messages}
        if provider == "anthropic":
            url = f"{BASE_URLS[provider]}/messages"
            body["max_tokens"] = ANTHROPIC_MAX_TOKENS
        else:
            url = f"{BASE_URLS[provider]}/chat/completions"
        return provider, url, headers, body

    def chat(self, account_id: str, prompt: str) -> str:
        messages = [{"role": "user", "content": prompt}]
        if self.providers.get_account(account_id)["auth_type"] == "subscription":
            return "".join(self.stream_chat(account_id, messages))
        provider, url, headers, body = self._prepare(account_id, messages, None)
        response = self.transport.request("POST", url, headers, body)
        if provider == "anthropic":
            content = response.get("content", [])
            return "\n".join(item.get("text", "") for item in content if item.get("type") == "text")
        return response["choices"][0]["message"]["content"]

    def stream_chat(self, account_id: str, messages: list[dict], model: str | None = None) -> Iterator[str]:
        """Yield the reply in pieces as the provider produces it (server-sent events)."""
        account = self.providers.get_account(account_id)
        if account["auth_type"] == "subscription":
            yield from self._runner().stream_chat(account["provider"], messages, model or account["model"])
            return
        provider, url, headers, body = self._prepare(account_id, messages, model)
        body["stream"] = True
        for line in self.transport.stream(url, headers, body):
            if not line.startswith("data:"):
                continue
            data = line[len("data:"):].strip()
            if data == "[DONE]":
                return
            event = json.loads(data)
            if event.get("error"):
                raise ProviderError(error_message(json.dumps(event).encode("utf-8")))
            if provider == "anthropic":
                if event.get("type") == "message_stop":
                    return
                delta = event.get("delta") or {}
                text = delta.get("text") if delta.get("type") == "text_delta" else None
            else:
                choices = event.get("choices") or [{}]
                text = (choices[0].get("delta") or {}).get("content")
            # Some reasoning models send structured content; only plain text is shown.
            if isinstance(text, str) and text:
                yield text

    def list_models(self, account_id: str) -> list[str]:
        account = self.providers.get_account(account_id)
        if account["auth_type"] == "subscription":
            return self._runner().list_models(account["provider"])
        return self.list_models_for(account["provider"], account["auth_type"], self.providers.get_secret(account_id))

    def list_models_for(self, provider: str, auth_type: str, secret) -> list[str]:
        headers = auth_headers(provider, auth_type, secret)
        url = f"{BASE_URLS[provider]}/models"
        items: list[dict] = []
        after = ""
        while True:
            page_url = url
            if provider == "anthropic":
                page_url += "?limit=1000" + (f"&after_id={quote(after)}" if after else "")
            response = self.transport.request("GET", page_url, headers, None)
            items.extend(response.get("data", []))
            if provider != "anthropic" or not response.get("has_more"):
                break
            after = response["last_id"]
        if provider == "openai":
            items = [item for item in items if not any(mark in item["id"] for mark in NON_CHAT_MARKERS)]
        elif provider == "mistral":
            items = [item for item in items if (item.get("capabilities") or {}).get("completion_chat", True)]
        models = list(dict.fromkeys(item["id"] for item in items))
        # Anthropic already lists newest first; sort the others by name.
        return models if provider == "anthropic" else sorted(models)
