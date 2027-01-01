@echo off
rem Database backup (+ email when online). Schedule with Windows Task Scheduler.
rem Offline? The email stays pending and is retried on the next run.
cd /d "%~dp0.."
if exist venv\Scripts\activate.bat call venv\Scripts\activate.bat
python manage.py backup_database %*
