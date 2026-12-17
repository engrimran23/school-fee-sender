"""
School Fee Sender — Web Dashboard
Run: python dashboard/app.py
Open: http://localhost:5000
"""
import sys, os, uuid as _uuid, json, threading, time, hashlib, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify, Response, session
from functools import wraps
from pathlib import Path
from datetime import datetime
import sqlite3, shutil, io

from config.settings import settings
from core.school_profile import SchoolProfile
from core.challan_generator import ChallanGenerator
from core.file_parser import FileParser
from core.validator import Validator
from database.models import init_db, upgrade_db
from database.db_manager import DatabaseManager
from core import license_client

app = Flask(__name__)
app.secret_key = os.getenv('DASHBOARD_SECRET', 'school-fee-dashboard-2026')
app.config['TEMPLATES_AUTO_RELOAD'] = True

# ── Owner admin PIN protection ─────────────────────────────────────────────────

def _check_admin_pin(pin):
    correct = os.getenv('ADMIN_PIN', '1234')
    return hashlib.sha256(pin.encode()).hexdigest() == hashlib.sha256(correct.encode()).hexdigest()

def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('is_admin'):
            return redirect(url_for('admin_login', next=request.path))
        return f(*args, **kwargs)
    return decorated

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        pin = request.form.get('pin', '')
        if _check_admin_pin(pin):
            session['is_admin'] = True
            return redirect(request.args.get('next') or url_for('admin_page'))
        flash('Incorrect PIN. Try again.', 'danger')
    return render_template('admin_login.html')

@app.route('/admin/logout', methods=['POST'])
def admin_logout():
    session.pop('is_admin', None)
    flash('Logged out of owner panel.', 'info')
    return redirect(url_for('index'))

# ── License info helper ───────────────────────────────────────────────────────

_LICENSE_FILE = Path(__file__).resolve().parent.parent / 'license.lic'

def license_info():
    """Return license metadata dict for display. Never raises."""
    from datetime import date
    try:
        if not _LICENSE_FILE.exists():
            return {'status': 'not_found', 'plan_type': '-', 'expiry_date': '-', 'days_left': None,
                    'school_name': '', 'license_key': '', 'admin_phone': ''}
        data = json.loads(_LICENSE_FILE.read_text(encoding='utf-8'))
        expiry = date.fromisoformat(data['expiry_date'])
        today  = date.today()
        days_left = (expiry - today).days
        status = data.get('status', 'active')
        if status != 'suspended' and today > expiry:
            status = 'expired'
        sup = data.get('support', {})
        return {
            'status':          status,
            'plan_type':       data.get('plan_type', '-'),
            'expiry_date':     data['expiry_date'],
            'days_left':       days_left,
            'school_name':     data.get('school_name', ''),
            'license_key':     data.get('license_key', ''),
            'admin_phone':     data.get('admin_phone', ''),
            'support_phone':   sup.get('phone', ''),
            'support_email':   sup.get('email', ''),
            'bank_name':       sup.get('bank_name', ''),
            'account_number':  sup.get('account_number', ''),
            'account_title':   sup.get('account_title', ''),
            'iban':            sup.get('iban', ''),
            'branch':          sup.get('branch', ''),
            'monthly_price':   sup.get('monthly_price', ''),
            'yearly_price':    sup.get('yearly_price', ''),
            'payment_history': data.get('payment_history', []),
        }
    except Exception:
        return {'status': 'invalid', 'plan_type': '-', 'expiry_date': '-', 'days_left': None,
                'school_name': '', 'license_key': '', 'admin_phone': '',
                'support_phone': '', 'support_email': '', 'bank_name': '',
                'account_number': '', 'account_title': '', 'iban': '', 'branch': '',
                'monthly_price': '', 'yearly_price': '', 'payment_history': []}

# ── In-memory caches (avoid repeated disk / DB reads per request) ──────────────
_cache_lock            = threading.Lock()
_schools_cache         = {'data': None, 'ts': 0.0}   # TTL 60 s
_license_cache         = {'data': None, 'ts': 0.0}   # TTL 30 s
_CACHE_TTL_SCHOOLS     = 60
_CACHE_TTL_LICENSE     = 30


def _cached_license_info():
    with _cache_lock:
        if time.time() - _license_cache['ts'] < _CACHE_TTL_LICENSE and _license_cache['data']:
            return _license_cache['data']
    data = license_info()
    with _cache_lock:
        _license_cache['data'] = data
        _license_cache['ts']   = time.time()
    return data


def _invalidate_license_cache():
    with _cache_lock:
        _license_cache['ts'] = 0.0


def _is_license_allowed():
    """Return True if the school may send right now.

    Checks the new online account system first (license server), then falls
    back to the old local license.lic. Cloud deployments only have the online
    system; local USB installs only have the .lic file.
    """
    # Online system (new) — fast cached check
    online = _cached_account_status()
    if online and online.get('allowed'):
        return True
    # Local file system (legacy USB installs)
    lc = _cached_license_info()
    return lc.get('status') == 'active'


def _is_license_suspended():
    """Return True if the license is explicitly suspended (blocks sending)."""
    online = _cached_account_status()
    if online and online.get('reason') == 'suspended':
        return True
    lc = _cached_license_info()
    return lc.get('status') == 'suspended'


@app.context_processor
def inject_license():
    return {'license': _cached_license_info()}


# ── School account gate (email login + 3-message trial + license lock) ─────────
# Replaces the old local license.lic check. The app now asks the online License
# Server "am I allowed?" (trial left OR valid license) and verifies the signed
# answer via core/license_client.py.

_acct_status_cache = {'data': None, 'ts': 0.0}
_CACHE_TTL_ACCT = 20  # seconds — avoid a network call on every request

def _cached_account_status():
    with _cache_lock:
        if (time.time() - _acct_status_cache['ts'] < _CACHE_TTL_ACCT
                and _acct_status_cache['data'] is not None):
            return _acct_status_cache['data']
    data = license_client.get_status()
    with _cache_lock:
        _acct_status_cache['data'] = data
        _acct_status_cache['ts']   = time.time()
    return data

def _invalidate_account_status():
    with _cache_lock:
        _acct_status_cache['ts'] = 0.0

# Endpoints reachable WITHOUT a logged-in account.
_ACCOUNT_ENDPOINTS = {'account_login', 'account_register', 'account_logout',
                      'account_home', 'account_activate'}
# Endpoints still reachable while LOCKED (trial used, no license).
_LOCK_EXEMPT_ENDPOINTS = _ACCOUNT_ENDPOINTS | {'static', 'send_progress',
                                               'api_send_progress'}

@app.before_request
def _account_gate():
    ep   = request.endpoint or ''
    path = request.path or ''
    # Owner panels use their own PIN — never gate them. Allow static assets.
    if ep == 'static' or path.startswith('/admin') or path.startswith('/owner'):
        return
    if ep in _ACCOUNT_ENDPOINTS:
        return
    # 1) Must be signed in with an email account.
    if not license_client.is_logged_in():
        if path.startswith('/api/'):
            return jsonify({'error': 'login required'}), 401
        return redirect(url_for('account_login'))
    # 2) Signed in — enforce the trial/license lock.
    status  = _cached_account_status()
    allowed = bool(status and status.get('allowed'))
    if not allowed and ep not in _LOCK_EXEMPT_ENDPOINTS:
        if path.startswith('/api/'):
            return jsonify({'error': 'locked',
                            'reason': (status or {}).get('reason', 'trial_used')}), 402
        return redirect(url_for('account_home'))


@app.route('/account/register', methods=['GET', 'POST'])
def account_register():
    if license_client.is_logged_in():
        return redirect(url_for('index'))
    if request.method == 'POST':
        email       = request.form.get('email', '').strip().lower()
        password    = request.form.get('password', '')
        school_name = request.form.get('school_name', '').strip()
        if not email or not password:
            flash('Email and password are required.', 'danger')
            return redirect(url_for('account_register'))
        try:
            license_client.register(email, password, school_name)
            _invalidate_account_status()
            flash('Account created! You have 3 free messages to try.', 'success')
            return redirect(url_for('index'))
        except license_client.LicenseError as e:
            flash(str(e), 'danger')
    return render_template('account_register.html')


@app.route('/account/login', methods=['GET', 'POST'])
def account_login():
    if license_client.is_logged_in():
        return redirect(url_for('index'))
    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        try:
            license_client.login(email, password)
            _invalidate_account_status()
            return redirect(url_for('index'))
        except license_client.LicenseError as e:
            flash(str(e), 'danger')
    return render_template('account_login.html')


@app.route('/account/logout', methods=['GET', 'POST'])
def account_logout():
    license_client.logout()
    _invalidate_account_status()
    flash('Logged out.', 'info')
    return redirect(url_for('account_login'))


@app.route('/account')
def account_home():
    if not license_client.is_logged_in():
        return redirect(url_for('account_login'))
    return render_template('account_home.html', status=_cached_account_status())


@app.route('/account/activate', methods=['POST'])
def account_activate():
    key = request.form.get('license_key', '').strip().upper()
    try:
        license_client.activate_license(key)
        _invalidate_account_status()
        flash('License activated! Everything is unlocked.', 'success')
    except license_client.LicenseError as e:
        flash(str(e), 'danger')
    return redirect(url_for('account_home'))


SCHOOLS_DIR = Path('schools')

_MONTHS_SHORT = ['','JAN','FEB','MAR','APR','MAY','JUN',
                 'JUL','AUG','SEP','OCT','NOV','DEC']

def _make_challan_ref(roll_number, month, year):
    """Generate unique payment reference: PAY-{ROLL}-{MMMYY}  e.g. PAY-501-MAY26"""
    clean_roll = re.sub(r'[^A-Za-z0-9]', '', str(roll_number)).upper()
    m = _MONTHS_SHORT[month] if 1 <= (month or 0) <= 12 else f"M{month}"
    y = str(year)[-2:] if year else '??'
    return f"PAY-{clean_roll}-{m}{y}"
UPLOAD_DIR  = Path('data/input')
TEMP_DIR    = Path('data/input/.tmp')
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)

# ── Reminder helpers ──────────────────────────────────────────────────────────

REMINDERS_FILE = Path('data/reminder_settings.json')
_reminder_lock = threading.Lock()

_DEFAULT_REMINDERS = {
    'enabled': True,
    '3day': {
        'enabled': True,
        'message': 'Dear Parent, fee challan for {student_name} (Class {class}) is due on {due_date}. Outstanding amount: Rs. {amount}. Please pay on time to avoid late fee.'
    },
    'due': {
        'enabled': True,
        'message': 'Dear Parent, fee challan for {student_name} (Class {class}) is DUE TODAY ({due_date}). Outstanding: Rs. {amount}. Please pay today to avoid late fee.'
    },
    'overdue': {
        'enabled': True,
        'message': 'Dear Parent, fee challan for {student_name} (Class {class}) is OVERDUE since {due_date}. Outstanding: Rs. {amount}. Please pay immediately to avoid further penalty.'
    }
}

def _load_reminder_settings():
    if REMINDERS_FILE.exists():
        try:
            return json.loads(REMINDERS_FILE.read_text(encoding='utf-8'))
        except Exception:
            pass
    return _DEFAULT_REMINDERS.copy()

def _save_reminder_settings(s):
    REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    REMINDERS_FILE.write_text(json.dumps(s, indent=2), encoding='utf-8')

def _format_reminder_msg(template, student, fee_record):
    return template.format(
        student_name=student.name,
        **{'class': student.class_name},
        due_date=fee_record.due_date.strftime('%d-%b-%Y') if fee_record.due_date else '—',
        amount=f"{fee_record.outstanding_balance:,.0f}",
    )

def _reminder_loop():
    """Background thread — checks every hour for reminders to send."""
    import sqlite3 as _sq
    from datetime import date, timedelta
    time.sleep(300)   # Wait 5 min after startup before first check
    while True:
        try:
            settings_r = _load_reminder_settings()
            if not settings_r.get('enabled'):
                time.sleep(3600)
                continue

            today = date.today()
            in3   = today + timedelta(days=3)

            # Collect all school DB paths (multi-tenant) + legacy shared DB
            all_dbs = _all_school_db_paths()
            legacy  = settings.DATABASE_URL.replace('sqlite:///', '')
            if not os.path.isabs(legacy):
                legacy = str(settings.BASE_DIR / legacy)
            if os.path.exists(legacy) and legacy not in all_dbs:
                all_dbs.append(legacy)

            for _db_path in all_dbs:
              try:
                conn = _sq.connect(_db_path)
                today = date.today()
                in3   = today + timedelta(days=3)

            # Fetch unpaid fee records with student phone
            rows = conn.execute("""
                SELECT f.id, f.student_id, f.outstanding_balance, f.due_date,
                       s.name, s.class_name, s.parent_phone
                FROM fee_records f
                JOIN students s ON s.id = f.student_id
                WHERE f.status != 'paid' AND f.outstanding_balance > 0
            """).fetchall()

            # Already sent reminders
            sent = set(conn.execute(
                "SELECT fee_record_id || '|' || reminder_type FROM reminder_logs WHERE status='sent'"
            ).fetchall())
            sent = {r[0] for r in sent}
            conn.close()

            client = None  # shared singleton, fetched lazily via get_wa_client()

            for (fid, sid, balance, due_str, sname, sclass, phone) in rows:
                if not due_str:
                    continue
                try:
                    due = date.fromisoformat(due_str[:10])
                except Exception:
                    continue
                days_left = (due - today).days

                to_send = []
                if days_left == 3 and settings_r.get('3day', {}).get('enabled') and f"{fid}|3day" not in sent:
                    to_send.append(('3day', settings_r['3day']['message']))
                if days_left == 0 and settings_r.get('due', {}).get('enabled') and f"{fid}|due" not in sent:
                    to_send.append(('due', settings_r['due']['message']))
                if days_left < 0 and settings_r.get('overdue', {}).get('enabled') and f"{fid}|overdue" not in sent:
                    to_send.append(('overdue', settings_r['overdue']['message']))

                for (rtype, template) in to_send:
                    msg = template.format(
                        student_name=sname,
                        **{'class': sclass},
                        due_date=due.strftime('%d-%b-%Y'),
                        amount=f"{balance:,.0f}",
                    )
                    status = 'failed'
                    try:
                        if client is None:
                            # Reuse the app-wide shared Chrome/WhatsApp session
                            # instead of spawning a second client on the same
                            # profile dir — two clients on one profile caused the
                            # lock conflicts that broke both reminders and the
                            # admin reconnect.
                            client = get_wa_client()
                        # retry_with_backoff validates the session before each
                        # send and auto-recovers (re-launch Chrome + restore the
                        # saved session) if the browser was closed/crashed
                        # mid-batch — so one dead browser no longer fails every
                        # remaining parent in the run.
                        result = client.retry_with_backoff(phone, message=msg)
                        status = 'sent' if result.get('success') else 'failed'
                    except Exception:
                        status = 'failed'

                    # Log to DB
                    try:
                        conn2 = _sq.connect(_db_path)
                        conn2.execute(
                            "INSERT OR IGNORE INTO reminder_logs (student_id, fee_record_id, reminder_type, phone_number, status, sent_at) VALUES (?,?,?,?,?,?)",
                            (sid, fid, rtype, phone, status, datetime.now().isoformat())
                        )
                        conn2.commit()
                        conn2.close()
                    except Exception:
                        pass

              except Exception:
                pass
              finally:
                try: conn.close()
                except Exception: pass

        except Exception:
            pass
        time.sleep(3600)   # Check every hour

