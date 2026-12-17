@echo off
chcp 65001 >nul
cd /d "%~dp0"
"D:\Program Files\python\python.exe" -X utf8 -B yuanbao_unblock.py
pause
