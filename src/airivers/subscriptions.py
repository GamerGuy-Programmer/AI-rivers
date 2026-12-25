"""Chat through the official Claude Code and Codex programs.

The user signs in inside those programs, and the programs keep the login. This
module only starts them: it never sees, stores or forwards account credentials.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Iterator


PLAN_DEFAULT = "plan-default"
MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,99}$")
SYSTEM_PROMPT = "You are a helpful assistant in a chat app. Answer the user directly."
CLAUDE_MODELS = ["sonnet", "opus", "haiku", "fable"]
# With these set, the programs would bill an API key or use another server
# instead of the signed-in plan.
OVERRIDES = {
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY",
}
TOOLS = {
    "anthropic": {
        "command": "claude",
        "name": "Claude Code",
        "label": "Claude plan",
        "login": ["auth", "login"],
        "install": "irm https://claude.ai/install.ps1 | iex",
    },
    "openai": {
        "command": "codex",
        "name": "Codex",
        "label": "ChatGPT plan",
        "login": ["login"],
        "install": "irm https://chatgpt.com/codex/install.ps1 | iex",
    },
}


class SubscriptionError(RuntimeError):
    pass


def tool_for(provider: str) -> dict:
    if provider not in TOOLS:
        raise ValueError("This provider only works with an API key")
    return TOOLS[provider]


def find_program(provider: str) -> str | None:
    command = tool_for(provider)["command"]
    found = shutil.which(command)
    if found:
        return found
    # A program installed while the hub is open is not on the hub's PATH yet.
    places = [Path.home() / ".local" / "bin"]
    if os.environ.get("LOCALAPPDATA"):
        places.append(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "OpenAI" / "Codex" / "bin")
    if os.environ.get("APPDATA"):
        places.append(Path(os.environ["APPDATA"]) / "npm")
    return shutil.which(command, path=os.pathsep.join(map(str, places)))


def environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.upper() not in OVERRIDES}


def transcript(messages: list[dict]) -> str:
    """Both programs take one prompt, so earlier turns are written out in it."""
    if len(messages) == 1:
        return messages[0]["content"]
    earlier = [
        f"{'User' if item['role'] == 'user' else 'Assistant'}:\n{item['content']}" for item in messages[:-1]
    ]
    return (
        "Here is the conversation so far.\n\n" + "\n\n".join(earlier)
        + "\n\nReply only to this new message from the user:\n\n" + messages[-1]["content"]
    )


def claude_arguments(model: str) -> list[str]:
    # No tools, MCP servers, settings or saved session: text in, text out.
    arguments = [
        "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
        "--no-session-persistence", "--permission-mode", "dontAsk", "--system-prompt", SYSTEM_PROMPT,
    ]
    return arguments if model == PLAN_DEFAULT else [*arguments, "--model", model]


def codex_arguments(model: str) -> list[str]:
    # Command running is off. The read-only sandbox blocks file edits as well.
    arguments = [
        "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
        "--ignore-user-config", "--ignore-rules",
        "-c", "approval_policy=never", "-c", "web_search=disabled",
    ]
    for feature in ("shell_tool", "unified_exec", "apps", "plugins", "view_image"):
        arguments += ["--disable", feature]
    if model != PLAN_DEFAULT:
        arguments += ["--model", model]
    return [*arguments, "-"]


def json_lines(lines) -> Iterator[dict]:
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue  # Warnings are mixed in with the events.
        if isinstance(event, dict):
            yield event


def read_claude(lines) -> Iterator[str]:
    for event in json_lines(lines):
        if event.get("type") == "stream_event" and not event.get("parent_tool_use_id"):
            delta = event.get("event", {}).get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                yield delta["text"]
        elif event.get("type") == "result" and event.get("is_error"):
            raise SubscriptionError(str(event.get("result") or "Claude Code reported an error")[:500])


def read_codex(lines) -> Iterator[str]:
    started = False
    for event in json_lines(lines):
        item = event.get("item") or {}
        if event.get("type") == "item.completed" and item.get("type") == "agent_message" and item.get("text"):
            yield ("\n\n" if started else "") + item["text"]
            started = True
        elif event.get("type") == "turn.failed":
            detail = (event.get("error") or {}).get("message") or "Codex reported an error"
            raise SubscriptionError(str(detail)[:500])


class SubscriptionRunner:
    def __init__(self, workspace: Path):
        # The programs run in an empty folder, so they pick up no project files.
        self.workspace = workspace

    def _program(self, provider: str) -> str:
        program = find_program(provider)
        if program is None:
            raise SubscriptionError(f"{tool_for(provider)['name']} is not installed")
        self.workspace.mkdir(parents=True, exist_ok=True)
        return program

    def _output(self, provider: str, *arguments: str) -> tuple[str, str]:
        try:
            result = subprocess.run(
                [self._program(provider), *arguments], cwd=self.workspace, env=environment(),
                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SubscriptionError(f"{tool_for(provider)['name']} did not respond") from error
        return result.stdout, result.stderr

    def signed_in(self, provider: str) -> bool:
        """True only for a plan login, not for an API key saved in the program."""
        if provider == "openai":
            stdout, stderr = self._output(provider, "login", "status")
            return "Logged in using ChatGPT" in stdout + stderr
        stdout, _ = self._output(provider, "auth", "status")
        try:
            status = json.loads(stdout)
        except ValueError:
            return False
        method = str(status.get("authMethod", "")).lower()
        return (
            status.get("loggedIn") is True
            and status.get("apiProvider", "firstParty") == "firstParty"
            and "key" not in method and "console" not in method
        )

    def start_sign_in(self, provider: str) -> None:
        """Open the program's own sign-in, in its own window."""
        subprocess.Popen(
            [self._program(provider), *tool_for(provider)["login"]], cwd=self.workspace, env=environment(),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )

    def list_models(self, provider: str) -> list[str]:
        if provider == "anthropic":
            return [PLAN_DEFAULT, *CLAUDE_MODELS]
        models = []
        try:
            for item in json.loads(self._output(provider, "debug", "models")[0])["models"]:
                if item.get("visibility") == "list" and MODEL_NAME.fullmatch(item["slug"]):
                    models.append(item["slug"])
        except (SubscriptionError, ValueError, KeyError, TypeError, AttributeError):
            pass  # The plan default still works without the catalog.
        return [PLAN_DEFAULT, *models]

    def stream_chat(self, provider: str, messages: list[dict], model: str) -> Iterator[str]:
        # The model name becomes a program argument, so its characters are limited.
        if not MODEL_NAME.fullmatch(model):
            raise ValueError("Invalid model name")
        arguments = claude_arguments(model) if provider == "anthropic" else codex_arguments(model)
        read = read_claude if provider == "anthropic" else read_codex
        program = self._program(provider)
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                [program, *arguments], cwd=self.workspace, env=environment(),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            replied = False
            try:
                try:
                    process.stdin.write(transcript(messages))
                    process.stdin.close()
                except OSError:
                    pass  # It quit early. The exit code below reports why.
                for piece in read(process.stdout):
                    replied = True
                    yield piece
                if process.wait(timeout=30) and not replied:
                    errors.seek(0)
                    lines = errors.read().decode("utf-8", errors="replace").strip().splitlines()
                    raise SubscriptionError((lines[-1] if lines else "The program stopped with an error")[:500])
            finally:
                stop(process)


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        if os.name == "nt":
            # npm installs start through cmd.exe, so the real program is a child process.
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            process.kill()
    process.wait()
    process.stdout.close()
