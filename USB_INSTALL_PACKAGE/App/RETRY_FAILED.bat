@echo off
title School Fee Sender — Retry Failed
color 1F
cd /d "%~dp0"
echo.
echo  ============================================================
echo   RETRY FAILED MESSAGES
echo  ============================================================
echo.
python main.py --retry-failed
echo.
pause
