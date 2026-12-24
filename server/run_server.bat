@echo off
rem Starts the BrowseMulti server. Copy settings.example.bat to settings.bat and fill it in first (settings.bat is never committed).
cd /d "%~dp0"
call settings.bat
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -q -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000
pause
