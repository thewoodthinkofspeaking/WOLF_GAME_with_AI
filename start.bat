@echo off
setlocal
cd /d "%~dp0"
set "WHALE_PET_COMPUTE=cuda"
set "pet_python="
if exist ".venv\Scripts\python.exe" set "pet_python=%~dp0.venv\Scripts\python.exe"
if not defined pet_python if exist "..\.venv\Scripts\python.exe" set "pet_python=%~dp0..\.venv\Scripts\python.exe"
if not defined pet_python set "pet_python=python"
"%pet_python%" main.py %*
if errorlevel 1 pause
