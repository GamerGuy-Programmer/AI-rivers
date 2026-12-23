from __future__ import annotations

import base64
import hashlib
import json
import os
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


class OAuthFlow:
    def __init__(self, authorization_endpoint: str, token_endpoint: str, client_id: str, scope: str):
        if not authorization_endpoint.startswith("https://") or not token_endpoint.startswith("https://"):
            raise ValueError("OAuth endpoints must use HTTPS")
        self.authorization_endpoint = authorization_endpoint
        self.token_endpoint = token_endpoint
        self.client_id = client_id
        self.scope = scope

    def authenticate(self, timeout_seconds: float = 300) -> dict:
        verifier, challenge = pkce_pair()
        state = base64.urlsafe_b64encode(os.urandom(24)).decode("ascii").rstrip("=")
        result = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                query = parse_qs(urlparse(self.path).query)
                if query.get("state", [""])[0] != state:
                    self.send_response(400)
                    self.end_headers()
                    return
                result["code"] = query.get("code", [""])[0]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"Authorization complete. You can close this window.")

            def log_message(self, format, *args):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        server.timeout = timeout_seconds
        try:
            redirect_uri = f"http://127.0.0.1:{server.server_port}/callback"
            query = urlencode({
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": redirect_uri,
                "scope": self.scope,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            })
            webbrowser.open(f"{self.authorization_endpoint}?{query}")
            server.handle_request()
        finally:
            server.server_close()
        if not result.get("code"):
            raise RuntimeError("OAuth authorization was not completed")
        body = {
            "grant_type": "authorization_code",
            "code": result["code"],
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        }
        request = Request(
            self.token_endpoint,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
