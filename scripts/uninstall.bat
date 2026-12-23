@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "DEST=%CD%"
title Удаление: Рабочее место ученика
if not exist "runtime\python.exe" goto :missing
if not exist "app\install_helper.py" goto :missing
"runtime\python.exe" "app\install_helper.py" uninstall %*
set "RC=%ERRORLEVEL%"
if "%RC%"=="1" exit /b 0
if not "%RC%"=="0" if not "%RC%"=="10" (
    echo.
    echo Не удалось выполнить удаление. Код ошибки: %RC%
    echo.
    pause
    exit /b 1
)
if exist "app" rmdir /s /q "app" 2>nul
if exist "runtime" rmdir /s /q "runtime" 2>nul
if exist "claude" rmdir /s /q "claude" 2>nul
del /q "install.bat" "start.bat" "stop.bat" "README.txt" "VERSION" 2>nul
if "%RC%"=="10" if exist "data" rmdir /s /q "data" 2>nul
echo.
set "LEFTOVER="
if exist "app" set "LEFTOVER=1"
if exist "runtime" set "LEFTOVER=1"
if exist "claude" set "LEFTOVER=1"
if exist "install.bat" set "LEFTOVER=1"
if exist "start.bat" set "LEFTOVER=1"
if exist "stop.bat" set "LEFTOVER=1"
if exist "README.txt" set "LEFTOVER=1"
if exist "VERSION" set "LEFTOVER=1"
if exist "data" goto :data_kept
echo Файлы программы и данные удалены.
goto :leftover_check
:data_kept
echo Данные сохранены в папке: "%DEST%\data"
:leftover_check
if defined LEFTOVER goto :leftover
echo Удаление завершено.
goto :final
:leftover
echo Внимание: не все файлы удалось удалить. Закройте окно сервера и удалите папку вручную:
echo   %DEST%
:final
for %%I in ("%DEST%") do set "DEST_NAME=%%~nxI"
cd /d "%DEST%\.."
rem Папка удаляется фоновым процессом после завершения этого файла: пока cmd читает
rem uninstall.bat, папка не пуста и rmdir сразу завершился бы ошибкой.
start "" /b cmd.exe /s /c "ping -n 3 127.0.0.1 >nul & rmdir "%DEST%" >nul 2>nul"
(goto) 2>nul & del /q "%~f0" 2>nul & exit /b 0
:missing
echo [Ошибка] Не найдены файлы удаления. Удалите папку программы вручную.
echo.
pause
exit /b 1
