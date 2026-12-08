@echo off
setlocal
set "PYTHON_CONFERENCIA=%~dp0python\python.exe"
if not exist "%PYTHON_CONFERENCIA%" (
    echo Copie Atualizar e Abrir.cmd e atualizar_conferencia.py para a pasta local que contem a pasta python.
    pause
    exit /b 1
)
"%PYTHON_CONFERENCIA%" -B -X utf8 "%~dp0atualizar_conferencia.py"
if errorlevel 1 (
    pause
    exit /b 1
)
