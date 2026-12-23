import unittest

from airivers.relay import HttpsRelayClient, MemoryRelay


class RelayTests(unittest.TestCase):
    def test_https_is_required(self):
        with self.assertRaises(ValueError):
            HttpsRelayClient("http://127.0.0.1:8080", "token", "device")
        with self.assertRaises(ValueError):
            HttpsRelayClient("https://user:pass@example.com", "token", "device")

    def test_memory_relay_routes_and_drains(self):
        relay = MemoryRelay()
        relay.send({"recipient": "agent", "kind": "test"})
        self.assertEqual(relay.poll("agent"), [{"recipient": "agent", "kind": "test"}])
        self.assertEqual(relay.poll("agent"), [])


if __name__ == "__main__":
    unittest.main()
