@echo off
setlocal
cd /d "%~dp0"
rem Planifie le prix du marche (conseils aux vendeurs) chaque dimanche a 22 h, dans le Planificateur de taches.
rem Les alertes par e-mail partent depuis le site, des leur creation : pas de tache pour elles.
rem installer-planification.cmd --supprimer   retire les taches
if /i "%~1"=="--supprimer" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer-planification.ps1" -Supprimer
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer-planification.ps1"
)
pause