threading.Thread(target=_reminder_loop, daemon=True).start()

# ── License Expiry Alert ───────────────────────────────────────────────────────

_LICENSE_ALERTS_FILE = Path('data/license_alerts.json')

def _load_license_alerts():
    if _LICENSE_ALERTS_FILE.exists():
        try:
            return json.loads(_LICENSE_ALERTS_FILE.read_text(encoding='utf-8'))
        except Exception:
            pass
    return {}

def _save_license_alerts(data):
    _LICENSE_ALERTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _LICENSE_ALERTS_FILE.write_text(json.dumps(data, indent=2), encoding='utf-8')

def _license_alert_loop():
    """Background thread — checks license expiry daily and sends WhatsApp alerts."""
    from datetime import date
    time.sleep(120)   # wait 2 minutes after startup
    while True:
        try:
            lc = license_info()
            if lc.get('status') not in ('active',):
                time.sleep(86400)
                continue

            days_left = lc.get('days_left')
            if days_left is None:
                time.sleep(86400)
                continue

            expiry_date  = lc.get('expiry_date', '')
            school_name  = lc.get('school_name', 'School')
            admin_phone  = lc.get('admin_phone', '')
            owner_phone  = lc.get('support_phone', '') or admin_phone
            bank_name    = lc.get('bank_name', '')
            account_num  = lc.get('account_number', '')
            account_title= lc.get('account_title', '')
            iban         = lc.get('iban', '')
            monthly_price= lc.get('monthly_price', '5000')
            yearly_price = lc.get('yearly_price', '50000')

            today_str = date.today().isoformat()
            alerts    = _load_license_alerts()

            # Alert at 7, 3, 1 days before expiry
            for threshold in [7, 3, 1]:
                if days_left <= threshold:
                    alert_key = f"{expiry_date}|{threshold}day"
                    if alert_key not in alerts:
                        # Message to SCHOOL
                        school_msg = (
                            f"*Fee Sender — License Expiry Alert*\n\n"
                            f"Dear {school_name},\n\n"
                            f"Your license expires in *{days_left} day(s)* on *{expiry_date}*.\n\n"
                            f"To renew and continue sending fee challans:\n"
                            f"*Payment Details:*\n"
                            f"Bank       : {bank_name}\n"
                            f"Account No : {account_num}\n"
                            f"Title      : {account_title}\n"
                            f"IBAN       : {iban}\n\n"
                            f"Monthly : Rs. {monthly_price}\n"
                            f"Yearly  : Rs. {yearly_price}\n\n"
                            f"After payment send screenshot to: {owner_phone}\n"
                            f"Your license will be renewed within 24 hours."
                        )
                        # Message to OWNER
                        owner_msg = (
                            f"*License Expiry Alert — Action Required*\n\n"
                            f"School  : {school_name}\n"
                            f"Expires : {expiry_date} (*{days_left} day(s) left*)\n\n"
                            f"Contact school to collect renewal payment.\n"
                            f"Admin Phone: {admin_phone}"
                        )

                        try:
                            client = get_wa_client()
                            # Send to school
                            if admin_phone:
                                client.send_text_message(admin_phone, school_msg)
                            # Send to owner (if different number)
                            if owner_phone and owner_phone != admin_phone:
                                client.send_text_message(owner_phone, owner_msg)
                        except Exception:
                            pass

                        # Mark alert as sent
                        alerts[alert_key] = today_str
                        _save_license_alerts(alerts)
                        break   # Only send one alert per day

            # Also alert when already expired
            if days_left < 0:
                alert_key = f"{expiry_date}|expired"
                if alert_key not in alerts:
                    expired_msg = (
                        f"*Fee Sender — License EXPIRED*\n\n"
                        f"Dear {school_name},\n\n"
                        f"Your license expired on *{expiry_date}*.\n"
                        f"Fee challan sending is now *disabled*.\n\n"
                        f"To renew immediately:\n"
                        f"Bank       : {bank_name}\n"
                        f"Account No : {account_num}\n"
                        f"Title      : {account_title}\n"
                        f"Monthly : Rs. {monthly_price} | Yearly : Rs. {yearly_price}\n\n"
                        f"Send payment screenshot to {owner_phone} for instant renewal."
                    )
                    try:
                        client = get_wa_client()
                        if admin_phone:
                            client.send_text_message(admin_phone, expired_msg)
                        if owner_phone and owner_phone != admin_phone:
                            owner_expired = (
                                f"*LICENSE EXPIRED — {school_name}*\n"
                                f"Expired: {expiry_date}\n"
                                f"Admin: {admin_phone}\n"
                                f"Collect payment and renew immediately."
                            )
                            client.send_text_message(owner_phone, owner_expired)
                    except Exception:
                        pass
                    alerts[alert_key] = today_str
                    _save_license_alerts(alerts)

        except Exception:
            pass

        time.sleep(86400)   # check once every 24 hours

threading.Thread(target=_license_alert_loop, daemon=True).start()

# ── Auto Payment Screenshot Monitor ──────────────────────────────────────────

def _payment_monitor_loop():
    """
    Background thread — every 10 minutes, scan WhatsApp for incoming images
    from parents who have unpaid fees. When a screenshot is detected,
    automatically mark their fee as paid and stop all future reminders.
    """
    time.sleep(120)   # Wait 2 min after startup before first scan
    while True:
        try:
            db_url = settings.DATABASE_URL.replace('sqlite:///', '')
            if not os.path.isabs(db_url):
                db_url = str(settings.BASE_DIR / db_url)

            conn = sqlite3.connect(db_url, timeout=5)

            # Get all parent phones + unpaid fee records with reference codes
            rows = conn.execute("""
                SELECT s.parent_phone, s.id, s.name,
                       f.id, f.total_amount, f.month, f.year,
                       COALESCE(f.challan_ref,'') as challan_ref
                FROM fee_records f
                JOIN students s ON s.id = f.student_id
                WHERE f.status != 'paid' AND f.outstanding_balance > 0
                  AND s.parent_phone IS NOT NULL AND s.parent_phone != ''
                ORDER BY f.year DESC, f.month DESC
            """).fetchall()
            conn.close()

            if not rows:
                time.sleep(600)
                continue

            # Build lookup maps
            parent_phones  = {r[0] for r in rows}
            # phone → (fee_id, total_amount, month, year)
            phone_fee_map  = {}
            # challan_ref → (fee_id, total_amount, phone, student_id, student_name)
            ref_fee_map    = {}
            for r in rows:
                phone, sid, sname, fid, amt, month, year, ref = r
                if phone not in phone_fee_map:
                    phone_fee_map[phone] = (fid, amt, month, year, sid, sname)
                if ref:
                    ref_fee_map[ref.upper()] = (fid, amt, phone, sid, sname, month, year)

            # Use the shared WhatsApp client to scan
            try:
                client = get_wa_client()
                # Screenshot detection (image messages)
                screenshot_phones = client.scan_payment_screenshots(parent_phones)
                # Text reply detection (reference code or payment keywords)
                text_matches = client.scan_payment_text_replies(
                    parent_phones, set(ref_fee_map.keys())
                )
            except Exception:
                time.sleep(600)
                continue

            # Merge: screenshot phones + text-matched phones/refs
            phones_to_mark = set(screenshot_phones)
            ref_to_mark    = {}   # ref → fee data (exact match via reference code)

            for match in text_matches:
                if match.get('type') == 'ref':
                    ref = match['ref'].upper()
                    if ref in ref_fee_map:
                        ref_to_mark[ref] = ref_fee_map[ref]
                elif match.get('type') == 'keyword':
                    phones_to_mark.add(match['phone'])

            if not phones_to_mark and not ref_to_mark:
                time.sleep(600)
                continue

            # Mark fees as paid
            conn = sqlite3.connect(db_url, timeout=5)

            # Exact matches via reference code (highest confidence)
            for ref, (fid, amt, phone, sid, sname, month, year) in ref_to_mark.items():
                try:
                    conn.execute(
                        "UPDATE fee_records SET status='paid', outstanding_balance=0 WHERE id=?",
                        (fid,)
                    )
                    conn.execute("""
                        INSERT INTO payment_history
                            (student_id, fee_record_id, amount_paid, payment_date, payment_method)
                        VALUES (?,?,?,?,?)
                    """, (sid, fid, amt, datetime.now().isoformat(),
                          f'Auto-Detected (Ref: {ref})'))
                    conn.commit()
                    month_name = _MONTHS_SHORT[month] if 1 <= (month or 0) <= 12 else str(month)
                    confirm_msg = (
                        f"✅ *Fee Payment Confirmed*\n\n"
                        f"Dear Parent,\n\n"
                        f"Your payment for *{sname}* — "
                        f"*{month_name} {year}* fee is marked as *PAID*.\n"
                        f"Reference: {ref}\n\n"
                        f"No further reminders will be sent. Thank you! 🎉"
                    )
                    try:
                        client.send_text_message(phone, confirm_msg)
                    except Exception:
                        pass
                except Exception:
                    conn.rollback()

            # Screenshot / keyword matches (match by phone → most recent unpaid fee)
            for phone in phones_to_mark:
                if phone in {v[2] for v in ref_to_mark.values()}:
                    continue  # already handled above
                try:
                    fee_row = conn.execute("""
                        SELECT f.id, f.total_amount, f.month, f.year,
                               s.id, s.name, COALESCE(f.challan_ref,'')
                        FROM fee_records f
                        JOIN students s ON s.id = f.student_id
                        WHERE s.parent_phone = ?
                          AND f.status != 'paid' AND f.outstanding_balance > 0
                        ORDER BY f.year DESC, f.month DESC LIMIT 1
                    """, (phone,)).fetchone()
                    if not fee_row:
                        continue
                    fid, amt, month, year, sid, sname, ref = fee_row
                    conn.execute(
                        "UPDATE fee_records SET status='paid', outstanding_balance=0 WHERE id=?",
                        (fid,)
                    )
                    conn.execute("""
                        INSERT INTO payment_history
                            (student_id, fee_record_id, amount_paid, payment_date, payment_method)
                        VALUES (?,?,?,?,?)
                    """, (sid, fid, amt, datetime.now().isoformat(),
                          'Auto-Detected (Screenshot/Message)'))
                    conn.commit()
                    month_name = _MONTHS_SHORT[month] if 1 <= (month or 0) <= 12 else str(month)
                    confirm_msg = (
                        f"✅ *Fee Payment Confirmed*\n\n"
                        f"Dear Parent,\n\n"
                        f"Your payment for *{sname}* — "
                        f"*{month_name} {year}* fee is marked as *PAID*.\n\n"
                        f"No further reminders will be sent. Thank you! 🎉"
                    )
                    try:
                        client.send_text_message(phone, confirm_msg)
                    except Exception:
                        pass
                except Exception:
                    conn.rollback()

            conn.close()

        except Exception:
            pass

        time.sleep(600)

threading.Thread(target=_payment_monitor_loop, daemon=True).start()

# ── Persistent WhatsApp Client ────────────────────────────────────────────────
# Per-school WhatsApp client pool — each school gets their own Chrome instance
# keyed by their email address. Sessions are stored in whatsapp_session/{hash}/.

_wa_clients: dict = {}       # {email: WhatsAppWebClient}
_wa_client_lock = threading.Lock()

def get_wa_client(email=None):
    """Return the WhatsApp client for this school, creating it if needed.
    Does NOT auto-login — the school must scan QR from their dashboard."""
    if email is None:
        email = current_user_email()
    if not email:
        raise RuntimeError('Not logged in — cannot get WhatsApp client.')

    from core.whatsapp_web_client import WhatsAppWebClient
    with _wa_client_lock:
        if email not in _wa_clients:
            client = WhatsAppWebClient(visible=False, session_id=email)
            client._persistent = True
            _wa_clients[email] = client

        client = _wa_clients[email]

    # Ensure Chrome is started (but don't block waiting for QR)
    if client.driver is None:
        client.initialize_driver()
        # Try to restore session from saved cookies (non-blocking, 20s max)
        try:
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.common.by import By
            client.driver.get("https://web.whatsapp.com")
            WebDriverWait(client.driver, 20).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "div[aria-label='Chat list']"))
            )
            client.is_logged_in = True
        except Exception:
            client.is_logged_in = False  # needs QR scan

    return client

def release_wa_client(email=None):
    """Close and remove the WhatsApp client for this school."""
    if email is None:
        email = current_user_email()
    with _wa_client_lock:
        client = _wa_clients.pop(email, None)
        if client:
            try:
                client.close()
            except Exception:
                pass

def _send_owner_report(stats, dry_run=False):
    """Send a WhatsApp summary report to the owner after every batch send."""
    try:
        lc = license_info()
        owner_phone = lc.get('support_phone') or lc.get('admin_phone', '')
        if not owner_phone:
            return

        school_name = lc.get('school_name', 'School')
        now = datetime.now().strftime('%d-%b-%Y %I:%M %p')
        file_name = stats.get('file_name', '')

        if stats.get('status') == 'error':
            msg = (
                f"*Fee Sender — Send FAILED*\n"
                f"School : {school_name}\n"
                f"File   : {file_name}\n"
                f"Time   : {now}\n"
                f"Error  : {stats.get('error', 'Unknown error')}\n"
                f"*Action required: check dashboard history.*"
            )
        else:
            mode   = '[DRY RUN] ' if dry_run else ''
            sent   = stats.get('sent', 0)
            failed = stats.get('failed', 0)
            skip_p = stats.get('skipped_paid', 0)
            skip_d = stats.get('skipped_dup', 0)
            total  = stats.get('total', 0)

            status_icon = '✅' if failed == 0 else '⚠️'
            msg = (
                f"*{mode}Fee Sender Report {status_icon}*\n"
                f"School  : {school_name}\n"
                f"File    : {file_name}\n"
                f"Time    : {now}\n"
                f"─────────────────\n"
                f"Total   : {total} students\n"
                f"Sent ✓  : {sent}\n"
                f"Failed ✗: {failed}\n"
                f"Skipped : {skip_p} (paid) | {skip_d} (duplicate)\n"
                f"─────────────────\n"
                f"{'All challans sent successfully!' if failed == 0 else f'{failed} challan(s) failed — check History to retry.'}"
            )

        client = get_wa_client()
        client.send_text_message(owner_phone, msg)
    except Exception:
        pass   # Never block the send process due to report failure

# ── Scheduler helpers ─────────────────────────────────────────────────────────

SCHEDULES_FILE = Path('data/schedules.json')
_sched_lock    = threading.Lock()

def _load_schedules():
    if SCHEDULES_FILE.exists():
        try:
            return json.loads(SCHEDULES_FILE.read_text(encoding='utf-8'))
        except Exception:
            return []
    return []

