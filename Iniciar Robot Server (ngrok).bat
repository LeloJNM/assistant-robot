@echo off
title Robot Server + ngrok
echo Iniciando servidor local e tunel ngrok...
echo.

cd /d C:\Users\lelo\assistant-robot\server

if not exist ".venv\Scripts\python.exe" (
  echo [ERRO] Nao encontrei o venv em server\.venv
  echo Crie com:  python -m venv .venv  ^&^&  .venv\Scripts\pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

start "servidor" .venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
start "ngrok" ngrok start robot

echo.
echo Servidor e tunel iniciados em janelas proprias.
echo Dominio publico: https://sulfate-plus-bagged.ngrok-free.dev
echo Painel admin:    https://sulfate-plus-bagged.ngrok-free.dev/app
echo.
echo Para parar: feche as duas janelas ("servidor" e "ngrok").
echo Esta janela pode ser fechada.
pause
