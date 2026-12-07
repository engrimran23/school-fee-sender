"""
VoucherTemplate — exact pixel-perfect replication of any school fee voucher.

How it works:
  1. Parse the original PDF into label → value pairs by scanning each text line.
  2. Use a label dictionary to decide: is this value student-specific (variable)
     or school-specific (static)?
  3. Render the page to a high-DPI image; white-out all variable values.
  4. For each new student, copy the blank background and draw new values at the
     exact same positions using the same font size.

Key design: LABEL-FIRST classification.  We do not guess from value patterns
alone — instead we identify the nearest label and use that to decide variability.
This correctly preserves static fields like MCB A/C No (school bank account)
while replacing student-specific ones like Consumer No, name, amounts, dates.
"""

import fitz
import io
import re
import pickle
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw


# ── Labels that mark the NEXT VALUE as student-specific (variable) ────────────
_VARIABLE_LABELS = {
    # Greeting / name
    'dear',
    # Student info
    'student name', 'student', 'name',
    'father name', 'father',
    'consumer no', 'consumer', 'roll no', 'roll number', 'roll',
    'class', 'grade',
    'session',
    # Dates
    'issue date', 'issue',
    'due date', 'due',
    'validity date', 'validity', 'expiry date',
    'fee month', 'fee month :',
    # Fee amounts
    'tuition fee', 'tuition',
    'transport fee', 'transport',
    'other fees', 'other fee', 'other',
    'need based scholarship', 'scholarship',
    'sibling discount', 'discount',
    'sub total', 'subtotal',
    'income advance tax', 'advance tax', 'tax',
    'arrears',
    'credit note adjustment', 'credit note', 'credit',
    'payable within due date', 'payable after due date',
    'payable within', 'payable after', 'payable',
    'before due date', 'after due date', 'before due', 'after due',
    # Voucher ID
    'voucher no', 'fee voucher no', 'fee voucher id', 'voucher id',
    'voucher',
    # Bank IDs that are per-student (bill IDs embed consumer no)
    'hbl bill id', 'hbl 1 bill id', 'bill id', 'bill',
    'consumer no', 'consumer',
}

# Labels that mark the NEXT VALUE as school-specific (STATIC — never blank)
_STATIC_LABELS = {
    'mcb a/c no', 'mcb a/c', 'mcb account no', 'mcb account',
    'hbl a/c no', 'hbl a/c',
    'ubl a/c no', 'abl a/c no',
    'a/c no', 'account no', 'account number',
    'bank a/c', 'bank account',
    'company code',
    'campus / branch', 'campus/branch', 'campus',
    'branch',
}

DPI = 3   # render scale (3× → ~216 dpi effective)


# ── Slot value-type validation ────────────────────────────────────────────────
# The line-based classifier is greedy: it can tag EVERY span on a line with the
# same slot (e.g. "Date : 17787 After Due Date : 17787" → all become
# total_amount). Without this guard the fee/balance value gets stamped over the
# label words ("Date", "After", "Due", ":") too — and those labels get whited
# out during build — making the amount sprawl below the due date and outside the
# voucher slip. We only accept a span as a value slot when its ORIGINAL text is
# consistent with the slot's data type, so label words stay untouched.

_AMOUNT_SLOTS = {
    'tuition_fee', 'transport_fee', 'other_fees',
    'scholarship_discount', 'sibling_discount', 'discount',
    'sub_total', 'tax', 'arrears', 'credit',
    'total_amount', 'total_after_due',
}
_DATE_SLOTS = {'issue_date', 'due_date'}
_ID_SLOTS   = {'consumer_no', 'bill_id', 'voucher_id'}

_AMOUNT_RE = re.compile(r'^-?\d[\d,]*(?:\.\d+)?$')
_DATE_RE   = re.compile(r'\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}')


def _value_ok(slot: str, text: str) -> bool:
    """Return True if `text` looks like a real value for `slot` (not a label)."""
    t = (text or '').strip()
    if not t:
        return False
    if slot in _AMOUNT_SLOTS:
        return bool(_AMOUNT_RE.match(t.replace(' ', '')))
    if slot in _DATE_SLOTS:
        return bool(_DATE_RE.search(t))
    if slot in _ID_SLOTS:
        return bool(re.search(r'\d{3,}', t))   # ids are numeric (≥3 digits)
    return True   # names / class / fee_month handled leniently


