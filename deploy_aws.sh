#!/bin/bash
# ============================================================
# AWS EC2 Full Deployment Script — School Fee Sender
# Run this ONCE on a fresh Ubuntu 22.04 t2.micro instance:
#   bash deploy_aws.sh
# ============================================================
set -e

APP_DIR="$HOME/school-fee-app"
LICENSE_DIR="$HOME/license-server"
VENV_APP="$APP_DIR/venv"
VENV_LIC="$LICENSE_DIR/venv"

echo "============================================"
echo " School Fee Sender — AWS EC2 Auto-Deploy"
echo "============================================"

# ── 1. System packages ────────────────────────────────────
echo "[1/8] Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y python3-pip python3-venv git curl wget nginx 2>/dev/null

# ── 2. Chrome (for Selenium / WhatsApp Web) ───────────────
echo "[2/8] Installing Google Chrome..."
if ! command -v google-chrome &>/dev/null; then
    wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    sudo apt-get install -y ./google-chrome-stable_current_amd64.deb 2>/dev/null
    rm -f google-chrome-stable_current_amd64.deb
fi
google-chrome --version

# ── 3. Swap (Chrome needs memory — t2.micro has only 1 GB) ─
echo "[3/8] Setting up 2 GB swap..."
if ! swapon --show | grep -q /swapfile; then
    sudo fallocate -l 2G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi
free -h

# ── 4. Clone repos ────────────────────────────────────────
echo "[4/8] Cloning repositories..."

if [ ! -d "$APP_DIR" ]; then
    git clone -b school-app https://github.com/engrimran23/school-fee-sender.git "$APP_DIR"
else
    echo "  App repo already exists, pulling latest..."
    git -C "$APP_DIR" pull
fi

if [ ! -d "$LICENSE_DIR" ]; then
    git clone -b main https://github.com/engrimran23/school-fee-sender.git "$LICENSE_DIR"
else
    echo "  License server repo already exists, pulling latest..."
    git -C "$LICENSE_DIR" pull
fi

# ── 5. Python virtualenvs + dependencies ─────────────────
echo "[5/8] Installing Python dependencies..."

python3 -m venv "$VENV_APP"
"$VENV_APP/bin/pip" install --quiet --upgrade pip
"$VENV_APP/bin/pip" install --quiet \
    pandas openpyxl xlrd selenium webdriver-manager cryptography \
    python-dotenv pyyaml schedule phonenumbers pydantic colorlog \
    sqlalchemy Pillow reportlab PyMuPDF flask gunicorn

python3 -m venv "$VENV_LIC"
"$VENV_LIC/bin/pip" install --quiet --upgrade pip
"$VENV_LIC/bin/pip" install --quiet -r "$LICENSE_DIR/requirements.txt"

# ── 6. Create .env files if they don't exist ─────────────
echo "[6/8] Creating .env files..."

if [ ! -f "$APP_DIR/.env" ]; then
    cat > "$APP_DIR/.env" <<'ENVEOF'
ADMIN_PIN=1234
DASHBOARD_SECRET=change-this-to-a-random-string
DATABASE_URL=sqlite:///database/school_fees.db
LICENSE_SERVER_URL=http://localhost:5001
DEBUG_SCREENSHOTS=false
ENVEOF
    echo "  Created $APP_DIR/.env — EDIT IT to set your ADMIN_PIN and DASHBOARD_SECRET"
fi

if [ ! -f "$LICENSE_DIR/.env" ]; then
    cat > "$LICENSE_DIR/.env" <<'ENVEOF'
DATABASE_URL=sqlite:///license_server.db
SECRET_KEY=change-this-to-a-long-random-string
SIGNING_PRIVATE_KEY_B64=viG/BD96PAEV4F7xIg323swSawC5mLMY+K/vRaJajqM=
TRIAL_LIMIT=3
ENVEOF
    echo "  Created $LICENSE_DIR/.env"
fi

# Ensure database directory exists for school app
mkdir -p "$APP_DIR/database" "$APP_DIR/data/input" "$APP_DIR/data/logs" "$APP_DIR/schools"

# ── 7. systemd services ───────────────────────────────────
echo "[7/8] Setting up systemd services..."

# License Server (port 5001)
sudo tee /etc/systemd/system/license-server.service > /dev/null <<SVCEOF
[Unit]
Description=School Fee License Server
After=network.target

[Service]
User=$USER
WorkingDirectory=$LICENSE_DIR
EnvironmentFile=$LICENSE_DIR/.env
ExecStart=$VENV_LIC/bin/gunicorn app:app --workers 2 --bind 0.0.0.0:5001 --timeout 60
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
SVCEOF

# School App (port 5000)
sudo tee /etc/systemd/system/schoolfee.service > /dev/null <<SVCEOF
[Unit]
Description=School Fee Sender Dashboard
After=network.target license-server.service

[Service]
User=$USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$VENV_APP/bin/gunicorn dashboard.app:app --workers 1 --bind 0.0.0.0:5000 --timeout 300
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
SVCEOF

sudo systemctl daemon-reload
sudo systemctl enable license-server schoolfee
sudo systemctl restart license-server
sleep 3
sudo systemctl restart schoolfee

# ── 8. Nginx reverse proxy (port 80 → app, /license-api → license server) ─
echo "[8/8] Configuring Nginx..."

sudo tee /etc/nginx/sites-available/schoolfee > /dev/null <<'NGINXEOF'
server {
    listen 80;
    server_name _;

    client_max_body_size 20M;

    # License server API (accessed by school apps remotely)
    location /license-api/ {
        rewrite ^/license-api/(.*) /$1 break;
        proxy_pass http://127.0.0.1:5001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # School dashboard (main app)
    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
        proxy_connect_timeout 60s;
    }
}
NGINXEOF

sudo ln -sf /etc/nginx/sites-available/schoolfee /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl restart nginx

echo ""
echo "============================================"
echo "  DEPLOYMENT COMPLETE"
echo "============================================"
echo ""
echo "  School Dashboard : http://$(curl -s ifconfig.me)"
echo "  License Server   : http://$(curl -s ifconfig.me)/license-api/health"
echo "  Admin panel      : http://$(curl -s ifconfig.me)/admin/login"
echo ""
echo "  IMPORTANT: Edit these .env files:"
echo "    $APP_DIR/.env     — set ADMIN_PIN and DASHBOARD_SECRET"
echo "    $LICENSE_DIR/.env — set a strong SECRET_KEY"
echo ""
echo "  Then restart: sudo systemctl restart schoolfee license-server"
echo ""
echo "  Service status:"
sudo systemctl status license-server --no-pager -l | tail -5
sudo systemctl status schoolfee --no-pager -l | tail -5
