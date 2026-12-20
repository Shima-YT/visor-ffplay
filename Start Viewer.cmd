@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 tools\rndis\visor_ffplay.py %*
) else (
  python tools\rndis\visor_ffplay.py %*
)
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