class VoucherTemplate:

    def __init__(self):
        self._bg       = None     # PIL Image of blanked background
        self._slots    = []       # [{bbox, slot, original_text, size, y_pct}, …]
        self._pw       = 0        # page width (PDF units)
        self._ph       = 0        # page height (PDF units)

    # ── Build ─────────────────────────────────────────────────────────────────

    def build_from_pdf(self, pdf_bytes: bytes) -> 'VoucherTemplate':
        doc  = fitz.open(stream=pdf_bytes, filetype='pdf')
        page = doc[0]
        self._pw = page.rect.width
        self._ph = page.rect.height

        # 1. Group every span into logical lines (same y ± 3 pt)
        lines = _group_into_lines(page, self._ph)

        # 2. Walk lines in order, track current label to classify values
        slots = _classify_lines(lines, self._ph)

        # 3. Render page to high-DPI image
        pix = page.get_pixmap(matrix=fitz.Matrix(DPI, DPI))
        img = Image.open(io.BytesIO(pix.tobytes('png'))).convert('RGB')
        draw = ImageDraw.Draw(img)

        doc.close()

        # 4. White-out all variable spans
        for sl in slots:
            x0, y0, x1, y1 = sl['bbox']
            draw.rectangle([
                max(0, int(x0*DPI)-3), max(0, int(y0*DPI)-3),
                min(img.width,  int(x1*DPI)+3),
                min(img.height, int(y1*DPI)+3),
            ], fill='white')

        self._bg    = img
        self._slots = slots
        return self

    # ── Generate ──────────────────────────────────────────────────────────────

    def generate(self, student: dict, output_path: str) -> str:
        if self._bg is None:
            raise RuntimeError("Call build_from_pdf() first.")

        img  = self._bg.copy()
        draw = ImageDraw.Draw(img)
        pool = _make_pool(student)

        for sl in self._slots:
            val = pool.get(sl['slot'])
            if val is None:
                val = ''          # blank rather than leave old data
            if val == '':
                continue

            x0, y0 = sl['bbox'][0], sl['bbox'][1]
            pt      = max(7, int(sl['size'] * DPI * 0.78))
            font    = _font(pt)
            draw.text((int(x0*DPI), int(y0*DPI)), str(val),
                      fill='black', font=font)

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        img.convert('RGB').save(output_path, 'PDF', resolution=72*DPI)
        return output_path

    # ── Persistence ───────────────────────────────────────────────────────────

    def save(self, path: str):
        data = {
            'bg': self._bg.tobytes(), 'bg_size': self._bg.size,
            'slots': self._slots, 'pw': self._pw, 'ph': self._ph,
        }
        Path(path).write_bytes(pickle.dumps(data))

    @classmethod
    def load(cls, path: str) -> 'VoucherTemplate':
        d = pickle.loads(Path(path).read_bytes())
        t = cls()
        t._bg    = Image.frombytes('RGB', d['bg_size'], d['bg'])
        t._slots = d['slots']
        t._pw    = d['pw']
        t._ph    = d['ph']
        return t


# ── Line grouping ─────────────────────────────────────────────────────────────

def _group_into_lines(page, page_h: float) -> list:
    """Return sorted list of lines; each line = list of span dicts."""
    spans = []
    for block in page.get_text('dict').get('blocks', []):
        if block.get('type') != 0:
            continue
        for line in block.get('lines', []):
            for sp in line.get('spans', []):
                text = sp['text'].strip()
                if not text:
                    continue
                spans.append({
                    'text':   text,
                    'bbox':   list(sp['bbox']),
                    'size':   sp.get('size', 9),
                    'font':   sp.get('font', ''),
                    'y':      sp['origin'][1],
                    'x':      sp['origin'][0],
                    'y_pct':  sp['origin'][1] / page_h,
                })

    # Group by y proximity (within 3 pt = same line)
    spans.sort(key=lambda s: (round(s['y']/3)*3, s['x']))
    lines, current, last_y = [], [], None
    for sp in spans:
        if last_y is None or abs(sp['y'] - last_y) <= 3:
            current.append(sp)
        else:
            if current:
                lines.append(sorted(current, key=lambda s: s['x']))
            current = [sp]
        last_y = sp['y']
    if current:
        lines.append(sorted(current, key=lambda s: s['x']))
    return lines


# ── Classification ────────────────────────────────────────────────────────────

