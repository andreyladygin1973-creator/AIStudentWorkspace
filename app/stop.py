"""Останавливает локальный сервер «Рабочего места ученика» (вызывается из stop.bat)."""

import argparse
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
BASE_DIR = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from instance_utils import find_running, read_instance, stop_running  # noqa: E402


def _utf8_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None):
    _utf8_console()
    parser = argparse.ArgumentParser(description="Остановить рабочее место ученика")
    parser.add_argument("--data-dir", default=os.environ.get("AIWS_DATA_DIR") or None)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).resolve() if args.data_dir else (BASE_DIR / "data").resolve()

    if not read_instance(data_dir):
        if not args.quiet:
            print("Рабочее место не запущено (файл instance.json не найден).")
        return 0
    if not find_running(data_dir):
        # Устаревший instance.json
        try:
            (data_dir / "instance.json").unlink(missing_ok=True)
        except OSError:
            pass
        if not args.quiet:
            print("Рабочее место уже не запущено (удалён устаревший instance.json).")
        return 0
    result = stop_running(data_dir)
    if result == "stopped":
        if not args.quiet:
            print("Рабочее место остановлено.")
        return 0
    if not args.quiet:
        print("Не удалось остановить сервер автоматически. Закройте окно сервера вручную или завершите процесс python.exe.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
