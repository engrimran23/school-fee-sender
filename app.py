"""License Server — the small cloud service.

Its ONLY jobs:
  1. Email register / login
  2. Count the 3 free trial messages
  3. Check / activate license keys
  4. SIGN every "allowed" answer so a fake server cannot fool the app

It does NOT store students, generate PDFs, or send WhatsApp — all of that stays
in the school app on the school's own PC.
"""
import json
from datetime import datetime, timedelta

from flask import (Flask, request, jsonify, render_template, redirect,
                   url_for, session, flash)
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

import config
from models import SessionLocal, School, License, init_db
from signing import sign

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
_tokens = URLSafeTimedSerializer(config.SECRET_KEY, salt="app-auth")

init_db()

PLAN_DAYS = {"monthly": 30, "yearly": 365, "trial": 7}


# ── helpers ──────────────────────────────────────────────────────────────────
def make_token(school_id: int) -> str:
    return _tokens.dumps({"sid": school_id})


def read_token(token: str):
    try:
        return _tokens.loads(token, max_age=config.TOKEN_MAX_AGE).get("sid")
    except (BadSignature, SignatureExpired, Exception):
        return None


def request_token():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    if request.is_json and request.get_json(silent=True):
        return (request.get_json(silent=True) or {}).get("token")
    return request.form.get("token")


def compute_status(db, school: School) -> dict:
    """The single source of truth: is this school allowed to send right now?"""
    now = datetime.utcnow()
    lic = (db.query(License)
             .filter(License.school_id == school.id, License.status == "active")
             .order_by(License.expiry_date.desc())
             .first())
    licensed = False
    license_expiry = None
    if lic:
        if lic.expiry_date and lic.expiry_date < now:
            lic.status = "expired"
            db.commit()
        else:
            licensed = True
            license_expiry = lic.expiry_date.isoformat() if lic.expiry_date else None

    trial_remaining = max(0, config.TRIAL_LIMIT - (school.trial_used or 0))
    return {
        "allowed": bool(licensed or trial_remaining > 0),
        "licensed": licensed,
        "trial_remaining": trial_remaining,
        "trial_limit": config.TRIAL_LIMIT,
        "license_expiry": license_expiry,
        "school_id": school.id,
        "email": school.email,
        "school_name": school.school_name or "",
        "timestamp": now.isoformat() + "Z",
    }


