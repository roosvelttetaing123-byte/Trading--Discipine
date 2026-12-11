@echo off
REM Removes the background guard tasks. The guard keeps running until you log out.
schtasks /Delete /F /TN "TradingDisciplineGuard"
schtasks /Delete /F /TN "TradingDisciplineGuardLogon"
pause
