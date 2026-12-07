"""
Extract EVERYTHING from an existing fee voucher (PDF or image):
- Logo image
- School name, address, phone, email
- Bank name, account number, account title
- Primary and header colours

Returns a VoucherData dict ready to be applied directly to a SchoolProfile.
"""
import io, re, base64
from pathlib import Path
from collections import Counter


# ── Public entry point ────────────────────────────────────────────────────────

def extract_from_voucher(file_bytes: bytes, filename: str) -> dict:
    ext = Path(filename).suffix.lower()
    if ext == '.pdf':
        return _from_pdf(file_bytes)
    elif ext in ('.png', '.jpg', '.jpeg', '.bmp', '.webp'):
        return _from_image(file_bytes)
    else:
        raise ValueError(f"Unsupported file type: {ext}. Use PDF, PNG, or JPG.")


# ── PDF extraction ────────────────────────────────────────────────────────────

def _from_pdf(file_bytes: bytes) -> dict:
    import fitz

    doc  = fitz.open(stream=file_bytes, filetype='pdf')
    page = doc[0]

    # 1. Full-page render for preview + colour analysis
    pix          = page.get_pixmap(matrix=fitz.Matrix(2, 2))
    page_png     = pix.tobytes('png')
    preview_b64  = base64.b64encode(page_png).decode()

    # 2. Extract embedded images → find logo (largest image in top 45%)
    logo_bytes, logo_ext = _extract_logo_from_pdf(doc, page)

    # 3. Extract text blocks with font-size info (must happen BEFORE doc.close())
    raw_text    = page.get_text('dict')
    full_text   = page.get_text('text')
    page_height = page.rect.height
    text_blocks = _parse_text_blocks(raw_text, page_height)

    doc.close()

    # 4. Parse school & bank info from text
    info = _parse_school_info(text_blocks, full_text)

    # 5. Dominant colours — try logo first (more colourful), fall back to page
    primary, header = _dominant_colors(page_png, top_strip_pct=0.30)
    if logo_bytes:
        lp, lh = _dominant_colors(logo_bytes, top_strip_pct=1.0)
        # Use logo colours if they are more saturated (not grey)
        def _is_grey(h):
            r, g, b = int(h[1:3],16), int(h[3:5],16), int(h[5:7],16)
            return max(abs(r-g), abs(g-b), abs(r-b)) < 30
        if not _is_grey(lp):
            primary, header = lp, lh

    return _build_result(
        logo_bytes=logo_bytes, logo_ext=logo_ext,
        preview_b64=preview_b64, primary=primary, header=header,
        info=info,
    )


def _extract_logo_from_pdf(doc, page):
    """Return (image_bytes, ext) for the most likely logo on the page."""
    page_h    = page.rect.height
    best      = None
    best_area = 0

    for img_info in page.get_images(full=True):
        xref     = img_info[0]
        base_img = doc.extract_image(xref)
        data     = base_img['image']
        ext      = base_img['ext']

        for rect in page.get_image_rects(xref):
            mid_y = (rect.y0 + rect.y1) / 2
            area  = (rect.x1 - rect.x0) * (rect.y1 - rect.y0)
            if mid_y < page_h * 0.45 and area > best_area:
                best_area = area
                best      = (data, ext)

    # Fallback: largest image anywhere
    if not best:
        for img_info in page.get_images(full=True):
            xref     = img_info[0]
            base_img = doc.extract_image(xref)
            w, h     = img_info[2], img_info[3]
            if w * h > best_area:
                best_area = w * h
                best      = (base_img['image'], base_img['ext'])

    return (best[0], best[1]) if best else (None, 'png')


def _parse_text_blocks(raw_dict: dict, page_height: float) -> list:
    """Flatten PyMuPDF dict into list of {text, size, y, bold}."""
    blocks = []
    for block in raw_dict.get('blocks', []):
        if block.get('type') != 0:
            continue
        for line in block.get('lines', []):
            for span in line.get('spans', []):
                text = span.get('text', '').strip()
                if not text:
                    continue
                blocks.append({
                    'text':  text,
                    'size':  span.get('size', 10),
                    'y':     span['origin'][1],
                    'bold':  'Bold' in span.get('font', '') or span.get('flags', 0) & 2**4,
                    'top_pct': span['origin'][1] / page_height,
                })
    return sorted(blocks, key=lambda b: b['y'])


# ── Image extraction ──────────────────────────────────────────────────────────

