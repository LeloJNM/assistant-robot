@echo off
title Robot Server (LAN, offline)
rem Versao offline (item 2.7): sobe o servidor do robo na rede local, sem ngrok.
rem As janelas abrem com "cmd /k": se um servico cair, o erro fica visivel nela.
rem Servicos locais: STT (sidecar, :8001), Ollama (:11434) e Kokoro (:8880).
rem Detalhes em docs\local-models-setup.md.

set "ROOT=C:\Users\lelo\assistant-robot"
set "STT_DIR=%ROOT%\server\sidecars\stt"
set "KOKORO_DIR=%USERPROFILE%\Kokoro-FastAPI"
set "OLLAMA_APP=%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"

cd /d "%ROOT%\server"

if not exist ".venv\Scripts\python.exe" (
  echo [ERRO] Nao encontrei o venv em server\.venv
  echo Crie com:  python -m venv .venv  ^&^&  .venv\Scripts\pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

echo Conferindo os servicos locais...
echo.

rem -- STT (sidecar proprio) ------------------------------------------------
call :up http://127.0.0.1:8001/health
if not errorlevel 1 (
  echo [ok]     STT ja esta no ar em :8001
) else if exist "%STT_DIR%\.venv-stt\Scripts\python.exe" (
  echo [subir]  STT: abrindo a janela "stt" ^(o modelo leva alguns segundos para carregar^)
  start "stt" /d "%STT_DIR%" cmd /k .venv-stt\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
  set "WAIT_STT=1"
) else (
  echo [AVISO]  STT fora do ar e sem venv em server\sidecars\stt\.venv-stt
  echo          Instale seguindo server\sidecars\stt\README.md
)

rem -- Kokoro (TTS, nativo) ---------------------------------------------------
call :up http://127.0.0.1:8880/health
if not errorlevel 1 (
  echo [ok]     Kokoro ja esta no ar em :8880
) else if exist "%KOKORO_DIR%\.venv\Scripts\python.exe" (
  echo [subir]  Kokoro: abrindo a janela "kokoro"
  call :start_kokoro
  set "WAIT_KOKORO=1"
) else (
  echo [AVISO]  Kokoro fora do ar e sem instalacao em %KOKORO_DIR%
  echo          Veja a secao "Kokoro-FastAPI" de docs\local-models-setup.md
)

rem -- Ollama (LLM + moderacao) -------------------------------------------------
rem O app de bandeja (ollama app.exe) sobe o "ollama serve" sozinho.
call :up http://127.0.0.1:11434/api/version
if not errorlevel 1 (
  echo [ok]     Ollama no ar em :11434
) else if exist "%OLLAMA_APP%" (
  echo [subir]  Ollama: abrindo o app ^(fica na bandeja do Windows^)
  start "" "%OLLAMA_APP%"
  set "WAIT_OLLAMA=1"
) else (
  echo [AVISO]  Ollama fora do ar e o app nao foi achado em %OLLAMA_APP%
  echo          Abra o app do Ollama ^(ou rode: ollama serve^)
)

rem Espera os servicos que acabaram de subir: o servidor confere e aquece
rem os tres no boot, e um servico ainda carregando sairia como "fora do ar".
if defined WAIT_STT call :wait http://127.0.0.1:8001/health STT
if defined WAIT_KOKORO call :wait http://127.0.0.1:8880/health Kokoro
if defined WAIT_OLLAMA call :wait http://127.0.0.1:11434/api/version Ollama

echo.
echo Subindo o servidor do robo em 0.0.0.0:8000 ^(janela "servidor"^)...
rem MDNS_ENABLED: anuncia o servidor na LAN (_robotvoice._tcp) para a ESP com URL "auto".
set "MDNS_ENABLED=true"
start "servidor" cmd /k .venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000

echo.
echo ============================================================
echo  Endereco do servidor na rede local (use na ESP e no celular):
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -ne $null -and $_.NetAdapter.Status -eq 'Up' } | ForEach-Object { $_.IPv4Address.IPAddress }"`) do (
  echo    ESP:          http://%%i:8000
  echo    Painel admin: http://%%i:8000/app
)
echo ============================================================
echo.
rem Firewall: confere (sem admin) as duas regras de entrada; so avisa, nunca cria.
call :fwrule "Robot Server 8000" "a ESP e o celular nao alcancam o servidor" "protocol=TCP localport=8000"
call :fwrule "Robot Server mDNS" "a ESP com URL auto nao acha o servidor" "protocol=UDP localport=5353"
echo A conexao com a rede local (cabo ou Wi-Fi) precisa estar como "Privada" no Windows.
echo Se o Windows perguntar sobre o python.exe, permita em "Redes privadas"
echo ^(um bloqueio do python.exe vence a regra da porta; ver docs\local-models-setup.md^).
echo.
echo Para parar: feche as janelas "servidor", "stt" e "kokoro".
echo Esta janela pode ser fechada.
pause
exit /b 0

rem ---------------------------------------------------------------------------
rem :fwrule NOME MOTIVO "protocol=.. localport=.." -> [ok] se a regra existe e esta ativa;
rem senao, avisa e mostra o comando para rodar num terminal de ADMINISTRADOR.
:fwrule
powershell -NoProfile -Command "if (Get-NetFirewallRule -DisplayName '%~1' -ErrorAction SilentlyContinue | Where-Object { $_.Enabled -eq 'True' -and $_.Action -eq 'Allow' }) { exit 0 } else { exit 1 }"
if not errorlevel 1 (
  echo [ok]     Firewall: regra "%~1" ativa
  exit /b 0
)
echo [AVISO]  Firewall: falta a regra "%~1" ^(sem ela, %~2^).
echo          Rode uma vez, num terminal de ADMINISTRADOR:
echo          netsh advfirewall firewall add rule name="%~1" dir=in action=allow %~3 profile=private
exit /b 1

rem ---------------------------------------------------------------------------
rem :up URL -> errorlevel 0 se o servico respondeu (HTTP 2xx) em ate 2 s
:up
curl.exe -s -f -o nul -m 2 %1
exit /b %errorlevel%

rem :wait URL NOME -> espera ate ~120 s o servico responder
:wait
set /a "TRIES=0"
:wait_loop
call :up %1
if not errorlevel 1 (
  echo [ok]     %2 no ar
  exit /b 0
)
set /a "TRIES+=1"
if %TRIES% geq 60 (
  echo [AVISO]  %2 nao respondeu em 120 s. Veja a janela dele. Seguindo assim mesmo.
  exit /b 1
)
rem ping em vez de timeout: o timeout falha quando a entrada nao e um console.
ping -n 3 127.0.0.1 >nul
goto wait_loop

rem :start_kokoro -> as mesmas variaveis do start-gpu.ps1, so em 127.0.0.1.
rem setlocal: as variaveis do Kokoro nao vazam para o servidor do robo.
:start_kokoro
setlocal
set "PHONEMIZER_ESPEAK_LIBRARY=C:\Program Files\eSpeak NG\libespeak-ng.dll"
set "PYTHONUTF8=1"
set "PROJECT_ROOT=%KOKORO_DIR%"
set "USE_GPU=true"
set "PYTHONPATH=%KOKORO_DIR%;%KOKORO_DIR%\api"
set "MODEL_DIR=src/models"
set "VOICES_DIR=src/voices/v1_0"
set "WEB_PLAYER_PATH=%KOKORO_DIR%\web"
start "kokoro" /d "%KOKORO_DIR%" cmd /k .venv\Scripts\python.exe -m uvicorn api.src.main:app --host 127.0.0.1 --port 8880
endlocal
exit /b 0
