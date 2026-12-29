from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path


CHAT_ID = re.compile(r"^[0-9a-f]{32}$")


class ChatStore:
    """One JSON file per conversation, kept on this computer only."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, chat_id: str) -> Path:
        # The ID comes from the browser, so it must never be able to form a path.
        if not isinstance(chat_id, str) or not CHAT_ID.fullmatch(chat_id):
            raise KeyError("Unknown chat")
        return self.directory / f"{chat_id}.json"

    def get(self, chat_id: str) -> dict:
        path = self._path(chat_id)
        if not path.exists():
            raise KeyError("Unknown chat")
        return json.loads(path.read_text(encoding="utf-8"))

    def list(self, query: str = "") -> list[dict]:
        """Newest first. A query matches the title or any message, ignoring case."""
        query = query.strip().casefold()
        chats = []
        for path in self.directory.glob("*.json"):
            try:
                chat = json.loads(path.read_text(encoding="utf-8"))
                texts = [chat["title"], *(message["content"] for message in chat["messages"])] if query else []
                if not query or any(query in text.casefold() for text in texts):
                    chats.append({key: chat[key] for key in ("id", "title", "updated_at")})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(chats, key=lambda chat: chat["updated_at"], reverse=True)

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex

    def append(
        self, chat_id: str, user: str, reply: str, account_id: str, model: str, replace_last: bool = False,
    ) -> None:
        with self._lock:
            try:
                chat = self.get(chat_id)
            except KeyError:
                chat = {"id": chat_id, "title": " ".join(user.split())[:60], "messages": []}
            if replace_last:
                del chat["messages"][-2:]
            chat["messages"] += [
                {"role": "user", "content": user},
                {"role": "assistant", "content": reply, "model": model},
            ]
            chat.update(account_id=account_id, model=model, updated_at=time.time())
            self._write(chat)

    def rename(self, chat_id: str, title: str) -> None:
        title = " ".join(title.split())[:60]
        if not title:
            raise ValueError("Enter a name for the chat")
        with self._lock:
            chat = self.get(chat_id)
            chat["title"] = title
            self._write(chat)

    def _write(self, chat: dict) -> None:
        path = self._path(chat["id"])
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)

    def delete(self, chat_id: str) -> None:
        with self._lock:
            self._path(chat_id).unlink(missing_ok=True)
