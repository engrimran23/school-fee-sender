"""Owner tool: create license keys to sell to schools.

  python generate_license.py            -> 1 yearly key
  python generate_license.py 10         -> 10 yearly keys
  python generate_license.py 5 monthly  -> 5 monthly keys

Keys start as 'unused'. A school activates one in the app/website, which ties it
to their account and starts the expiry clock.
"""
import sys
import secrets
import string

from models import SessionLocal, License, init_db


def gen_key() -> str:
    alphabet = string.ascii_uppercase + string.digits
    groups = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4)]
    return "PTM-" + "-".join(groups)


def main():
    init_db()
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    plan = sys.argv[2] if len(sys.argv) > 2 else "yearly"
    if plan not in ("monthly", "yearly", "trial"):
        print("Plan must be: monthly, yearly, or trial")
        return

    db = SessionLocal()
    keys = []
    try:
        for _ in range(count):
            key = gen_key()
            db.add(License(key=key, plan=plan, status="unused"))
            keys.append(key)
        db.commit()
    finally:
        db.close()

    print(f"Generated {count} {plan} license key(s):")
    for key in keys:
        print("  ", key)


if __name__ == "__main__":
    main()
