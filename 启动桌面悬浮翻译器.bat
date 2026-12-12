@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 Switch 实时屏幕翻译器（桌面透明悬浮版）...
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0desktop_app.py"
