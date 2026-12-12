@echo off
:: Pede administrador (necessario para FPS/PresentMon e, depois, controlar janelas)
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
title Stream Deck - servidor
cd /d "%~dp0server"

:inicio
"%~dp0.venv\Scripts\python.exe" -X faulthandler main.py
:: saida normal (Ctrl+C) = 0, porta ocupada = 3: encerra. Qualquer outro codigo = queda: religa.
if %errorlevel% equ 0 goto fim
if %errorlevel% equ 3 goto fim
echo.
echo  [!] O servidor caiu (codigo %errorlevel%). Religando em 2 segundos...
echo      Seu microfone volta sozinho no Discord e no jogo.
echo %date% %time% - queda codigo %errorlevel% >> "%~dp0quedas.log"
timeout /t 2 /nobreak >nul
goto inicio

:fim
pause
