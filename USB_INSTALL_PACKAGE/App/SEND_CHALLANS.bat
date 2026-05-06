@echo off
title School Fee Sender — Send Challans
color 1F
cd /d "%~dp0"
echo.
echo  ============================================================
echo   SEND FEE CHALLANS
echo  ============================================================
echo.
echo  Place your Excel file in:  data\input\
echo.
set /p FILE="Enter Excel file name (e.g. fees_june.xlsx): "
if "%FILE%"=="" (
    echo  No file entered. Running process-all mode...
    python main.py --process-all
) else (
    python main.py --file "data\input\%FILE%"
)
echo.
pause
