from __future__ import annotations

import json

from .crypto import IdentityKeys, b64decode, b64encode, generate_identity
from .secure_storage import SecureStorage


def load_or_create_identity(storage: SecureStorage, prefix: str) -> IdentityKeys:
    raw = storage.get_text(f"{prefix}.identity")
    if raw:
        value = json.loads(raw)
        return IdentityKeys(
            device_id=value["device_id"],
            private_key=b64decode(value["private_key"]),
            public_key=b64decode(value["public_key"]),
        )
    identity = generate_identity(prefix)
    storage.set_text(f"{prefix}.identity", json.dumps({
        "device_id": identity.device_id,
        "private_key": b64encode(identity.private_key),
        "public_key": b64encode(identity.public_key),
    }))
    return identity
