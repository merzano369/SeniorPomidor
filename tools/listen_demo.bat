@echo off
cd /d "%~dp0.."
start "" ".venv\Scripts\pythonw.exe" tools\listen_demo.py %*
