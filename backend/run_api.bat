@echo off
REM Start the paper-trading API for phone access over Tailscale.
REM Binds to all interfaces so the Tailscale address can reach it. Keep this window open.
cd /d %~dp0
..\.venv314\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port 8000
