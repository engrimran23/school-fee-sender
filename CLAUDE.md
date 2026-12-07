# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Project Is

A Python/Flask web application that automatically generates PDF fee challans and sends them to parents via WhatsApp Web (Selenium-driven, no API key required). It is sold as a per-school SaaS product by the owner (Engr. Muhammad Imran), with a built-in license system controlling access.

## Running the App

```bash
# Start the web dashboard (primary way to run)
python dashboard/app.py
# Then open http://localhost:5000

# CLI send (no dashboard)
python main.py --file data/input/fees_may.xlsx
python main.py --file data/input/fees_may.xlsx --dry-run
python main.py --process-all
python main.py --retry-failed
```

Double-clicking `START_DASHBOARD.bat` is equivalent to running `python dashboard/app.py`.

## Architecture Overview

### Two Distinct User Roles in One App

The single Flask app (`dashboard/app.py`) serves two completely separate audiences:

| Route prefix | Audience | Template | Purpose |
|---|---|---|---|
| `/` (school routes) | School staff | `base.html` sidebar | Daily fee operations |
| `/admin` | Owner only | `admin.html` | Remote management of ONE installed school |
| `/owner` | Owner only | `owner_panel.html` | Manage ALL school licenses centrally |

Both `/admin` and `/owner` are protected by `@admin_required` (PIN stored in `ADMIN_PIN` env var, default `1234`). The login link is deliberately hidden in the sidebar as a tiny lock icon.

### Two Separate License Systems

1. **Per-installation license** (`license.lic` at project root) — controls whether the local school app can run. Read by `core/license.py` and `license_info()` in `app.py`. The `lc` variable passed to `admin.html` comes from this file.

2. **Multi-client license store** (`For_Owner/licenses/*.lic`) — one `.lic` file per school client managed by the owner. Read by `_load_all_licenses()`. Used exclusively by `/owner` routes. These files live in `_LICENSES_DIR`.

License keys are HMAC-derived: `PTM-XXXX-XXXX-XXXX-XXXX` from `SHA256(school_name + SALT)`. The salt `PAK-TURK-MAARIF-SECURE-SALT-2026` is hardcoded in both `core/license.py` and `app.py` (they must stay in sync).

### WhatsApp Web Client (Singleton)

`core/whatsapp_web_client.py` wraps Selenium/Chrome. The app keeps **one persistent Chrome instance** shared across all sends via `_wa_client` global + `_wa_client_lock`. Use `get_wa_client()` to get it (auto-initialises + auto-logins). Session cookies are persisted in `whatsapp_session/` so QR scan is only needed once.

Key behaviour: `release_wa_client()` closes Chrome cleanly; `visible=True` shows the Chrome window (used for remote QR reconnect from admin panel).

### Database

SQLite at `database/school_fees.db` via SQLAlchemy ORM. Models in `database/models.py`:
- `Student` → `FeeRecord` (one per month/year) → `SentMessage`, `PaymentHistory`, `ReminderLog`
- Schema migrations are additive (`upgrade_db()` uses `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`-style try/except).

The `admin_page` route also queries the database directly with `sqlite3` (bypassing SQLAlchemy) for fast stats counts.

### Background Threads at Startup

`app.py` starts two daemon threads on import:
- `_reminder_loop()` — checks every hour for 3-day/due/overdue fee reminders, sends WhatsApp messages
- `_license_alert_loop()` — checks daily for expiring licenses (7/3/1 day alerts), sends WhatsApp messages to school admin phone

### PDF Generation

`core/challan_generator.py` uses ReportLab to generate PDF fee challans. School branding (logo, colours, bank details) comes from `schools/<school_name>/profile.yaml` managed by `core/school_profile.py`.

### Template Duplication

`For_Owner/USB_INSTALL_PACKAGE/App/` is a full copy of the app for USB deployment to schools. When editing templates or routes, check if the change should also be applied to the USB package copy. Key files duplicated there: `dashboard/templates/admin.html`, `dashboard/templates/base.html`, etc. `owner_panel.html` does NOT exist in the USB copy (it's owner-only).

## Key env vars

| Var | Default | Purpose |
|---|---|---|
| `ADMIN_PIN` | `1234` | Protects `/admin` and `/owner` routes |
| `DASHBOARD_SECRET` | `school-fee-dashboard-2026` | Flask session secret |
| `DATABASE_URL` | `sqlite:///database/school_fees.db` | DB path |
| `DEBUG_SCREENSHOTS` | `false` | Save Selenium screenshots for debugging |

## Route Map (dashboard/app.py)

School-facing routes: `/`, `/schools`, `/students`, `/send`, `/send-progress`, `/history`, `/payments`, `/scheduler`, `/reminders`, `/faq`, `/license`

Owner-only routes (all require `@admin_required`):
- `/admin` — system health, WhatsApp reconnect, client control for local school
- `/admin/whatsapp-reconnect` (POST) — starts Chrome visible for remote QR scan
- `/admin/block-client`, `/admin/unblock-client` — suspend/restore local school license
- `/admin/send-warning` — send custom WhatsApp message to school
- `/owner` — all school licenses table
- `/owner/generate`, `/owner/suspend/<filename>`, `/owner/activate/<filename>`, `/owner/renew`, `/owner/download/<filename>`, `/owner/send-warning`
