"""
School Fee Sender — Web Dashboard
Run: python dashboard/app.py
Open: http://localhost:5000
"""
import sys, os, uuid as _uuid, json, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify, Response
from pathlib import Path
from datetime import datetime
from sqlalchemy import text
import shutil, io

from config.settings import settings
from core.school_profile import SchoolProfile
from core.challan_generator import ChallanGenerator
from core.file_parser import FileParser
from core.validator import Validator
from database.models import init_db, upgrade_db
from database.db_manager import DatabaseManager

app = Flask(__name__)
app.secret_key = os.getenv('DASHBOARD_SECRET', 'school-fee-dashboard-2026')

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

@app.context_processor
def inject_license():
    return {'license': license_info()}

_APP_DIR    = Path(__file__).resolve().parent.parent
SCHOOLS_DIR = Path(os.environ.get('SCHOOLS_DATA_DIR', str(_APP_DIR / 'schools')))
UPLOAD_DIR  = _APP_DIR / 'data' / 'input'
TEMP_DIR    = _APP_DIR / 'data' / 'input' / '.tmp'
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)

# ── Scheduler helpers ─────────────────────────────────────────────────────────

SCHEDULES_FILE = _APP_DIR / 'data' / 'schedules.json'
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

# ── Helpers ───────────────────────────────────────────────────────────────────

def get_db():
    from database.models import get_engine
    return get_engine().connect()

def all_schools():
    profiles = SchoolProfile.load_all(str(SCHOOLS_DIR))
    if not profiles:
        # Auto-create default from .env
        p = SchoolProfile.from_settings(settings)
        p.save(str(SCHOOLS_DIR / 'default' / 'profile.yaml'))
        profiles = {'default': p}
    return profiles

def db_stats():
    conn = get_db()
    now = datetime.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_end = month_start.replace(month=now.month % 12 + 1, year=now.year + (1 if now.month == 12 else 0))
    stats = {}
    stats['total_students'] = conn.execute(text("SELECT COUNT(*) FROM students")).fetchone()[0]
    stats['sent_this_month'] = conn.execute(
        text("SELECT COUNT(*) FROM sent_messages WHERE status='sent' AND created_at >= :s AND created_at < :e"),
        {"s": month_start, "e": month_end}
    ).fetchone()[0]
    stats['failed_total'] = conn.execute(
        text("SELECT COUNT(*) FROM sent_messages WHERE status='failed'")
    ).fetchone()[0]
    stats['total_fees'] = conn.execute(
        text("SELECT COALESCE(SUM(total_amount),0) FROM fee_records")
    ).fetchone()[0]
    stats['pending_fees'] = conn.execute(
        text("SELECT COALESCE(SUM(outstanding_balance),0) FROM fee_records WHERE status!='paid'")
    ).fetchone()[0]
    conn.close()
    return stats

# ── Routes ────────────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return render_template('index.html', stats=db_stats(), schools=all_schools())

@app.route('/license')
def license_page():
    from datetime import date, timedelta
    lc = license_info()
    PLAN_DAYS = {'monthly': 30, 'yearly': 365, 'trial': 7}
    total_days = PLAN_DAYS.get(lc.get('plan_type', ''), 30)
    days_left  = lc.get('days_left') or 0
    if days_left < 0:
        days_left = 0
    days_used  = max(0, total_days - days_left)
    progress   = round((days_used / total_days) * 100) if total_days else 0
    return render_template('license.html', lc=lc, total_days=total_days,
                           days_used=days_used, progress=progress)

@app.route('/license/renew', methods=['POST'])
def license_renew():
    from core.license import renew_license
    plan_type       = request.form.get('plan_type', '').strip()
    transaction_ref = request.form.get('transaction_ref', '').strip()
    payer_name      = request.form.get('payer_name', '').strip()
    amount_paid     = request.form.get('amount_paid', '').strip()
    ok, msg = renew_license(plan_type, transaction_ref, payer_name, amount_paid)
    if ok:
        flash(msg, 'success')
    else:
        flash(msg, 'danger')
    return redirect(url_for('license_page'))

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
    return render_template('schools.html', schools=all_schools())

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


