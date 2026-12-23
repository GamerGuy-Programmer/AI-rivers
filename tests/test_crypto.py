import unittest

from airivers.crypto import (
    SecureChannel,
    derive_channel_keys,
    derive_phone_channel_keys,
    generate_identity,
    make_pairing_ack,
    make_pairing_hello,
    verify_pairing_ack,
    verify_pairing_hello,
)


class CryptoTests(unittest.TestCase):
    def setUp(self):
        self.agent = generate_identity("agent")
        self.phone = generate_identity("phone")
        self.code = "test-pairing-code"

    def test_pairing_and_encrypted_round_trip(self):
        hello = make_pairing_hello(self.phone, self.agent.device_id, self.code)
        payload = verify_pairing_hello(hello, self.agent.device_id, self.code)
        ack = make_pairing_ack(
            self.agent.public_key, self.phone.device_id, self.agent.device_id, self.code, payload["nonce"]
        )
        ack_payload = verify_pairing_ack(ack, self.phone, self.agent.device_id, self.code)
        agent_to_phone, phone_to_agent = derive_channel_keys(
            self.agent.private_key, self.phone.public_key, self.agent.device_id, self.phone.device_id, payload["nonce"]
        )
        phone_agent_to_phone, phone_phone_to_agent = derive_phone_channel_keys(
            self.phone.private_key, self.agent.public_key, self.agent.device_id, self.phone.device_id, ack_payload["nonce"]
        )
        self.assertEqual(agent_to_phone, phone_agent_to_phone)
        self.assertEqual(phone_to_agent, phone_phone_to_agent)
        agent_channel = SecureChannel(agent_to_phone, phone_to_agent, self.agent.device_id, self.phone.device_id)
        phone_channel = SecureChannel(phone_phone_to_agent, phone_agent_to_phone, self.phone.device_id, self.agent.device_id)
        message = phone_channel.seal({"type": "status.get"})
        self.assertEqual(agent_channel.open(message), {"type": "status.get"})
        response = agent_channel.seal({"type": "response", "ok": True})
        self.assertEqual(phone_channel.open(response), {"type": "response", "ok": True})

    def test_tampering_and_replay_are_rejected(self):
        hello = make_pairing_hello(self.phone, self.agent.device_id, self.code)
        payload = verify_pairing_hello(hello, self.agent.device_id, self.code)
        agent_to_phone, phone_to_agent = derive_channel_keys(
            self.agent.private_key, self.phone.public_key, self.agent.device_id, self.phone.device_id, payload["nonce"]
        )
        phone_to_agent_keys = derive_phone_channel_keys(
            self.phone.private_key, self.agent.public_key, self.agent.device_id, self.phone.device_id, payload["nonce"]
        )
        agent_channel = SecureChannel(agent_to_phone, phone_to_agent, self.agent.device_id, self.phone.device_id)
        phone_channel = SecureChannel(phone_to_agent_keys[1], phone_to_agent_keys[0], self.phone.device_id, self.agent.device_id)
        message = phone_channel.seal({"type": "status.get"})
        agent_channel.open(message)
        with self.assertRaises(ValueError):
            agent_channel.open(message)
        tampered = dict(message)
        tampered["ciphertext"] = message["ciphertext"][:-1] + "A"
        with self.assertRaises(Exception):
            agent_channel.open(tampered)

    def test_wrong_pairing_code_is_rejected(self):
        hello = make_pairing_hello(self.phone, self.agent.device_id, self.code)
        with self.assertRaises(ValueError):
            verify_pairing_hello(hello, self.agent.device_id, "wrong-code")


if __name__ == "__main__":
    unittest.main()
