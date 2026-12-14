@echo off
REM Runs the Trading Discipline guard silently in the background, always.
REM * starts within a minute of logging in to Windows
REM * restarts within a minute if it is closed or crashes
REM * never closes MT5 and never opens browser tabs
REM Double-click once. To remove: uninstall-autostart-windows.bat
setlocal
set "GUARD=%~dp0guard.py"
set "PYW="
for /f "delims=" %%i in ('where pyw 2^>nul') do if not defined PYW set "PYW=%%i"
if defined PYW (set "RUN=\"%PYW%\" -3 \"%GUARD%\" --background") else (
  for /f "delims=" %%i in ('where pythonw 2^>nul') do if not defined PYW set "PYW=%%i"
  if not defined PYW (echo Python not found. Install it from python.org and tick "Add python.exe to PATH". & pause & exit /b 1)
)
if not defined RUN set "RUN=\"%PYW%\" \"%GUARD%\" --background"
schtasks /Create /F /TN "TradingDisciplineGuard" /SC MINUTE /MO 1 /TR "%RUN%" >nul
if errorlevel 1 (echo Could not create the task. & pause & exit /b 1)
REM Optional extra: start right at logon. Needs admin; without it the task above
REM still starts the guard within a minute of logging in.
schtasks /Create /F /TN "TradingDisciplineGuardLogon" /SC ONLOGON /TR "%RUN%" >nul 2>&1
schtasks /Run /TN "TradingDisciplineGuard" >nul
echo Installed. The guard now runs in the background. Open http://127.0.0.1:8765 to see your day.
pause
