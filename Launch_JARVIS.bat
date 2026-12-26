@echo off
title JARVIS Personal AI Assistant
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment ^(.venv^) nahi mila!
    echo README.md me setup steps dekhein.
    pause
    exit /b 1
)

if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "main.py"
) else (
    ".venv\Scripts\python.exe" "main.py"
)
