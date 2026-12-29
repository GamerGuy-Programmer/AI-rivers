import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from airivers.hub import Hub, HubServer
from airivers.provider_client import ProviderClient, ProviderError, error_message
from airivers.providers import ProviderManager

from helpers import MemoryStorage

KEY = "sk-very-secret"


def delta(text):
    return "data: " + json.dumps({"choices": [{"delta": {"content": text}}]})


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.lines = [delta("Hel"), "", delta("lo"), "data: [DONE]"]
        self.models = {"data": [{"id": "gpt-b"}, {"id": "gpt-a"}, {"id": "text-embedding-3"}]}
        self.fail = None

    def request(self, method, url, headers, body):
        if self.fail:
            raise ProviderError(self.fail)
        self.calls.append((method, url, headers, body))
        return self.models

    def stream(self, url, headers, body):
        self.calls.append(("POST", url, headers, body))
        yield from self.lines
        if self.fail:
            raise ProviderError(self.fail)


class HubTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.transport = FakeTransport()
        self.hub = Hub(MemoryStorage(), self.root, self.transport)
        self.server = HubServer(self.hub, port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.close)
        self.addCleanup(self.server.server.shutdown)

    def call(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        self.addCleanup(connection.close)
        headers = {"X-AIRivers-Token": self.server.token, **{k.replace("_", "-"): v for k, v in headers.items()}}
        connection.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        return response.status, response.read().decode()

    def add(self):
        status, text = self.call("POST", "/api/accounts", {"provider": "openai", "label": "My work", "api_key": KEY})
        self.assertEqual(status, 200, text)
        return json.loads(text)

    def chat(self, message, chat_id=None):
        status, text = self.call("POST", "/api/chat", {
            "account_id": "My-work", "model": "gpt-a", "message": message, "chat_id": chat_id,
        })
        self.assertEqual(status, 200, text)
        return [json.loads(line) for line in text.splitlines()]

    def test_api_needs_token_and_local_host(self):
        self.assertEqual(self.call("GET", "/api/state", X_AIRivers_Token="wrong")[0], 401)
        self.assertEqual(self.call("GET", "/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/")[0], 200)

    def test_account_is_checked_and_key_never_returned(self):
        added = self.add()
        self.assertEqual(added["models"], ["gpt-a", "gpt-b"])
        self.assertNotIn(KEY, json.dumps(added) + self.call("GET", "/api/state")[1])
        self.assertEqual(self.add()["account"]["account_id"], "My-work-2")

    def test_rejected_key_is_not_saved_or_echoed(self):
        self.transport.fail = f"Incorrect API key: {KEY}"
        status, text = self.call("POST", "/api/accounts", {"provider": "openai", "api_key": KEY})
        self.assertEqual(status, 400)
        self.assertNotIn(KEY, text)
        self.assertEqual(self.hub.providers.list_accounts(), [])

    def test_conversation_keeps_history(self):
        self.add()
        events = self.chat("first")
        self.assertEqual("".join(event.get("delta", "") for event in events), "Hello")
        self.assertEqual(events[-1], {"done": True})
        chat_id = events[0]["chat_id"]
        self.chat("second", chat_id)
        sent = self.transport.calls[-1][3]["messages"]
        self.assertEqual([item["content"] for item in sent], ["first", "Hello", "second"])
        self.assertEqual(len(json.loads(self.call("GET", f"/api/chats/{chat_id}")[1])["messages"]), 4)
        self.assertEqual(self.hub.providers.get_account("My-work")["model"], "gpt-a")
        self.call("DELETE", f"/api/chats/{chat_id}")
        self.assertEqual(self.hub.chats.list(), [])

    def test_regenerate_replaces_only_on_success(self):
        self.add()
        chat_id = self.chat("first")[0]["chat_id"]
        request = {"account_id": "My-work", "model": "gpt-a", "chat_id": chat_id, "regenerate": True}
        self.transport.lines = [delta("New")]
        self.transport.fail = "quota"
        self.call("POST", "/api/chat", request)
        self.assertEqual(self.hub.chats.get(chat_id)["messages"][1]["content"], "Hello")
        self.transport.fail = None
        self.call("POST", "/api/chat", request)
        self.assertEqual([m["content"] for m in self.hub.chats.get(chat_id)["messages"]], ["first", "New"])
        self.assertEqual([m["content"] for m in self.transport.calls[-1][3]["messages"]], ["first"])

    def test_search_and_rename(self):
        self.add()
        chat_id = self.chat("about rivers")[0]["chat_id"]
        found = lambda query: len(json.loads(self.call("GET", f"/api/chats?q={query}")[1])["chats"])
        self.assertEqual((found("RIVERS"), found("hello"), found("ocean")), (1, 1, 0))
        self.assertEqual(self.call("PATCH", f"/api/chats/{chat_id}", {"title": "  Water  "})[0], 200)
        self.assertEqual(self.hub.chats.list()[0]["title"], "Water")
        self.assertEqual(self.call("PATCH", f"/api/chats/{chat_id}", {"title": " "})[0], 400)

    def test_failure_before_any_text_saves_nothing(self):
        self.add()
        self.transport.lines = []
        self.transport.fail = "quota"
        self.assertEqual(self.chat("hi")[-1], {"error": "quota"})
        self.assertEqual(self.hub.chats.list(), [])

    def test_stopping_saves_the_partial_reply(self):
        self.add()
        events = self.hub.send({"account_id": "My-work", "model": "gpt-a", "message": "hi"})
        next(events)
        next(events)
        events.close()
        chat = self.hub.chats.get(self.hub.chats.list()[0]["id"])
        self.assertEqual(chat["messages"][1]["content"], "Hel")

    def test_chat_id_cannot_escape_the_directory(self):
        for bad in ["../secret", "a" * 31, "..%2Fsecret"]:
            with self.assertRaises(KeyError):
                self.hub.chats.get(bad)


class ProviderClientTests(unittest.TestCase):
    def test_anthropic_format(self):
        transport = FakeTransport()
        transport.lines = [
            "event: content_block_delta",
            'data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"no"}}',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"yes"}}',
            'data: {"type":"message_stop"}',
        ]
        providers = ProviderManager(MemoryStorage())
        providers.add_api_key("anthropic", "a", "", "some-model", KEY)
        client = ProviderClient(providers, transport)
        self.assertEqual(list(client.stream_chat("a", [{"role": "user", "content": "x"}])), ["yes"])
        headers = transport.calls[-1][2]
        self.assertEqual(headers["x-api-key"], KEY)
        self.assertIn("anthropic-version", headers)

    def test_account_without_model_gives_clear_error(self):
        providers = ProviderManager(MemoryStorage())
        providers.add_api_key("mistral", "m", "", "", KEY)
        with self.assertRaisesRegex(ValueError, "No model"):
            ProviderClient(providers, FakeTransport()).chat("m", "x")

    def test_accounts_are_shared_between_processes(self):
        storage = MemoryStorage()
        first, second = ProviderManager(storage), ProviderManager(storage)
        first.add_api_key("mistral", "m", "", "", KEY)
        self.assertEqual(second.get_account("m")["provider"], "mistral")

    def test_error_message(self):
        self.assertEqual(error_message(b'{"error":{"message":"bad key"}}'), "bad key")
        self.assertEqual(error_message(b"plain"), "plain")


if __name__ == "__main__":
    unittest.main()
