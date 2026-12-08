@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Environnement Python absent. Creez-le avec : python -m venv .venv
  exit /b 1
)
rem Agent d alertes : envoie par e-mail les nouvelles alertes des utilisateurs qui l ont demande.
rem   envoyer-alertes.cmd              envoi, avec affichage
rem   envoyer-alertes.cmd --dry-run    simulation, rien n est envoye
rem   envoyer-alertes.cmd --auto       pour le Planificateur de taches : sans pause, journal dans logs\agent-alertes.log
if /i "%~1"=="--auto" (
  ".venv\Scripts\python.exe" -m app.agent.send --log logs\agent-alertes.log
  exit /b %errorlevel%
)
".venv\Scripts\python.exe" -m app.agent.send %*
pause
