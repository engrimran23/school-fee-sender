# License Server (Phase 1)

The small cloud service that handles **email login + the 3-message trial +
license checks** for the School Fee Sender. It does NOT touch students, PDFs, or
WhatsApp — those stay in the school app.

It is **host-portable**: plain Flask + PostgreSQL, configured entirely by
environment variables. Run it on Render today, move it to your own server later.

---

## Run it on your PC (testing)

```bash
cd license_server
pip install -r requirements.txt
python app.py
# open http://localhost:5000
```

This uses a local SQLite file (`license_server.db`) automatically — no database
setup needed for testing.

### Turn on fake-server protection (signing)
```bash
python generate_keys.py
```
Copy the **PRIVATE** key into a `.env` file (or env var) as
`SIGNING_PRIVATE_KEY_B64=...`, restart the server. Keep the **PUBLIC** key — it
goes into the school app later. Test it end-to-end:
```bash
python verify_example.py <PUBLIC_KEY_B64> test@school.com mypassword
# -> Signature valid: True
```

### Make license keys to sell
```bash
python generate_license.py 10 yearly   # prints 10 keys
```
A school activates a key on the website (`/dashboard`) or in the app.

---

## Deploy to Render (temporary, free to start)

1. Push this repo to GitHub.
2. Render → **New → Blueprint** (uses `render.yaml`), or **New → Web Service**:
   - Root dir: `license_server`
   - Build: `pip install -r requirements.txt`
   - Start: `gunicorn app:app --workers 2 --timeout 60`
3. Set env vars: `SECRET_KEY`, `SIGNING_PRIVATE_KEY_B64`, `TRIAL_LIMIT=3`,
   and `DATABASE_URL`.
4. ⚠️ **Production data:** do NOT use Render's free PostgreSQL (deleted after 90
   days). Use a persistent/paid database and point `DATABASE_URL` at it.
5. Later: put your own domain (e.g. `api.feesender.online`) in front, so you can
   change hosts anytime without touching the app.

---

## API (used by the school app)

| Endpoint | Body | Returns |
|---|---|---|
| `POST /api/register` | email, password, school_name | token + signed status |
| `POST /api/login` | email, password | token + signed status |
| `GET/POST /api/status` | token (Bearer) | signed status |
| `POST /api/use-trial` | token | signed status (trial +1) |
| `POST /api/activate-license` | token, license_key | signed status |

Every status answer includes `signed_data` (the exact signed string) and
`signature`. The app verifies the signature with the embedded **public key**
before trusting it — see `verify_example.py`.
