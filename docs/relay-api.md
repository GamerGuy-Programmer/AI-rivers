# Relay API

The desktop agent and Android phone are outbound-only HTTPS clients. They do not listen for connections.

The optional `airivers-relay` server is a reference relay for a private network or overlay. It refuses wildcard and public bind addresses and requires a TLS certificate and key.

## Authentication

Every request requires:

- `Authorization: Bearer <relay-token>`
- `X-Device-ID: <device-id>`

The token is entered interactively by the relay operator. Clients store their tokens in DPAPI on Windows or Android Keystore on Android.

## Send a message

`POST /v1/messages`

```json
{
  "recipient": "agent-or-phone-device-id",
  "message": {
    "kind": "secure",
    "sender": "device-id",
    "recipient": "agent-or-phone-device-id",
    "sequence": 1,
    "nonce": "base64url",
    "ciphertext": "base64url"
  }
}
```

The relay accepts the message only when the body recipient, envelope recipient, and `X-Device-ID` sender agree.

## Poll messages

`GET /v1/messages?device_id=<device-id>`

The `X-Device-ID` header must match the query value. A successful response is:

```json
{
  "messages": []
}
```

Polling drains the device's queued messages. Messages are end-to-end encrypted and authenticated by the paired devices; the relay cannot read task commands or provider credentials.
