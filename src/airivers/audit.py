from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


SENSITIVE_KEY = re.compile(r"(key|token|secret|password|authorization|credential|prompt)", re.IGNORECASE)


def redact(value, string_redactor: Callable[[str], str] | None = None):
    if isinstance(value, dict):
        return {
            str(key): "[redacted]" if SENSITIVE_KEY.search(str(key)) else redact(item, string_redactor)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, string_redactor) for item in value]
    if isinstance(value, str):
        value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[redacted]", value)
        return string_redactor(value) if string_redactor else value
    return value


class AuditLog:
    def __init__(self, path: Path, string_redactor: Callable[[str], str] | None = None):
        self.path = path
        self.string_redactor = string_redactor
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        if not self.path.exists():
            self.path.touch()
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def record(self, event: str, actor: str, details: dict | None = None) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "actor": actor,
            "details": redact(details or {}, self.string_redactor),
        }
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)

    def recent(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        entries = []
        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return entries
