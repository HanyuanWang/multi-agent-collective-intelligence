@echo off
chcp 65001 >nul
setlocal
echo ==========================================================
echo   Switch XHS scheduled tasks to background (no window)
echo ==========================================================
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Switch-XHS-Tasks-To-Background.ps1"
echo.
echo ----------------------------------------------------------
echo   Finished. Press any key to close this window.
echo ----------------------------------------------------------
pause >nul
