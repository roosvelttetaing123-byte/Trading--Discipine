@echo off
REM Double-click to start the Trading Discipline blocker.
REM To start it with Windows: press Win+R, type shell:startup, and put a shortcut to this file there.
cd /d "%~dp0"
py -3 guard.py %*
if errorlevel 9009 python guard.py %*
pause
