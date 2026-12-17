@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 思证 ReasonTrace - 本地演示（关闭窗口或按 Ctrl+C 结束）
where python >nul 2>nul
if %errorlevel%==0 (
  python server.py %*
) else (
  py -3 server.py %*
)
pause
