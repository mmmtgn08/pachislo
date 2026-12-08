@echo off
rem 管理画面を起動してブラウザで開く
cd /d "%~dp0"
start "" http://127.0.0.1:8765/
"%~dp0.venv\Scripts\python.exe" -m nss dashboard
