@echo off
title School Fee Sender — Dashboard
color 1F
cd /d "%~dp0"
echo.
echo  ============================================================
echo   SCHOOL FEE SENDER — Starting Dashboard
echo  ============================================================
echo.
echo  Opening dashboard at: http://localhost:5000
echo  Keep this window open while using the application.
echo  Press Ctrl+C to stop.
echo.
start "" http://localhost:5000
python dashboard/app.py
pause
