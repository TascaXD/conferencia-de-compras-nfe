@echo off
cd /d "%~dp0"
set "CONFERENCIA_PYTHON=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
if not exist "%CONFERENCIA_PYTHON%" set "CONFERENCIA_PYTHON=python.exe"
"%CONFERENCIA_PYTHON%" -B -X utf8 verificar_conferencia.py %*
exit /b %errorlevel%
