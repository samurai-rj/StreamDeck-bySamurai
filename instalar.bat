@echo off
title Stream Deck - instalacao
cd /d "%~dp0"

echo.
echo  ==============================================
echo    STREAM DECK - instalacao
echo  ==============================================
echo.

rem 1) acha o Python (launcher "py" primeiro; "python" pode ser o atalho falso da Microsoft Store)
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY where python >nul 2>&1 && set "PY=python"
if not defined PY goto sempython

rem 2) cria o ambiente isolado (.venv) na primeira vez
if exist ".venv\Scripts\python.exe" goto temvenv
echo  [1/3] Criando ambiente Python em .venv ...
%PY% -m venv .venv
if errorlevel 1 goto sempython
goto libs
:temvenv
echo  [1/3] Ambiente .venv ja existe.

:libs
rem 3) instala as bibliotecas
echo  [2/3] Instalando bibliotecas (pode levar alguns minutos) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto erro

rem 4) confere o VB-Cable e escolhe o microfone
echo  [3/3] Audio
".venv\Scripts\python.exe" server\escolher_mic.py

echo.
echo  ==============================================
echo    Pronto! Abra "Iniciar Stream Deck.bat".
echo    O icone aparece perto do relogio; clique duas
echo    vezes nele para ver o QR Code do celular.
echo  ==============================================
echo.
pause
exit /b 0

:sempython
echo.
echo  [!] Python nao encontrado (ou e so o atalho da Microsoft Store).
echo      Instale o Python 3.12 ou mais novo em https://www.python.org/downloads/
echo      e marque "Add python.exe to PATH" na primeira tela do instalador.
echo      Depois rode este instalar.bat de novo.
echo.
pause
exit /b 1

:erro
echo.
echo  [!] A instalacao das bibliotecas falhou. Veja a mensagem acima.
echo      Dica: confira a internet e se o Python e 64 bits (3.12 ou mais novo).
echo.
pause
exit /b 1
