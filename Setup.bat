@echo off
cd /d "%~dp0"
set "REQ=requirements.txt"
if exist "team\requirements.txt" set "REQ=team\requirements.txt"
py -3.12 -m venv .venv
if errorlevel 1 (
  echo Install Python 3.12 from python.org, including the Python Launcher, then retry.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r "%REQ%"
if errorlevel 1 (
  echo Dependency installation failed. Check the network and message above.
  pause
  exit /b 1
)
echo Setup complete. Double-click Start.bat to open the app.
pause
