@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title Установка: Рабочее место ученика
if not exist "runtime\python.exe" goto :missing
if not exist "app\install_helper.py" goto :missing
"runtime\python.exe" "app\install_helper.py" install %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Установка не завершена. Код ошибки: %RC%
    echo.
    pause
)
exit /b %RC%
:missing
echo [Ошибка] Архив распакован не полностью: не найдены runtime\python.exe или app\install_helper.py.
echo Распакуйте ZIP-архив целиком в отдельную папку и повторите запуск install.bat.
echo.
pause
exit /b 1
