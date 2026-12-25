from __future__ import annotations

import json
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .agent import Agent
from .agent_cli import data_directory
from .relay import HttpsRelayClient
from .secure_storage import DPAPISecureStorage


class CompanionApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("AI Rivers Companion")
        self.root.geometry("820x620")
        self.directory = data_directory()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.agent = Agent(
            DPAPISecureStorage(self.directory / "secure-store.json"),
            self.directory,
            self.directory / "tasks.json",
            approval_callback=self.approve,
        )
        self._load_relay()
        self._build_ui()
        self.polling = threading.Thread(target=self._poll_loop, daemon=True)
        self.polling.start()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _load_relay(self) -> None:
        url = self.agent.storage.get_text("relay.url")
        token = self.agent.storage.get_text("relay.token")
        if url and token:
            self.agent.relay = HttpsRelayClient(url, token, self.agent.device_id)

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)
        self.relay_url = tk.StringVar(value=self.agent.storage.get_text("relay.url") or "")
        self.relay_token = tk.StringVar(value=self.agent.storage.get_text("relay.token") or "")
        self.pair_code = tk.StringVar()
        self.task_id = tk.StringVar()
        self.provider_account = tk.StringVar()
        self.prompt = tk.StringVar()
        self.output = tk.Text(container, wrap=tk.WORD)
        self.output.pack(fill=tk.BOTH, expand=True, pady=(8, 8))
        ttk.Label(container, text="Relay HTTPS URL").pack(anchor=tk.W)
        ttk.Entry(container, textvariable=self.relay_url).pack(fill=tk.X)
        ttk.Label(container, text="Relay bearer token").pack(anchor=tk.W, pady=(6, 0))
        ttk.Entry(container, textvariable=self.relay_token, show="*").pack(fill=tk.X)
        row = ttk.Frame(container)
        row.pack(fill=tk.X, pady=8)
        ttk.Button(row, text="Save relay", command=self.save_relay).pack(side=tk.LEFT)
        ttk.Button(row, text="Begin pairing", command=self.begin_pairing).pack(side=tk.LEFT, padx=6)
        ttk.Button(row, text="Refresh", command=self.refresh).pack(side=tk.LEFT)
        ttk.Label(container, text="Pairing code / agent ID").pack(anchor=tk.W)
        ttk.Entry(container, textvariable=self.pair_code).pack(fill=tk.X)
        ttk.Label(container, text="Task template ID").pack(anchor=tk.W, pady=(6, 0))
        ttk.Entry(container, textvariable=self.task_id).pack(fill=tk.X)
        ttk.Label(container, text="Provider account ID (optional)").pack(anchor=tk.W, pady=(6, 0))
        ttk.Entry(container, textvariable=self.provider_account).pack(fill=tk.X)
        ttk.Label(container, text="Prompt / stdin").pack(anchor=tk.W, pady=(6, 0))
        ttk.Entry(container, textvariable=self.prompt).pack(fill=tk.X)
        row = ttk.Frame(container)
        row.pack(fill=tk.X, pady=8)
        ttk.Button(row, text="Start task", command=self.start_task).pack(side=tk.LEFT)
        ttk.Button(row, text="Stop task", command=self.stop_task).pack(side=tk.LEFT, padx=6)
        ttk.Button(row, text="Add API key account", command=self.add_provider).pack(side=tk.LEFT)
        ttk.Button(row, text="Show logs", command=self.show_logs).pack(side=tk.LEFT, padx=6)

    def _run(self, action, *args) -> None:
        def worker():
            try:
                result = action(*args)
                self.root.after(0, lambda: self.output.insert(tk.END, json.dumps(result, indent=2, ensure_ascii=False) + "\n"))
            except Exception as error:
                self.root.after(0, lambda: self.output.insert(tk.END, f"Error: {error}\n"))
            self.root.after(0, self.output.see, tk.END)
        threading.Thread(target=worker, daemon=True).start()

    def approve(self, details: dict) -> bool:
        result = {"approved": False}
        event = threading.Event()
        def prompt():
            result["approved"] = messagebox.askyesno("Approval required", json.dumps(details, indent=2, ensure_ascii=False))
            event.set()
        self.root.after(0, prompt)
        event.wait()
        return result["approved"]

    def save_relay(self) -> None:
        def worker():
            try:
                self.agent.handle_local({"type": "relay.configure", "url": self.relay_url.get(), "token": self.relay_token.get()})
                self.root.after(0, self._load_relay)
                self.root.after(0, lambda: self.output.insert(tk.END, "Relay configured\n"))
            except Exception as error:
                self.root.after(0, lambda: self.output.insert(tk.END, f"Error: {error}\n"))
        threading.Thread(target=worker, daemon=True).start()

    def begin_pairing(self) -> None:
        def worker():
            try:
                result = self.agent.handle_local({"type": "pairing.begin"})
                self.root.after(0, lambda: self.pair_code.set(f"{result['code']} | {result['agent_id']}"))
                self.root.after(0, lambda: self.output.insert(tk.END, result["code"] + "\n"))
            except Exception as error:
                self.root.after(0, lambda: self.output.insert(tk.END, f"Error: {error}\n"))
        threading.Thread(target=worker, daemon=True).start()

    def start_task(self) -> None:
        self._run(self.agent.handle_local, {
            "type": "task.start",
            "template_id": self.task_id.get(),
            "provider_account_id": self.provider_account.get() or None,
            "prompt": self.prompt.get(),
        })

    def stop_task(self) -> None:
        self._run(self.agent.handle_local, {"type": "task.stop", "task_id": self.task_id.get()})

    def add_provider(self) -> None:
        provider = simpledialog.askstring("Provider", "Provider (openai, anthropic, mistral):")
        if not provider:
            return
        account_id = simpledialog.askstring("Account", "Account ID:")
        if not account_id:
            return
        model = simpledialog.askstring("Model", "Model name (blank to pick later in the hub):")
        if model is None:
            return
        api_key = simpledialog.askstring("API key", "API key (stored in DPAPI):", show="*")
        if not api_key:
            return
        self._run(self.agent.handle_local, {
            "type": "provider.add_api_key",
            "provider": provider,
            "account_id": account_id,
            "label": account_id,
            "model": model.strip(),
            "api_key": api_key,
        })

    def show_logs(self) -> None:
        self._run(self.agent.handle_local, {"type": "logs.get"})

    def refresh(self) -> None:
        self._run(self.agent.handle_local, {"type": "status.get"})

    def _poll_loop(self) -> None:
        while True:
            try:
                self.agent.poll_once()
            except Exception:
                pass
            threading.Event().wait(2)

    def close(self) -> None:
        self.agent.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    CompanionApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