def _from_image(file_bytes: bytes) -> dict:
    from PIL import Image

    img    = Image.open(io.BytesIO(file_bytes)).convert('RGB')
    w, h   = img.size

    # Logo = top-left 35% × top 30%
    logo_region = img.crop((0, 0, int(w * 0.35), int(h * 0.30)))
    buf = io.BytesIO()
    logo_region.save(buf, format='PNG')
    logo_bytes = buf.getvalue()

    # Preview = full image shrunk
    preview = img.copy(); preview.thumbnail((600, 850))
    pbuf = io.BytesIO(); preview.save(pbuf, format='PNG')

    primary, header = _dominant_colors(file_bytes, top_strip_pct=0.30)

    # OCR for text if pytesseract available
    info = {}
    try:
        import pytesseract
        text = pytesseract.image_to_string(img)
        info = _parse_school_info([], text)
    except Exception:
        pass

    return _build_result(
        logo_bytes=logo_bytes, logo_ext='png',
        preview_b64=base64.b64encode(pbuf.getvalue()).decode(),
        primary=primary, header=header, info=info,
    )


# ── Text parsing ──────────────────────────────────────────────────────────────

def _parse_school_info(blocks: list, full_text: str) -> dict:
    """
    Extract school name, address, phone, email, bank name, account number,
    account title from text blocks and raw text.
    Handles both standard school letterhead formats and Cloud Campus ERP formats.
    """
    info = {
        'name': '', 'address': '', 'phone': '', 'email': '',
        'bank_name': '', 'account_number': '', 'account_title': '',
    }

    lines = [l.strip() for l in full_text.splitlines() if l.strip()]
    email_re = re.compile(r'[\w.\-+]+@[\w.\-]+\.\w{2,}')
    phone_re = re.compile(r'(\+?\d[\d\s\-]{8,17})')

    # ── School name ───────────────────────────────────────────────────────────
    # Pattern 1: "part of the <SCHOOL> learning community" (Cloud Campus ERP style)
    community_m = re.search(
        r'part\s+of\s+the\s+(.+?)\s+(?:learning\s+community|community|school)',
        full_text, re.I
    )
    if community_m:
        info['name'] = community_m.group(1).strip()

    # Pattern 2: largest font text in top 35%
    if not info['name']:
        top_blocks = [b for b in blocks if b['top_pct'] < 0.35]
        if top_blocks:
            biggest = max(top_blocks, key=lambda b: b['size'])
            # Skip if it looks like a motto/tagline (short, no proper nouns)
            candidate = biggest['text']
            if len(candidate.split()) >= 2:
                info['name'] = candidate

    # Pattern 3: first meaningful line
    if not info['name']:
        for l in lines[:6]:
            if len(l) > 8 and not re.match(r'^dear\b', l, re.I):
                info['name'] = l
                break

    # ── Address / Campus ──────────────────────────────────────────────────────
    # Pattern: "Campus/Branch:\nPeshawar Abdara Campus" (value on next line)
    campus_m = re.search(
        r'campus\s*/\s*branch\s*:\s*\n?\s*([^\n]+)',
        full_text, re.I
    )
    if campus_m:
        val = campus_m.group(1).strip()
        # Reject if it looks like an account title (contains digits or parentheses at end)
        if not re.search(r'\(\d+\)$', val):
            info['address'] = val

    # Fallback: line ending in "Campus" that looks like a branch name
    if not info['address']:
        for l in lines:
            if re.search(r'\bcampus\b', l, re.I) and len(l) < 60:
                if not re.search(r'(?:fee|amount|due|date|voucher|a/?c|tmf|company)', l, re.I):
                    info['address'] = l.strip()
                    break

    # Fallback: any address-like line
    if not info['address']:
        for l in lines:
            if re.search(r'\b(?:road|street|avenue|sector|phase|block)\b', l, re.I):
                if len(l) < 80:
                    info['address'] = l
                    break

    # ── Phone ─────────────────────────────────────────────────────────────────
    for l in lines:
        if re.search(r'(?:ph|tel|mob|contact|phone)', l, re.I):
            m = phone_re.search(l)
            if m and len(re.sub(r'\D', '', m.group(1))) >= 9:
                info['phone'] = m.group(1).strip()
                break

    # ── Email ─────────────────────────────────────────────────────────────────
    for l in lines:
        m = email_re.search(l)
        if m:
            info['email'] = m.group(0)
            break

    # ── Bank name ─────────────────────────────────────────────────────────────
    # Prefer the bank that has an A/C number (not just a Bill ID)
    bank_ac_m = re.search(
        r'\b(HBL|MCB|UBL|ABL|NBP|Meezan|Allied|Askari|Faysal|Habib|Standard)'
        r'\s*[Aa]/[Cc](?:\s*[Nn]o)?[:\s]',
        full_text, re.I
    )
    if bank_ac_m:
        info['bank_name'] = bank_ac_m.group(1).strip()
    else:
        # Fallback: first bank name mentioned
        bank_m = re.search(
            r'\b(HBL|MCB|UBL|ABL|NBP|Meezan|Allied|Askari|Faysal|Habib|Standard)\b',
            full_text, re.I
        )
        if bank_m:
            info['bank_name'] = bank_m.group(1).strip()
        else:
            bm = re.search(r'bank[:\s]+([A-Za-z ]{3,30})', full_text, re.I)
            if bm:
                info['bank_name'] = bm.group(1).strip()

    # ── Account number ────────────────────────────────────────────────────────
    # Try MCB A/C No first, then HBL Bill ID, then generic account patterns
    acct_patterns = [
        r'(?:mcb|hbl|ubl|nbl|abl)\s*a/?c\s*no[:\s]+(\d[\d\-]{10,})',
        r'(?:a/?c|account)\s*(?:no|number|#)[:\s]+(\d[\d\-]{8,})',
        r'bill\s*id[:\s]+(\d{10,})',
        r'account[:\s]+(\d{8,})',
    ]
    for pat in acct_patterns:
        m = re.search(pat, full_text, re.I)
        if m:
            info['account_number'] = re.sub(r'[\s\-]', '', m.group(1))
            break

    # ── Account title ─────────────────────────────────────────────────────────
    # Pattern: "MCB A/C: TMF Peshawar..." or "Account Title: X"
    title_patterns = [
        r'(?:mcb|hbl|ubl)\s*a/?c[:\s]+([A-Za-z][\w\s\(\)]{3,50}?)(?:\s*\(|$|\n)',
        r'account\s*title[:\s]+(.+)',
        r'a/?c\s*title[:\s]+(.+)',
    ]
    for pat in title_patterns:
        m = re.search(pat, full_text, re.I)
        if m:
            title = m.group(1).strip().split('\n')[0].strip()
            if len(title) > 2 and not re.match(r'^\d+$', title):
                info['account_title'] = title
                break

    return info


