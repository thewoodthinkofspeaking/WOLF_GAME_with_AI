@echo off
setlocal
cd /d "%~dp0"
py -3.12 -m venv .venv
if errorlevel 1 goto failed
if not exist ".venv\Scripts\python.exe" goto failed
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" scripts\download_asr_model.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" scripts\download_turn_models.py
if errorlevel 1 goto failed
echo.
echo Setup complete (MindSpore ready). Double-click start.bat to run the pet.
pause
exit /b 0
:failed
echo.
echo Setup failed. Install Python 3.12 x64 and see README.md.
pause
exit /b 1
