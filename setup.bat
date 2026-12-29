@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (python setup_friday.py %*) else (py -3.12 setup_friday.py %*)
pause