# ── Colour extraction ─────────────────────────────────────────────────────────

def _dominant_colors(img_bytes: bytes, top_strip_pct: float = 0.30):
    from PIL import Image
    img   = Image.open(io.BytesIO(img_bytes)).convert('RGB')
    w, h  = img.size
    strip = img.crop((0, 0, w, max(1, int(h * top_strip_pct))))
    strip = strip.resize((100, max(1, int(100 * strip.height / w))))

    def q(c): return (c[0] // 32) * 32, (c[1] // 32) * 32, (c[2] // 32) * 32

    counts = Counter()
    for r, g, b in strip.getdata():
        brightness = (r + g + b) / 3
        if brightness > 215 or brightness < 25:
            continue
        counts[q((r, g, b))] += 1

    top = [c for c, _ in counts.most_common(10)]

    def to_hex(rgb): return '#{:02X}{:02X}{:02X}'.format(*rgb)
    def lum(h):
        rgb = tuple(int(h[i:i+2], 16) for i in (1, 3, 5))
        return sum(rgb) / 3

    primary = to_hex(top[0]) if top else '#2563EB'
    header  = to_hex(top[1]) if len(top) > 1 else '#1E3A5F'

    # Make header the darker of the two
    if lum(header) > lum(primary):
        primary, header = header, primary

    return primary, header


# ── Result builder ────────────────────────────────────────────────────────────

def save_template_pdf(pdf_bytes: bytes, school_id: str) -> str:
    """Save the original voucher PDF into the school folder for template use."""
    dest = Path('schools') / school_id / 'original_voucher.pdf'
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(pdf_bytes)
    return str(dest)


def _build_result(logo_bytes, logo_ext, preview_b64, primary, header, info):
    logo_b64 = base64.b64encode(logo_bytes).decode() if logo_bytes else None
    return {
        'logo_bytes':     logo_bytes,
        'logo_ext':       logo_ext or 'png',
        'logo_b64':       logo_b64,
        'primary_color':  primary,
        'header_color':   header,
        'preview_b64':    preview_b64,
        'preview_mime':   'image/png',
        **info,          # name, address, phone, email, bank_name, account_number, account_title
    }
