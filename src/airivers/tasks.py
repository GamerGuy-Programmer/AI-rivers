from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .provider_client import ProviderClient


@dataclass
class TaskTemplate:
    id: str
    name: str
    type: str = "command"
    command: list[str] = field(default_factory=list)
    prompt: str = ""
    cwd: str | None = None
    timeout_seconds: int = 300
    requires_approval: bool = True

    @classmethod
    def from_dict(cls, value: dict) -> "TaskTemplate":
        task_type = value.get("type", "command")
        if task_type not in {"command", "provider"}:
            raise ValueError("Task type must be command or provider")
        command = value.get("command", [])
        if task_type == "command" and (
            not isinstance(command, list) or not command or not all(isinstance(part, str) for part in command)
        ):
            raise ValueError("Command tasks require a non-empty string array")
        return cls(
            id=str(value["id"]),
            name=str(value.get("name", value["id"])),
            type=task_type,
            command=command,
            prompt=str(value.get("prompt", "")),
            cwd=value.get("cwd"),
            timeout_seconds=int(value.get("timeout_seconds", 300)),
            requires_approval=bool(value.get("requires_approval", True)),
        )

    def metadata(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "command": self.command,
            "has_prompt": bool(self.prompt),
            "cwd": self.cwd,
            "timeout_seconds": self.timeout_seconds,
            "requires_approval": self.requires_approval,
        }


@dataclass
class TaskRecord:
    id: str
    template_id: str
    status: str = "pending"
    provider_account_id: str | None = None
    output: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    process: subprocess.Popen | None = field(default=None, repr=False)
    cancelled: bool = field(default=False, repr=False)

    def metadata(self) -> dict:
        return {
            "id": self.id,
            "template_id": self.template_id,
            "status": self.status,
            "provider_account_id": self.provider_account_id,
            "output": self.output[-8000:],
            "output_truncated": len(self.output) > 8000,
            "error": self.error[-2000:],
            "created_at": self.created_at,
        }


class TaskManager:
    def __init__(
        self,
        templates: list[TaskTemplate],
        provider_client: ProviderClient | None = None,
        redactor: Callable[[str], str] | None = None,
    ):
        self.templates = {template.id: template for template in templates}
        self.provider_client = provider_client
        self.redactor = redactor or (lambda value: value)
        self.records: dict[str, TaskRecord] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_file(
        cls,
        path: Path,
        provider_client: ProviderClient | None = None,
        redactor: Callable[[str], str] | None = None,
    ) -> "TaskManager":
        if not path.exists():
            return cls([], provider_client, redactor)
        values = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            [TaskTemplate.from_dict(value) for value in values.get("tasks", [])],
            provider_client,
            redactor,
        )

    def list_templates(self) -> list[dict]:
        return [template.metadata() for template in self.templates.values()]

    def list_records(self) -> list[dict]:
        with self._lock:
            return [record.metadata() for record in self.records.values()]

    def get_record(self, task_id: str) -> dict:
        with self._lock:
            return self.records[task_id].metadata()

    def start(self, template_id: str, provider_account_id: str | None = None, prompt: str = "") -> dict:
        template = self.templates.get(template_id)
        if template is None:
            raise KeyError("Unknown task template")
        if template.type == "provider":
            if self.provider_client is None or not provider_account_id:
                raise ValueError("Provider tasks require a provider account")
            self.provider_client.providers.get_account(provider_account_id)
        record = TaskRecord(
            id=str(uuid.uuid4()),
            template_id=template.id,
            status="running",
            provider_account_id=provider_account_id,
        )
        with self._lock:
            self.records[record.id] = record
        thread = threading.Thread(target=self._run, args=(record, template, prompt), daemon=True)
        thread.start()
        return record.metadata()

    def _run(self, record: TaskRecord, template: TaskTemplate, prompt: str) -> None:
        try:
            if template.type == "provider":
                output = self.provider_client.chat(record.provider_account_id, prompt or template.prompt)
                if record.cancelled:
                    record.status = "stopped"
                    return
                record.output = self.redactor(output)
                record.status = "succeeded"
                return
            process = subprocess.Popen(
                template.command,
                cwd=template.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            record.process = process
            stdout, stderr = process.communicate(input=prompt, timeout=template.timeout_seconds)
            if record.cancelled:
                record.status = "stopped"
                return
            record.output = self.redactor(stdout)
            record.error = self.redactor(stderr)
            record.status = "succeeded" if process.returncode == 0 else "failed"
            if process.returncode != 0 and not record.error:
                record.error = f"Task exited with code {process.returncode}"
        except subprocess.TimeoutExpired:
            record.process.kill()
            record.process.communicate()
            record.status = "failed"
            record.error = "Task timed out"
        except Exception as error:
            record.status = "failed"
            record.error = self.redactor(str(error))
        finally:
            record.process = None

    def stop(self, task_id: str) -> dict:
        with self._lock:
            record = self.records.get(task_id)
            if record is None:
                raise KeyError("Unknown task")
            process = record.process
        record.cancelled = True
        if process is not None and process.poll() is None:
            process.terminate()
            record.status = "stopped"
        elif record.status == "running":
            record.status = "stopped"
        return record.metadata()
