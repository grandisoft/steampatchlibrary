@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python main.py
) else (
    py -3 main.py
)
if errorlevel 1 (
    echo.
    echo 启动失败：请先安装 requirements.txt 中的依赖。
    pause
)
