"""Помощник установки/удаления для install.bat и uninstall.bat.

Установка полностью portable: копирует программу (app, runtime и портативный Claude Code
в папке claude) в %LOCALAPPDATA%\\AIStudentWorkspace, создаёт ярлыки штатными средствами
Windows (WScript.Shell), не использует реестр, службы и exe-инсталлятор. Данные ученика
(data) сохраняются при обновлении.
"""

import argparse
import base64
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from instance_utils import stop_running  # noqa: E402

APP_NAME = "Рабочее место ученика"
COPY_DIRS = ["app", "runtime", "claude"]
ROOT_FILES = ["install.bat", "start.bat", "stop.bat", "uninstall.bat", "README.txt", "VERSION"]
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def get_install_dir():
    override = os.environ.get("AIWS_INSTALL_DIR")
    if override:
        return Path(override).resolve()
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return (Path(local) / "AIStudentWorkspace").resolve()
    return (Path.home() / "AIStudentWorkspace").resolve()


def _read_version(base):
    try:
        text = (Path(base) / "app" / "version.py").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("VERSION"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    try:
        return (Path(base) / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "?"


def _run_powershell(script, timeout=60):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        return False
    return proc.returncode == 0


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _shortcut_locations_ps():
    test_root = os.environ.get("AIWS_SHORTCUTS_DIR")
    if test_root:
        lines = [
            f"$desktop = Join-Path {_ps_quote(test_root)} 'Desktop'",
            f"$programs = Join-Path {_ps_quote(test_root)} 'StartMenu'",
        ]
    else:
        lines = [
            "$desktop = [Environment]::GetFolderPath('Desktop')",
            "$programs = [Environment]::GetFolderPath('Programs')",
        ]
    return lines, test_root


def create_shortcuts(dest):
    dest = Path(dest).resolve()
    loc_lines, _ = _shortcut_locations_ps()
    icon = dest / "app" / "icon.ico"
    start_bat = dest / "start.bat"
    uninstall_bat = dest / "uninstall.bat"
    script = "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "$ws = New-Object -ComObject WScript.Shell",
            f"$dest = {_ps_quote(dest)}",
            *_ps_lines_assign(loc_lines),
            "New-Item -ItemType Directory -Force -Path $desktop | Out-Null",
            f"$iconLoc = if (Test-Path -LiteralPath {_ps_quote(icon)}) {{ {_ps_quote(icon)} }} else {{ \"$env:SystemRoot\\System32\\shell32.dll,220\" }}",
            "function New-Link([string]$lnk, [string]$target, [string]$iconPath, [string]$desc) {",
            "  $sc = $ws.CreateShortcut($lnk)",
            "  $sc.TargetPath = $target",
            "  $sc.WorkingDirectory = $dest",
            "  $sc.IconLocation = $iconPath",
            "  $sc.Description = $desc",
            "  $sc.WindowStyle = 1",
            "  $sc.Save()",
            "}",
            f"New-Link (Join-Path $desktop ({_ps_quote(APP_NAME)} + '.lnk')) {_ps_quote(start_bat)} $iconLoc 'Запустить рабочее место ученика'",
            f"$smDir = Join-Path $programs {_ps_quote(APP_NAME)}",
            "New-Item -ItemType Directory -Force -Path $smDir | Out-Null",
            f"New-Link (Join-Path $smDir ({_ps_quote(APP_NAME)} + '.lnk')) {_ps_quote(start_bat)} $iconLoc 'Запустить рабочее место ученика'",
            f"New-Link (Join-Path $smDir 'Удалить рабочее место ученика.lnk') {_ps_quote(uninstall_bat)} \"$env:SystemRoot\\System32\\shell32.dll,131\" 'Удалить рабочее место ученика'",
        ]
    )
    return _run_powershell(script)


def _ps_lines_assign(lines):
    return lines


def remove_shortcuts():
    loc_lines, _ = _shortcut_locations_ps()
    script = "\n".join(
        [
            "$ErrorActionPreference = 'SilentlyContinue'",
            *loc_lines,
            f"Remove-Item -LiteralPath (Join-Path $desktop ({_ps_quote(APP_NAME)} + '.lnk')) -Force -ErrorAction SilentlyContinue",
            f"$smDir = Join-Path $programs {_ps_quote(APP_NAME)}",
            "if (Test-Path -LiteralPath $smDir) { Remove-Item -LiteralPath $smDir -Recurse -Force -ErrorAction SilentlyContinue }",
            "exit 0",
        ]
    )
    return _run_powershell(script)


def _copy_ignore(_directory, names):
    ignored = []
    for name in names:
        low = name.lower()
        if name == "__pycache__" or low.endswith(".pyc") or low.endswith(".pyo") or name == "data":
            ignored.append(name)
    return ignored


