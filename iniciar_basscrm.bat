@echo off
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  echo No se encontro el lanzador de Python. Instala Python para Windows.
  pause
  exit /b 1
)
start "BassCRM - servidor" cmd /k "py server.py"
timeout /t 3 /nobreak >nul
start "" "http://127.0.0.1:8000"
