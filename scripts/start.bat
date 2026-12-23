@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title Рабочее место ученика — сервер (не закрывайте окно)
if not exist "runtime\python.exe" (
    echo [Ошибка] Не найден встроенный Python: runtime\python.exe
    echo Распакуйте архив полностью или переустановите программу через install.bat.
    echo.
    pause
    exit /b 1
)
if not exist "app\server.py" (
    echo [Ошибка] Не найден app\server.py. Переустановите программу.
    pause
    exit /b 1
)
"runtime\python.exe" "app\server.py" --open %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Сервер завершился с ошибкой. Код: %RC%
    pause
)
exit /b %RC%
