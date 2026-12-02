@echo off
cd /d "%~dp0"
where python >nul 2>nul || (echo Python is not on PATH. Install Python 3.11 or newer first. & pause & exit /b 1)
python -c "import fastapi, uvicorn, jinja2, multipart" 2>nul || (
  echo Installing dependencies...
  python -m pip install -r requirements.txt || (pause & exit /b 1)
)
if not exist data\cmms.db (
  echo No database found. Seeding demo data. Delete data\cmms.db to start clean.
  python -m app.seed --reset
)
start "" http://127.0.0.1:8950/
python -m uvicorn app.main:app --host 127.0.0.1 --port 8950
