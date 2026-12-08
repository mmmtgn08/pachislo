@echo off
rem タスクスケジューラから15分ごとに呼ばれる定期処理
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -m nss cycle >> "%~dp0data\logs\cycle_stdout.log" 2>&1
