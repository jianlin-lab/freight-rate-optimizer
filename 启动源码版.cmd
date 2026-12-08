@echo off
chcp 65001 >nul
cd /d "%~dp0"
python app.py
if errorlevel 1 (
  echo 请安装Python 3.10或以上并将python加入PATH，或使用可执行程序目录中的LogisticsAgent.exe。
  pause
)
