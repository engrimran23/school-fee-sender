# School Fee Sender — Complete Guide

**Automatically sends PDF fee challans to parents on WhatsApp.**

No technical knowledge needed. Just open the dashboard in your browser and click.

---

## Quick Start (First Time Setup)

### Step 1 — Open the Dashboard

Double-click **`START_DASHBOARD.bat`** (or run the command below in the project folder):

```
python dashboard/app.py
```

Then open your browser and go to: **http://localhost:5000**

---

### Step 2 — Set Up Your School

1. Click **Schools** in the left menu
2. Click **Add School**
3. Fill in:
   - School name, address, phone, email
   - Bank name, account number, account title
   - Upload your school **logo** (PNG recommended)
   - Pick your school **colours** for the fee voucher
4. Click **Save School**
5. Click **Preview Challan** to see how the PDF will look

> If you have multiple branches, add each one as a separate school.

---

### Step 3 — Add Student Fee Data

**Option A — Upload Excel File (recommended)**

1. Click **Students** in the left menu
2. Click **Upload File** and select your Excel file
3. Your Excel file must have these columns (exact spelling):

| Student Name | Class | Roll Number | Parent Phone | Total Amount | Due Date |
|---|---|---|---|---|---|
| Ahmed Ali | 5-A | 2024001 | +923001234567 | 7500 | 2026-05-15 |

Optional columns: `Tuition Fee`, `Transport Fee`, `Other Fees`, `Outstanding Balance`

Phone numbers must start with country code: **+923001234567** (Pakistan)

**Option B — Add students manually**

1. Click **Students → Add Student**
2. Fill in the form and click Save

**Option C — Export existing students to Excel, edit, re-upload**

1. Click **Students → Export Excel**
2. Edit the downloaded file in Excel
3. Re-upload it

---

### Step 4 — Send Fee Challans

1. Click **Send Challans** in the left menu
2. Select the **school** (determines logo and bank details on voucher)
3. Select the **Excel file** with fee data
4. *(Optional)* Tick **Dry Run** to test without actually sending
5. Click **Preview Before Sending** — review the list
6. Click **Confirm & Send**

**What happens next:**
- Chrome browser opens automatically
- WhatsApp Web loads — **scan the QR code once** with your phone
- The system sends a PDF challan to each parent
- Progress is shown on screen
- Results are saved in **History**

> After the first scan, the session is saved. Next time, Chrome connects automatically — no QR scan needed.

---

### Step 5 — Record Payments (when parents pay)

1. Click **Payments** in the left menu
2. Enter the student's roll number, amount, and date
3. Select the month the payment is for
4. Click **Record Payment**

The fee voucher status updates automatically:
- **Issued** → challan sent, not yet paid
- **Partial** → some payment made
- **Paid** → fully paid
- **Overdue** → past due date, not paid

---

### Step 6 — View History & Download PDFs

1. Click **History** to see all sent challans
2. Download any PDF challan with the **download** button
3. Failed sends show a retry button

---

## Multi-School Fee Voucher Formats

Each school has its own:

| Feature | Where to set it |
|---------|----------------|
| School name & address | Schools → Edit |
| Logo (appears on PDF) | Schools → Edit → Upload Logo |
| Primary colour (table header) | Schools → Edit → Primary Colour |
| Header colour (school name) | Schools → Edit → Header Colour |
| Bank & account details | Schools → Edit → Bank Details |
| License key | Schools → Edit → License |

When sending, **select the correct school** — the PDF challan will automatically use that school's logo, colours, and bank details.

---

## Excel File Format

Download a ready-made template from **Students → Export Excel**.

