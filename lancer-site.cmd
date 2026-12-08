@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Environnement Python absent. Creez-le avec : python -m venv .venv
  pause
  exit /b 1
)
echo Taman Pro : http://127.0.0.1:8010
echo Gardez cette fenetre ouverte pendant l'utilisation du site.
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8010
pause
