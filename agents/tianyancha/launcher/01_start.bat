@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"

if not exist "%ROOT%runtime\python\python.exe" (
  echo [ERROR] runtime\python\python.exe not found.
  echo Re-extract the full zip package.
  pause
  exit /b 1
)

"%ROOT%runtime\python\python.exe" "%ROOT%launcher\launcher.py"
if errorlevel 1 pause
endlocal
