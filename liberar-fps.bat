@echo off
:: Coloca o seu usuário no grupo "Usuarios de log de desempenho" (Performance Log Users),
:: para o PresentMon ler o FPS sem o deck precisar rodar como administrador.
:: Precisa de administrador uma unica vez. Vale depois de sair e entrar no Windows.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%USERNAME%' -Verb RunAs"
    exit /b
)
set "ALVO=%~1"
if "%ALVO%"=="" set "ALVO=%USERNAME%"
echo Adicionando "%ALVO%" ao grupo de log de desempenho...
powershell -NoProfile -Command "try { Add-LocalGroupMember -SID 'S-1-5-32-559' -Member $env:ALVO -ErrorAction Stop; 'OK: adicionado.' } catch { if ($_.FullyQualifiedErrorId -like 'MemberExists*') { 'OK: ja era membro.' } else { 'ERRO: ' + $_.Exception.Message } }"
echo.
echo Agora SAIA e ENTRE de novo no Windows (ou reinicie) para valer.
pause
