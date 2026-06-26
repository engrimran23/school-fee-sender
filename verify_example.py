"""Reference: how the SCHOOL APP will verify the server's signed answer.

This is the code we will move into the school app in Step 1.3. Run it against a
running server to prove the signature works:

  python verify_example.py <PUBLIC_KEY_B64> <email> <password>
"""
import sys
import json
import base64
import urllib.request

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

SERVER = "http://localhost:5000"


def verify(public_key_b64: str, signed_data: str, signature_b64: str) -> bool:
    """True only if `signed_data` was really signed by OUR server's private key."""
    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
    try:
        pub.verify(base64.b64decode(signature_b64), signed_data.encode("utf-8"))
        return True
    except InvalidSignature:
        return False


def _post(path, payload, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(SERVER + path,
                                 data=json.dumps(payload).encode(),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return
    public_key_b64, email, password = sys.argv[1], sys.argv[2], sys.argv[3]

    # Try login; if it fails, register.
    try:
        resp = _post("/api/login", {"email": email, "password": password})
    except Exception:
        resp = _post("/api/register",
                     {"email": email, "password": password, "school_name": "Test School"})

    token = resp.get("token")
    ok = verify(public_key_b64, resp["signed_data"], resp["signature"])
    print("Signature valid:", ok)
    print("Status:", json.loads(resp["signed_data"]))
    print("Token:", token[:24], "...")


if __name__ == "__main__":
    main()
