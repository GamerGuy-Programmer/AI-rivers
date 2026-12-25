from __future__ import annotations

import json
import re
import threading

from .secure_storage import SecureStorage


SUPPORTED_PROVIDERS = {"openai", "anthropic", "mistral"}
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class ProviderManager:
    def __init__(self, storage: SecureStorage):
        self.storage = storage
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        raw = self.storage.get_text("provider.accounts")
        if not raw:
            return []
        accounts = json.loads(raw)
        if not isinstance(accounts, list):
            raise ValueError("Invalid provider account store")
        return accounts

    def _save(self, accounts: list[dict]) -> None:
        self.storage.set_text("provider.accounts", json.dumps(accounts))

    def add_api_key(self, provider: str, account_id: str, label: str, model: str, api_key: str) -> dict:
        return self._add_account(provider, account_id, label, model, "api_key", api_key)

    def add_oauth_account(self, provider: str, account_id: str, label: str, model: str, token: dict) -> dict:
        if not isinstance(token, dict) or not token.get("access_token"):
            raise ValueError("OAuth access token is required")
        return self._add_account(provider, account_id, label, model, "oauth", token)

    def add_subscription(self, provider: str, account_id: str, label: str, model: str) -> dict:
        """An account whose login lives in the provider's own program, so no secret is stored."""
        return self._add_account(provider, account_id, label, model, "subscription", None)

    def _add_account(
        self,
        provider: str,
        account_id: str,
        label: str,
        model: str,
        auth_type: str,
        secret: str | dict | None,
    ) -> dict:
        if provider not in SUPPORTED_PROVIDERS:
            raise ValueError("Unsupported provider")
        if not ACCOUNT_ID.fullmatch(account_id):
            raise ValueError("Invalid account ID")
        if auth_type != "subscription" and not api_key_safe(secret):
            raise ValueError("A provider secret is required")
        account = {
            "account_id": account_id,
            "provider": provider,
            "label": label or account_id,
            "model": model or "default",
            "auth_type": auth_type,
        }
        with self._lock:
            accounts = [item for item in self._load() if item["account_id"] != account_id]
            accounts.append(account)
            if secret is None:
                self.storage.delete(f"provider.secret.{account_id}")
            else:
                self.storage.set_text(f"provider.secret.{account_id}", json.dumps(secret))
            self._save(accounts)
        return dict(account)

    # Accounts are read from storage every time, so that a running agent sees
    # accounts added by the hub or CLI in another process.
    def list_accounts(self) -> list[dict]:
        with self._lock:
            return self._load()

    def get_account(self, account_id: str) -> dict:
        for account in self.list_accounts():
            if account["account_id"] == account_id:
                return account
        raise KeyError("Unknown provider account")

    def set_model(self, account_id: str, model: str) -> None:
        with self._lock:
            accounts = self._load()
            for account in accounts:
                if account["account_id"] == account_id:
                    account["model"] = model
            self._save(accounts)

    def get_secret(self, account_id: str):
        raw = self.storage.get_text(f"provider.secret.{account_id}")
        if raw is None:
            raise KeyError("Provider secret not found")
        return json.loads(raw)

    def remove_account(self, account_id: str) -> None:
        with self._lock:
            accounts = [item for item in self._load() if item["account_id"] != account_id]
            self.storage.delete(f"provider.secret.{account_id}")
            self._save(accounts)

    def redact_text(self, value: str) -> str:
        for account in self.list_accounts():
            try:
                secret = self.get_secret(account["account_id"])
            except KeyError:
                continue
            secrets = [secret] if isinstance(secret, str) else secret.values()
            for item in secrets:
                if isinstance(item, str) and item:
                    value = value.replace(item, "[redacted]")
        return value


def api_key_safe(secret: str | dict) -> bool:
    if isinstance(secret, str):
        return bool(secret.strip())
    return isinstance(secret, dict) and bool(secret.get("access_token"))
