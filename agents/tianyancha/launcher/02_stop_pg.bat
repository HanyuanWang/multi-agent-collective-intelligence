@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"

echo Stopping local PostgreSQL (data\pg) ...
if exist "%ROOT%runtime\pgsql\bin\pg_ctl.exe" (
  "%ROOT%runtime\pgsql\bin\pg_ctl.exe" -D "%ROOT%data\pg" -m fast stop
) else (
  echo pg_ctl.exe not found.
)
echo.
echo If the data directory still has a postmaster.pid but nothing is running,
echo delete data\pg\postmaster.pid before starting again.
pause
endlocal