def _save_schedules(schedules):
    SCHEDULES_FILE.parent.mkdir(parents=True, exist_ok=True)
    SCHEDULES_FILE.write_text(json.dumps(schedules, indent=2), encoding='utf-8')

def _next_run_dt(day, hour, minute):
    """Return next datetime when this schedule should fire."""
    now = datetime.now()
    for delta_months in range(0, 3):
        month = ((now.month - 1 + delta_months) % 12) + 1
        year  = now.year + ((now.month - 1 + delta_months) // 12)
        import calendar
        max_day = calendar.monthrange(year, month)[1]
        d = min(day, max_day)
        candidate = now.replace(year=year, month=month, day=d,
                                hour=hour, minute=minute, second=0, microsecond=0)
        if candidate > now:
            return candidate
    return now

def _next_run_str(day, hour, minute):
    return _next_run_dt(day, hour, minute).strftime('%Y-%m-%d %H:%M')

def _execute_schedule(s, dry_run=False):
    """Run a scheduled send. Returns result string."""
    sid       = s.get('school_id', 'default')
    file_name = s.get('file_name', '')
    file_path = UPLOAD_DIR / file_name
    if not file_path.exists():
        return f"File not found: {file_name}"
    try:
        from main import SchoolFeeSender
        profiles = SchoolProfile.load_all(str(SCHOOLS_DIR))
        profile  = profiles.get(sid)
        original_init = ChallanGenerator.__init__
        def _patched(self, format_type='pdf', school_profile=None):
            original_init(self, format_type=format_type, school_profile=profile)
        ChallanGenerator.__init__ = _patched
        try:
            sender = SchoolFeeSender(dry_run=dry_run)
            sender.process_file(str(file_path))
            st = sender.stats
            prefix = '[DRY RUN] ' if dry_run else ''
            return f"{prefix}Sent: {st['sent_success']}  Failed: {st['sent_failed']}  Skipped: {st['skipped_paid']}"
        finally:
            ChallanGenerator.__init__ = original_init
    except Exception as e:
        return f"Error: {e}"

def _scheduler_loop():
    """Background thread — checks every 60 s whether any schedule is due."""
    time.sleep(10)   # let Flask fully start first
    while True:
        try:
            with _sched_lock:
                schedules = _load_schedules()
                changed   = False
                now       = datetime.now()
                for s in schedules:
                    if not s.get('enabled'):
                        continue
                    nxt = s.get('next_run', '')
                    if not nxt:
                        continue
                    if now >= datetime.strptime(nxt, '%Y-%m-%d %H:%M'):
                        result = _execute_schedule(s)
                        s['last_run']    = now.strftime('%Y-%m-%d %H:%M')
                        s['last_status'] = result
                        s['run_count']   = s.get('run_count', 0) + 1
                        s['next_run']    = _next_run_str(s['day'], s['hour'], s['minute'])
                        changed = True
                if changed:
                    _save_schedules(schedules)
        except Exception:
            pass
        time.sleep(60)

threading.Thread(target=_scheduler_loop, daemon=True).start()

# ── Startup ───────────────────────────────────────────────────────────────────
init_db()
upgrade_db()
settings.create_directories()

# Set WAL mode once at startup — allows reads while writing, no per-request lock
try:
    _db_url = settings.DATABASE_URL.replace('sqlite:///', '')
    if not os.path.isabs(_db_url):
        _db_url = str(settings.BASE_DIR / _db_url)
    _c = sqlite3.connect(_db_url)
    _c.execute("PRAGMA journal_mode=WAL")
    _c.close()
except Exception:
    pass

# ── Helpers ───────────────────────────────────────────────────────────────────

def current_user_email():
    """Return email of the logged-in school, or '' if not in a request context."""
    try:
        status = _cached_account_status()
        return (status or {}).get('email', '') or ''
    except Exception:
        return ''

_school_db_initialized: set = set()
_school_db_lock = threading.Lock()

def _get_school_db_path(email: str):
    """Return the SQLite file path for this school's private database."""
    import hashlib
    h = hashlib.md5(email.lower().strip().encode()).hexdigest()[:16]
    db_dir = settings.BASE_DIR / 'database' / 'schools' / h
    db_dir.mkdir(parents=True, exist_ok=True)
    return str(db_dir / 'school_fees.db')

def _ensure_school_db(db_path: str):
    """Initialise schema for a new school DB (idempotent, runs once per path)."""
    with _school_db_lock:
        if db_path in _school_db_initialized:
            return
        try:
            from sqlalchemy import create_engine
            from database.models import Base
            engine = create_engine(f'sqlite:///{db_path}', echo=False,
                                   connect_args={'check_same_thread': False})
            Base.metadata.create_all(engine)
            engine.dispose()
        except Exception as e:
            pass
        _school_db_initialized.add(db_path)

def get_db(email=None):
    """Return a SQLite connection routed to the school's own database."""
    if email is None:
        email = current_user_email()
    if email:
        db_path = _get_school_db_path(email)
        _ensure_school_db(db_path)
    else:
        db_url = settings.DATABASE_URL.replace('sqlite:///', '')
        if not os.path.isabs(db_url):
            db_url = str(settings.BASE_DIR / db_url)
        db_path = db_url
    conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def get_db_manager(email=None):
    """Return a DatabaseManager connected to the current school's database."""
    if email is None:
        email = current_user_email()
    if email:
        db_path = _get_school_db_path(email)
        _ensure_school_db(db_path)
        return DatabaseManager(db_path=db_path)
    return DatabaseManager()

def _all_school_db_paths():
    """Return list of (email_hash, db_path) for every registered school DB."""
    schools_dir = settings.BASE_DIR / 'database' / 'schools'
    if not schools_dir.exists():
        return []
    result = []
    for d in schools_dir.iterdir():
        if d.is_dir():
            db_path = str(d / 'school_fees.db')
            if Path(db_path).exists():
                result.append(db_path)
    return result

def all_schools():
    with _cache_lock:
        if time.time() - _schools_cache['ts'] < _CACHE_TTL_SCHOOLS and _schools_cache['data']:
            return _schools_cache['data']
    profiles = SchoolProfile.load_all(str(SCHOOLS_DIR))
    if not profiles:
        p = SchoolProfile.from_settings(settings)
        p.save(str(SCHOOLS_DIR / 'default' / 'profile.yaml'))
        profiles = {'default': p}
    with _cache_lock:
        _schools_cache['data'] = profiles
        _schools_cache['ts']   = time.time()
    return profiles


def _invalidate_schools_cache():
    with _cache_lock:
        _schools_cache['ts'] = 0.0


def db_stats():
    """All stats in a single DB round-trip."""
    conn = get_db()
    now  = datetime.now().strftime('%Y-%m')
    row  = conn.execute("""
        SELECT
          (SELECT COUNT(*) FROM students)                                              AS total_students,
          (SELECT COUNT(*) FROM sent_messages
            WHERE status='sent' AND strftime('%Y-%m', created_at)=?)                  AS sent_this_month,
          (SELECT COUNT(*) FROM sent_messages WHERE status='failed')                  AS failed_total,
          (SELECT COALESCE(SUM(total_amount),0) FROM fee_records)                     AS total_fees,
          (SELECT COALESCE(SUM(outstanding_balance),0)
            FROM fee_records WHERE status!='paid')                                    AS pending_fees
    """, (now,)).fetchone()
    conn.close()
    cols = ['total_students','sent_this_month','failed_total','total_fees','pending_fees']
    return dict(zip(cols, row))

# ── Routes ────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html', stats=db_stats())

@app.route('/mobile')
def mobile_dashboard():
    return render_template('mobile_index.html', stats=db_stats())

@app.route('/app')
def app_dashboard():
    return render_template('app_index.html', stats=db_stats())

@app.route('/install')
def install_page():
    return render_template('install.html')

@app.route('/license')
def license_page():
    from datetime import date, timedelta
    lc = license_info()
    # Also fetch the online account status (new license system)
    online = _cached_account_status() or {}
    PLAN_DAYS = {'monthly': 30, 'yearly': 365, 'trial': 7}
    # If no local license, derive display values from the online status
    if lc['status'] in ('not_found', 'invalid') and online.get('licensed'):
        expiry_str = (online.get('license_expiry') or '')[:10]
        try:
            expiry_date = date.fromisoformat(expiry_str)
            days_left   = (expiry_date - date.today()).days
        except Exception:
            expiry_date = None
            days_left   = 0
        lc = {
            'status':        'active',
            'plan_type':     'yearly',
            'expiry_date':   expiry_str,
            'days_left':     max(0, days_left),
            'school_name':   online.get('school_name', ''),
            'license_key':   '',
            'admin_phone':   online.get('email', ''),
            'support_phone': '', 'support_email': '', 'bank_name': '',
            'account_number': '', 'account_title': '', 'iban': '',
            'branch': '', 'monthly_price': '', 'yearly_price': '',
            'payment_history': [],
        }
    total_days = PLAN_DAYS.get(lc.get('plan_type', ''), 365)
    days_left  = lc.get('days_left') or 0
    if days_left < 0:
        days_left = 0
    days_used  = max(0, total_days - days_left)
    progress   = round((days_used / total_days) * 100) if total_days else 0
    # Pass trial info for schools not yet licensed
    trial_remaining = online.get('trial_remaining', 0)
    return render_template('license.html', lc=lc, total_days=total_days,
                           days_used=days_used, progress=progress,
                           online=online, trial_remaining=trial_remaining)


# ─── Favicon & static assets ─────────────────────────────────────────────────

@app.route('/favicon.ico')
def favicon():
    ico = Path(__file__).parent / 'static' / 'app_icon.ico'
    if ico.exists():
        return send_file(str(ico), mimetype='image/x-icon')
    return send_file(
        Path(__file__).parent / 'static' / 'favicon.svg',
        mimetype='image/svg+xml'
    )

@app.route('/schools/<sid>/logo')
def school_logo(sid):
    """Serve the school logo image, or an SVG placeholder if none uploaded."""
    profiles = all_schools()
    profile  = profiles.get(sid)

    if profile and profile.logo_exists:
        logo = Path(profile.logo_path)
        mime = 'image/png' if logo.suffix.lower() == '.png' else \
               'image/jpeg' if logo.suffix.lower() in ('.jpg', '.jpeg') else 'image/png'
        return send_file(str(logo.resolve()), mimetype=mime)

    # Placeholder SVG — building icon in school colours
    color = (profile.header_color if profile else '#1E3A5F')
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80">
  <rect width="120" height="80" rx="8" fill="{color}" opacity=".12"/>
  <text x="60" y="48" font-size="36" text-anchor="middle"
        font-family="Arial,sans-serif" fill="{color}">🏫</text>
</svg>'''
    return Response(svg, mimetype='image/svg+xml')

# ─── Schools ──────────────────────────────────────────────────────────────────

@app.route('/schools')
def schools():
    return redirect(url_for('index'))

@app.route('/schools/import-voucher', methods=['GET', 'POST'])
def import_voucher():
    """Step 1 — upload; Step 2 — review extracted logo/colours; Step 3 — save."""
    from core.voucher_importer import extract_from_voucher

    if request.method == 'GET':
        return render_template('import_voucher.html', step=1, extracted=None)

    # ── Step 1 → 2: process uploaded file ────────────────────────────────────
    if 'voucher_file' in request.files and request.files['voucher_file'].filename:
        f = request.files['voucher_file']
        raw_bytes = f.read()
        filename  = f.filename
        try:
            result = extract_from_voucher(raw_bytes, filename)
        except Exception as e:
            flash(f'Could not process file: {e}', 'danger')
            return render_template('import_voucher.html', step=1, extracted=None)

        # Save original PDF to a temp file — avoids passing huge base64 through hidden form fields
        tmp_token = ''
        if filename.lower().endswith('.pdf'):
            tmp_token = str(_uuid.uuid4())
            (TEMP_DIR / f'{tmp_token}.pdf').write_bytes(raw_bytes)

        result['tmp_token'] = tmp_token
        return render_template('import_voucher.html', step=2, extracted=result)

    # ── Step 2 → 3: save school from confirmed data ───────────────────────────
    import base64
    logo_b64  = request.form.get('logo_b64', '')
    logo_ext  = request.form.get('logo_ext', 'png')
    sid       = request.form.get('school_id', '').strip().replace(' ', '_').lower()
    tmp_token = request.form.get('tmp_token', '')

    if not sid:
        flash('School ID is required.', 'danger')
        return redirect(url_for('import_voucher'))

    profile = SchoolProfile(
        school_id      = sid,
        name           = request.form.get('name', ''),
        address        = request.form.get('address', ''),
        phone          = request.form.get('phone', ''),
        email          = request.form.get('email', ''),
        bank_name      = request.form.get('bank_name', ''),
        account_number = request.form.get('account_number', ''),
        account_title  = request.form.get('account_title', ''),
        primary_color  = request.form.get('primary_color', '#2563EB'),
        header_color   = request.form.get('header_color', '#1E3A5F'),
        license_key    = request.form.get('license_key', ''),
    )

    logo_dir = SCHOOLS_DIR / sid
    logo_dir.mkdir(parents=True, exist_ok=True)

    # Logo — manual upload takes priority over extracted
    manual_logo = request.files.get('logo')
    if manual_logo and manual_logo.filename:
        ext       = Path(manual_logo.filename).suffix.lower()
        logo_path = logo_dir / f'logo{ext}'
        manual_logo.save(str(logo_path))
        profile.logo_path = str(logo_path)
    elif logo_b64:
        logo_path = logo_dir / f'logo.{logo_ext}'
        logo_path.write_bytes(base64.b64decode(logo_b64))
        profile.logo_path = str(logo_path)

    # Move temp PDF to school folder as the voucher template
    if tmp_token:
        tmp_file = TEMP_DIR / f'{tmp_token}.pdf'
        if tmp_file.exists():
            tmpl_path = logo_dir / 'original_voucher.pdf'
            shutil.copy(str(tmp_file), str(tmpl_path))
            profile.voucher_template_pdf = str(tmpl_path)
            tmp_file.unlink()

    profile.save(str(SCHOOLS_DIR / sid / 'profile.yaml'))
    flash(f'School "{profile.name}" saved — full voucher layout will be replicated for all future challans.', 'success')
    return redirect(url_for('school_preview', sid=sid))


@app.route('/schools/<sid>/quick-edit', methods=['POST'])
def quick_edit_school(sid):
    """Ajax endpoint: save school details from the inline edit modal."""
    profiles = all_schools()
    profile  = profiles.get(sid)
    if not profile:
        return jsonify({'ok': False, 'error': 'School not found'}), 404

    profile.name           = request.form.get('name', profile.name).strip()
    profile.address        = request.form.get('address', profile.address).strip()
    profile.phone          = request.form.get('phone', profile.phone).strip()
    profile.email          = request.form.get('email', profile.email).strip()
    profile.bank_name      = request.form.get('bank_name', profile.bank_name).strip()
    profile.account_number = request.form.get('account_number', profile.account_number).strip()
    profile.account_title  = request.form.get('account_title', profile.account_title).strip()
    profile.primary_color  = request.form.get('primary_color', profile.primary_color).strip()
    profile.header_color   = request.form.get('header_color', profile.header_color).strip()
    profile.license_key    = request.form.get('license_key', profile.license_key).strip()

    logo = request.files.get('logo')
    if logo and logo.filename:
        logo_dir = SCHOOLS_DIR / sid
        logo_dir.mkdir(parents=True, exist_ok=True)
        ext = Path(logo.filename).suffix.lower()
        logo_path = str(logo_dir / f'logo{ext}')
        logo.save(logo_path)
        profile.logo_path = logo_path

    profile.save(profile.profile_yaml_path())
    return jsonify({'ok': True, 'name': profile.name,
                    'header_color': profile.header_color,
                    'primary_color': profile.primary_color})


@app.route('/schools/<sid>/update-template', methods=['POST'])
def update_school_template(sid):
    """Ajax endpoint: drop a voucher PDF onto a school card to update its template."""
    profiles = all_schools()
    profile  = profiles.get(sid)
    if not profile:
        return jsonify({'ok': False, 'error': 'School not found'}), 404

    f = request.files.get('voucher_file')
    if not f or not f.filename:
        return jsonify({'ok': False, 'error': 'No file received'}), 400

    from core.voucher_importer import extract_from_voucher
    raw_bytes = f.read()
    try:
        result = extract_from_voucher(raw_bytes, f.filename)
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 400

    logo_dir  = SCHOOLS_DIR / sid
    logo_dir.mkdir(parents=True, exist_ok=True)
    tmpl_path = logo_dir / 'original_voucher.pdf'
    tmpl_path.write_bytes(raw_bytes)
    profile.voucher_template_pdf = str(tmpl_path)

    # Clear stale cache
    if profile.voucher_template_cache:
        old = Path(profile.voucher_template_cache)
        if not old.is_absolute():
            old = settings.BASE_DIR / old
        if old.exists():
            old.unlink()
    profile.voucher_template_cache = None

    # Update extracted details if they were found
    if result.get('name'):    profile.name           = result['name']
    if result.get('address'): profile.address        = result['address']
    if result.get('phone'):   profile.phone          = result['phone']
    if result.get('email'):   profile.email          = result['email']
    if result.get('bank_name'):      profile.bank_name      = result['bank_name']
    if result.get('account_number'): profile.account_number = result['account_number']
    if result.get('account_title'):  profile.account_title  = result['account_title']
    if result.get('primary_color'):  profile.primary_color  = result['primary_color']
    if result.get('header_color'):   profile.header_color   = result['header_color']

    # Update logo if extracted
    import base64 as _b64
    if result.get('logo_bytes'):
        logo_path = logo_dir / f"logo.{result.get('logo_ext','png')}"
        logo_path.write_bytes(result['logo_bytes'])
        profile.logo_path = str(logo_path)

    profile.save(profile.profile_yaml_path())
    return jsonify({'ok': True, 'name': profile.name})



@app.route('/schools/<sid>/preview')
def school_preview(sid):
    """Generate a sample challan PDF for this school and return it."""
    profiles = all_schools()
    profile = profiles.get(sid)
    if not profile:
        flash('School not found.', 'danger')
        return redirect(url_for('schools'))

    sample = {
        'student_name': 'Sample Student',
        'class': '5-A',
        'roll_number': 'SAMPLE-001',
        'tuition_fee': 5000.0,
        'transport_fee': 1000.0,
        'other_fees': 500.0,
        'total_amount': 6500.0,
        'outstanding_balance': 6500.0,
        'due_date': datetime.now().replace(day=28),
        'late_fee': 0.0,
        'last_payment_amount': 0.0,
        'last_payment_date': None,
    }
    gen = ChallanGenerator(format_type='pdf', school_profile=profile)
    _, pdf_path = gen.generate_challan(sample)
    return send_file(pdf_path, mimetype='application/pdf',
                     download_name=f'preview_{sid}.pdf', as_attachment=False)

# ─── Students ─────────────────────────────────────────────────────────────────

@app.route('/students')
def students():
    conn = get_db()
    rows = conn.execute("""
        SELECT s.id, s.name, s.class_name, s.roll_number, s.parent_phone,
               COALESCE(f.outstanding_balance,0) as balance,
               COALESCE(f.status,'—') as fee_status,
               COALESCE(f.due_date,'—') as due_date
        FROM students s
        LEFT JOIN fee_records f ON f.student_id=s.id
        ORDER BY s.class_name, s.name
    """).fetchall()
    conn.close()
    return render_template('students.html', students=rows, schools=all_schools())

@app.route('/students/add', methods=['GET', 'POST'])
def student_add():
    if request.method == 'POST':
        db = get_db_manager()
        try:
            db.create_student(
                name=request.form['name'],
                class_name=request.form['class_name'],
                roll_number=request.form['roll_number'],
                parent_phone=request.form['parent_phone'],
            )
            # Add fee record if any fee info provided
            tuition   = float(request.form.get('tuition_fee')   or 0)
            transport = float(request.form.get('transport_fee') or 0)
            other     = float(request.form.get('other_fees')    or 0)
            total     = float(request.form.get('total_amount')  or 0)
            due_str   = request.form.get('due_date', '').strip()
            # Auto-calculate total if not entered but breakdown exists
            if not total and (tuition + transport + other) > 0:
                total = tuition + transport + other
            if total > 0 and due_str:
                student = db.get_student_by_roll(request.form['roll_number'])
                due = datetime.strptime(due_str, '%Y-%m-%d')
                db.create_fee_record(
                    student_id=student.id,
                    tuition_fee=tuition,
                    transport_fee=transport,
                    other_fees=other,
                    total_amount=total,
                    outstanding_balance=total,
                    due_date=due, month=due.month, year=due.year,
                )
            flash(f"Student {request.form['name']} added.", 'success')
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            db.close()
        return redirect(url_for('students'))
    return render_template('student_form.html', student=None)

@app.route('/students/<int:sid>/edit', methods=['GET', 'POST'])
def student_edit(sid):
    conn = get_db()
    row = conn.execute("SELECT * FROM students WHERE id=?", (sid,)).fetchone()
    conn.close()
    if not row:
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    if request.method == 'POST':
        conn = get_db()
        conn.execute("""
            UPDATE students SET name=?,class_name=?,roll_number=?,parent_phone=?,updated_at=?
            WHERE id=?
        """, (
            request.form['name'], request.form['class_name'],
            request.form['roll_number'], request.form['parent_phone'],
            datetime.now().isoformat(), sid
        ))
        conn.commit(); conn.close()
        flash('Student updated.', 'success')
        return redirect(url_for('students'))

    student = dict(zip(['id','name','class_name','roll_number','parent_phone',
                        'created_at','updated_at'], row))
    return render_template('student_form.html', student=student)

@app.route('/students/<int:sid>/delete', methods=['POST'])
def student_delete(sid):
    conn = get_db()
    conn.execute('DELETE FROM payment_history WHERE student_id=?', (sid,))
    conn.execute('DELETE FROM sent_messages WHERE student_id=?', (sid,))
    conn.execute('DELETE FROM fee_records WHERE student_id=?', (sid,))
    conn.execute('DELETE FROM students WHERE id=?', (sid,))
    conn.commit(); conn.close()
    flash('Student deleted.', 'success')
    return redirect(url_for('students'))

@app.route('/students/<int:sid>/mark-paid', methods=['POST'])
def student_mark_paid(sid):
    amount_str   = request.form.get('amount', '').strip()
    date_str     = request.form.get('payment_date', '').strip()
    method       = request.form.get('payment_method', 'Cash').strip() or 'Cash'
    send_receipt = request.form.get('send_receipt') == '1'

    conn = get_db()
    student_row = conn.execute(
        "SELECT id, name, class_name, roll_number, parent_phone FROM students WHERE id=?", (sid,)
    ).fetchone()
    if not student_row:
        conn.close()
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    fee_row = conn.execute("""
        SELECT id, total_amount, outstanding_balance, month, year
        FROM fee_records
        WHERE student_id=? AND status != 'paid' AND outstanding_balance > 0
        ORDER BY year DESC, month DESC LIMIT 1
    """, (sid,)).fetchone()

    if not fee_row:
        conn.close()
        flash('No unpaid fee found for this student.', 'warning')
        return redirect(url_for('students'))

    fid, total_amount, outstanding, month, year = fee_row
    try:
        amount  = float(amount_str) if amount_str else outstanding
        pd_date = datetime.strptime(date_str, '%Y-%m-%d') if date_str else datetime.now()
    except ValueError:
        conn.close()
        flash('Invalid amount or date.', 'danger')
        return redirect(url_for('students'))

    new_balance = max(0.0, round(outstanding - amount, 2))
    new_status  = 'paid' if new_balance == 0 else 'partial'

    conn.execute(
        "UPDATE fee_records SET status=?, outstanding_balance=? WHERE id=?",
        (new_status, new_balance, fid)
    )
    conn.execute("""
        INSERT INTO payment_history (student_id, fee_record_id, amount_paid, payment_date, payment_method)
        VALUES (?,?,?,?,?)
    """, (sid, fid, amount, pd_date.isoformat(), method))
    conn.commit()
    conn.close()

    sname = student_row[1]
    if send_receipt and student_row[4]:
        import types
        fake_student = types.SimpleNamespace(
            name=student_row[1], class_name=student_row[2],
            roll_number=student_row[3], parent_phone=student_row[4]
        )
        fake_fee = types.SimpleNamespace(month=month, year=year)
        _send_payment_receipt(fake_student, amount, pd_date, method, None, fake_fee, new_balance)

    flash(f'Rs. {amount:,.0f} payment recorded for {sname} — fee marked {new_status}.', 'success')
    return redirect(url_for('students'))

@app.route('/students/delete-selected', methods=['POST'])
def students_delete_selected():
    ids = request.form.getlist('selected_ids')
    if not ids:
        flash('No students selected.', 'warning')
        return redirect(url_for('students'))
    conn = get_db()
    for sid in ids:
        conn.execute('DELETE FROM payment_history WHERE student_id=?', (sid,))
        conn.execute('DELETE FROM sent_messages WHERE student_id=?', (sid,))
        conn.execute('DELETE FROM fee_records WHERE student_id=?', (sid,))
        conn.execute('DELETE FROM students WHERE id=?', (sid,))
    conn.commit(); conn.close()
    flash(f'{len(ids)} student(s) deleted.', 'success')
    return redirect(url_for('students'))

@app.route('/students/delete-all', methods=['POST'])
def students_delete_all():
    conn = get_db()
    conn.execute('DELETE FROM payment_history')
    conn.execute('DELETE FROM sent_messages')
    conn.execute('DELETE FROM fee_records')
    conn.execute('DELETE FROM students')
    conn.commit(); conn.close()
    flash('All student data cleared.', 'success')
    return redirect(url_for('students'))

@app.route('/students/<int:sid>/add-fee', methods=['GET', 'POST'])
def student_add_fee(sid):
    """Add or update fee record for an existing student."""
    conn = get_db()
    row = conn.execute("SELECT id,name,class_name,roll_number,parent_phone FROM students WHERE id=?",
                       (sid,)).fetchone()
    conn.close()
    if not row:
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    student = dict(zip(['id','name','class_name','roll_number','parent_phone'], row))

    if request.method == 'POST':
        db = get_db_manager()
        try:
            tuition   = float(request.form.get('tuition_fee')   or 0)
            transport = float(request.form.get('transport_fee') or 0)
            other     = float(request.form.get('other_fees')    or 0)
            total     = float(request.form.get('total_amount')  or 0)
            due_str   = request.form.get('due_date', '').strip()

            if not total:
                total = tuition + transport + other

            due = datetime.strptime(due_str, '%Y-%m-%d')
            db.create_fee_record(
                student_id=sid,
                tuition_fee=tuition, transport_fee=transport,
                other_fees=other, total_amount=total,
                outstanding_balance=total,
                due_date=due, month=due.month, year=due.year,
            )
            flash(f'Fee record added for {student["name"]}.', 'success')
            return redirect(url_for('students'))
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            db.close()

    return render_template('student_add_fee.html', student=student,
                           now=datetime.now().strftime('%Y-%m-%d'))


@app.route('/students/<int:sid>/send-challan', methods=['GET', 'POST'])
def student_send_challan(sid):
    """Preview then send challan to a single student."""
    if _is_license_suspended():
        flash('License SUSPENDED. Contact support.', 'danger')
        return redirect(url_for('students'))
    if not _is_license_allowed():
        flash('License expired or not active. Renew to continue sending.', 'danger')
        return redirect(url_for('license_page'))
    conn = get_db()
    row = conn.execute("""
        SELECT s.id, s.name, s.class_name, s.roll_number, s.parent_phone,
               f.id, f.tuition_fee, f.transport_fee, f.other_fees,
               f.total_amount, f.outstanding_balance, f.due_date, f.late_fee
        FROM students s
        LEFT JOIN fee_records f ON f.student_id = s.id
        WHERE s.id = ?
        ORDER BY f.due_date DESC LIMIT 1
    """, (sid,)).fetchone()
    conn.close()

    if not row:
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    (stud_id, name, class_name, roll, phone,
     fee_id, tuition, transport, other,
     total, balance, due_date_str, late_fee) = row

    if not fee_id:
        flash(f'No fee record found for {name}. Add a fee record first.', 'warning')
        return redirect(url_for('students'))

    if not balance or balance <= 0:
        flash(f'{name} has already paid — no challan needed.', 'info')
        return redirect(url_for('students'))

    # Parse due date
    try:
        due_date = datetime.strptime(due_date_str[:10], '%Y-%m-%d') if due_date_str and due_date_str != 'None' else datetime.now()
    except Exception:
        due_date = datetime.now()

    record = {
        'student_name':        name,
        'class':               class_name,
        'roll_number':         roll,
        'parent_phone':        phone,
        'tuition_fee':         tuition   or 0.0,
        'transport_fee':       transport or 0.0,
        'other_fees':          other     or 0.0,
        'total_amount':        total     or 0.0,
        'outstanding_balance': balance   or 0.0,
        'due_date':            due_date,
        'late_fee':            late_fee  or 0.0,
        'last_payment_amount': 0.0,
        'last_payment_date':   None,
    }

    # GET → show preview
    if request.method == 'GET':
        profiles = all_schools()
        profile  = list(profiles.values())[0] if profiles else None
        return render_template('student_send_preview.html',
                               student_id=sid, record=record, profile=profile)

    # POST → confirmed, run send job
    profiles = all_schools()
    profile  = list(profiles.values())[0] if profiles else None

    job_id = str(_uuid.uuid4())[:8]
    with _jobs_lock:
        _send_jobs[job_id] = {
            'status':       'running',
            'progress':     0,
            'total':        1,
            'current_name': name,
            'current_idx':  0,
            'sent':         0,
            'failed':       0,
            'skipped_paid': 0,
            'skipped_dup':  0,
            'error':        None,
            'dry_run':      False,
            'file_name':    f'Single: {name}',
        }

    def _run():
        from database.db_manager import DatabaseManager
        original_init = ChallanGenerator.__init__
        def patched(self, format_type='pdf', school_profile=None):
            original_init(self, format_type=format_type, school_profile=profile)
        ChallanGenerator.__init__ = patched
        try:
            # Generate PDF
            gen = ChallanGenerator(format_type='pdf', school_profile=profile)
            challan_id, pdf_path = gen.generate_challan(record)

            with _jobs_lock:
                _send_jobs[job_id]['current_idx'] = 1
                _send_jobs[job_id]['progress']    = 40

            # Use persistent client — no Chrome restart
            client = get_wa_client()
            result = client.retry_with_backoff(
                phone_number=phone,
                message=f'Fee Challan for {name}',
                pdf_path=pdf_path,
                max_retries=3
            )

            # If send failed due to session issue, release and let user know
            if not result.get('success') and 'session' in str(result.get('error', '')).lower():
                release_wa_client()

            status = 'sent' if result.get('success') else 'failed'
            db = get_db_manager()
            db.log_sent_message(
                student_id=stud_id, fee_record_id=fee_id,
                challan_id=challan_id, phone_number=phone,
                message_content=f'PDF: {pdf_path}', status=status
            )
            if status == 'sent':
                db.update_message_status(challan_id=challan_id, status='sent')
            else:
                db.update_message_status(challan_id=challan_id, status='failed',
                                         error_message=result.get('error'))
            db.close()

            with _jobs_lock:
                _send_jobs[job_id]['status']   = 'done'
                _send_jobs[job_id]['progress'] = 100
                _send_jobs[job_id]['sent']     = 1 if status == 'sent' else 0
                _send_jobs[job_id]['failed']   = 1 if status != 'sent' else 0

        except Exception as e:
            release_wa_client()
            with _jobs_lock:
                _send_jobs[job_id]['status'] = 'error'
                _send_jobs[job_id]['error']  = str(e)
        finally:
            ChallanGenerator.__init__ = original_init

    threading.Thread(target=_run, daemon=True).start()
    return redirect(url_for('send_progress', job_id=job_id))


@app.route('/students/<int:sid>/print-challan')
def student_print_challan(sid):
    """Generate a fresh PDF challan for a student and open it for printing."""
    conn = get_db()
    row = conn.execute("""
        SELECT s.id, s.name, s.class_name, s.roll_number, s.parent_phone,
               f.tuition_fee, f.transport_fee, f.other_fees,
               f.total_amount, f.outstanding_balance, f.due_date, f.late_fee
        FROM students s
        LEFT JOIN fee_records f ON f.student_id = s.id
        WHERE s.id = ?
        ORDER BY f.due_date DESC LIMIT 1
    """, (sid,)).fetchone()
    conn.close()

    if not row:
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    (stud_id, name, class_name, roll, phone,
     tuition, transport, other, total, balance, due_date_str, late_fee) = row

    if not total:
        flash(f'No fee record for {name}. Add fee details first.', 'warning')
        return redirect(url_for('students'))

    try:
        due_date = datetime.strptime(due_date_str[:10], '%Y-%m-%d') if due_date_str else datetime.now()
    except Exception:
        due_date = datetime.now()

    record = {
        'student_name':        name,
        'class':               class_name,
        'roll_number':         roll,
        'parent_phone':        phone,
        'tuition_fee':         tuition   or 0.0,
        'transport_fee':       transport or 0.0,
        'other_fees':          other     or 0.0,
        'total_amount':        total     or 0.0,
        'outstanding_balance': balance   or 0.0,
        'due_date':            due_date,
        'late_fee':            late_fee  or 0.0,
        'last_payment_amount': 0.0,
        'last_payment_date':   None,
    }

    profiles = all_schools()
    profile  = list(profiles.values())[0] if profiles else None
    gen = ChallanGenerator(format_type='pdf', school_profile=profile)
    _, pdf_path = gen.generate_challan(record)

    return send_file(str(Path(pdf_path).resolve()), mimetype='application/pdf',
                     download_name=f'challan_{roll}.pdf', as_attachment=False)


@app.route('/students/upload', methods=['POST'])
def students_upload():
    f = request.files.get('excel_file')
    if not f or not f.filename:
        flash('No file selected.', 'danger')
        return redirect(url_for('students'))
    dest = UPLOAD_DIR / f.filename
    f.save(str(dest))

    # Parse file and import students + fee records into the database
    try:
        import pandas as pd
        from core.column_mapper import auto_detect

        raw_df = pd.read_excel(dest) if dest.suffix.lower() in ('.xlsx', '.xls') else pd.read_csv(dest)
        col_mapping = auto_detect(list(raw_df.columns))

        parser = FileParser()
        records = parser.parse_file(str(dest), column_mapping=col_mapping)

        if not records:
            flash(f'File "{f.filename}" saved but no valid records found. '
                  f'Make sure columns exist for: Student Name, Class, Roll Number, '
                  f'Parent Phone, Total Amount, Due Date — and that Total Amount is not empty.', 'warning')
            return redirect(url_for('students'))

        db = get_db_manager()
        imported = 0
        try:
            for record in records:
                student = db.create_student(
                    name=record['student_name'],
                    class_name=record['class'],
                    roll_number=record['roll_number'],
                    parent_phone=record['parent_phone'],
                )
                db.create_fee_record(
                    student_id=student.id,
                    tuition_fee=record['tuition_fee'],
                    transport_fee=record['transport_fee'],
                    other_fees=record['other_fees'],
                    total_amount=record['total_amount'],
                    outstanding_balance=record['outstanding_balance'],
                    due_date=record['due_date'],
                    late_fee=record['late_fee'],
                    month=record['due_date'].month,
                    year=record['due_date'].year,
                )
                imported += 1
        finally:
            db.close()

        flash(f'Successfully imported {imported} student(s) from "{f.filename}".', 'success')
    except ValueError as e:
        flash(f'File format error: {e}', 'danger')
    except Exception as e:
        flash(f'Error importing file: {e}', 'danger')

    return redirect(url_for('students'))

@app.route('/students/export')
def students_export():
    import pandas as pd
    conn = get_db()
    rows = conn.execute("""
        SELECT s.name 'Student Name', s.class_name 'Class', s.roll_number 'Roll Number',
               s.parent_phone 'Parent Phone',
               COALESCE(f.tuition_fee,0) 'Tuition Fee',
               COALESCE(f.transport_fee,0) 'Transport Fee',
               COALESCE(f.other_fees,0) 'Other Fees',
               COALESCE(f.total_amount,0) 'Total Amount',
               COALESCE(f.outstanding_balance,0) 'Outstanding Balance',
               COALESCE(f.due_date,'') 'Due Date'
        FROM students s LEFT JOIN fee_records f ON f.student_id=s.id
        ORDER BY s.class_name, s.name
    """).fetchall()
    cols = ['Student Name','Class','Roll Number','Parent Phone','Tuition Fee',
            'Transport Fee','Other Fees','Total Amount','Outstanding Balance','Due Date']
    conn.close()
    df = pd.DataFrame(rows, columns=cols)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine='openpyxl')
    buf.seek(0)
    return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     download_name=f'students_{datetime.now().strftime("%Y%m%d")}.xlsx',
                     as_attachment=True)

# ─── Send Challans ────────────────────────────────────────────────────────────

# In-memory store for background send jobs
_send_jobs = {}  # job_id -> {status, progress, total, current_name, stats, error}
_jobs_lock = threading.Lock()

@app.route('/send', methods=['GET', 'POST'])
def send():
    input_files = list(UPLOAD_DIR.glob('*.xlsx')) + \
                  list(UPLOAD_DIR.glob('*.xls'))  + \
                  list(UPLOAD_DIR.glob('*.csv'))
    if request.method == 'POST':
        school_id = request.form.get('school_id', 'default')
        file_name = request.form.get('file_name')
        dry_run   = request.form.get('dry_run') == '1'

        if not file_name:
            flash('Please select an Excel/CSV file.', 'danger')
            return redirect(url_for('send'))

        file_path = UPLOAD_DIR / file_name
        if not file_path.exists():
            flash(f'File not found: {file_name}', 'danger')
            return redirect(url_for('send'))

        profiles = all_schools()
        profile  = profiles.get(school_id)

        # Parse & validate
        parser    = FileParser()
        validator = Validator()
        try:
            col_mapping = None
            try:
                import pandas as pd
                from core.column_mapper import auto_detect
                raw = pd.read_excel(str(file_path)) if str(file_path).lower().endswith(('.xlsx','.xls')) else pd.read_csv(str(file_path))
                col_mapping = auto_detect(list(raw.columns))
            except Exception:
                pass
            records = parser.parse_file(str(file_path), column_mapping=col_mapping)
            valid, invalid = validator.validate_batch(records)
        except Exception as e:
            flash(f'Error reading file: {e}', 'danger')
            return redirect(url_for('send'))

        return render_template('send_preview.html',
                               valid=valid, invalid=invalid,
                               school_id=school_id, file_name=file_name,
                               dry_run=dry_run, profile=profile)

    return render_template('send.html', schools=all_schools(), input_files=input_files)


@app.route('/send/execute', methods=['POST'])
def send_execute():
    """Start send job in background thread — redirect to live progress page."""
    # ── Online trial / license check ───────────────────────────────────────────
    _invalidate_account_status()
    status = _cached_account_status()
    if not (status and status.get('allowed')):
        flash('Your free trial is finished. Enter a license to keep sending.', 'danger')
        return redirect(url_for('account_home'))
    trial_mode      = not status.get('licensed')          # True = still on free trial
    trial_remaining = int(status.get('trial_remaining') or 0)
    # ─────────────────────────────────────────────────────────────────────────
    from main import SchoolFeeSender
    school_id = request.form.get('school_id', 'default')
    file_name = request.form.get('file_name')
    dry_run   = request.form.get('dry_run') == '1'
    file_path = UPLOAD_DIR / file_name

    profiles = all_schools()
    profile  = profiles.get(school_id)

    job_id = str(_uuid.uuid4())[:8]
    with _jobs_lock:
        _send_jobs[job_id] = {
            'status':       'starting',
            'progress':     0,
            'total':        0,
            'current_name': '',
            'current_idx':  0,
            'sent':         0,
            'failed':       0,
            'skipped_paid': 0,
            'skipped_dup':  0,
            'error':        None,
            'dry_run':      dry_run,
            'file_name':    file_name,
        }

    def _run_job():
        original_init = ChallanGenerator.__init__
        def patched_init(self, format_type='pdf', school_profile=None):
            original_init(self, format_type=format_type, school_profile=profile)
        ChallanGenerator.__init__ = patched_init

        try:
            # Parse file to get total count first
            parser    = FileParser()
            validator = Validator()
            import pandas as pd
            from core.column_mapper import auto_detect
            try:
                raw = pd.read_excel(str(file_path)) if str(file_path).lower().endswith(('.xlsx','.xls')) else pd.read_csv(str(file_path))
                col_mapping = auto_detect(list(raw.columns))
            except Exception:
                col_mapping = None
            records = parser.parse_file(str(file_path), column_mapping=col_mapping)
            valid, _ = validator.validate_batch(records)

            with _jobs_lock:
                _send_jobs[job_id]['total']  = len(valid)
                _send_jobs[job_id]['status'] = 'running'

            # Monkey-patch process_record to capture per-student progress
            sender = SchoolFeeSender(dry_run=dry_run)

            # Use persistent WhatsApp client — Chrome stays open between students
            if not dry_run:
                try:
                    sender.whatsapp_client = get_wa_client()
                    sender.whatsapp_client.is_logged_in = True
                except Exception as e:
                    with _jobs_lock:
                        _send_jobs[job_id]['status'] = 'error'
                        _send_jobs[job_id]['error']  = str(e)
                    return

            orig_process_record = sender.process_record
            _trial_left = {'n': trial_remaining}  # free messages remaining this run

            def tracked_record(record):
                # During the free trial, stop sending once the 3 messages are used.
                if trial_mode and not dry_run and _trial_left['n'] <= 0:
                    with _jobs_lock:
                        _send_jobs[job_id]['skipped_trial'] = \
                            _send_jobs[job_id].get('skipped_trial', 0) + 1
                    return
                # Stamp challan_ref onto the fee record before sending
                try:
                    _db = get_db_manager()
                    _stu = _db.get_student_by_roll(str(record.get('roll_number', '')))
                    if _stu:
                        from datetime import datetime as _dt
                        _due = record.get('due_date', '')
                        try:
                            _d = _dt.strptime(str(_due)[:10], '%Y-%m-%d')
                            _m, _y = _d.month, _d.year
                        except Exception:
                            _m, _y = _dt.now().month, _dt.now().year
                        _fr = _db.get_fee_record_by_month(_stu.id, _m, _y)
                        if _fr and not getattr(_fr, 'challan_ref', ''):
                            _ref = _make_challan_ref(_stu.roll_number, _m, _y)
                            _db.session.execute(
                                __import__('sqlalchemy').text(
                                    "UPDATE fee_records SET challan_ref=:r WHERE id=:i"
                                ),
                                {'r': _ref, 'i': _fr.id}
                            )
                            _db.session.commit()
                    _db.close()
                except Exception:
                    pass

                with _jobs_lock:
                    idx = _send_jobs[job_id]['current_idx'] + 1
                    _send_jobs[job_id]['current_idx']  = idx
                    _send_jobs[job_id]['current_name'] = record.get('student_name', '')
                    total = _send_jobs[job_id]['total']
                    _send_jobs[job_id]['progress'] = round((idx / total) * 100) if total else 0
                _sent_before = sender.stats['sent_success']
                orig_process_record(record)
                with _jobs_lock:
                    s = sender.stats
                    _send_jobs[job_id]['sent']         = s['sent_success']
                    _send_jobs[job_id]['failed']       = s['sent_failed']
                    _send_jobs[job_id]['skipped_paid'] = s['skipped_paid']
                    _send_jobs[job_id]['skipped_dup']  = s['skipped_duplicate']
                # On a real trial send, consume one free credit on the server.
                if trial_mode and not dry_run and sender.stats['sent_success'] > _sent_before:
                    try:
                        st = license_client.use_trial()
                        _trial_left['n'] = int(st.get('trial_remaining') or 0)
                    except Exception:
                        _trial_left['n'] -= 1

            sender.process_record = tracked_record
            sender.process_file(str(file_path))

            with _jobs_lock:
                _send_jobs[job_id]['status']   = 'done'
                _send_jobs[job_id]['progress'] = 100
                final_stats = dict(_send_jobs[job_id])

            # Send summary report to owner via WhatsApp
            _send_owner_report(final_stats, dry_run)

        except Exception as e:
            with _jobs_lock:
                _send_jobs[job_id]['status'] = 'error'
                _send_jobs[job_id]['error']  = str(e)
            # Send error report to owner
            _send_owner_report({'status': 'error', 'error': str(e),
                                'file_name': file_name, 'dry_run': dry_run,
                                'sent': 0, 'failed': 0, 'skipped_paid': 0, 'skipped_dup': 0,
                                'total': 0}, dry_run)
        finally:
            ChallanGenerator.__init__ = original_init
            # Close Chrome after every send job — frees RAM immediately
            release_wa_client()
            # Trial count changed on the server — refresh the lock state.
            _invalidate_account_status()

    threading.Thread(target=_run_job, daemon=True).start()
    return redirect(url_for('send_progress', job_id=job_id))


@app.route('/send/progress/<job_id>')
def send_progress(job_id):
    with _jobs_lock:
        job = dict(_send_jobs.get(job_id, {}))
    if not job:
        flash('Send job not found.', 'danger')
        return redirect(url_for('send'))
    return render_template('send_progress.html', job=job, job_id=job_id)


@app.route('/api/send/progress/<job_id>')
def api_send_progress(job_id):
    with _jobs_lock:
        job = dict(_send_jobs.get(job_id, {}))
    return jsonify(job)

# ─── History ──────────────────────────────────────────────────────────────────

@app.route('/history')
def history():
    conn = get_db()
    rows = conn.execute("""
        SELECT m.challan_id, s.name, s.class_name, s.roll_number, m.phone_number,
               m.status, m.sent_at, m.retry_count, m.error_message,
               f.total_amount, f.outstanding_balance
        FROM sent_messages m
        JOIN students s ON s.id=m.student_id
        LEFT JOIN fee_records f ON f.id=m.fee_record_id
        ORDER BY m.created_at DESC LIMIT 500
    """).fetchall()
    cols = ['challan_id','name','class_name','roll_number','phone','status',
            'sent_at','retry_count','error','total_amount','outstanding_balance']
    messages = [dict(zip(cols, r)) for r in rows]
    conn.close()
    return render_template('history.html', messages=messages)

@app.route('/history/<challan_id>/download')
def download_challan(challan_id):
    pdf_path = Path('data/output/challans') / f'{challan_id}.pdf'
    if not pdf_path.exists():
        flash('PDF not found — it may have been deleted.', 'warning')
        return redirect(url_for('history'))
    return send_file(str(pdf_path.resolve()), mimetype='application/pdf',
                     download_name=f'{challan_id}.pdf', as_attachment=True)

@app.route('/history/<challan_id>/print')
def print_challan(challan_id):
    """Serve PDF inline in browser so user can print with Ctrl+P."""
    pdf_path = Path('data/output/challans') / f'{challan_id}.pdf'
    if not pdf_path.exists():
        flash('PDF not found — it may have been deleted.', 'warning')
        return redirect(url_for('history'))
    return send_file(str(pdf_path.resolve()), mimetype='application/pdf',
                     download_name=f'{challan_id}.pdf', as_attachment=False)

@app.route('/history/<challan_id>/delete', methods=['POST'])
def delete_challan(challan_id):
    conn = get_db()
    conn.execute('DELETE FROM sent_messages WHERE challan_id=?', (challan_id,))
    conn.commit(); conn.close()
    flash('Record deleted.', 'success')
    return redirect(url_for('history'))

@app.route('/history/delete-selected', methods=['POST'])
def history_delete_selected():
    ids = request.form.getlist('selected_ids')
    if not ids:
        flash('No records selected.', 'warning')
        return redirect(url_for('history'))
    conn = get_db()
    for cid in ids:
        conn.execute('DELETE FROM sent_messages WHERE challan_id=?', (cid,))
    conn.commit(); conn.close()
    flash(f'{len(ids)} record(s) deleted.', 'success')
    return redirect(url_for('history'))

@app.route('/history/delete-all', methods=['POST'])
def history_delete_all():
    conn = get_db()
    conn.execute('DELETE FROM sent_messages')
    conn.commit(); conn.close()
    flash('All history cleared.', 'success')
    return redirect(url_for('history'))

@app.route('/history/<challan_id>/resend', methods=['POST'])
def resend_challan(challan_id):
    conn = get_db()
    conn.execute(
        "UPDATE sent_messages SET status='failed', retry_count=0 WHERE challan_id=?",
        (challan_id,)
    )
    conn.commit(); conn.close()
    flash(f'Challan {challan_id} queued for retry. Run --retry-failed from the terminal.', 'info')
    return redirect(url_for('history'))

# ─── Payments ─────────────────────────────────────────────────────────────────

def _send_payment_receipt(student, amount, payment_date, method, receipt_no,
                           fee_record, remaining_balance):
    """Send WhatsApp payment receipt to parent in background."""
    def _run():
        try:
            lc          = license_info()
            school_name = lc.get('school_name', 'School')
            bank_name   = lc.get('bank_name', '')

            method_str  = f" via {method}" if method else ""
            receipt_str = f"\nReceipt No : {receipt_no}" if receipt_no else ""
            month_str   = ""
            if fee_record and fee_record.month and fee_record.year:
                from calendar import month_name
                month_str = f"\nFor Month  : {month_name[fee_record.month]} {fee_record.year}"

            balance_str = (
                f"\nBalance Due: Rs. {remaining_balance:,.0f}"
                if remaining_balance and remaining_balance > 0
                else "\nBalance Due: Rs. 0 (Fully Paid ✅)"
            )

            msg = (
                f"*Payment Receipt*\n"
                f"{'─' * 30}\n"
                f"School     : {school_name}\n"
                f"Student    : {student.name}\n"
                f"Class      : {student.class_name}\n"
                f"Roll No    : {student.roll_number}"
                f"{month_str}\n"
                f"{'─' * 30}\n"
                f"Amount Paid: *Rs. {amount:,.0f}*{method_str}\n"
                f"Date       : {payment_date.strftime('%d-%b-%Y')}"
                f"{receipt_str}"
                f"{balance_str}\n"
                f"{'─' * 30}\n"
                f"Thank you for your payment.\n"
                f"— {school_name}"
            )

            client = get_wa_client()
            client.send_text_message(student.parent_phone, msg)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


@app.route('/api/student-unpaid/<roll>')
def api_student_unpaid(roll):
    """Return student info + all unpaid fee records for the payment form."""
    conn = get_db()
    try:
        student = conn.execute(
            "SELECT id, name, class_name, parent_phone FROM students WHERE roll_number=?",
            (roll.strip(),)
        ).fetchone()
        if not student:
            return jsonify({'found': False})

        rows = conn.execute("""
            SELECT id, month, year, total_amount, outstanding_balance,
                   status, due_date, COALESCE(challan_ref,'')
            FROM fee_records
            WHERE student_id=? AND status != 'paid' AND outstanding_balance > 0
            ORDER BY year DESC, month DESC
        """, (student[0],)).fetchall()

        records = [
            {
                'id':          r[0],
                'month':       r[1],
                'year':        r[2],
                'total':       r[3],
                'outstanding': r[4],
                'status':      r[5],
                'due_date':    r[6][:10] if r[6] else '',
                'challan_ref': r[7],
            }
            for r in rows
        ]
        return jsonify({
            'found':   True,
            'name':    student[1],
            'class':   student[2],
            'phone':   student[3],
            'records': records,
        })
    finally:
        conn.close()


@app.route('/payments', methods=['GET', 'POST'])
def payments():
    if request.method == 'POST':
        db = get_db_manager()
        try:
            roll = request.form['roll_number']
            amount = float(request.form['amount'])
            date_str = request.form['payment_date']
            method = request.form.get('payment_method') or None
            receipt = request.form.get('receipt_number') or None
            fee_month = int(request.form.get('fee_month') or 0) or None
            fee_year  = int(request.form.get('fee_year')  or 0) or None

            student = db.get_student_by_roll(roll)
            if not student:
                flash(f'Student with roll number {roll} not found.', 'danger')
            else:
                pd = datetime.strptime(date_str, '%Y-%m-%d')
                fee_record = db.get_fee_record_by_month(
                    student.id, fee_month or pd.month, fee_year or pd.year
                )
                db.add_payment(
                    student_id=student.id,
                    amount_paid=amount,
                    payment_date=pd,
                    payment_method=method,
                    receipt_number=receipt,
                    fee_record_id=fee_record.id if fee_record else None,
                )

                # Calculate remaining balance after payment
                remaining = 0.0
                if fee_record:
                    updated_record = db.get_fee_record_by_month(
                        student.id, fee_month or pd.month, fee_year or pd.year
                    )
                    remaining = updated_record.outstanding_balance if updated_record else 0.0

                # Send WhatsApp receipt if checkbox is checked
                send_receipt = request.form.get('send_receipt') == '1'
                if send_receipt:
                    _send_payment_receipt(student, amount, pd, method, receipt,
                                          fee_record, remaining)
                    flash(f'Payment of Rs. {amount:,.0f} recorded for {student.name} — receipt sent via WhatsApp.', 'success')
                else:
                    flash(f'Payment of Rs. {amount:,.0f} recorded for {student.name}.', 'success')
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            db.close()
        return redirect(url_for('payments'))

    conn = get_db()
    history = conn.execute("""
        SELECT ph.id, s.name, s.class_name, s.roll_number, ph.amount_paid,
               ph.payment_date, ph.payment_method, ph.receipt_number,
               f.month, f.year, f.status
        FROM payment_history ph
        JOIN students s ON s.id=ph.student_id
        LEFT JOIN fee_records f ON f.id=ph.fee_record_id
        ORDER BY ph.payment_date DESC LIMIT 200
    """).fetchall()
    conn.close()
    cols = ['id','name','class_name','roll_number','amount','date','method',
            'receipt','month','year','fee_status']
    return render_template('payments.html',
                           payments=[dict(zip(cols,r)) for r in history],
                           now=datetime.now().strftime('%Y-%m-%d'))

# ─── API (for JS fetch) ───────────────────────────────────────────────────────

@app.route('/receipt/<int:payment_id>')
def fee_receipt(payment_id):
    conn = get_db()
    row = conn.execute("""
        SELECT ph.id, ph.amount_paid, ph.payment_date, ph.payment_method,
               ph.receipt_number, s.name, s.class_name, s.roll_number, s.parent_phone,
               f.month, f.year, f.total_amount, COALESCE(f.challan_ref,''), f.due_date
        FROM payment_history ph
        JOIN students s ON s.id = ph.student_id
        LEFT JOIN fee_records f ON f.id = ph.fee_record_id
        WHERE ph.id = ?
    """, (payment_id,)).fetchone()
    conn.close()

    if not row:
        flash('Receipt not found.', 'danger')
        return redirect(url_for('fee_collection'))

    schools = all_schools()
    school  = next(iter(schools.values())) if schools else None

    cols = ['pay_id','amount','pay_date','method','receipt_no',
            'student_name','class_name','roll_number','parent_phone',
            'month','year','total_amount','challan_ref','due_date']
    rec = dict(zip(cols, row))

    month_name = _MONTHS_SHORT[rec['month']] if 1 <= (rec['month'] or 0) <= 12 else ''
    rec['month_name'] = month_name

    return render_template('fee_receipt.html', rec=rec, school=school)


@app.route('/faq')
def faq():
    return render_template('faq.html')

@app.route('/whatsapp')
def whatsapp_page():
    """School-facing WhatsApp page — each school connects their own number."""
    email = current_user_email()
    # Build initial status for this school's client
    with _wa_client_lock:
        client = _wa_clients.get(email)
    connected = client is not None and getattr(client, 'is_logged_in', False)
    status = {'status': 'connected' if connected else 'idle',
              'message': 'WhatsApp connected.' if connected else '',
              'screenshot': None}
    return render_template('whatsapp.html', wa_status=status)


# Per-school reconnect state: {email: {status, message, screenshot}}
_school_reconnect: dict = {}
_school_reconnect_lock = threading.Lock()


@app.route('/whatsapp/connect', methods=['POST'])
def whatsapp_connect():
    """Start QR scan for the logged-in school's own WhatsApp number."""
    email = current_user_email()
    if not email:
        return jsonify({'ok': False, 'error': 'Not logged in'}), 401

    with _school_reconnect_lock:
        _school_reconnect[email] = {'status': 'starting', 'message': 'Opening WhatsApp Web...', 'screenshot': None}

    def _reconnect(email=email):
        import base64, sys, time as _time
        from core.whatsapp_web_client import WhatsAppWebClient
        from selenium.webdriver.common.by import By

        def _set(status, message, screenshot=None):
            with _school_reconnect_lock:
                _school_reconnect[email] = {'status': status, 'message': message, 'screenshot': screenshot}

        try:
            # Release old client and create fresh one for this school
            release_wa_client(email)

            _headless = (sys.platform != 'win32' and not os.environ.get('DISPLAY'))
            with _wa_client_lock:
                client = WhatsAppWebClient(visible=not _headless, session_id=email)
                client._persistent = True
                _wa_clients[email] = client

            if not client.driver:
                client.initialize_driver()

            client.driver.get("https://web.whatsapp.com")
            _set('qr_waiting', 'Scan the QR code below with your phone WhatsApp → Linked Devices → Link a Device')

            for _ in range(100):  # up to ~5 minutes
                try:
                    png = None
                    try:
                        qr_el = client.driver.find_element(
                            By.CSS_SELECTOR,
                            "canvas[aria-label='Scan this QR code to link a device'], div[data-testid='qrcode'] canvas, canvas"
                        )
                        png = qr_el.screenshot_as_png
                    except Exception:
                        pass
                    if not png:
                        png = client.driver.get_screenshot_as_png()
                    b64 = base64.b64encode(png).decode()

                    # Check if logged in
                    chats = client.driver.find_elements(By.CSS_SELECTOR, "div[aria-label='Chat list']")
                    if chats:
                        client.is_logged_in = True
                        _set('connected', 'WhatsApp connected! Switching to background mode...', b64)
                        _time.sleep(1.5)
                        # Restart in headless mode to run silently in background
                        release_wa_client(email)
                        with _wa_client_lock:
                            bg_client = WhatsAppWebClient(visible=False, session_id=email)
                            bg_client._persistent = True
                            _wa_clients[email] = bg_client
                        bg_client.recover_session()
                        _set('connected', 'WhatsApp connected successfully!')
                        return
                    else:
                        with _school_reconnect_lock:
                            _school_reconnect[email]['screenshot'] = b64
                except Exception:
                    pass
                _time.sleep(3)

            _set('timeout', 'QR code not scanned in 5 minutes. Try again.')
            release_wa_client(email)

        except Exception as e:
            _set('error', f'Error: {e}')
            release_wa_client(email)

    threading.Thread(target=_reconnect, daemon=True).start()
    return jsonify({'ok': True})


@app.route('/api/whatsapp/status')
def api_school_whatsapp_status():
    """Return the WhatsApp connection status for the logged-in school."""
    email = current_user_email()
    with _school_reconnect_lock:
        status = dict(_school_reconnect.get(email, {}))
    if not status:
        with _wa_client_lock:
            client = _wa_clients.get(email)
        connected = client is not None and getattr(client, 'is_logged_in', False)
        status = {'status': 'connected' if connected else 'idle',
                  'message': 'WhatsApp is connected.' if connected else 'Not connected. Click Reconnect to link your WhatsApp.',
                  'screenshot': None}
    return jsonify(status)


# ── Manual Fee Collection (Cash / Counter) ────────────────────────────────────

@app.route('/fee-collection', methods=['GET', 'POST'])
def fee_collection():
    if request.method == 'POST':
        db = get_db_manager()
        try:
            roll         = request.form['roll_number'].strip()
            fee_id       = int(request.form['fee_record_id'])
            amount       = float(request.form['amount'])
            date_str     = request.form['payment_date']
            method       = request.form.get('payment_method') or 'Cash'
            receipt      = request.form.get('receipt_number') or None
            send_receipt = request.form.get('send_receipt') == '1'

            student = db.get_student_by_roll(roll)
            if not student:
                flash('Student not found.', 'danger')
                return redirect(url_for('fee_collection'))

            pd_date = datetime.strptime(date_str, '%Y-%m-%d')
            db.add_payment(
                student_id=student.id, amount_paid=amount,
                payment_date=pd_date, payment_method=method,
                receipt_number=receipt, fee_record_id=fee_id
            )

            # Force mark as paid regardless of partial amount (staff confirmed)
            conn = get_db()
            conn.execute(
                "UPDATE fee_records SET status='paid', outstanding_balance=0 WHERE id=?",
                (fee_id,)
            )
            conn.commit()
            conn.close()

            if send_receipt:
                fee_row = None
                try:
                    _conn = get_db()
                    fee_row = _conn.execute(
                        "SELECT month, year, challan_ref FROM fee_records WHERE id=?",
                        (fee_id,)
                    ).fetchone()
                    _conn.close()
                except Exception:
                    pass

                month_name = _MONTHS_SHORT[fee_row[0]] if fee_row and 1 <= (fee_row[0] or 0) <= 12 else ''
                year_str   = str(fee_row[1]) if fee_row else ''
                ref_str    = fee_row[2] if fee_row and fee_row[2] else ''
                msg = (
                    f"✅ *Fee Receipt — {student.name}*\n\n"
                    f"Amount   : Rs. {amount:,.0f}\n"
                    f"Month    : {month_name} {year_str}\n"
                    f"Method   : {method}\n"
                    f"Date     : {date_str}\n"
                    + (f"Receipt  : {receipt}\n" if receipt else '')
                    + (f"Ref      : {ref_str}\n" if ref_str else '')
                    + f"\nFee status: *PAID* ✓\nNo further reminders will be sent."
                )
                try:
                    client = get_wa_client()
                    client.send_text_message(student.parent_phone, msg)
                except Exception:
                    pass

            flash(f'Payment of Rs. {amount:,.0f} recorded for {student.name}. Fee marked PAID — reminders stopped.', 'success')

            # Get the payment id just inserted for the receipt
            try:
                _c = get_db()
                pay_id = _c.execute(
                    "SELECT id FROM payment_history WHERE student_id=? AND fee_record_id=? ORDER BY id DESC LIMIT 1",
                    (student.id, fee_id)
                ).fetchone()
                _c.close()
                if pay_id:
                    return redirect(url_for('fee_receipt', payment_id=pay_id[0]))
            except Exception:
                pass

        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            db.close()
        return redirect(url_for('fee_collection'))

    # Recent hand-collected payments
    conn = get_db()
    recent = conn.execute("""
        SELECT ph.id, s.name, s.class_name, s.roll_number, ph.amount_paid,
               ph.payment_date, ph.payment_method, ph.receipt_number,
               f.month, f.year, f.status, COALESCE(f.challan_ref,'')
        FROM payment_history ph
        JOIN students s ON s.id = ph.student_id
        LEFT JOIN fee_records f ON f.id = ph.fee_record_id
        WHERE ph.payment_method NOT LIKE '%Auto%'
          AND ph.payment_method NOT LIKE '%Screenshot%'
        ORDER BY ph.payment_date DESC LIMIT 100
    """).fetchall()
    conn.close()
    cols = ['pay_id','name','class_name','roll_number','amount','date',
            'method','receipt','month','year','fee_status','challan_ref']
    return render_template('fee_collection.html',
                           payments=[dict(zip(cols, r)) for r in recent],
                           now=datetime.now().strftime('%Y-%m-%d'))

# ─── Owner Admin Panel ────────────────────────────────────────────────────────

_wa_reconnect_status = {'status': 'idle', 'screenshot': None, 'message': ''}
_wa_reconnect_lock   = threading.Lock()

# ══════════════════════════════════════════════════════════════════════════════
# OWNER PANEL — License Management for All School Clients
# ══════════════════════════════════════════════════════════════════════════════

_LICENSES_DIR = Path(__file__).resolve().parent.parent / 'For_Owner' / 'licenses'
_LICENSES_DIR.mkdir(parents=True, exist_ok=True)

_SALT_LIC = "PAK-TURK-MAARIF-SECURE-SALT-2026"

def _lic_key(school_name):
    h = hashlib.sha256((school_name + '|' + _SALT_LIC).encode()).hexdigest()[:16].upper()
    return f"PTM-{h[:4]}-{h[4:8]}-{h[8:12]}-{h[12:16]}"

def _lic_sig(lic):
    data = f"{lic['school_name']}|{lic['license_key']}|{lic['plan_type']}|{lic['expiry_date']}|{lic['admin_phone']}|{_SALT_LIC}"
    return hashlib.sha256(data.encode()).hexdigest()

def _load_all_licenses():
    from datetime import date as _date
    result = []
    for f in sorted(_LICENSES_DIR.glob('*.lic')):
        try:
            lic = json.loads(f.read_text(encoding='utf-8'))
            expiry = _date.fromisoformat(lic['expiry_date'])
            days_left = (expiry - _date.today()).days
            if lic['status'] != 'suspended' and days_left < 0:
                lic['status'] = 'expired'
            lic['days_left'] = days_left
            lic['filename']  = f.name
            result.append(lic)
        except Exception:
            pass
    return sorted(result, key=lambda x: x.get('days_left', 9999))

@app.route('/owner')
@admin_required
def owner_panel():
    return render_template('owner_panel.html', licenses=_load_all_licenses())

@app.route('/owner/generate', methods=['POST'])
@admin_required
def owner_generate():
    from datetime import date as _date, timedelta
    school_name  = request.form.get('school_name', '').strip()
    admin_phone  = request.form.get('admin_phone', '').strip()
    plan_type    = request.form.get('plan_type', 'yearly')
    days         = {'yearly': 365, 'monthly': 30, 'trial': 7}.get(plan_type, 365)
    expiry_date  = (_date.today() + timedelta(days=days)).isoformat()
    license_key  = _lic_key(school_name)
    lic = {
        'school_name':  school_name,
        'license_key':  license_key,
        'plan_type':    plan_type,
        'expiry_date':  expiry_date,
        'status':       'active',
        'admin_phone':  admin_phone,
        'signature':    '',
        'support': {
            'phone':          '+923455651152',
            'email':          'engrimranmanik27@gmail.com',
            'bank_name':      'HBL',
            'account_number': '11897900146103',
            'account_title':  'MUHAMMAD IMRAN',
            'iban':           'PK24HABB0011897900146103',
            'branch':         'PAROA',
            'monthly_price':  '5000',
            'yearly_price':   '50000',
        },
        'payment_history': [],
    }
    lic['signature'] = _lic_sig(lic)
    safe_name = school_name.replace(' ', '_').replace('/', '_')
    out_file  = _LICENSES_DIR / f"{safe_name}.lic"
    out_file.write_text(json.dumps(lic, indent=2), encoding='utf-8')
    flash(f"License generated for {school_name} — key: {license_key}", 'success')
    return redirect(url_for('owner_panel'))

@app.route('/owner/suspend/<filename>', methods=['POST'])
@admin_required
def owner_suspend(filename):
    f = _LICENSES_DIR / filename
    if f.exists():
        lic = json.loads(f.read_text(encoding='utf-8'))
        lic['status'] = 'suspended'
        f.write_text(json.dumps(lic, indent=2), encoding='utf-8')
        notify = request.form.get('notify') == '1'
        if notify:
            admin_phone   = lic.get('admin_phone', '')
            school_name   = lic.get('school_name', 'School')
            sup           = lic.get('support', {})
            monthly_price = sup.get('monthly_price', '5000')
            yearly_price  = sup.get('yearly_price', '50000')
            support_phone = sup.get('phone', '')
            def _notify():
                msg = (
                    f"*Fee Sender — Service SUSPENDED*\n\n"
                    f"Dear {school_name},\n\n"
                    f"Your fee sender service has been *suspended* due to non-payment.\n\n"
                    f"To restore service immediately, please pay the renewal fee:\n"
                    f"Monthly : Rs. {monthly_price}\n"
                    f"Yearly  : Rs. {yearly_price}\n\n"
                    f"Send payment screenshot to {support_phone} for instant activation.\n"
                    f"Support: {support_phone}"
                )
                try:
                    client = get_wa_client()
                    if admin_phone:
                        client.send_text_message(admin_phone, msg)
                except Exception:
                    pass
            threading.Thread(target=_notify, daemon=True).start()
        flash(f"{lic['school_name']} has been SUSPENDED.", 'danger')
    return redirect(url_for('owner_panel'))


@app.route('/owner/activate/<filename>', methods=['POST'])
@admin_required
def owner_activate(filename):
    f = _LICENSES_DIR / filename
    if f.exists():
        lic = json.loads(f.read_text(encoding='utf-8'))
        lic['status'] = 'active'
        f.write_text(json.dumps(lic, indent=2), encoding='utf-8')
        notify = request.form.get('notify') == '1'
        if notify:
            admin_phone = lic.get('admin_phone', '')
            school_name = lic.get('school_name', 'School')
            expiry_date = lic.get('expiry_date', '')
            def _notify():
                msg = (
                    f"*Fee Sender — Service RESTORED*\n\n"
                    f"Dear {school_name},\n\n"
                    f"Your fee sender service has been *reactivated*.\n"
                    f"License valid until: *{expiry_date}*\n\n"
                    f"You can now send fee challans normally. Thank you!"
                )
                try:
                    client = get_wa_client()
                    if admin_phone:
                        client.send_text_message(admin_phone, msg)
                except Exception:
                    pass
            threading.Thread(target=_notify, daemon=True).start()
        flash(f"{lic['school_name']} has been ACTIVATED.", 'success')
    return redirect(url_for('owner_panel'))


@app.route('/owner/send-warning', methods=['POST'])
@admin_required
def owner_send_warning():
    """Send a custom warning message to a specific school via WhatsApp."""
    filename = request.form.get('filename', '')
    message  = request.form.get('warning_message', '').strip()
    if not filename or not message:
        flash('Warning message cannot be empty.', 'danger')
        return redirect(url_for('owner_panel'))
    f = _LICENSES_DIR / filename
    if not f.exists():
        flash('License file not found.', 'danger')
        return redirect(url_for('owner_panel'))
    lic         = json.loads(f.read_text(encoding='utf-8'))
    admin_phone = lic.get('admin_phone', '')
    school_name = lic.get('school_name', 'School')
    if not admin_phone:
        flash(f'No WhatsApp number on file for {school_name}.', 'danger')
        return redirect(url_for('owner_panel'))
    def _send():
        full_msg = f"*Fee Sender — Notice for {school_name}*\n\n{message}"
        try:
            client = get_wa_client()
            client.send_text_message(admin_phone, full_msg)
        except Exception:
            pass
    threading.Thread(target=_send, daemon=True).start()
    flash(f'Warning sent to {school_name} ({admin_phone}) via WhatsApp.', 'success')
    return redirect(url_for('owner_panel'))

@app.route('/owner/renew', methods=['POST'])
@admin_required
def owner_renew():
    from datetime import date as _date, timedelta
    filename      = request.form.get('filename', '')
    plan_type     = request.form.get('plan_type', 'yearly')
    txn_ref       = request.form.get('transaction_ref', '').strip()
    days          = {'yearly': 365, 'monthly': 30, 'trial': 7}.get(plan_type, 365)
    f = _LICENSES_DIR / filename
    if f.exists():
        lic = json.loads(f.read_text(encoding='utf-8'))
        new_expiry        = (_date.today() + timedelta(days=days)).isoformat()
        lic['plan_type']  = plan_type
        lic['expiry_date']= new_expiry
        lic['status']     = 'active'
        lic['signature']  = _lic_sig(lic)
        lic.setdefault('payment_history', []).append({
            'date': _date.today().isoformat(),
            'plan_type': plan_type,
            'transaction_ref': txn_ref,
            'new_expiry': new_expiry,
        })
        f.write_text(json.dumps(lic, indent=2), encoding='utf-8')
        flash(f"{lic['school_name']} renewed — expires {new_expiry}", 'success')
    return redirect(url_for('owner_panel'))

@app.route('/owner/download/<filename>')
@admin_required
def owner_download(filename):
    f = _LICENSES_DIR / filename
    if not f.exists():
        flash('License file not found.', 'danger')
        return redirect(url_for('owner_panel'))
    return send_file(str(f), as_attachment=True, download_name='license.lic')

# ─────────────────────────────────────────────────────────────────────────────

@app.route('/admin')
@admin_required
def admin_page():
    with _wa_reconnect_lock:
        status = dict(_wa_reconnect_status)

    # System health checks (use short timeout to avoid blocking)
    health = {
        'dashboard': True,
        'database':  False,
        'whatsapp':  any(getattr(c, 'is_logged_in', False) for c in _wa_clients.values()),
        'license':   license_info().get('status') == 'active',
    }
    stats = {'total_students': 0, 'sent_this_month': 0, 'failed_total': 0}
    try:
        import sqlite3 as _sq2
        db_url = settings.DATABASE_URL.replace('sqlite:///', '')
        if not os.path.isabs(db_url):
            db_url = str(settings.BASE_DIR / db_url)
        conn = _sq2.connect(db_url, timeout=3)
        stats['total_students']  = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        stats['sent_this_month'] = conn.execute("SELECT COUNT(*) FROM sent_messages WHERE status='sent'").fetchone()[0]
        stats['failed_total']    = conn.execute("SELECT COUNT(*) FROM sent_messages WHERE status='failed'").fetchone()[0]
        conn.close()
        health['database'] = True
    except Exception:
        pass

    lc = license_info()
    alerts = _load_license_alerts()
    return render_template('admin.html', health=health, stats=stats, lc=lc,
                           wa_status=status, alerts=alerts)

@app.route('/admin/whatsapp-reconnect', methods=['POST'])
def admin_whatsapp_reconnect():
    """Release old client and start fresh login with visible Chrome for QR scan."""
    with _wa_reconnect_lock:
        _wa_reconnect_status['status']     = 'starting'
        _wa_reconnect_status['screenshot'] = None
        _wa_reconnect_status['message']    = 'Opening Chrome...'

    def _reconnect():
        from core.whatsapp_web_client import WhatsAppWebClient
        import base64, io, sys

        _admin_key = '__admin__'
        release_wa_client(_admin_key)

        _headless_server = (sys.platform != 'win32' and
                            not os.environ.get('DISPLAY'))

        with _wa_client_lock:
            _admin_client = WhatsAppWebClient(visible=not _headless_server, session_id=_admin_key)
            _admin_client._persistent = True
            _wa_clients[_admin_key] = _admin_client

        with _wa_reconnect_lock:
            _wa_reconnect_status['status']  = 'qr_waiting'
            if _headless_server:
                _wa_reconnect_status['message'] = 'Loading WhatsApp Web... QR code will appear below in a few seconds. Scan it with your phone.'
            else:
                _wa_reconnect_status['message'] = 'Chrome opened — QR code is showing. Tell school to scan.'

        # Navigate to WhatsApp Web
        try:
            if not _admin_client.driver:
                _admin_client.initialize_driver()
            _admin_client.driver.get("https://web.whatsapp.com")

            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.common.by import By
            import time

            for _ in range(100):
                try:
                    png = None
                    try:
                        qr_el = _admin_client.driver.find_element(
                            By.CSS_SELECTOR, "canvas[aria-label='Scan this QR code to link a device']"
                        )
                        png = qr_el.screenshot_as_png
                    except Exception:
                        pass
                    if not png:
                        try:
                            qr_el = _admin_client.driver.find_element(
                                By.CSS_SELECTOR, "div[data-testid='qrcode'] canvas, canvas"
                            )
                            png = qr_el.screenshot_as_png
                        except Exception:
                            pass
                    if not png:
                        png = _admin_client.driver.get_screenshot_as_png()
                    b64 = base64.b64encode(png).decode('utf-8')
                    with _wa_reconnect_lock:
                        _wa_reconnect_status['screenshot'] = b64

                    chat_list = _admin_client.driver.find_elements(
                        By.CSS_SELECTOR, "div[aria-label='Chat list']"
                    )
                    if chat_list:
                        _admin_client.is_logged_in = True
                        with _wa_reconnect_lock:
                            _wa_reconnect_status['status']     = 'connected'
                            _wa_reconnect_status['message']    = 'WhatsApp connected! Switching to background mode...'
                            _wa_reconnect_status['screenshot'] = b64
                        try:
                            time.sleep(1.5)
                            release_wa_client(_admin_key)
                            with _wa_client_lock:
                                bg = WhatsAppWebClient(visible=False, session_id=_admin_key)
                                bg._persistent = True
                                _wa_clients[_admin_key] = bg
                            bg.recover_session()
                        except Exception:
                            pass
                        with _wa_reconnect_lock:
                            _wa_reconnect_status['status']  = 'connected'
                            _wa_reconnect_status['message'] = 'WhatsApp connected successfully!'
                        return
                except Exception:
                    pass
                time.sleep(3)

            with _wa_reconnect_lock:
                _wa_reconnect_status['status']  = 'timeout'
                _wa_reconnect_status['message'] = 'QR code not scanned within 5 minutes. Try again.'
            release_wa_client(_admin_key)

        except Exception as e:
            with _wa_reconnect_lock:
                _wa_reconnect_status['status']  = 'error'
                _wa_reconnect_status['message'] = f'Error: {str(e)}'
            release_wa_client(_admin_key)

    threading.Thread(target=_reconnect, daemon=True).start()
    return jsonify({'ok': True})

@app.route('/api/admin/whatsapp-status')
def api_whatsapp_status():
    with _wa_reconnect_lock:
        return jsonify(dict(_wa_reconnect_status))

@app.route('/admin/send-license-alert', methods=['POST'])
def admin_send_license_alert_now():
    """Manually trigger a license renewal reminder to the school right now."""
    def _send():
        lc = license_info()
        admin_phone  = lc.get('admin_phone', '')
        owner_phone  = lc.get('support_phone', '') or admin_phone
        school_name  = lc.get('school_name', 'School')
        expiry_date  = lc.get('expiry_date', '')
        days_left    = lc.get('days_left', '?')
        bank_name    = lc.get('bank_name', '')
        account_num  = lc.get('account_number', '')
        account_title= lc.get('account_title', '')
        iban         = lc.get('iban', '')
        monthly_price= lc.get('monthly_price', '5000')
        yearly_price = lc.get('yearly_price', '50000')

        msg = (
            f"*Fee Sender — License Renewal Reminder*\n\n"
            f"Dear {school_name},\n\n"
            f"Your license expires on *{expiry_date}* ({days_left} days remaining).\n\n"
            f"*Renewal Payment Details:*\n"
            f"Bank       : {bank_name}\n"
            f"Account No : {account_num}\n"
            f"Title      : {account_title}\n"
            f"IBAN       : {iban}\n\n"
            f"Monthly : Rs. {monthly_price}\n"
            f"Yearly  : Rs. {yearly_price}\n\n"
            f"After payment, send screenshot to {owner_phone}.\n"
            f"License renewed within 24 hours."
        )
        try:
            client = get_wa_client()
            if admin_phone:
                client.send_text_message(admin_phone, msg)
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()
    flash(f'Renewal reminder sent to school via WhatsApp.', 'success')
    return redirect(url_for('admin_page'))

@app.route('/admin/block-client', methods=['POST'])
@admin_required
def admin_block_client():
    """Suspend the school's license — blocks all challan sending immediately."""
    try:
        data = json.loads(_LICENSE_FILE.read_text(encoding='utf-8'))
        data['status'] = 'suspended'
        _LICENSE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')

        # Notify school via WhatsApp in background
        notify = request.form.get('notify') == '1'
        if notify:
            lc = license_info()
            admin_phone = lc.get('admin_phone', '')
            owner_phone = lc.get('support_phone', '') or admin_phone
            school_name = lc.get('school_name', 'School')
            monthly_price = lc.get('monthly_price', '5000')
            yearly_price  = lc.get('yearly_price', '50000')
            def _notify():
                msg = (
                    f"*Fee Sender — Service SUSPENDED*\n\n"
                    f"Dear {school_name},\n\n"
                    f"Your fee sender service has been *suspended* due to non-payment.\n\n"
                    f"To restore service immediately, please pay the renewal fee:\n"
                    f"Monthly : Rs. {monthly_price}\n"
                    f"Yearly  : Rs. {yearly_price}\n\n"
                    f"Send payment screenshot to {owner_phone} for instant activation.\n"
                    f"Support: {owner_phone}"
                )
                try:
                    client = get_wa_client()
                    if admin_phone:
                        client.send_text_message(admin_phone, msg)
                except Exception:
                    pass
            threading.Thread(target=_notify, daemon=True).start()

        flash('Client BLOCKED — license suspended. Challan sending is now disabled.', 'danger')
    except Exception as e:
        flash(f'Error blocking client: {e}', 'danger')
    return redirect(url_for('admin_page'))


@app.route('/admin/unblock-client', methods=['POST'])
@admin_required
def admin_unblock_client():
    """Restore the school's license to active."""
    try:
        data = json.loads(_LICENSE_FILE.read_text(encoding='utf-8'))
        data['status'] = 'active'
        _LICENSE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')

        notify = request.form.get('notify') == '1'
        if notify:
            lc = license_info()
            admin_phone = lc.get('admin_phone', '')
            school_name = lc.get('school_name', 'School')
            expiry_date = lc.get('expiry_date', '')
            def _notify():
                msg = (
                    f"*Fee Sender — Service RESTORED*\n\n"
                    f"Dear {school_name},\n\n"
                    f"Your fee sender service has been *reactivated*.\n"
                    f"License valid until: *{expiry_date}*\n\n"
                    f"You can now send fee challans normally. Thank you!"
                )
                try:
                    client = get_wa_client()
                    if admin_phone:
                        client.send_text_message(admin_phone, msg)
                except Exception:
                    pass
            threading.Thread(target=_notify, daemon=True).start()

        flash('Client UNBLOCKED — license restored to active.', 'success')
    except Exception as e:
        flash(f'Error unblocking client: {e}', 'danger')
    return redirect(url_for('admin_page'))


@app.route('/admin/send-warning', methods=['POST'])
@admin_required
def admin_send_warning():
    """Send a custom warning message to the school via WhatsApp."""
    message = request.form.get('warning_message', '').strip()
    if not message:
        flash('Warning message cannot be empty.', 'danger')
        return redirect(url_for('admin_page'))

    lc = license_info()
    admin_phone = lc.get('admin_phone', '')
    school_name = lc.get('school_name', 'School')

    if not admin_phone:
        flash('No admin phone number found in license file.', 'danger')
        return redirect(url_for('admin_page'))

    def _send():
        full_msg = f"*Fee Sender — Notice for {school_name}*\n\n{message}"
        try:
            client = get_wa_client()
            client.send_text_message(admin_phone, full_msg)
        except Exception:
            pass

    threading.Thread(target=_send, daemon=True).start()
    flash(f'Warning message sent to {school_name} ({admin_phone}) via WhatsApp.', 'success')
    return redirect(url_for('admin_page'))


@app.route('/admin/whatsapp-disconnect', methods=['POST'])
def admin_whatsapp_disconnect():
    release_wa_client()
    with _wa_reconnect_lock:
        _wa_reconnect_status['status']     = 'idle'
        _wa_reconnect_status['screenshot'] = None
        _wa_reconnect_status['message']    = 'Disconnected.'
    flash('WhatsApp disconnected.', 'info')
    # Return to the page the user came from. This endpoint is used by both the
    # owner admin panel AND the school-facing home / mobile / app pages, so we
    # must NOT force a redirect to admin_page (which is PIN-protected and would
    # bounce school staff to the admin login).
    return redirect(request.referrer or url_for('index'))

# ─── Reminders ────────────────────────────────────────────────────────────────

@app.route('/reminders', methods=['GET', 'POST'])
def reminders():
    if request.method == 'POST':
        s = _load_reminder_settings()
        s['enabled']              = request.form.get('enabled') == '1'
        s['3day']['enabled']      = request.form.get('3day_enabled') == '1'
        s['3day']['message']      = request.form.get('3day_message', s['3day']['message']).strip()
        s['due']['enabled']       = request.form.get('due_enabled') == '1'
        s['due']['message']       = request.form.get('due_message', s['due']['message']).strip()
        s['overdue']['enabled']   = request.form.get('overdue_enabled') == '1'
        s['overdue']['message']   = request.form.get('overdue_message', s['overdue']['message']).strip()
        _save_reminder_settings(s)
        flash('Reminder settings saved.', 'success')
        return redirect(url_for('reminders'))

    settings_r = _load_reminder_settings()

    # Load reminder history
    conn = get_db()
    history = conn.execute("""
        SELECT rl.id, s.name, s.class_name, s.roll_number, rl.phone_number,
               rl.reminder_type, rl.status, rl.sent_at,
               f.outstanding_balance, f.due_date
        FROM reminder_logs rl
        JOIN students s  ON s.id  = rl.student_id
        JOIN fee_records f ON f.id = rl.fee_record_id
        ORDER BY rl.sent_at DESC LIMIT 200
    """).fetchall()
    conn.close()
    cols = ['id','name','class_name','roll_number','phone','type','status','sent_at','balance','due_date']
    history = [dict(zip(cols, r)) for r in history]

    return render_template('reminders.html', settings=settings_r, history=history)

# ─── Scheduler ────────────────────────────────────────────────────────────────

@app.route('/scheduler')
def scheduler():
    with _sched_lock:
        schedules = _load_schedules()
    input_files = sorted(
        [f.name for f in UPLOAD_DIR.glob('*.xlsx')] +
        [f.name for f in UPLOAD_DIR.glob('*.xls')]  +
        [f.name for f in UPLOAD_DIR.glob('*.csv')]
    )
    return render_template('scheduler.html',
                           schedules=schedules,
                           schools=all_schools(),
                           input_files=input_files,
                           now=datetime.now().strftime('%Y-%m-%d %H:%M'))

@app.route('/scheduler/add', methods=['POST'])
def scheduler_add():
    sid       = request.form.get('school_id', 'default')
    file_name = request.form.get('file_name', '').strip()
    day       = int(request.form.get('day', 1))
    hour      = int(request.form.get('hour', 9))
    minute    = int(request.form.get('minute', 0))
    label     = request.form.get('label', '').strip() or f"Monthly send — day {day}"

    if not file_name:
        flash('Please select an Excel file.', 'danger')
        return redirect(url_for('scheduler'))

    entry = {
        'id':          str(_uuid.uuid4())[:8],
        'label':       label,
        'school_id':   sid,
        'file_name':   file_name,
        'day':         day,
        'hour':        hour,
        'minute':      minute,
        'enabled':     True,
        'created_at':  datetime.now().strftime('%Y-%m-%d %H:%M'),
        'next_run':    _next_run_str(day, hour, minute),
        'last_run':    None,
        'last_status': None,
        'run_count':   0,
    }
    with _sched_lock:
        schedules = _load_schedules()
        schedules.append(entry)
        _save_schedules(schedules)

    flash(f'Schedule "{label}" created — next run: {entry["next_run"]}', 'success')
    return redirect(url_for('scheduler'))

@app.route('/scheduler/<sid>/toggle', methods=['POST'])
def scheduler_toggle(sid):
    with _sched_lock:
        schedules = _load_schedules()
        for s in schedules:
            if s['id'] == sid:
                s['enabled'] = not s.get('enabled', True)
                if s['enabled']:
                    s['next_run'] = _next_run_str(s['day'], s['hour'], s['minute'])
                break
        _save_schedules(schedules)
    return redirect(url_for('scheduler'))

@app.route('/scheduler/<sid>/delete', methods=['POST'])
def scheduler_delete(sid):
    with _sched_lock:
        schedules = [s for s in _load_schedules() if s['id'] != sid]
        _save_schedules(schedules)
    flash('Schedule deleted.', 'success')
    return redirect(url_for('scheduler'))

@app.route('/scheduler/<sid>/run-now', methods=['POST'])
def scheduler_run_now(sid):
    with _sched_lock:
        schedules = _load_schedules()
        target = next((s for s in schedules if s['id'] == sid), None)
    if not target:
        flash('Schedule not found.', 'danger')
        return redirect(url_for('scheduler'))

    # Mark as running immediately so the UI shows it
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    with _sched_lock:
        schedules = _load_schedules()
        for s in schedules:
            if s['id'] == sid:
                s['last_run']    = now_str
                s['last_status'] = 'Running…'
                break
        _save_schedules(schedules)

    dry_run = request.form.get('dry_run') == '1'

    # Run in background thread — don't block the HTTP request
    def _bg_run():
        result = _execute_schedule(target, dry_run=dry_run)
        done   = datetime.now().strftime('%Y-%m-%d %H:%M')
        with _sched_lock:
            data = _load_schedules()
            for s in data:
                if s['id'] == sid:
                    s['last_run']    = done
                    s['last_status'] = result
                    s['run_count']   = s.get('run_count', 0) + 1
                    s['next_run']    = _next_run_str(s['day'], s['hour'], s['minute'])
                    break
            _save_schedules(data)

    threading.Thread(target=_bg_run, daemon=True).start()
    flash('Send job started in background — check back in a few minutes for results.', 'info')
    return redirect(url_for('scheduler'))

@app.route('/api/stats')
def api_stats():
    return jsonify(db_stats())

# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == '__main__':
    print("\n" + "="*60)
    print("  School Fee Sender Dashboard  [v2-PIN-PROTECTED]")
    print("  Open in browser: http://localhost:8081")
    print("="*60 + "\n")
    app.run(debug=False, host='0.0.0.0', port=8081, threaded=True)
