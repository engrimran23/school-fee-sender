@echo off
title Fee Sender — Tunnel 24/7 (Keep Open)
cd /d "%~dp0"

:start_flask
:: Start Flask if not already running
netstat -ano | findstr ":5000" | findstr "LISTENING" > nul
if errorlevel 1 (
    echo [%date% %time%] Starting Flask dashboard...
    start "" /min cmd /c "python dashboard/app.py"
    timeout /t 5 /nobreak > nul
) else (
    echo [%date% %time%] Flask already running on port 5000.
)

:reconnect
echo [%date% %time%] Connecting SSH tunnel to serveo.net...
ssh -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -i "C:\Users\lenovo\.ssh\serveo_key" -R feesender:80:localhost:5000 serveo.net
echo [%date% %time%] Tunnel dropped. Restarting in 10 seconds...
timeout /t 10 /nobreak > nul
goto start_flask
