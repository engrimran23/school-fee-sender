"""Bridge between the school app and the online License Server.

This replaces the old local `license.lic` check. It:
  - registers / logs in a school by email,
  - asks the server "am I allowed to send?" (trial left OR valid license),
  - VERIFIES the server's answer with an embedded PUBLIC key so a FAKE server
    cannot unlock the app,
  - reports each trial message used, and activates license keys.

The token and the last verified status are cached in data/ so brief server
outages don't instantly lock a paying school (short offline grace).
"""
import os
import json
import time
import base64
import urllib.request
import urllib.error
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

# Where the server lives. Defaults to localhost for testing; set
# LICENSE_SERVER_URL to your Render/domain address in production.
SERVER_URL = os.getenv("LICENSE_SERVER_URL", "http://localhost:5000").rstrip("/")

# Embedded PUBLIC key (safe to ship — it can only VERIFY, never sign).
# Must match the server's SIGNING_PRIVATE_KEY_B64. Override via env to rotate.
PUBLIC_KEY_B64 = os.getenv(
    "LICENSE_PUBLIC_KEY_B64",
    "2Aq6ZlSY/niY43W6hcpsUSF0w01ovY21bnWCvsZJm44=",
)

# If the server is unreachable, keep working for this long using the last
# verified "allowed" status (so a server blip doesn't brick paying schools).
OFFLINE_GRACE_SECONDS = int(os.getenv("LICENSE_OFFLINE_GRACE", str(3 * 24 * 3600)))

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_TOKEN_FILE = _DATA_DIR / "license_token.json"
_STATUS_FILE = _DATA_DIR / "license_status.json"


# ── local storage ────────────────────────────────────────────────────────────
def _save_json(path, obj):
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def _load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_token(token, email="", school_name=""):
    _save_json(_TOKEN_FILE, {"token": token, "email": email, "school_name": school_name})


def get_token():
    data = _load_json(_TOKEN_FILE)
    return data.get("token") if data else None


def get_saved_profile():
    """Return {email, school_name} saved at login/register time."""
    data = _load_json(_TOKEN_FILE) or {}
    return {"email": data.get("email", ""), "school_name": data.get("school_name", "")}


def logout():
    for p in (_TOKEN_FILE, _STATUS_FILE):
        try:
            p.unlink()
        except Exception:
            pass


def is_logged_in():
    return bool(get_token())


# ── signature verification (fake-server protection) ──────────────────────────
def _verify(signed_data: str, signature_b64: str) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))
        pub.verify(base64.b64decode(signature_b64), signed_data.encode("utf-8"))
        return True
    except (InvalidSignature, Exception):
        return False


def _read_signed(resp: dict):
    """Verify a server response and return the trusted status dict, or None if
    the signature is missing/forged (i.e. a fake server)."""
    signed_data = resp.get("signed_data")
    signature = resp.get("signature")
    if not signed_data or not signature:
        return None
    if not _verify(signed_data, signature):
        return None
    try:
        return json.loads(signed_data)
    except Exception:
        return None


# ── HTTP ─────────────────────────────────────────────────────────────────────
class LicenseError(Exception):
    pass


def _request(path, payload=None, token=None, method="POST"):
    url = SERVER_URL + path
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read()), None
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", str(e))
        except Exception:
            msg = str(e)
        return None, msg
    except Exception as e:
        # Network/server unreachable — caller decides about offline grace.
        return None, "__offline__"


# ── public API used by the app ───────────────────────────────────────────────
def register(email, password, school_name=""):
    resp, err = _request("/api/register",
                         {"email": email, "password": password,
                          "school_name": school_name})
    if err:
        raise LicenseError("Could not reach server." if err == "__offline__" else err)
    status = _read_signed(resp)
    if status is None:
        raise LicenseError("Server answer failed security check (fake server?).")
    save_token(resp.get("token"), email=email, school_name=school_name)
    _cache_status(status)
    return status


def login(email, password):
    resp, err = _request("/api/login", {"email": email, "password": password})
    if err:
        raise LicenseError("Could not reach server." if err == "__offline__" else err)
    status = _read_signed(resp)
    if status is None:
        raise LicenseError("Server answer failed security check (fake server?).")
    # Preserve school_name from previous save if not returned by server
    prev = get_saved_profile()
    save_token(resp.get("token"), email=email,
               school_name=prev.get("school_name", ""))
    _cache_status(status)
    return status


def _cache_status(status):
    _save_json(_STATUS_FILE, {"status": status, "ts": time.time()})


def get_status(force_offline_ok=True):
    """Return the trusted status dict. Falls back to the last verified status
    within the offline grace window if the server can't be reached."""
    token = get_token()
    if not token:
        return None
    resp, err = _request("/api/status", token=token, method="POST",
                         payload={"token": token})
    if not err:
        status = _read_signed(resp)
        if status is not None:
            _cache_status(status)
            return status
        # Signature failed — do NOT trust it.
        return {"allowed": False, "reason": "security_check_failed"}
    # Offline: use last verified status within grace.
    if force_offline_ok:
        cached = _load_json(_STATUS_FILE)
        if cached and (time.time() - cached.get("ts", 0)) < OFFLINE_GRACE_SECONDS:
            s = dict(cached["status"])
            s["offline"] = True
            return s
    return {"allowed": False, "reason": "offline"}


def use_trial():
    """Tell the server one trial message was sent; returns updated status."""
    token = get_token()
    if not token:
        raise LicenseError("Not logged in.")
    resp, err = _request("/api/use-trial", token=token, payload={"token": token})
    if err:
        raise LicenseError("Could not reach server." if err == "__offline__" else err)
    status = _read_signed(resp)
    if status is None:
        raise LicenseError("Server answer failed security check (fake server?).")
    _cache_status(status)
    return status


def activate_license(license_key):
    token = get_token()
    if not token:
        raise LicenseError("Not logged in.")
    resp, err = _request("/api/activate-license", token=token,
                         payload={"token": token, "license_key": license_key})
    if err:
        raise LicenseError("Could not reach server." if err == "__offline__" else err)
    status = _read_signed(resp)
    if status is None:
        raise LicenseError(resp.get("error", "Activation failed.") if resp
                           else "Server answer failed security check.")
    _cache_status(status)
    return status


def is_allowed():
    """Convenience: True if the school may send right now (trial left or licensed)."""
    status = get_status()
    return bool(status and status.get("allowed"))
