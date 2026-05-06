@echo off
title School Fee Sender — With Permanent Tunnel
color 1F
cd /d "%~dp0"

echo.
echo  ============================================================
echo   SCHOOL FEE SENDER — Starting with Permanent Tunnel
echo  ============================================================
echo.
echo  This will start:
echo    1) Flask Dashboard  (http://localhost:5000)
echo    2) Permanent Tunnel (https://feesender.serveousercontent.com)
echo.
echo  Keep this window open. Close it = tunnel goes offline.
echo  ============================================================
echo.

:: Start Flask dashboard in a separate window so it keeps running
start "Fee Sender Dashboard" cmd /c "python dashboard/app.py & pause"

:: Give Flask time to start
timeout /t 4 /nobreak > nul

:: Open browser
start "" http://localhost:5000

echo.
echo  Dashboard started: http://localhost:5000
echo.
echo  Starting SSH tunnel to serveo.net...
echo  Mobile App URL  : https://feesender.serveousercontent.com/app
echo  Install Page    : https://feesender.serveousercontent.com/install
echo  Desktop URL     : https://feesender.serveousercontent.com
echo.
echo  Connecting... (this may take 10-20 seconds)
echo.

:: Start SSH tunnel (blocks — keeps window open while tunnel is live)
ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -i "C:\Users\lenovo\.ssh\serveo_key" -R feesender:80:localhost:5000 serveo.net

echo.
echo  Tunnel disconnected.
pause