@app.route('/schools/new', methods=['GET', 'POST'])
def school_new():
    if request.method == 'POST':
        sid = request.form['school_id'].strip().replace(' ', '_').lower()
        if not sid:
            flash('School ID is required.', 'danger')
            return redirect(url_for('school_new'))
        p = SchoolProfile(
            school_id=sid,
            name=request.form.get('name', ''),
            address=request.form.get('address', ''),
            phone=request.form.get('phone', ''),
            email=request.form.get('email', ''),
            bank_name=request.form.get('bank_name', ''),
            account_number=request.form.get('account_number', ''),
            account_title=request.form.get('account_title', ''),
            primary_color=request.form.get('primary_color', '#2563EB'),
            header_color=request.form.get('header_color', '#1E3A5F'),
            license_key=request.form.get('license_key', ''),
        )
        # Save logo if uploaded
        logo = request.files.get('logo')
        if logo and logo.filename:
            logo_dir = SCHOOLS_DIR / sid
            logo_dir.mkdir(parents=True, exist_ok=True)
            ext = Path(logo.filename).suffix.lower()
            logo_path = str(logo_dir / f'logo{ext}')
            logo.save(logo_path)
            p.logo_path = logo_path
        p.save(str(SCHOOLS_DIR / sid / 'profile.yaml'))
        flash(f'School "{p.name}" created successfully.', 'success')
        return redirect(url_for('schools'))
    return render_template('school_form.html', school=None, action='New')

@app.route('/schools/<sid>/edit', methods=['GET', 'POST'])
def school_edit(sid):
    profiles = all_schools()
    profile = profiles.get(sid)
    if not profile:
        flash('School not found.', 'danger')
        return redirect(url_for('schools'))

    if request.method == 'POST':
        profile.name           = request.form.get('name', profile.name)
        profile.address        = request.form.get('address', profile.address)
        profile.phone          = request.form.get('phone', profile.phone)
        profile.email          = request.form.get('email', profile.email)
        profile.bank_name      = request.form.get('bank_name', profile.bank_name)
        profile.account_number = request.form.get('account_number', profile.account_number)
        profile.account_title  = request.form.get('account_title', profile.account_title)
        profile.primary_color  = request.form.get('primary_color', profile.primary_color)
        profile.header_color   = request.form.get('header_color', profile.header_color)
        profile.license_key    = request.form.get('license_key', profile.license_key)

        logo = request.files.get('logo')
        if logo and logo.filename:
            logo_dir = SCHOOLS_DIR / sid
            logo_dir.mkdir(parents=True, exist_ok=True)
            ext = Path(logo.filename).suffix.lower()
            logo_path = str(logo_dir / f'logo{ext}')
            logo.save(logo_path)
            profile.logo_path = logo_path

        # Voucher template PDF upload — replaces the pixel-perfect layout
        voucher_pdf = request.files.get('voucher_template')
        if voucher_pdf and voucher_pdf.filename:
            logo_dir = SCHOOLS_DIR / sid
            logo_dir.mkdir(parents=True, exist_ok=True)
            tmpl_path = logo_dir / 'original_voucher.pdf'
            voucher_pdf.save(str(tmpl_path))
            profile.voucher_template_pdf = str(tmpl_path)
            # Clear stale template cache so it rebuilds from new PDF
            if profile.voucher_template_cache:
                old_cache = Path(profile.voucher_template_cache)
                if not old_cache.is_absolute():
                    old_cache = settings.BASE_DIR / old_cache
                if old_cache.exists():
                    old_cache.unlink()
            profile.voucher_template_cache = None

        profile.save(profile.profile_yaml_path())
        flash(f'School "{profile.name}" updated.', 'success')
        return redirect(url_for('schools'))

    return render_template('school_form.html', school=profile, action='Edit')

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
    rows = conn.execute(text("""
        SELECT s.id, s.name, s.class_name, s.roll_number, s.parent_phone,
               COALESCE(f.outstanding_balance,0) as balance,
               COALESCE(f.status,'—') as fee_status,
               COALESCE(f.due_date,'—') as due_date
        FROM students s
        LEFT JOIN fee_records f ON f.student_id=s.id
        ORDER BY s.class_name, s.name
    """)).fetchall()
    conn.close()
    return render_template('students.html', students=rows, schools=all_schools())

