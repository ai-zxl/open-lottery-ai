@echo off
chcp 65001 >nul
title Open-Lottery-AI 一键启动

REM 路径按需修改
set PROJECT_DIR=E:\open-lottery-ai
set PYTHON_EXE=D:\install\anaconda\envs\lottery\python.exe

cd /d %PROJECT_DIR%

echo 前端: http://localhost:8888
echo 接口: http://127.0.0.1:8010/docs
echo 按 Ctrl+C 停止后端（前端窗口单独关）
echo.

REM 前端（独立窗口）
start "Frontend" cmd /k "cd /d %PROJECT_DIR%\lottery-ui && npm run dev"

REM 后端（本窗口，api + worker + beat）
"%PYTHON_EXE%" "%PROJECT_DIR%\main.py" all

pause
