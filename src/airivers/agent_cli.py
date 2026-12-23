from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
from pathlib import Path

from .agent import Agent
from .oauth import OAuthFlow
from .secure_storage import DPAPISecureStorage


def data_directory() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "AIRivers"
    return Path.home() / ".local" / "share" / "airivers"


def build_agent(approval_callback=None) -> Agent:
    directory = data_directory()
    directory.mkdir(parents=True, exist_ok=True)
    storage = DPAPISecureStorage(directory / "secure-store.json")
    return Agent(
        storage,
        directory,
        directory / "tasks.json",
        approval_callback=approval_callback,
    )


def console_approval(details: dict) -> bool:
    print(json.dumps(details, indent=2, ensure_ascii=False))
    answer = input("Approve this action? [y/N] ").strip().lower()
    return answer in {"y", "yes"}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="airivers-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("run", help="Run the outbound relay polling loop")
    subparsers.add_parser("pair", help="Create a phone pairing code")
    subparsers.add_parser("status", help="Show agent status")
    subparsers.add_parser("logs", help="Show recent audit logs")
    subparsers.add_parser("tasks", help="List task templates and records")
    subparsers.add_parser("providers", help="List provider accounts")
    configure = subparsers.add_parser("configure-relay", help="Configure the outbound HTTPS relay")
    configure.add_argument("url")
    relay_provider = subparsers.add_parser("provider", help="Manage provider accounts")
    provider_subparsers = relay_provider.add_subparsers(dest="provider_command", required=True)
    api_key = provider_subparsers.add_parser("add-api-key")
    api_key.add_argument("provider", choices=["openai", "anthropic", "mistral"])
    api_key.add_argument("account_id")
    api_key.add_argument("--label", default="")
    api_key.add_argument("--model", default="")
    oauth = provider_subparsers.add_parser("add-oauth")
    oauth.add_argument("provider", choices=["openai", "anthropic", "mistral"])
    oauth.add_argument("account_id")
    oauth.add_argument("--label", default="")
    oauth.add_argument("--model", default="")
    oauth.add_argument("--authorization-endpoint", required=True)
    oauth.add_argument("--token-endpoint", required=True)
    oauth.add_argument("--client-id", required=True)
    oauth.add_argument("--scope", default="openid")
    args = parser.parse_args(argv)
    if args.command == "run":
        agent = build_agent(console_approval)
        if agent.relay is None:
            raw_url = agent.storage.get_text("relay.url")
            raw_token = agent.storage.get_text("relay.token")
            if raw_url and raw_token:
                from .relay import HttpsRelayClient
                agent.relay = HttpsRelayClient(raw_url, raw_token, agent.device_id)
        try:
            agent.run_forever()
        except KeyboardInterrupt:
            agent.stop()
        return
    agent = build_agent(console_approval)
    if args.command == "pair":
        result = agent.handle_local({"type": "pairing.begin"})
        print(result["code"])
        print(f"Agent ID: {result['agent_id']}", file=sys.stderr)
        return
    if args.command == "status":
        print(json.dumps(agent.status(), indent=2, ensure_ascii=False))
        return
    if args.command == "logs":
        print(json.dumps(agent.audit.recent(), indent=2, ensure_ascii=False))
        return
    if args.command == "tasks":
        print(json.dumps({"templates": agent.tasks.list_templates(), "tasks": agent.tasks.list_records()}, indent=2, ensure_ascii=False))
        return
    if args.command == "providers":
        print(json.dumps(agent.providers.list_accounts(), indent=2, ensure_ascii=False))
        return
    if args.command == "configure-relay":
        token = getpass.getpass("Relay bearer token: ")
        agent.handle_local({"type": "relay.configure", "url": args.url, "token": token})
        print("Relay configured")
        return
    if args.command == "provider":
        if args.provider_command == "add-api-key":
            api_key_value = getpass.getpass("Provider API key: ")
            result = agent.handle_local({
                "type": "provider.add_api_key",
                "provider": args.provider,
                "account_id": args.account_id,
                "label": args.label,
                "model": args.model,
                "api_key": api_key_value,
            })
            print(json.dumps(result, indent=2))
            return
        if args.provider_command == "add-oauth":
            flow = OAuthFlow(
                args.authorization_endpoint,
                args.token_endpoint,
                args.client_id,
                args.scope,
            )
            token = flow.authenticate()
            result = agent.handle_local({
                "type": "provider.add_oauth_account",
                "provider": args.provider,
                "account_id": args.account_id,
                "label": args.label,
                "model": args.model,
                "token": token,
            })
            print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
