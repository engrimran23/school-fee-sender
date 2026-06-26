"""Ed25519 signing of server answers — this is the fake-server protection.

The server signs every "you are allowed" answer with its PRIVATE key. The school
app verifies the signature with the matching PUBLIC key baked inside it. A cheater
who redirects the app to a fake server cannot forge this signature (they don't
have the private key), so the app refuses to unlock.
"""
import base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import config

_private_key = None
_loaded = False


def _load_private_key():
    global _private_key, _loaded
    if _loaded:
        return _private_key
    _loaded = True
    b64 = config.SIGNING_PRIVATE_KEY_B64.strip()
    if not b64:
        _private_key = None
        return None
    raw = base64.b64decode(b64)
    _private_key = Ed25519PrivateKey.from_private_bytes(raw)
    return _private_key


def sign(message: str) -> str:
    """Return a base64 Ed25519 signature of `message`, or '' if no key is set
    (e.g. during local testing before you generate keys)."""
    key = _load_private_key()
    if key is None:
        return ""
    signature = key.sign(message.encode("utf-8"))
    return base64.b64encode(signature).decode("ascii")
