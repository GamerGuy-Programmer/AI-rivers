import unittest

from airivers.relay_server import validate_bind_host


class RelayServerTests(unittest.TestCase):
    def test_private_and_loopback_binds_are_allowed(self):
        self.assertEqual(validate_bind_host("localhost"), "127.0.0.1")
        self.assertEqual(validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(validate_bind_host("192.168.1.10"), "192.168.1.10")
        self.assertEqual(validate_bind_host("100.64.0.1"), "100.64.0.1")

    def test_public_and_wildcard_binds_are_rejected(self):
        for host in ["0.0.0.0", "::", "8.8.8.8", "example.com"]:
            with self.subTest(host=host), self.assertRaises(ValueError):
                validate_bind_host(host)


if __name__ == "__main__":
    unittest.main()