def signed_response(payload: dict, extra: dict = None):
    """Wrap an answer so the app can verify it really came from THIS server.

    `signed_data` is the EXACT string that was signed — the app must verify the
    signature over this string, then parse it as JSON (avoids re-serialization
    mismatch)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    body = {"signed_data": canonical, "signature": sign(canonical)}
    if extra:
        body.update(extra)
    return jsonify(body)


def _activate_key(db, school: School, key: str):
    """Shared license-activation logic. Returns (ok, message)."""
    lic = db.query(License).filter(License.key == key).first()
    if not lic:
        return False, "License key not found."
    if lic.school_id and lic.school_id != school.id:
        return False, "License already used by another account."
    if lic.status == "suspended":
        return False, "License is suspended."
    lic.school_id = school.id
    lic.status = "active"
    lic.activated_at = datetime.utcnow()
    lic.expiry_date = datetime.utcnow() + timedelta(days=PLAN_DAYS.get(lic.plan, 365))
    db.commit()
    return True, "License activated successfully!"


# ── API (used by the school app) ─────────────────────────────────────────────
@app.post("/api/register")
def api_register():
    data = request.get_json(force=True, silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    school_name = (data.get("school_name") or "").strip()
    if not email or not password:
        return jsonify({"error": "email and password required"}), 400

    db = SessionLocal()
    try:
        if db.query(School).filter(School.email == email).first():
            return jsonify({"error": "email already registered"}), 409
        school = School(email=email,
                        password_hash=generate_password_hash(password),
                        school_name=school_name)
        db.add(school)
        db.commit()
        db.refresh(school)
        return signed_response(compute_status(db, school),
                               {"token": make_token(school.id)})
    finally:
        db.close()


@app.post("/api/login")
def api_login():
    data = request.get_json(force=True, silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    db = SessionLocal()
    try:
        school = db.query(School).filter(School.email == email).first()
        if not school or not check_password_hash(school.password_hash, password):
            return jsonify({"error": "invalid email or password"}), 401
        return signed_response(compute_status(db, school),
                               {"token": make_token(school.id)})
    finally:
        db.close()


@app.route("/api/status", methods=["GET", "POST"])
def api_status():
    sid = read_token(request_token() or "")
    if not sid:
        return jsonify({"error": "invalid or missing token"}), 401
    db = SessionLocal()
    try:
        school = db.get(School, sid)
        if not school:
            return jsonify({"error": "account not found"}), 404
        return signed_response(compute_status(db, school))
    finally:
        db.close()


@app.post("/api/use-trial")
def api_use_trial():
    """App reports it sent one trial message. Server increments (capped) — only
    if the school is NOT licensed and still has trial left."""
    sid = read_token(request_token() or "")
    if not sid:
        return jsonify({"error": "invalid or missing token"}), 401
    db = SessionLocal()
    try:
        school = db.get(School, sid)
        if not school:
            return jsonify({"error": "account not found"}), 404
        status = compute_status(db, school)
        if not status["licensed"] and status["trial_remaining"] > 0:
            school.trial_used = (school.trial_used or 0) + 1
            db.commit()
        return signed_response(compute_status(db, school))
    finally:
        db.close()


@app.post("/api/activate-license")
def api_activate_license():
    sid = read_token(request_token() or "")
    if not sid:
        return jsonify({"error": "invalid or missing token"}), 401
    data = request.get_json(force=True, silent=True) or {}
    key = (data.get("license_key") or "").strip().upper()
    db = SessionLocal()
    try:
        school = db.get(School, sid)
        if not school:
            return jsonify({"error": "account not found"}), 404
        ok, msg = _activate_key(db, school, key)
        if not ok:
            return jsonify({"error": msg}), 400
        return signed_response(compute_status(db, school), {"message": msg})
    finally:
        db.close()


# ── Web pages (the public "one link" to register in a browser) ───────────────
@app.get("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def web_register():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        school_name = (request.form.get("school_name") or "").strip()
        if not email or not password:
            flash("Email and password are required.")
            return redirect(url_for("web_register"))
        db = SessionLocal()
        try:
            if db.query(School).filter(School.email == email).first():
                flash("That email is already registered. Please log in.")
                return redirect(url_for("web_login"))
            school = School(email=email,
                            password_hash=generate_password_hash(password),
                            school_name=school_name)
            db.add(school)
            db.commit()
            db.refresh(school)
            session["sid"] = school.id
            return redirect(url_for("web_dashboard"))
        finally:
            db.close()
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def web_login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        db = SessionLocal()
        try:
            school = db.query(School).filter(School.email == email).first()
            if not school or not check_password_hash(school.password_hash, password):
                flash("Invalid email or password.")
                return redirect(url_for("web_login"))
            session["sid"] = school.id
            return redirect(url_for("web_dashboard"))
        finally:
            db.close()
    return render_template("login.html")


@app.get("/logout")
def web_logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/dashboard", methods=["GET", "POST"])
def web_dashboard():
    sid = session.get("sid")
    if not sid:
        return redirect(url_for("web_login"))
    db = SessionLocal()
    try:
        school = db.get(School, sid)
        if not school:
            session.clear()
            return redirect(url_for("web_login"))
        if request.method == "POST":
            key = (request.form.get("license_key") or "").strip().upper()
            _, msg = _activate_key(db, school, key)
            flash(msg)
            return redirect(url_for("web_dashboard"))
        return render_template("dashboard.html",
                               status=compute_status(db, school), school=school)
    finally:
        db.close()


@app.get("/health")
def health():
    return {"ok": True}


if __name__ == "__main__":
    import os
    port = int(os.getenv("PORT", "5000"))
    print(f"\nLicense Server running at http://localhost:{port}\n")
    app.run(host="0.0.0.0", port=port, debug=True)
