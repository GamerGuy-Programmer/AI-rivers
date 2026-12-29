"""Local web app: chat with every configured provider from one place."""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .agent_cli import data_directory
from .audit import AuditLog
from .chats import ChatStore
from .provider_client import ProviderClient, ProviderTransport
from .providers import SUPPORTED_PROVIDERS, ProviderManager
from .secure_storage import DPAPISecureStorage, SecureStorage
from .subscriptions import PLAN_DEFAULT, SubscriptionRunner, find_program, tool_for


WEB_DIRECTORY = Path(__file__).parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/markdown.js": ("markdown.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_BODY = 1_000_000


class Hub:
    def __init__(self, storage: SecureStorage, data_dir: Path, transport: ProviderTransport | None = None):
        self.providers = ProviderManager(storage)
        self.subscriptions = SubscriptionRunner(data_dir / "workspace")
        self.client = ProviderClient(self.providers, transport, self.subscriptions)
        self.chats = ChatStore(data_dir / "chats")
        self.audit = AuditLog(data_dir / "audit.jsonl", self.providers.redact_text)

    def state(self) -> dict:
        return {"accounts": self.providers.list_accounts(), "chats": self.chats.list()}

    def add_account(self, provider: str, label: str, api_key: str) -> dict:
        api_key = api_key.strip()
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError("Unsupported provider")
        if not api_key:
            raise ValueError("Enter an API key")
        # Listing models proves the key works before anything is saved.
        try:
            models = self.client.list_models_for(provider, "api_key", api_key)
        except Exception as error:
            raise ValueError(str(error).replace(api_key, "[redacted]")) from error
        label = label.strip() or provider
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", label).strip("-_")[:50] or provider
        taken = {account["account_id"] for account in self.providers.list_accounts()}
        account_id, number = slug, 2
        while account_id in taken:
            account_id, number = f"{slug}-{number}", number + 1
        account = self.providers.add_api_key(provider, account_id, label, "", api_key)
        self.audit.record("provider.added", "hub", {"provider": provider, "account_id": account_id})
        return {"account": account, "models": models}

    def connect_plan(self, provider: str, start: bool) -> dict:
        """Add the plan account once its program is signed in, starting the sign-in if asked."""
        tool = tool_for(provider)
        if find_program(provider) is None:
            return {"status": "missing", "name": tool["name"], "install": tool["install"]}
        if not self.subscriptions.signed_in(provider):
            if start:
                self.subscriptions.start_sign_in(provider)
            return {"status": "waiting", "name": tool["name"]}
        for account in self.providers.list_accounts():
            if account["provider"] == provider and account["auth_type"] == "subscription":
                return {"status": "connected", "account": account}
        account = self.providers.add_subscription(provider, f"{tool['command']}-plan", tool["label"], PLAN_DEFAULT)
        self.audit.record("provider.added", "hub", {"provider": provider, "account_id": account["account_id"]})
        return {"status": "connected", "account": account}

    def remove_account(self, account_id: str) -> None:
        self.providers.get_account(account_id)
        self.providers.remove_account(account_id)
        self.audit.record("provider.removed", "hub", {"account_id": account_id})

    def send(self, request: dict):
        """Validate a chat request, then return an iterator of events for the browser."""
        account_id = str(request.get("account_id", ""))
        model = str(request.get("model", "")).strip()
        message = str(request.get("message", ""))
        regenerate = request.get("regenerate") is True
        chat_id = request.get("chat_id")
        account = self.providers.get_account(account_id)
        if not model:
            raise ValueError("Pick a model")
        history = self.chats.get(chat_id)["messages"] if chat_id else []
        if regenerate:
            if len(history) < 2:
                raise ValueError("There is no reply to regenerate")
            message, history = history[-2]["content"], history[:-2]
        if not message.strip():
            raise ValueError("Type a message")
        chat_id = chat_id or self.chats.new_id()
        messages = [{"role": item["role"], "content": item["content"]} for item in history]
        messages.append({"role": "user", "content": message})

        def events():
            reply = ""
            complete = False
            yield {"chat_id": chat_id}
            try:
                for piece in self.client.stream_chat(account_id, messages, model):
                    reply += piece
                    yield {"delta": piece}
                complete = True
                if not reply:
                    yield {"error": "The model returned no text."}
                    return
            except Exception as error:
                yield {"error": self.providers.redact_text(str(error))}
                return
            finally:
                # Runs on success, on a provider error and when the user presses Stop.
                # A regenerated reply only replaces the old one if it finished.
                if reply and (complete or not regenerate):
                    self.chats.append(chat_id, message, reply, account_id, model, replace_last=regenerate)
                    # Give CLI and phone tasks a usable default for accounts added here.
                    if account["model"] == "default":
                        self.providers.set_model(account_id, model)
            yield {"done": True}

        return events()