def _classify_lines(lines: list, page_h: float) -> list:
    """
    Walk lines top-to-bottom.  Track the most recent label to decide if
    each value span is variable (student-specific) or static.
    Returns list of slot-dicts for variable spans only.
    """
    slots        = []
    current_label = ''   # normalised label text seen on the same or previous line
    label_x_end  = 0     # x-coordinate where the label ended

    for line in lines:
        full_line_text = ' '.join(sp['text'] for sp in line).lower().strip()

        # ── Special: "Dear STUDENT NAME" on one line ─────────────────────────
        if full_line_text.startswith('dear') and len(line) > 1:
            # Everything after "Dear" is the student name
            for sp in line[1:]:
                slots.append(_make_slot('student_name_caps', sp))
            current_label = 'dear'
            continue

        # ── Detect if this line is purely a label ──────────────────────────────
        line_is_label, norm_label = _is_label_line(full_line_text)

        if line_is_label:
            current_label = norm_label
            label_x_end   = max(sp['bbox'][2] for sp in line)
            continue

        # ── Mixed label : value on the same line ─────────────────────────────
        # e.g. "Name : MUHAMMAD SHAFEEN KHAN"  or  "Consumer No : 319000"
        colon_pos = full_line_text.find(':')
        if colon_pos > 0:
            label_part = full_line_text[:colon_pos].strip()
            norm_lp    = _normalise(label_part)

            if norm_lp in _VARIABLE_LABELS and norm_lp not in _STATIC_LABELS:
                # Everything after the colon on this line is variable
                current_label = norm_lp
                label_x_end   = 0
                for sp in line:
                    if sp['x'] > (line[0]['bbox'][2] + 2):   # past the label span
                        slot = _label_to_slot(current_label, sp['text'])
                        _add_slot(slots, slot, sp)
                continue

            if norm_lp in _STATIC_LABELS:
                current_label = ''    # reset — next values are static
                continue

        # ── Values on a line by themselves (or following a label line) ────────
        if current_label and current_label not in _STATIC_LABELS:
            for sp in line:
                slot = _label_to_slot(current_label, sp['text'])
                _add_slot(slots, slot, sp)
            # Most labels only cover ONE following value line, then reset
            # EXCEPT: multi-line amount sections (keep label for those)
            if current_label not in {
                'tuition fee','transport fee','other fees',
                'need based scholarship','scholarship',
                'sibling discount','discount',
                'arrears','tax','credit note adjustment',
                'payable within due date','payable after due date',
                'before due date','after due date',
            }:
                current_label = ''
        else:
            # No active label — check if this line itself has known amounts
            _try_bare_amounts(line, slots)

    return slots


def _is_label_line(text: str):
    """Return (True, normalised_label) if this line is purely a label."""
    t = text.rstrip(':').strip()
    for lab in sorted(_VARIABLE_LABELS | _STATIC_LABELS, key=len, reverse=True):
        if t == lab or text == lab + ':' or text == lab + ' :':
            return True, lab
    return False, ''


def _normalise(s: str) -> str:
    return re.sub(r'\s+', ' ', s.lower().strip().rstrip(':'))


def _try_bare_amounts(line: list, slots: list):
    """Catch standalone fee amounts in the fee-breakdown table rows."""
    # A line that ends with an amount and has a description label at left
    full = ' '.join(sp['text'] for sp in line)
    m = re.search(r'(-?\d{1,3}(?:,\d{3})+(?:\.\d{2})?)$', full)
    if m:
        desc = full[:full.rfind(m.group(0))].lower().strip()
        for key, slot in [
            ('tuition', 'tuition_fee'),
            ('scholarship', 'scholarship_discount'),
            ('sibling', 'sibling_discount'),
            ('discount', 'discount'),
            ('sub total', 'sub_total'),
            ('tax', 'tax'),
            ('arrears', 'arrears'),
            ('credit', 'credit'),
            ('payable within', 'total_amount'),
            ('payable after', 'total_after_due'),
            ('before due', 'total_amount'),
            ('after due', 'total_after_due'),
        ]:
            if key in desc:
                # Find the amount span
                for sp in reversed(line):
                    if re.match(r'-?\d', sp['text'].replace(',', '')):
                        slots.append(_make_slot(slot, sp))
                        break
                break


