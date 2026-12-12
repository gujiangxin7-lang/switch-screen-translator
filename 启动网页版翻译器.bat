@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 Switch 实时屏幕翻译器（网页版 http://127.0.0.1:8765）...
"%~dp0.venv\Scripts\python.exe" "%~dp0web_app.py"
pause
