@echo off
chcp 65001 >nul
setlocal
echo ==========================================================
echo   Scheduled task console-window check
echo ==========================================================
echo.
echo   [1] Report only  (change nothing)
echo   [2] Fix now      (re-point tasks at hidden launchers)
echo   [3] Exit
echo.
choice /c 123 /n /m "Select 1/2/3: "
if errorlevel 3 goto :eof
if errorlevel 2 goto :apply
if errorlevel 1 goto :report

:report
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Protect-ScheduledTasks.ps1"
goto :done

:apply
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Protect-ScheduledTasks.ps1" -Apply
goto :done

:done
echo.
echo ----------------------------------------------------------
pause
