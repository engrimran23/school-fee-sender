from datetime import datetime
import uuid
import os
from pathlib import Path
from config.settings import settings
from utils.logger import app_logger
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.platypus import Table, TableStyle
from reportlab.lib.utils import ImageReader

class ChallanGenerator:
    """Generate fee challans in text, PDF or image format.

    Pass a SchoolProfile instance to use school-specific logo and branding.
    Falls back to global settings when no profile is given.
    """

    def __init__(self, format_type='pdf', school_profile=None):
        self.format_type = format_type
        self.school_profile = school_profile  # optional SchoolProfile instance
        self.pdf_output_dir = Path('data/output/challans')
        self.pdf_output_dir.mkdir(parents=True, exist_ok=True)

    # ── Helpers that read from profile OR settings ────────────────────────────

    def _val(self, attr, fallback):
        """Return profile attribute if a profile is set, else fallback."""
        if self.school_profile and hasattr(self.school_profile, attr):
            v = getattr(self.school_profile, attr)
            if v:
                return v
        return fallback

    @property
    def _name(self):    return self._val('name',           settings.SCHOOL_NAME)
    @property
    def _address(self): return self._val('address',        settings.SCHOOL_ADDRESS)
    @property
    def _phone(self):   return self._val('phone',          settings.SCHOOL_PHONE)
    @property
    def _email(self):   return self._val('email',          settings.SCHOOL_EMAIL)
    @property
    def _bank(self):    return self._val('bank_name',      settings.BANK_NAME)
    @property
    def _acct(self):    return self._val('account_number', settings.ACCOUNT_NUMBER)
    @property
    def _title(self):   return self._val('account_title',  settings.ACCOUNT_TITLE)
    @property
    def _primary_hex(self): return self._val('primary_color', '#2563EB')
    @property
    def _header_hex(self):  return self._val('header_color',  '#1E3A5F')
    @property
    def _logo_path(self):
        if self.school_profile and self.school_profile.logo_exists:
            return self.school_profile.logo_path
        return None

    def generate_challan(self, record):
        """
        Generate challan based on format type.

        If the school profile has a voucher_template_pdf, the challan is generated
        by replicating the original school voucher layout exactly (template mode).
        Otherwise falls back to the built-in PDF / text layout.
        """
        # Template mode: replicate the school's original voucher format
        if (self.school_profile
                and self.school_profile.voucher_template_pdf
                and Path(self.school_profile.voucher_template_pdf).exists()):
            try:
                return self._generate_from_template(record)
            except Exception as e:
                app_logger.warning(f"Template generation failed ({e}), falling back to standard PDF")

        if self.format_type == 'text':
            return self.generate_text_challan(record)
        elif self.format_type == 'pdf':
            return self.generate_pdf_challan(record)
        elif self.format_type == 'image':
            return self.generate_image_challan(record)
        else:
            raise ValueError(f"Unsupported format type: {self.format_type}")

    def _resolve_path(self, p: str) -> Path:
        """Resolve a possibly-relative profile path to absolute."""
        from config.settings import settings
        path = Path(p)
        return path if path.is_absolute() else settings.BASE_DIR / path

    def _generate_from_template(self, record):
        """Replicate the school's original voucher using VoucherTemplate."""
        from core.voucher_template import VoucherTemplate

        profile = self.school_profile
        challan_id = self.create_challan_id()
        record['challan_id'] = challan_id

        tmpl_pdf = self._resolve_path(profile.voucher_template_pdf)

        # Load or build template
        cache_path = profile.voucher_template_cache
        cache_abs  = self._resolve_path(cache_path) if cache_path else None
        if cache_abs and cache_abs.exists():
            tmpl = VoucherTemplate.load(str(cache_abs))
        else:
            pdf_bytes = tmpl_pdf.read_bytes()
            tmpl = VoucherTemplate().build_from_pdf(pdf_bytes)
            # Cache it for speed
            cache_path = str(tmpl_pdf.parent / 'template.tmpl')
            tmpl.save(cache_path)
            profile.voucher_template_cache = cache_path
            profile.save(profile.profile_yaml_path())

        out_path = str(self.pdf_output_dir / f"{challan_id}.pdf")
        tmpl.generate(record, out_path)
        app_logger.info(f"Generated template challan: {out_path}")
        return challan_id, str(Path(out_path).resolve())

    def generate_text_challan(self, record):
        """
        Generate text-based challan

        Args:
            record: Student fee record dictionary

        Returns:
            Formatted challan text
        """
        challan_id = self.create_challan_id()

        # Format payment history if available
        payment_history = ""
        if record.get('last_payment_amount') and record.get('last_payment_amount') > 0:
            payment_date = record.get('last_payment_date')
            payment_date_str = payment_date.strftime('%d-%b-%Y') if payment_date else 'N/A'
            payment_history = f"\nPayment History:\n- Last Payment: Rs. {self.format_currency(record['last_payment_amount'])} on {payment_date_str}"

        # Late fee line for breakdown (only shown if applicable)
        late_fee_line = ""
        if record.get('late_fee', 0) > 0:
            late_fee_line = f"- Late Fee:      Rs. {self.format_currency(record['late_fee'])}\n"

        # Build challan (ASCII only - no Unicode emojis or special characters)
        challan = f"""{self._name.upper()}
{self._address}
Phone: {self._phone}

========================================
FEE CHALLAN
========================================

Challan ID: {challan_id}
Date: {datetime.now().strftime('%d-%b-%Y')}

STUDENT DETAILS:
- Name: {record['student_name']}
- Class: {record['class']}
- Roll No: {record['roll_number']}

FEE BREAKDOWN:
- Tuition Fee:   Rs. {self.format_currency(record.get('tuition_fee', 0))}
- Transport Fee: Rs. {self.format_currency(record.get('transport_fee', 0))}
- Other Fees:    Rs. {self.format_currency(record.get('other_fees', 0))}
{late_fee_line}========================================
Total Amount: Rs. {self.format_currency(record['total_amount'])}

Due Date: {record['due_date'].strftime('%d-%b-%Y')}
Outstanding Balance: Rs. {self.format_currency(record['outstanding_balance'])}
{payment_history}

PAYMENT DETAILS:
Bank: {self._bank}
Account No: {self._acct}
Account Title: {self._title}

========================================
Please pay before the due date to avoid late fees.

For queries: {self._email}
========================================"""

        return challan_id, challan

    def generate_pdf_challan(self, record):
        """
        Generate PDF-based challan

        Args:
            record: Student fee record dictionary

        Returns:
            Tuple (challan_id, pdf_file_path)
        """
        challan_id = self.create_challan_id()
        pdf_filename = f"{challan_id}.pdf"
        pdf_path = self.pdf_output_dir / pdf_filename

        primary   = colors.HexColor(self._primary_hex)
        header_bg = colors.HexColor(self._header_hex)

        c = canvas.Canvas(str(pdf_path), pagesize=A4)
        width, height = A4
        y = height - 40

        # ── Logo + School header ──────────────────────────────────────────────
        logo_path = self._logo_path
        if logo_path:
            try:
                img = ImageReader(logo_path)
                iw, ih = img.getSize()
                logo_h = 55
                logo_w = logo_h * iw / ih
                c.drawImage(logo_path, 50, y - logo_h, width=logo_w, height=logo_h,
                            preserveAspectRatio=True, mask='auto')
                # School name beside logo
                c.setFont("Helvetica-Bold", 16)
                c.setFillColor(header_bg)
                c.drawString(60 + logo_w + 10, y - 20, self._name.upper())
                c.setFont("Helvetica", 9)
                c.setFillColor(colors.black)
                c.drawString(60 + logo_w + 10, y - 34, self._address)
                c.drawString(60 + logo_w + 10, y - 46, f"Phone: {self._phone}")
                y -= logo_h + 15
            except Exception:
                logo_path = None  # fall through to text-only header

        if not logo_path:
            c.setFont("Helvetica-Bold", 18)
            c.setFillColor(header_bg)
            c.drawCentredString(width / 2, y, self._name.upper())
            y -= 22
            c.setFont("Helvetica", 10)
            c.setFillColor(colors.black)
            c.drawCentredString(width / 2, y, self._address)
            y -= 14
            c.drawCentredString(width / 2, y, f"Phone: {self._phone}")
            y -= 20

        # ── FEE CHALLAN title bar ─────────────────────────────────────────────
        c.setFillColor(primary)
        c.rect(50, y - 8, width - 100, 28, fill=True, stroke=False)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 14)
        c.drawCentredString(width / 2, y + 5, "FEE CHALLAN")
        c.setFillColor(colors.black)
        y -= 38

        # Challan ID / Date
        c.setFont("Helvetica", 10)
        c.drawString(60, y, f"Challan ID: {challan_id}")
        c.drawRightString(width - 60, y, f"Date: {datetime.now().strftime('%d-%b-%Y')}")
        y -= 25

        # ── Student details ───────────────────────────────────────────────────
        c.setFont("Helvetica-Bold", 11)
        c.setFillColor(header_bg)
        c.drawString(60, y, "STUDENT DETAILS")
        c.setFillColor(colors.black)
        y -= 18
        c.setFont("Helvetica", 10)
        for line in [
            f"Name:    {record['student_name']}",
            f"Class:   {record['class']}",
            f"Roll No: {record['roll_number']}",
        ]:
            c.drawString(75, y, line);  y -= 16
        y -= 6

        # ── Fee breakdown table ───────────────────────────────────────────────
        c.setFont("Helvetica-Bold", 11)
        c.setFillColor(header_bg)
        c.drawString(60, y, "FEE BREAKDOWN")
        c.setFillColor(colors.black)
        y -= 20

        rows = [
            ['Description', 'Amount (Rs.)'],
            ['Tuition Fee',   self.format_currency(record.get('tuition_fee', 0))],
            ['Transport Fee', self.format_currency(record.get('transport_fee', 0))],
            ['Other Fees',    self.format_currency(record.get('other_fees', 0))],
        ]
        if record.get('late_fee', 0) > 0:
            rows.append(['Late Fee', self.format_currency(record['late_fee'])])
        rows.append(['TOTAL AMOUNT', self.format_currency(record['total_amount'])])

        tbl = Table(rows, colWidths=[3.5 * inch, 2 * inch])
        tbl.setStyle(TableStyle([
            ('BACKGROUND',   (0, 0), (-1, 0),  primary),
            ('TEXTCOLOR',    (0, 0), (-1, 0),  colors.white),
            ('FONTNAME',     (0, 0), (-1, 0),  'Helvetica-Bold'),
            ('FONTSIZE',     (0, 0), (-1, 0),  11),
            ('ALIGN',        (1, 0), (1, -1),  'RIGHT'),
            ('FONTNAME',     (0, 1), (-1, -2), 'Helvetica'),
            ('FONTSIZE',     (0, 1), (-1, -2), 10),
            ('FONTNAME',     (0, -1),(-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE',     (0, -1),(-1, -1), 11),
            ('BACKGROUND',   (0, -1),(-1, -1), colors.HexColor('#F0F4FF')),
            ('TOPPADDING',   (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING',(0, 0), (-1, -1), 7),
            ('GRID',         (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
            ('LINEBELOW',    (0, -1),(-1, -1), 2, primary),
        ]))
        row_h = 26
        tbl_h = len(rows) * row_h
        tbl.wrapOn(c, width, height)
        tbl.drawOn(c, 60, y - tbl_h)
        y -= tbl_h + 18

        # ── Due date / outstanding balance ────────────────────────────────────
        c.setFont("Helvetica-Bold", 10)
        c.drawString(60, y, f"Due Date:            {record['due_date'].strftime('%d-%b-%Y')}")
        y -= 16
        c.drawString(60, y, f"Outstanding Balance: Rs. {self.format_currency(record['outstanding_balance'])}")
        y -= 14

        if record.get('last_payment_amount', 0) > 0:
            pd = record.get('last_payment_date')
            pd_str = pd.strftime('%d-%b-%Y') if pd else 'N/A'
            c.setFont("Helvetica", 10)
            c.drawString(60, y, f"Last Payment: Rs. {self.format_currency(record['last_payment_amount'])} on {pd_str}")
            y -= 14
        y -= 10

        # ── Payment details ───────────────────────────────────────────────────
        c.setFont("Helvetica-Bold", 11)
        c.setFillColor(header_bg)
        c.drawString(60, y, "PAYMENT DETAILS")
        c.setFillColor(colors.black)
        y -= 18
        c.setFont("Helvetica", 10)
        for line in [
            f"Bank:          {self._bank}",
            f"Account No:    {self._acct}",
            f"Account Title: {self._title}",
        ]:
            c.drawString(75, y, line);  y -= 16
        y -= 10

        # ── Footer ────────────────────────────────────────────────────────────
        c.setFillColor(colors.HexColor('#DC2626'))
        c.setFont("Helvetica-Bold", 10)
        c.drawCentredString(width / 2, y, "Please pay before the due date to avoid late fees.")
        c.setFillColor(colors.HexColor('#555555'))
        c.setFont("Helvetica-Oblique", 9)
        y -= 14
        c.drawCentredString(width / 2, y, f"For queries: {self._email}")

        c.setStrokeColor(primary)
        c.setLineWidth(2)
        c.line(50, 40, width - 50, 40)

        c.save()
        app_logger.info(f"Generated PDF challan: {pdf_path}")
        return challan_id, str(pdf_path.resolve())

    def generate_image_challan(self, record):
        """
        Generate image-based challan (placeholder for future implementation)

        Args:
            record: Student fee record dictionary

        Returns:
            Tuple (challan_id, image_bytes)
        """
        # TODO: Implement image generation using Pillow
        app_logger.warning("Image challan generation not yet implemented, falling back to text")
        return self.generate_text_challan(record)

    def create_challan_id(self):
        """
        Generate unique challan ID

        Returns:
            Unique challan ID string
        """
        timestamp = datetime.now().strftime('%Y%m%d')
        unique_id = str(uuid.uuid4())[:8].upper()
        return f"CH-{timestamp}-{unique_id}"

    def format_currency(self, amount):
        """
        Format currency amount

        Args:
            amount: Numeric amount

        Returns:
            Formatted currency string
        """
        return f"{amount:,.2f}"