class HubServer:
    def __init__(self, hub: Hub, port: int = 8765, token: str | None = None):
        self.hub = hub
        self.token = token or secrets.token_urlsafe(32)
        handler = self._make_handler()
        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError:
            self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_port

    @property
    def url(self) -> str:
        # The token sits after "#", which browsers never send over the network.
        return f"http://127.0.0.1:{self.port}/#token={self.token}"

    def _make_handler(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            def _headers(self, status: int, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")

            def _bytes(self, status: int, content_type: str, body: bytes) -> None:
                self._headers(status, content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, value: dict) -> None:
                self._bytes(status, "application/json", json.dumps(value).encode("utf-8"))

            def _local_host(self) -> bool:
                # Blocks DNS rebinding: a website cannot reach this server under its own name.
                return self.headers.get("Host") in {f"127.0.0.1:{app.port}", f"localhost:{app.port}"}

            def _route(self, method: str) -> None:
                path = urlparse(self.path).path
                if not self._local_host():
                    self._json(403, {"error": "forbidden"})
                    return
                if method == "GET" and path in STATIC_FILES:
                    name, content_type = STATIC_FILES[path]
                    self._bytes(200, content_type, (WEB_DIRECTORY / name).read_bytes())
                    return
                supplied = self.headers.get("X-AIRivers-Token", "")
                if not hmac.compare_digest(supplied.encode("utf-8"), app.token.encode("utf-8")):
                    self._json(401, {"error": "Open the hub from the AI Rivers window again."})
                    return
                try:
                    self._api(method, path.strip("/").split("/"))
                except KeyError as error:
                    self._json(404, {"error": str(error.args[0])})
                except ValueError as error:
                    self._json(400, {"error": str(error)})
                except Exception as error:
                    self._json(502, {"error": app.hub.providers.redact_text(str(error))})

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_BODY:
                    raise ValueError("Message too large")
                value = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(value, dict):
                    raise ValueError("Invalid request")
                return value

            def _api(self, method: str, parts: list[str]) -> None:
                hub = app.hub
                match method, parts:
                    case "GET", ["api", "state"]:
                        self._json(200, hub.state())
                    case "GET", ["api", "chats"]:
                        query = parse_qs(urlparse(self.path).query).get("q", [""])[0]
                        self._json(200, {"chats": hub.chats.list(query)})
                    case "PATCH", ["api", "chats", chat_id]:
                        hub.chats.rename(chat_id, str(self._body().get("title", "")))
                        self._json(200, {})
                    case "POST", ["api", "accounts"]:
                        body = self._body()
                        self._json(200, hub.add_account(
                            str(body.get("provider", "")), str(body.get("label", "")), str(body.get("api_key", "")),
                        ))
                    case "POST" | "GET", ["api", "plans", provider]:
                        self._json(200, hub.connect_plan(provider, start=method == "POST"))
                    case "GET", ["api", "accounts", account_id, "models"]:
                        self._json(200, {"models": hub.client.list_models(account_id)})
                    case "DELETE", ["api", "accounts", account_id]:
                        hub.remove_account(account_id)
                        self._json(200, {})
                    case "GET", ["api", "chats", chat_id]:
                        self._json(200, hub.chats.get(chat_id))
                    case "DELETE", ["api", "chats", chat_id]:
                        hub.chats.delete(chat_id)
                        self._json(200, {})
                    case "POST", ["api", "chat"]:
                        self._stream(hub.send(self._body()))
                    case _:
                        self._json(404, {"error": "not found"})

            def _stream(self, events) -> None:
                # One JSON object per line; the connection closing marks the end.
                self._headers(200, "application/x-ndjson")
                self.end_headers()
                try:
                    for event in events:
                        self.wfile.write(json.dumps(event).encode("utf-8") + b"\n")
                        self.wfile.flush()
                except OSError:
                    pass  # The browser stopped the reply.
                finally:
                    events.close()

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def do_PATCH(self):
                self._route("PATCH")

            def do_DELETE(self):
                self._route("DELETE")

            def log_message(self, format, *args):
                return

        return Handler

    def serve_forever(self) -> None:
        self.server.serve_forever()

    def close(self) -> None:
        self.server.server_close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="airivers", description="Start the AI Rivers hub")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Print the address instead of opening it")
    args = parser.parse_args(argv)
    if os.name != "nt":
        parser.exit(1, "The hub stores API keys with Windows DPAPI, so it only runs on Windows.\n")
    directory = data_directory()
    directory.mkdir(parents=True, exist_ok=True)
    app = HubServer(Hub(DPAPISecureStorage(directory / "secure-store.json"), directory), args.port)
    print(f"AI Rivers hub: {app.url}\nKeep this window open. Press Ctrl+C to quit.", flush=True)
    if not args.no_browser:
        webbrowser.open(app.url)
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()


if __name__ == "__main__":
    main()
