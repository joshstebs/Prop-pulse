@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
echo Starting PropPulse on http://localhost:8000
cd backend && uvicorn app:app --host 127.0.0.1 --port 8000 --reload
