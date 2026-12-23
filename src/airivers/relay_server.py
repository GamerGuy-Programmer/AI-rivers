from __future__ import annotations

import argparse
import getpass
import hmac
import ipaddress
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def validate_bind_host(host: str) -> str:
    if host == "localhost":
        return "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError as error:
        raise ValueError("Relay bind host must be an IP address or localhost") from error
    allowed_overlay = ipaddress.ip_network("100.64.0.0/10")
    if address.is_unspecified or not (address.is_loopback or address.is_private or address in allowed_overlay):
        raise ValueError("Relay must bind only to loopback, private, or overlay addresses")
    return host


class RelayServer:
    def __init__(self, host: str, port: int, token: str, cert_file: str, key_file: str):
        self.host = validate_bind_host(host)
        self.token = token
        self.queues: dict[str, list[dict]] = {}
        self.lock = threading.Lock()
        handler = self._make_handler()
        self.server = ThreadingHTTPServer((self.host, port), handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_file, key_file)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)

    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def _authorized(self) -> bool:
                return hmac.compare_digest(self.headers.get("Authorization", ""), f"Bearer {server.token}")

            def _json(self, status: int, value: dict) -> None:
                body = json.dumps(value).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if urlparse(self.path).path != "/v1/messages" or not self._authorized():
                    self._json(401, {"error": "unauthorized"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > 1_000_000:
                        raise ValueError("Message too large")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    recipient = body["recipient"]
                    message = body["message"]
                    if not isinstance(recipient, str) or not isinstance(message, dict):
                        raise ValueError("Invalid message")
                    if message.get("recipient") != recipient or self.headers.get("X-Device-ID") != message.get("sender"):
                        raise ValueError("Invalid sender or recipient")
                    with server.lock:
                        server.queues.setdefault(recipient, []).append(message)
                    self._json(202, {"accepted": True})
                except Exception:
                    self._json(400, {"error": "invalid message"})

            def do_GET(self):
                parsed = urlparse(self.path)
                device_id = parse_qs(parsed.query).get("device_id", [""])[0]
                if parsed.path != "/v1/messages" or not self._authorized() or self.headers.get("X-Device-ID") != device_id:
                    self._json(401, {"error": "unauthorized"})
                    return
                with server.lock:
                    messages = server.queues.pop(device_id, [])
                self._json(200, {"messages": messages})

            def log_message(self, format, *args):
                return

        return Handler

    def serve_forever(self) -> None:
        self.server.serve_forever()

    def close(self) -> None:
        self.server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="airivers-relay")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    args = parser.parse_args()
    token = getpass.getpass("Relay bearer token: ")
    server = RelayServer(args.host, args.port, token, args.cert, args.key)
    print(f"Relay listening on https://{server.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
