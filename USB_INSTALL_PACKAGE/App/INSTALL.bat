@echo off
title School Fee Sender — Installation
color 1F
cls
echo.
echo  ============================================================
echo   SCHOOL FEE SENDER AI EMPLOYEE — INSTALLER
echo   Developed by Engr. Muhammad Imran
echo   WhatsApp: 0345-9839105
echo  ============================================================
echo.
echo  This installer will:
echo   [1] Check Python installation
echo   [2] Install all required packages
echo   [3] Create necessary folders
echo   [4] Prepare the application
echo.
echo  Estimated time: 3-5 minutes
echo.
pause

:: ── Check Python ──────────────────────────────────────────────
echo.
echo  [Step 1/4] Checking Python...
python --version >nul 2>&1
if %errorlevel% neq 0 (
    color 4F
    echo.
    echo  ERROR: Python is not installed!
    echo.
    echo  Please install Python 3.9 or higher from:
    echo  https://www.python.org/downloads/
    echo.
    echo  IMPORTANT: Tick "Add Python to PATH" during installation!
    echo.
    pause
    exit /b 1
)
python --version
echo  Python OK!

:: ── Install packages ──────────────────────────────────────────
echo.
echo  [Step 2/4] Installing required packages...
echo  (This may take 3-5 minutes on first run)
echo.
cd /d "%~dp0"
pip install -r requirements.txt --quiet
if %errorlevel% neq 0 (
    echo.
    echo  Retrying with verbose output...
    pip install -r requirements.txt
)
echo  Packages installed!

:: ── Create folders ────────────────────────────────────────────
echo.
echo  [Step 3/4] Creating folders...
if not exist "data\input"     mkdir "data\input"
if not exist "data\templates" mkdir "data\templates"
if not exist "data\logs"      mkdir "data\logs"
if not exist "database"       mkdir "database"
if not exist "schools"        mkdir "schools"
echo  Folders ready!

:: ── Setup .env ────────────────────────────────────────────────
echo.
echo  [Step 4/4] Preparing configuration...
if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo  Configuration file created from template.
) else (
    echo  Configuration file already exists — skipped.
)

:: ── Done ──────────────────────────────────────────────────────
echo.
color 2F
echo  ============================================================
echo   INSTALLATION COMPLETE!
echo  ============================================================
echo.
echo   Next Steps:
echo   1. Place your license.lic file in this folder
echo   2. Run  SETUP_LICENSE.bat  to configure school details
echo   3. Run  START_DASHBOARD.bat  to open the dashboard
echo   4. Scan the WhatsApp QR code on first launch
echo.
echo   Support: 0345-9839105 (WhatsApp)
echo            engrimranmanik27@gmail.com
echo.
pause
