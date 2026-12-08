@echo off
setlocal
cd /d "%~dp0"
rem Donne l acces a l espace admin (/admin) a un membre inscrit.
rem   Double-clic : demande l adresse e-mail du membre
rem   definir-admin.cmd moi@exemple.com            devient admin
rem   definir-admin.cmd moi@exemple.com --retirer  n est plus admin
rem   definir-admin.cmd --liste                    liste les admins
if "%~1"=="" (
  set /p EMAIL=Adresse e-mail du compte a rendre admin : 
) else (
  set EMAIL= moundirjorio24@gmail.com
)
if defined EMAIL (
  ".venv\Scripts\python.exe" -m app.make_admin "%EMAIL%"
) else (
  ".venv\Scripts\python.exe" -m app.make_admin %*
)
echo.
pause