| Column | Required | Example | Notes |
|--------|----------|---------|-------|
| Student Name | Yes | Ahmed Ali | Full name |
| Class | Yes | 5-A | Class and section |
| Roll Number | Yes | 2024001 | Must be unique |
| Parent Phone | Yes | +923001234567 | With country code |
| Total Amount | Yes | 7500 | Total fee due |
| Due Date | Yes | 2026-05-15 | YYYY-MM-DD format |
| Tuition Fee | No | 5000 | Shown in breakdown |
| Transport Fee | No | 2000 | Shown in breakdown |
| Other Fees | No | 500 | Shown in breakdown |
| Outstanding Balance | No | 7500 | Defaults to Total Amount |
| Last Payment Amount | No | 3000 | Shows previous payment |
| Last Payment Date | No | 2026-04-15 | YYYY-MM-DD format |

---

## Command Line (Advanced Users)

```bash
# Run the web dashboard
python dashboard/app.py

# Send from command line (without dashboard)
python main.py --file data/input/fees_may.xlsx

# Dry run (test without sending)
python main.py --file data/input/fees_may.xlsx --dry-run

# Process all files in data/input/
python main.py --process-all

# Retry failed sends
python main.py --retry-failed

# Record a payment
python tools/record_payment.py --roll 2024001 --amount 7500 --date 2026-05-10 --fee-month 5 --fee-year 2026
```

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| "WhatsApp QR code" keeps appearing | Session expired — scan once and it saves for 2–4 weeks |
| "Invalid phone number" | Use format +923001234567 (country code + number, no spaces) |
| "Student not found" in payments | Run Send Challans first — it registers students in the database |
| PDF challan has no logo | Go to Schools → Edit → upload a PNG logo |
| "License key invalid" | Go to Schools → Edit → generate key from `For_Owner/generate_license.py` |
| Send failed for some students | Click History → Retry button, or run `python main.py --retry-failed` |
| File not in the Send dropdown | Upload it first via Students → Upload File |

---

## Folder Structure

```
School fee sender Employee/
├── main.py                  ← Command-line entry point
├── launcher.pyw             ← GUI launcher (double-click to start)
├── START_DASHBOARD.bat      ← Quick-start batch file
├── requirements.txt         ← Python dependencies
├── .env                     ← Configuration (do not share)
├── dashboard/               ← Web dashboard (Flask app)
│   ├── app.py
│   ├── static/              ← Icons and assets
│   └── templates/           ← HTML pages
├── core/                    ← Business logic
│   ├── challan_generator.py
│   ├── column_mapper.py
│   ├── file_parser.py
│   ├── school_profile.py
│   ├── validator.py
│   ├── voucher_importer.py
│   ├── voucher_template.py
│   ├── whatsapp_client.py
│   └── whatsapp_web_client.py
├── config/                  ← App settings
│   ├── config.yaml
│   └── settings.py
├── database/                ← Database layer
│   ├── db_manager.py
│   ├── models.py
│   └── school_fees.db       ← All data (students, payments, history)
├── schools/                 ← One folder per school
│   └── <school_name>/
│       ├── profile.yaml     ← School settings
│       └── logo.jpeg        ← School logo
├── data/
│   ├── input/               ← Place your Excel files here
│   ├── output/challans/     ← Generated PDF challans
│   └── logs/                ← Activity logs
├── scheduler/               ← Monthly automation
│   └── monthly_scheduler.py
├── tools/                   ← Utility scripts
│   └── record_payment.py
├── utils/                   ← Shared helpers
│   └── logger.py
├── tests/                   ← Unit tests
│   ├── test_challan.py
│   ├── test_parser.py
│   └── test_whatsapp.py
├── For_Owner/               ← Owner/admin guides and license tools
│   └── generate_license.py
├── For_Schools/             ← School user guides and batch files
└── whatsapp_session/        ← Saved WhatsApp login session (do not delete)
```

---

## Security Notes

- Keep the `.env` file private — it contains your school's license key
- The WhatsApp session is stored in `whatsapp_session/` — do not share this folder
- Database `school_fees.db` contains parent phone numbers — keep it secure
- The dashboard runs only on your local computer (not visible on the internet)

---

## Support

- Check logs: `data/logs/errors.log`
- History of sent challans: Dashboard → History
- Built with Python, Flask, Selenium, ReportLab
