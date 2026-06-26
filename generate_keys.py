"""Run ONCE to create your signing key pair.

  python generate_keys.py

- Put the PRIVATE key into the server's SIGNING_PRIVATE_KEY_B64 env var (secret!).
- Put the PUBLIC key into the school app (safe to ship — it can only verify).
"""
import base64
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization


def main():
    priv = Ed25519PrivateKey.generate()
    raw_priv = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    raw_pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )

    print("=" * 70)
    print("PRIVATE KEY  ->  set as env var SIGNING_PRIVATE_KEY_B64 on the SERVER")
    print("             (KEEP SECRET — never put this in the school app)")
    print("-" * 70)
    print(base64.b64encode(raw_priv).decode())
    print("=" * 70)
    print("PUBLIC KEY   ->  embed this in the SCHOOL APP (safe to share)")
    print("-" * 70)
    print(base64.b64encode(raw_pub).decode())
    print("=" * 70)


if __name__ == "__main__":
    main()
