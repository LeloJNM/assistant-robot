@echo off
rem Painel de servicos (item 2.7, PARTE 6): abre STT, Kokoro, Ollama e o servidor
rem do robo sem janelas de terminal e mostra o estado deles no navegador, em
rem http://127.0.0.1:8090 (so neste PC). Se o painel ja estiver aberto, so abre
rem o navegador. Logs: server\logs\. Plano B: "Iniciar Robot Server (LAN).bat".

cd /d "%~dp0server"

if not exist ".venv\Scripts\pythonw.exe" (
  echo [ERRO] Nao encontrei o venv em server\.venv
  echo Crie com:  python -m venv .venv  ^&^&  .venv\Scripts\pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

rem pythonw: sem console. O proprio painel abre o navegador quando estiver no ar.
start "" ".venv\Scripts\pythonw.exe" -m launcher
exit /b 0
