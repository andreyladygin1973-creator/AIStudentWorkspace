"""Работа с файлом запущенного экземпляра: поиск, ping, остановка."""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_ID = "ai-student-workspace"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def read_instance(data_dir):
    path = Path(data_dir) / "instance.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def ping_instance(url, timeout=1.0):
    try:
        with urllib.request.urlopen(str(url).rstrip("/") + "/api/ping", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and data.get("app") == APP_ID:
            return data
    except Exception:
        return None
    return None


def find_running(data_dir):
    info = read_instance(data_dir)
    if not info or not info.get("url"):
        return None
    if ping_instance(info["url"], timeout=1.2):
        return info
    return None


def _remove_stale_instance(data_dir):
    path = Path(data_dir) / "instance.json"
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def stop_running(data_dir, timeout=8.0, allow_taskkill=True):
    """Останавливает запущенный экземпляр в data_dir. Возвращает not_running/stopped/failed."""
    info = find_running(data_dir)
    if not info:
        _remove_stale_instance(data_dir)
        return "not_running"
    url = str(info["url"]).rstrip("/")
    token = str(info.get("token") or "")
    data = json.dumps({"confirm": True}).encode("utf-8")
    req = urllib.request.Request(
        url + "/api/shutdown",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-AIWS-Token": token,
            "Origin": url,
            "User-Agent": "AIStudentWorkspace-stopper",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            resp.read()
    except Exception:
        pass  # сервер мог закрыть соединение, не успев ответить — проверим ping

    deadline = time.time() + timeout
    while time.time() < deadline:
        if not ping_instance(url, timeout=0.6):
            _remove_stale_instance(data_dir)
            return "stopped"
        time.sleep(0.2)

    pid = info.get("pid")
    if allow_taskkill and pid and os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                capture_output=True,
                timeout=10,
                creationflags=_CREATE_NO_WINDOW,
            )
            time.sleep(0.8)
        except Exception:
            pass
        if not ping_instance(url, timeout=0.6):
            _remove_stale_instance(data_dir)
            return "stopped"
    return "failed"
