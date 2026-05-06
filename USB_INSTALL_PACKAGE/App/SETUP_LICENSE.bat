@echo off
title School Fee Sender — License Setup
color 1F
cls
echo.
echo  ============================================================
echo   LICENSE & SCHOOL SETUP
echo  ============================================================
echo.

cd /d "%~dp0"

:: ── Check license.lic ─────────────────────────────────────────
if not exist "license.lic" (
    color 4F
    echo  ERROR: license.lic file not found!
    echo.
    echo  Please place the license.lic file in this folder:
    echo  %~dp0
    echo.
    echo  Contact support to get your license file:
    echo  WhatsApp: 0345-9839105
    echo.
    pause
    exit /b 1
)
color 2F
echo  license.lic found!
echo.

:: ── Read school name from license ─────────────────────────────
python -c "
import json
with open('license.lic') as f:
    lic = json.load(f)
print('School  :', lic.get('school_name',''))
print('Plan    :', lic.get('plan_type','').upper())
print('Expires :', lic.get('expiry_date',''))
print('Status  :', lic.get('status','').upper())
"
echo.

:: ── Configure .env ────────────────────────────────────────────
color 1F
echo  Now let's configure your school details in .env file.
echo  Press Enter to skip any field and keep default.
echo.

set /p SCHOOL_NAME="Enter School Name (e.g. Al-Noor Academy): "
set /p SCHOOL_ADDRESS="Enter School Address: "
set /p SCHOOL_PHONE="Enter School Phone (e.g. +92-51-1234567): "
set /p SCHOOL_EMAIL="Enter School Email: "
set /p BANK_NAME="Enter Bank Name: "
set /p ACCOUNT_NUMBER="Enter Account Number: "
set /p ACCOUNT_TITLE="Enter Account Title: "

python -c "
import os, re
env_path = '.env'
with open(env_path, 'r') as f:
    content = f.read()

updates = {
    'SCHOOL_NAME':    r'%SCHOOL_NAME%',
    'SCHOOL_ADDRESS': r'%SCHOOL_ADDRESS%',
    'SCHOOL_PHONE':   r'%SCHOOL_PHONE%',
    'SCHOOL_EMAIL':   r'%SCHOOL_EMAIL%',
    'BANK_NAME':      r'%BANK_NAME%',
    'ACCOUNT_NUMBER': r'%ACCOUNT_NUMBER%',
    'ACCOUNT_TITLE':  r'%ACCOUNT_TITLE%',
}
for key, val in updates.items():
    if val.strip():
        pattern = rf'^{key}=.*$'
        replacement = f'{key}={val}'
        content = re.sub(pattern, replacement, content, flags=re.MULTILINE)
        if key not in content:
            content += f'\n{key}={val}'

with open(env_path, 'w') as f:
    f.write(content)
print('Configuration saved!')
"

color 2F
echo.
echo  ============================================================
echo   SETUP COMPLETE!
echo  ============================================================
echo.
echo  Your school details have been saved.
echo  Run START_DASHBOARD.bat to open the application.
echo.
pause
