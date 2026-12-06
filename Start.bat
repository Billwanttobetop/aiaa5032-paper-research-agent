@echo off
cd /d "%~dp0"
set "LAUNCHER=scripts\launch.py"
if not exist "%LAUNCHER%" set "LAUNCHER=team\scripts\launch.py"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -B "%LAUNCHER%" %*
) else if exist "team\.venv\Scripts\python.exe" (
  "team\.venv\Scripts\python.exe" -B "%LAUNCHER%" %*
) else (
  where py >nul 2>nul
  if not errorlevel 1 (py -3 -B "%LAUNCHER%" %*) else (python -B "%LAUNCHER%" %*)
)
if errorlevel 1 (
  echo Startup failed. Run Setup.bat first and check the message above.
  pause
  exit /b 1
)