def _label_to_slot(label: str, value_text: str) -> str:
    """Map a label string to a semantic slot name."""
    mapping = {
        'dear':                'student_name_caps',
        'student name':        'student_name_proper',
        'student':             'student_name_proper',
        'name':                'student_name_proper',
        'father name':         'father_name',
        'father':              'father_name',
        'consumer no':         'consumer_no',
        'consumer':            'consumer_no',
        'roll no':             'consumer_no',
        'roll number':         'consumer_no',
        'roll':                'consumer_no',
        'class':               'class',
        'grade':               'class',
        'session':             'session',
        'issue date':          'issue_date',
        'issue':               'issue_date',
        'due date':            'due_date',
        'due':                 'due_date',
        'validity date':       'due_date',
        'validity':            'due_date',
        'expiry date':         'due_date',
        'fee month':           'fee_month',
        'tuition fee':         'tuition_fee',
        'tuition':             'tuition_fee',
        'transport fee':       'transport_fee',
        'transport':           'transport_fee',
        'other fees':          'other_fees',
        'other fee':           'other_fees',
        'other':               'other_fees',
        'need based scholarship': 'scholarship_discount',
        'scholarship':         'scholarship_discount',
        'sibling discount':    'sibling_discount',
        'discount':            'discount',
        'sub total':           'sub_total',
        'subtotal':            'sub_total',
        'income advance tax':  'tax',
        'advance tax':         'tax',
        'tax':                 'tax',
        'arrears':             'arrears',
        'credit note adjustment': 'credit',
        'credit note':         'credit',
        'credit':              'credit',
        'payable within due date': 'total_amount',
        'payable within':      'total_amount',
        'payable after due date': 'total_after_due',
        'payable after':       'total_after_due',
        'payable':             'total_amount',
        'before due date':     'total_amount',
        'before due':          'total_amount',
        'after due date':      'total_after_due',
        'after due':           'total_after_due',
        'voucher no':          'voucher_id',
        'fee voucher no':      'voucher_id',
        'fee voucher id':      'voucher_id',
        'voucher id':          'voucher_id',
        'voucher':             'voucher_id',
        'hbl bill id':         'bill_id',
        'hbl 1 bill id':       'bill_id',
        'bill id':             'bill_id',
        'bill':                'bill_id',
    }
    slot = mapping.get(label)
    if slot == 'student_name_proper':
        # If value is ALL CAPS, use caps slot
        if value_text.isupper() and len(value_text) > 1:
            return 'student_name_caps'
    return slot


def _add_slot(slots: list, slot: str, sp: dict):
    """Append a slot only if the original span text matches the slot's type.
    Prevents amount/date/id values being stamped over (and whiting out) label
    words that the greedy classifier lumped onto the same slot."""
    if slot and _value_ok(slot, sp.get('text', '')):
        slots.append(_make_slot(slot, sp))


def _make_slot(slot: str, sp: dict) -> dict:
    return {
        'slot':          slot,
        'original_text': sp['text'],
        'bbox':          sp['bbox'],
        'size':          sp['size'],
        'y_pct':         sp.get('y_pct', 0),
    }


# ── Value pool ────────────────────────────────────────────────────────────────

def _make_pool(student: dict) -> dict:
    due = student.get('due_date') or datetime.now()
    if isinstance(due, str):
        due = datetime.strptime(due, '%Y-%m-%d')

    today    = datetime.now().strftime('%d/%m/%Y')
    due_str  = due.strftime('%d/%m/%Y')
    fee_mon  = due.strftime('%b-%Y')      # e.g. May-2026
    session  = student.get('session', f"{due.year-1}-{due.year}")

    name      = student.get('student_name', '')
    father    = student.get('father_name', '')
    roll      = str(student.get('roll_number', ''))
    cls       = str(student.get('class', ''))
    challan   = student.get('challan_id', '')

    tution    = float(student.get('tuition_fee', 0) or 0)
    transport = float(student.get('transport_fee', 0) or 0)
    other     = float(student.get('other_fees', 0) or 0)
    total     = float(student.get('total_amount', 0) or tution + transport + other)
    balance   = float(student.get('outstanding_balance', total) or total)

    # Bill ID: typically school_code + student_id (we approximate with challan prefix)
    bill_id   = student.get('bill_id', '') or challan

    return {
        'student_name_caps':    name.upper(),
        'student_name_proper':  name.title(),
        'father_name':          father.title() if father else '',
        'consumer_no':          roll,
        'class':                cls,
        'session':              session,
        'issue_date':           today,
        'due_date':             due_str,
        'fee_month':            fee_mon,
        # For split "May" / "-2026" spans, provide both halves
        'fee_month_part1':      due.strftime('%b'),
        'fee_month_part2':      f"-{due.year}",
        'tuition_fee':          _fmt(tution),
        'transport_fee':        _fmt(transport),
        'other_fees':           _fmt(other),
        'scholarship_discount': '0.00',
        'sibling_discount':     '0.00',
        'discount':             '0.00',
        'sub_total':            _fmt(balance),
        'tax':                  '0.00',
        'arrears':              '0.00',
        'credit':               '0.00',
        'total_amount':         _fmt(balance),
        'total_after_due':      _fmt(balance),
        'voucher_id':           challan,
        'bill_id':              bill_id,
    }


# ── Utilities ─────────────────────────────────────────────────────────────────

def _fmt(n) -> str:
    try:
        v = float(n or 0)
        return f"{int(v):,}" if v == int(v) else f"{v:,.2f}"
    except Exception:
        return str(n)


def _font(size: int):
    from PIL import ImageFont
    for name in [
        'C:/Windows/Fonts/arial.ttf',
        'C:/Windows/Fonts/calibri.ttf',
        'C:/Windows/Fonts/times.ttf',
        'arial.ttf', 'DejaVuSans.ttf',
    ]:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()
