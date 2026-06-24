@echo off
REM 开发调试用: 直接以管理员权限运行源码版 (会弹 UAC)
chcp 65001 >nul
powershell -Command "Start-Process python -ArgumentList 'main.py' -Verb RunAs -WorkingDirectory '%~dp0'"