def cmd_install(args):
    src = BASE_DIR.resolve()
    dest = get_install_dir()
    version = _read_version(src)
    print("=" * 62)
    print(f"  Установка: {APP_NAME} (версия {version})")
    print("=" * 62)
    print(f"Источник:        {src}")
    print(f"Папка установки: {dest}")
    print()

    same = _norm(src) == _norm(dest)
    if not same:
        if not (src / "runtime" / "python.exe").is_file():
            print("[Ошибка] Не найден встроенный Python: runtime\\python.exe.")
            print("Распакуйте ZIP-архив полностью и запустите install.bat из корня папки.")
            return 1
        copy_dirs = [d for d in COPY_DIRS if (src / d).is_dir()]
        for d in ("app", "runtime"):
            if d not in copy_dirs:
                print(f"[Ошибка] В архиве отсутствует папка {d}\\.")
                return 1
        if "claude" not in copy_dirs:
            print("Предупреждение: в архиве нет папки claude\\ (портативный Claude Code).")
        data_dir = dest / "data"
        if data_dir.exists():
            res = stop_running(data_dir)
            if res == "stopped":
                print("Запущенный экземпляр остановлен для обновления.")
            elif res == "failed":
                print("[Ошибка] Не удалось остановить запущенное рабочее место. Закройте окно сервера и повторите установку.")
                return 1
        try:
            dest.mkdir(parents=True, exist_ok=True)
            for d in copy_dirs:
                target = dest / d
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(src / d, target, ignore=_copy_ignore)
            for name in ROOT_FILES:
                source_file = src / name
                if source_file.is_file():
                    shutil.copy2(source_file, dest / name)
        except OSError as exc:
            print(f"[Ошибка] Не удалось скопировать файлы: {exc}")
            print("Закройте программы, использующие файлы рабочего места, и повторите установку.")
            return 1
        print("Файлы программы скопированы. Папка data (данные ученика) не затронута.")
    else:
        print("Запуск из папки установки: копирование не требуется.")

    if not args.no_shortcuts and os.environ.get("AIWS_NO_SHORTCUTS") != "1":
        if create_shortcuts(dest):
            print("Ярлыки созданы: на рабочем столе и в меню «Пуск».")
        else:
            print("Предупреждение: не удалось создать ярлыки. Запускайте start.bat вручную.")
    else:
        print("Создание ярлыков пропущено.")

    fresh = not (dest / "data" / "config.json").exists()
    print()
    if fresh:
        print("Первый запуск: браузер откроет мастер настройки.")
        print("API-ключ Vopros API нужно один раз вставить в браузере — он сохранится на диске ученика.")
        print("Claude Code уже входит в комплект (папка claude) — устанавливать его не нужно.")
    else:
        print("Настройки и данные уже сохранены: API-ключ и чаты подхватятся автоматически.")
    print()

    if args.no_launch or os.environ.get("AIWS_NO_LAUNCH") == "1":
        print("Автозапуск пропущен (--no-launch).")
    else:
        start_bat = dest / "start.bat"
        if start_bat.is_file():
            print("Запускаю рабочее место в отдельном окне...")
            try:
                subprocess.Popen(["cmd.exe", "/c", "start", "", str(start_bat)], cwd=str(dest))
                time.sleep(0.6)
            except OSError as exc:
                print(f"Не удалось запустить автоматически: {exc}. Запустите start.bat вручную.")
        else:
            print("Файл start.bat не найден — запустите рабочее место вручную.")
    print()
    print("Готово! Установка завершена.")
    print(f"Запуск в дальнейшем: ярлык «{APP_NAME}» или {dest / 'start.bat'}")
    return 0


def cmd_uninstall(args):
    src = BASE_DIR.resolve()
    dest = get_install_dir()
    if _norm(src) != _norm(dest):
        print("Эта копия не устанавливалась через install.bat (portable-папка).")
        print("Чтобы удалить переносимую копию, просто удалите папку:")
        print(f"  {src}")
        return 1
    print("=" * 62)
    print(f"  Удаление: {APP_NAME}")
    print("=" * 62)
    print(f"Папка установки: {dest}")
    if not args.yes:
        try:
            answer = input("Удалить рабочее место ученика и ярлыки? [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes", "д", "да"):
            print("Удаление отменено.")
            return 1
    purge = False
    if args.purge:
        purge = True
    elif not args.keep_data:
        try:
            answer = input("Удалить также данные ученика (чаты, проекты, настройки, API-ключ)? [y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        purge = answer in ("y", "yes", "д", "да")

    data_dir = dest / "data"
    if data_dir.exists():
        res = stop_running(data_dir)
        if res == "stopped":
            print("Запущенный сервер остановлен.")
        elif res == "failed":
            print("[Ошибка] Не удалось остановить сервер. Закройте окно сервера и повторите удаление.")
            return 1

    if not args.no_shortcuts and os.environ.get("AIWS_NO_SHORTCUTS") != "1":
        if remove_shortcuts():
            print("Ярлыки удалены (рабочий стол и меню «Пуск»).")
        else:
            print("Предупреждение: не удалось удалить ярлыки. Удалите их вручную.")

    if purge:
        try:
            if data_dir.exists():
                shutil.rmtree(data_dir)
            print("Данные ученика удалены.")
        except OSError as exc:
            print(f"Не удалось полностью удалить папку data: {exc}")
    elif data_dir.exists():
        print("Данные ученика сохранены в папке data.")
    print("Удаляю файлы программы...")
    return 10 if purge else 0


def main(argv=None):
    _utf8_console()
    parser = argparse.ArgumentParser(description="Установка/удаление рабочего места ученика")
    sub = parser.add_subparsers(dest="command")
    p_install = sub.add_parser("install")
    p_install.add_argument("--no-launch", action="store_true")
    p_install.add_argument("--no-shortcuts", action="store_true")
    p_uninstall = sub.add_parser("uninstall")
    p_uninstall.add_argument("--yes", action="store_true")
    p_uninstall.add_argument("--purge", action="store_true")
    p_uninstall.add_argument("--keep-data", action="store_true")
    p_uninstall.add_argument("--no-shortcuts", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "install":
        return cmd_install(args)
    if args.command == "uninstall":
        return cmd_uninstall(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
