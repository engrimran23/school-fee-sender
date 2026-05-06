#!/usr/bin/env python3
"""Generate a PAK TURK MAARIF license file (license.lic)."""

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

_SALT = "PAK-TURK-MAARIF-SECURE-SALT-2026"
OUTPUT_FILE = Path(__file__).resolve().parent.parent / "license.lic"

PLAN_DAYS = {'monthly': 30, 'yearly': 365, 'trial': 7}

print("=" * 55)
print("   PAK TURK License Key Generator")
print("=" * 55)

school_name  = input("\nEnter school name: ").strip()
admin_phone  = input("Admin WhatsApp number (e.g. +923001234567): ").strip()

print("\nPlan type options: monthly / yearly / trial")
plan_type = input("Enter plan type: ").strip().lower()
while plan_type not in PLAN_DAYS:
    plan_type = input("  Invalid. Enter monthly / yearly / trial: ").strip().lower()

expiry_date = (date.today() + timedelta(days=PLAN_DAYS[plan_type])).isoformat()

# Generate PTM key
h = hashlib.sha256(f"{school_name}|{_SALT}".encode()).hexdigest()[:16].upper()
license_key = f"PTM-{h[:4]}-{h[4:8]}-{h[8:12]}-{h[12:16]}"

# Signature (covers identity fields only — not support/payment info)
sig_data  = f"{school_name}|{license_key}|{plan_type}|{expiry_date}|{admin_phone}|{_SALT}"
signature = hashlib.sha256(sig_data.encode()).hexdigest()

print("\n--- Support & Payment Details (shown to school in renewal modal) ---")
support_phone  = input("Support WhatsApp (e.g. +923001234567): ").strip()
support_email  = input("Support email: ").strip()
bank_name      = input("Bank name: ").strip()
account_number = input("Account number: ").strip()
account_title  = input("Account title: ").strip()
iban           = input("IBAN (optional): ").strip()
branch         = input("Branch name (optional): ").strip()
monthly_price  = input("Monthly subscription price (Rs.): ").strip()
yearly_price   = input("Yearly subscription price (Rs.): ").strip()

lic = {
    "school_name":    school_name,
    "license_key":    license_key,
    "plan_type":      plan_type,
    "expiry_date":    expiry_date,
    "status":         "active",
    "admin_phone":    admin_phone,
    "signature":      signature,
    "support": {
        "phone":          support_phone,
        "email":          support_email,
        "bank_name":      bank_name,
        "account_number": account_number,
        "account_title":  account_title,
        "iban":           iban,
        "branch":         branch,
        "monthly_price":  monthly_price,
        "yearly_price":   yearly_price,
    },
    "payment_history": [],
}

with open(OUTPUT_FILE, 'w') as f:
    json.dump(lic, f, indent=2)

print()
print(f"  School      : {school_name}")
print(f"  License Key : {license_key}")
print(f"  Plan        : {plan_type}  ({PLAN_DAYS[plan_type]} days)")
print(f"  Expires     : {expiry_date}")
print(f"  Status      : active")
print(f"  Saved to    : {OUTPUT_FILE}")
print()
input("Press Enter to close...")
