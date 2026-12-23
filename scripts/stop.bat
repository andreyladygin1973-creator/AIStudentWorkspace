@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title Остановка: Рабочее место ученика
if not exist "runtime\python.exe" goto :noruntime
"runtime\python.exe" "app\stop.py" %*
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" exit /b 0
echo.
pause
exit /b %RC%
:noruntime
echo [Ошибка] Не найден runtime\python.exe. Если сервер запущен, закройте его окно вручную.
exit /b 1
