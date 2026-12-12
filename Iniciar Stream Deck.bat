@echo off
:: Abre o Stream Deck escondido, com o icone perto do relogio.
:: (Para ver o servidor numa janela preta, use "Stream Deck (modo janela).bat")
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0server\tray.py"
