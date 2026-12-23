import tempfile
import unittest
from pathlib import Path

from airivers.agent import Agent
from airivers.phone_client import PhoneClient
from airivers.relay import MemoryRelay

from helpers import MemoryStorage


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.relay = MemoryRelay()
        self.agent = Agent(MemoryStorage(), self.root, self.root / "tasks.json", self.relay, lambda details: True)
        self.phone = PhoneClient(MemoryStorage(), self.relay)
        code = self.agent.begin_pairing()
        self.phone.pair(code, self.agent.device_id)
        self.agent.poll_once()
        self.phone.poll()
        self.agent.poll_once()
        self.phone.poll()

    def tearDown(self):
        self.temporary.cleanup()

    def request(self, command):
        request_id = self.phone.send_command(command)
        self.agent.poll_once()
        responses = self.phone.poll()
        return next(response for response in responses if response.get("request_id") == request_id)

    def test_pairing_and_status(self):
        self.assertTrue(self.agent.pairing_status()["paired"])
        response = self.request({"type": "status.get"})
        self.assertTrue(response["ok"])
        self.assertTrue(response["result"]["paired"])

    def test_denied_action_is_not_executed(self):
        self.agent.approval_callback = lambda details: False
        response = self.request({"type": "task.stop", "task_id": "missing"})
        self.assertFalse(response["ok"])
        self.assertIn("not approved", response["error"])

    def test_unknown_command_returns_error(self):
        response = self.request({"type": "unknown"})
        self.assertFalse(response["ok"])

    def test_local_provider_secret_is_not_listed(self):
        self.agent.handle_local({
            "type": "provider.add_api_key",
            "provider": "mistral",
            "account_id": "personal",
            "label": "Personal",
            "model": "mistral-large-latest",
            "api_key": "super-secret-value",
        })
        response = self.request({"type": "provider.list"})
        self.assertNotIn("super-secret-value", str(response))
        self.assertEqual(response["result"]["accounts"][0]["account_id"], "personal")
        self.assertNotIn("super-secret-value", (self.root / "audit.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
