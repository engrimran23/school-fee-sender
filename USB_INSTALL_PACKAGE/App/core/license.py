import json
import hashlib
from datetime import date
from pathlib import Path

_SALT = "PAK-TURK-MAARIF-SECURE-SALT-2026"
LICENSE_FILE = Path(__file__).resolve().parent.parent / "license.lic"


def _expected_key(school_name):
    h = hashlib.sha256(f"{school_name}|{_SALT}".encode()).hexdigest()[:16].upper()
    return f"PTM-{h[:4]}-{h[4:8]}-{h[8:12]}-{h[12:16]}"


def _signature(lic):
    data = f"{lic['school_name']}|{lic['license_key']}|{lic['plan_type']}|{lic['expiry_date']}|{lic['admin_phone']}|{_SALT}"
    return hashlib.sha256(data.encode()).hexdigest()


def _save(lic):
    with open(LICENSE_FILE, 'w') as f:
        json.dump(lic, f, indent=2)


def renew_license(plan_type, transaction_ref, payer_name, amount_paid):
    """
    Activate/renew license after payment. Updates expiry, recomputes signature,
    appends payment record. Returns (ok, message).
    """
    from datetime import timedelta
    PLAN_DAYS = {'monthly': 30, 'yearly': 365, 'trial': 7}
    if plan_type not in PLAN_DAYS:
        return False, "Invalid plan type."
    if not transaction_ref.strip():
        return False, "Transaction reference is required."
    if not LICENSE_FILE.exists():
        return False, "license.lic not found."

    with open(LICENSE_FILE, 'r') as f:
        lic = json.load(f)

    new_expiry  = (date.today() + timedelta(days=PLAN_DAYS[plan_type])).isoformat()
    lic['plan_type']    = plan_type
    lic['expiry_date']  = new_expiry
    lic['status']       = 'active'
    lic['signature']    = _signature(lic)

    record = {
        'date':            date.today().isoformat(),
        'plan_type':       plan_type,
        'transaction_ref': transaction_ref.strip(),
        'payer_name':      payer_name.strip(),
        'amount_paid':     amount_paid.strip(),
        'new_expiry':      new_expiry,
    }
    lic.setdefault('payment_history', []).append(record)
    _save(lic)
    return True, f"License renewed. New expiry: {new_expiry}."


def _send_whatsapp_reminder(phone):
    try:
        from core.whatsapp_web_client import WhatsAppWebClient
        client = WhatsAppWebClient()
        client.send_text_message(phone, "Your system license expired. Renew to continue.")
        client.close()
    except Exception:
        pass


def validate_license():
    if not LICENSE_FILE.exists():
        print("\n" + "="*70)
        print("[ERROR] license.lic not found. Contact support to activate.")
        print("="*70 + "\n")
        return False

    with open(LICENSE_FILE, 'r') as f:
        lic = json.load(f)

    # Tamper check
    if lic.get('signature') != _signature(lic):
        print("\n" + "="*70)
        print("[ERROR] License file is invalid or tampered.")
        print("="*70 + "\n")
        return False

    # Key-to-school match
    if lic['license_key'] != _expected_key(lic['school_name']):
        print("\n" + "="*70)
        print("[ERROR] License key does not match school name.")
        print("="*70 + "\n")
        return False

    # Suspended
    if lic['status'] == 'suspended':
        print("\n" + "="*70)
        print("[ERROR] License SUSPENDED. Contact support to reactivate.")
        print("="*70 + "\n")
        return False

    # Expiry check (auto-expire)
    expiry = date.fromisoformat(lic['expiry_date'])
    today = date.today()

    if today > expiry or lic['status'] == 'expired':
        lic['status'] = 'expired'
        _save(lic)
        print("\n" + "="*70)
        print(f"[ERROR] License EXPIRED on {lic['expiry_date']}.")
        print("Sending WhatsApp reminder to admin...")
        print("="*70 + "\n")
        _send_whatsapp_reminder(lic['admin_phone'])
        return False

    days_left = (expiry - today).days
    plan_label = lic['plan_type'].upper()
    if days_left <= 7:
        print(f"[WARNING] {plan_label} license expires in {days_left} day(s) on {lic['expiry_date']}!")

    return True
