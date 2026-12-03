@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Team-Setup.ps1" %*
set "SF_TEAM_EXIT=%ERRORLEVEL%"
if not "%SF_TEAM_EXIT%"=="0" echo SprintForge helper exited with code %SF_TEAM_EXIT%.
pause
exit /b %SF_TEAM_EXIT%
