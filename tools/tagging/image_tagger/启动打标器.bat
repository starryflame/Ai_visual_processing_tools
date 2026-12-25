@echo off
chcp 65001 >nul
title 图片打标器 · WebUI
cd /d "%~dp0"

set "PY="
if exist "%~dp0..\..\..\.venv\Scripts\python.exe" set "PY=%~dp0..\..\..\.venv\Scripts\python.exe"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo 未找到可用的 Python 环境。
    echo 请在项目根目录执行 uv sync 或 pip install -r requirements.txt 后重试。
    pause
    exit /b 1
)

"%PY%" main.py %*
if errorlevel 1 pause
