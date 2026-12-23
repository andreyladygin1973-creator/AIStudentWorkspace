"""Сборка портативного ZIP-архива «Рабочее место ученика».

Структура архива:
  AIStudentWorkspace-<версия>/
    install.bat start.bat stop.bat uninstall.bat README.txt VERSION
    app/...      (без __pycache__, *.pyc, data)
    runtime/...  (встроенный Python 3.12.10)
    claude/...   (портативный Claude Code CLI, полученный tools/fetch_claude.py)

Запуск: python tools/build_zip.py [--out путь-к-zip]
По умолчанию: ../dist/AIStudentWorkspace-<версия>.zip
"""

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
RUNTIME_DIR = ROOT / "build" / "runtime"
CLAUDE_DIR = ROOT / "claude"
SCRIPTS_DIR = ROOT / "scripts"
DEFAULT_DIST = ROOT.parent / "dist"

ROOT_FILES = ["README.txt", "VERSION"]
BAT_FILES = ["install.bat", "start.bat", "stop.bat", "uninstall.bat"]
EXCLUDE_DIRS = {"__pycache__", "data", ".git", ".idea", ".pytest_cache", "node_modules"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".pdb")
EXCLUDE_NAMES = {"Thumbs.db", ".DS_Store", "desktop.ini"}


def read_version():
    text = (APP_DIR / "version.py").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.startswith("VERSION"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("Не удалось определить VERSION из app/version.py")


def should_skip(path: Path, base: Path) -> bool:
    rel = path.relative_to(base)
    if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]):
        return True
    if path.is_dir():
        return path.name in EXCLUDE_DIRS
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    if path.name in EXCLUDE_NAMES:
        return True
    return False


def iter_files(src: Path):
    for path in sorted(src.rglob("*")):
        if should_skip(path, src):
            continue
        if path.is_file():
            yield path, path.relative_to(src).as_posix()


def bat_bytes(src: Path) -> bytes:
    text = src.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\n", "\r\n").encode("utf-8")


def build(out_path: Path):
    version = read_version()
    if not (RUNTIME_DIR / "python.exe").is_file():
        raise SystemExit(f"Не найден встроенный Python: {RUNTIME_DIR / 'python.exe'}")
    if not (APP_DIR / "server.py").is_file():
        raise SystemExit("Не найден app/server.py")
    if not (CLAUDE_DIR / "claude.exe").is_file():
        raise SystemExit("Не найден портативный Claude Code: claude/claude.exe (запустите python tools/fetch_claude.py)")
    for name in ROOT_FILES:
        if not (ROOT / name).is_file():
            raise SystemExit(f"Не найден обязательный файл: {name}")
    for name in BAT_FILES:
        if not (SCRIPTS_DIR / name).is_file():
            raise SystemExit(f"Не найден скрипт: scripts/{name}")

    prefix = f"AIStudentWorkspace-{version}"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    count = 0
    entries = []  # (arcname, source_path | bytes)
    for name in BAT_FILES:
        entries.append((f"{prefix}/{name}", bat_bytes(SCRIPTS_DIR / name)))
    for name in ROOT_FILES:
        data = (ROOT / name).read_bytes()
        entries.append((f"{prefix}/{name}", data))
    for base, folder in ((APP_DIR, "app"), (RUNTIME_DIR, "runtime"), (CLAUDE_DIR, "claude")):
        for path, rel in iter_files(base):
            entries.append((f"{prefix}/{folder}/{rel}", path))

    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for arcname, payload in entries:
            if isinstance(payload, (bytes, bytearray)):
                zf.writestr(arcname, payload)
            else:
                zf.write(payload, arcname)
            count += 1
    tmp_path.replace(out_path)
    return version, count, out_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Сборка ZIP-архива рабочего места ученика")
    parser.add_argument("--out", default="", help="Путь к итоговому ZIP (по умолчанию ../dist/AIStudentWorkspace-<версия>.zip)")
    args = parser.parse_args(argv)
    version = read_version()
    out_path = Path(args.out).resolve() if args.out else (DEFAULT_DIST / f"AIStudentWorkspace-{version}.zip").resolve()
    version, count, out_path = build(out_path)
    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"Версия: {version}")
    print(f"Файлов в архиве: {count}")
    print(f"Размер: {size_mb:.2f} МБ")
    print(f"Готово: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
