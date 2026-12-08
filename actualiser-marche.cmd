@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Environnement Python absent. Creez-le avec : python -m venv .venv
  pause
  exit /b 1
)
rem Apres un scrape : importe les annonces du marche et alerte les vendeurs dont le prix s ecarte du marche.
rem Ajoutez --dry-run pour voir le resultat sans rien ecrire : actualiser-marche.cmd --dry-run
".venv\Scripts\python.exe" -m app.market.refresh %*
pause
