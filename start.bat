@echo off
title AFROTO - Mass Report System
color 0C
echo.
echo    █████╗ ███████╗██████╗  ██████╗ ████████╗ ██████╗ 
echo   ██╔══██╗██╔════╝██╔══██╗██╔═══██╗╚══██╔══╝██╔═══██╗
echo   ███████║█████╗  ██████╔╝██║   ██║   ██║   ██║   ██║
echo   ██╔══██║██╔══╝  ██╔══██╗██║   ██║   ██║   ██║   ██║
echo   ██║  ██║██║     ██║  ██║╚██████╔╝   ██║   ╚██████╔╝
echo   ╚═╝  ╚═╝╚═╝     ╚═╝  ╚═╝ ╚═════╝    ╚═╝    ╚═════╝ 
echo.
echo    ========== AFROTO MASS REPORT SYSTEM ==========
echo.
echo    [*] Installing requirements...
pip install -r requirements.txt
echo.
echo    [*] Starting AFROTO Server...
python app.py
pause