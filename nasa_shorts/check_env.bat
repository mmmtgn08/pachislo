@echo off
rem Phase 1: PC環境チェック
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m nss check
) else (
  py -3 -m nss check
)
pause
