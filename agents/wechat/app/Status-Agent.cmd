@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\wechat-collector-core\wechat_service_control.ps1" -Action status -Agent investment
pause