@app.route('/students/add', methods=['GET', 'POST'])
def student_add():
    if request.method == 'POST':
        db = DatabaseManager()
        try:
            db.create_student(
                name=request.form['name'],
                class_name=request.form['class_name'],
                roll_number=request.form['roll_number'],
                parent_phone=request.form['parent_phone'],
            )
            # Optionally add fee record
            if request.form.get('total_amount'):
                from core.file_parser import FileParser
                student = db.get_student_by_roll(request.form['roll_number'])
                due = datetime.strptime(request.form['due_date'], '%Y-%m-%d')
                db.create_fee_record(
                    student_id=student.id,
                    tuition_fee=float(request.form.get('tuition_fee') or 0),
                    transport_fee=float(request.form.get('transport_fee') or 0),
                    other_fees=float(request.form.get('other_fees') or 0),
                    total_amount=float(request.form['total_amount']),
                    outstanding_balance=float(request.form.get('outstanding_balance') or request.form['total_amount']),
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
    row = conn.execute(text("SELECT * FROM students WHERE id=:id"), {"id": sid}).fetchone()
    conn.close()
    if not row:
        flash('Student not found.', 'danger')
        return redirect(url_for('students'))

    if request.method == 'POST':
        conn = get_db()
        conn.execute(text("""
            UPDATE students SET name=:name,class_name=:cls,roll_number=:roll,parent_phone=:phone,updated_at=:updated
            WHERE id=:id
        """), {
            "name": request.form['name'], "cls": request.form['class_name'],
            "roll": request.form['roll_number'], "phone": request.form['parent_phone'],
            "updated": datetime.now().isoformat(), "id": sid
        })
        conn.commit(); conn.close()
        flash('Student updated.', 'success')
        return redirect(url_for('students'))

    student = dict(zip(['id','name','class_name','roll_number','parent_phone',
                        'created_at','updated_at'], row))
    return render_template('student_form.html', student=student)

@app.route('/students/<int:sid>/delete', methods=['POST'])
def student_delete(sid):
    conn = get_db()
    conn.execute(text('DELETE FROM payment_history WHERE student_id=:id'), {"id": sid})
    conn.execute(text('DELETE FROM sent_messages WHERE student_id=:id'), {"id": sid})
    conn.execute(text('DELETE FROM fee_records WHERE student_id=:id'), {"id": sid})
    conn.execute(text('DELETE FROM students WHERE id=:id'), {"id": sid})
    conn.commit(); conn.close()
    flash('Student deleted.', 'success')
    return redirect(url_for('students'))

@app.route('/students/delete-selected', methods=['POST'])
def students_delete_selected():
    ids = request.form.getlist('selected_ids')
    if not ids:
        flash('No students selected.', 'warning')
        return redirect(url_for('students'))
    conn = get_db()
    for sid in ids:
        conn.execute(text('DELETE FROM payment_history WHERE student_id=:id'), {"id": sid})
        conn.execute(text('DELETE FROM sent_messages WHERE student_id=:id'), {"id": sid})
        conn.execute(text('DELETE FROM fee_records WHERE student_id=:id'), {"id": sid})
        conn.execute(text('DELETE FROM students WHERE id=:id'), {"id": sid})
    conn.commit(); conn.close()
    flash(f'{len(ids)} student(s) deleted.', 'success')
    return redirect(url_for('students'))

@app.route('/students/delete-all', methods=['POST'])
def students_delete_all():
    conn = get_db()
    conn.execute(text('DELETE FROM payment_history'))
    conn.execute(text('DELETE FROM sent_messages'))
    conn.execute(text('DELETE FROM fee_records'))
    conn.execute(text('DELETE FROM students'))
    conn.commit(); conn.close()
    flash('All student data cleared.', 'success')
    return redirect(url_for('students'))

@app.route('/students/upload', methods=['POST'])
def students_upload():
    f = request.files.get('excel_file')
    if not f or not f.filename:
        flash('No file selected.', 'danger')
        return redirect(url_for('students'))
    dest = UPLOAD_DIR / f.filename
    f.save(str(dest))
    flash(f'File "{f.filename}" uploaded to data/input/. Use Send Challans to process it.', 'success')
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
        parser  = FileParser()
        validator = Validator()
        try:
            records = parser.parse_file(str(file_path))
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
    """Launch the send job (runs synchronously for small batches)."""
    from main import SchoolFeeSender
    school_id = request.form.get('school_id', 'default')
    file_name = request.form.get('file_name')
    dry_run   = request.form.get('dry_run') == '1'
    file_path = UPLOAD_DIR / file_name

    profiles = all_schools()
    profile  = profiles.get(school_id)

    # Patch challan generator to use school profile
    original_init = ChallanGenerator.__init__
    def patched_init(self, format_type='pdf', school_profile=None):
        original_init(self, format_type=format_type, school_profile=profile)
    ChallanGenerator.__init__ = patched_init

    try:
        app_obj = SchoolFeeSender(dry_run=dry_run)
        app_obj.process_file(str(file_path))
        stats = app_obj.stats
    except Exception as e:
        flash(f'Send error: {e}', 'danger')
        return redirect(url_for('send'))
    finally:
        ChallanGenerator.__init__ = original_init

    flash(
        f"Done — Sent: {stats['sent_success']} | "
        f"Failed: {stats['sent_failed']} | "
        f"Skipped (paid): {stats['skipped_paid']} | "
        f"Skipped (duplicate): {stats['skipped_duplicate']}",
        'success' if stats['sent_failed'] == 0 else 'warning'
    )
    return redirect(url_for('history'))

# ─── History ──────────────────────────────────────────────────────────────────

@app.route('/history')
def history():
    conn = get_db()
    rows = conn.execute(text("""
        SELECT m.challan_id, s.name, s.class_name, s.roll_number, m.phone_number,
               m.status, m.sent_at, m.retry_count, m.error_message,
               f.total_amount, f.outstanding_balance
        FROM sent_messages m
        JOIN students s ON s.id=m.student_id
        LEFT JOIN fee_records f ON f.id=m.fee_record_id
        ORDER BY m.created_at DESC LIMIT 500
    """)).fetchall()
    cols = ['challan_id','name','class_name','roll_number','phone','status',
            'sent_at','retry_count','error','total_amount','outstanding_balance']
    messages = [dict(zip(cols, r)) for r in rows]
    conn.close()
    return render_template('history.html', messages=messages)

@app.route('/history/<challan_id>/download')
def download_challan(challan_id):
    pdf_path = _APP_DIR / 'data' / 'output' / 'challans' / f'{challan_id}.pdf'
    if not pdf_path.exists():
        flash('PDF not found — it may have been deleted.', 'warning')
        return redirect(url_for('history'))
    return send_file(str(pdf_path.resolve()), mimetype='application/pdf',
                     download_name=f'{challan_id}.pdf', as_attachment=True)

@app.route('/history/<challan_id>/delete', methods=['POST'])
def delete_challan(challan_id):
    conn = get_db()
    conn.execute(text('DELETE FROM sent_messages WHERE challan_id=:id'), {"id": challan_id})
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
        conn.execute(text('DELETE FROM sent_messages WHERE challan_id=:id'), {"id": cid})
    conn.commit(); conn.close()
    flash(f'{len(ids)} record(s) deleted.', 'success')
    return redirect(url_for('history'))

@app.route('/history/delete-all', methods=['POST'])
def history_delete_all():
    conn = get_db()
    conn.execute(text('DELETE FROM sent_messages'))
    conn.commit(); conn.close()
    flash('All history cleared.', 'success')
    return redirect(url_for('history'))

@app.route('/history/<challan_id>/resend', methods=['POST'])
def resend_challan(challan_id):
    conn = get_db()
    conn.execute(
        text("UPDATE sent_messages SET status='failed', retry_count=0 WHERE challan_id=:id"),
        {"id": challan_id}
    )
    conn.commit()
    conn.close()
    flash(f'Challan {challan_id} queued for retry. Run --retry-failed from the terminal.', 'info')
    return redirect(url_for('history'))

# ─── Payments ─────────────────────────────────────────────────────────────────

@app.route('/payments', methods=['GET', 'POST'])
def payments():
    if request.method == 'POST':
        db = DatabaseManager()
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
                flash(f'Payment of Rs. {amount:,.0f} recorded for {student.name}.', 'success')
        except Exception as e:
            flash(f'Error: {e}', 'danger')
        finally:
            db.close()
        return redirect(url_for('payments'))

    conn = get_db()
    history = conn.execute(text("""
        SELECT ph.id, s.name, s.roll_number, ph.amount_paid,
               ph.payment_date, ph.payment_method, ph.receipt_number,
               f.month, f.year
        FROM payment_history ph
        JOIN students s ON s.id=ph.student_id
        LEFT JOIN fee_records f ON f.id=ph.fee_record_id
        ORDER BY ph.payment_date DESC LIMIT 200
    """)).fetchall()
    conn.close()
    cols = ['id','name','roll_number','amount','date','method','receipt','month','year']
    return render_template('payments.html',
                           payments=[dict(zip(cols,r)) for r in history],
                           now=datetime.now().strftime('%Y-%m-%d'))

# ─── API (for JS fetch) ───────────────────────────────────────────────────────

@app.route('/faq')
def faq():
    return render_template('faq.html')

@app.route('/app')
def mobile_app():
    return render_template('app.html', stats=db_stats(), schools=all_schools())

@app.route('/install')
def install_page():
    return render_template('install.html')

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
    print("  School Fee Sender Dashboard")
    print("  Open in browser: http://localhost:5000")
    print("="*60 + "\n")
    app.run(debug=False, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))
