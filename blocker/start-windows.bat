@echo off
REM Double-click to start the Trading Discipline guard.
REM To start it with Windows: press Win+R, type shell:startup, and put a shortcut to this file there.
cd /d "%~dp0"
py -3 guard.py --open %*
if errorlevel 9009 python guard.py --open %*
pause
