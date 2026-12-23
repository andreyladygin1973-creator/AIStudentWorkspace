"""Обнаружение, настройка и запуск Claude Code CLI."""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from config import claude_gateway
from errors import AppError

_VERSION_CACHE = {}
_CACHE_LOCK = threading.Lock()
_CACHE_TTL = 20.0
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
# Корень рабочего места: рядом с папкой app лежат runtime и claude (портативный Claude Code CLI).
BASE_DIR = Path(__file__).resolve().parent.parent


def _env_dir(var):
    value = os.environ.get(var)
    return value or ""


def augmented_path():
    """PATH с типичными местами установки Claude Code и Node.js."""
    current = os.environ.get("PATH") or ""
    parts = [p for p in current.split(os.pathsep) if p]
    extra = []
    appdata = _env_dir("APPDATA")
    localappdata = _env_dir("LOCALAPPDATA")
    userprofile = _env_dir("USERPROFILE")
    if appdata:
        extra += [os.path.join(appdata, "npm"), os.path.join(appdata, "npm", "node_modules", ".bin")]
    if userprofile:
        extra += [
            os.path.join(userprofile, ".local", "bin"),
            os.path.join(userprofile, ".claude", "local"),
            os.path.join(userprofile, ".bun", "bin"),
            os.path.join(userprofile, "scoop", "shims"),
        ]
    if localappdata:
        extra += [
            os.path.join(localappdata, "Programs", "claude"),
            os.path.join(localappdata, "Programs", "claude-code"),
            os.path.join(localappdata, "pnpm"),
            os.path.join(localappdata, "AnthropicClaude"),
        ]
    seen = set()
    result = []
    for part in parts + extra:
        key = part.casefold()
        if part and key not in seen:
            seen.add(key)
            result.append(part)
    return os.pathsep.join(result)


def bundled_claude_path():
    """Путь к портативному Claude Code CLI из комплекта рабочего места (папка claude/)."""
    for name in ("claude.exe", "claude.cmd", "claude"):
        candidate = BASE_DIR / "claude" / name
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def find_claude_path_info(config=None):
    """Ищет исполняемый файл claude. Возвращает (путь или None, источник)."""
    config = config or {}
    for source, override in (("env", os.environ.get("AIWS_CLAUDE_PATH")), ("config", config.get("claude_path"))):
        if override and str(override).strip():
            p = Path(str(override).strip().strip('"'))
            if p.is_file():
                return str(p.resolve()), source
    bundled = bundled_claude_path()
    if bundled:
        return bundled, "bundled"
    which = shutil.which("claude", path=augmented_path())
    if which and Path(which).is_file():
        return str(Path(which).resolve()), "path"

    candidates = []
    appdata = _env_dir("APPDATA")
    localappdata = _env_dir("LOCALAPPDATA")
    userprofile = _env_dir("USERPROFILE")
    if appdata:
        candidates += [
            os.path.join(appdata, "npm", "claude.cmd"),
            os.path.join(appdata, "npm", "claude.ps1"),
            os.path.join(appdata, "npm", "claude"),
        ]
    if userprofile:
        candidates += [
            os.path.join(userprofile, ".local", "bin", "claude.exe"),
            os.path.join(userprofile, ".local", "bin", "claude.cmd"),
            os.path.join(userprofile, ".claude", "local", "claude.exe"),
            os.path.join(userprofile, ".claude", "local", "claude.cmd"),
        ]
    if localappdata:
        candidates += [
            os.path.join(localappdata, "Programs", "claude", "claude.exe"),
            os.path.join(localappdata, "Programs", "claude-code", "claude.exe"),
            os.path.join(localappdata, "AnthropicClaude", "claude.exe"),
        ]
        programs = Path(localappdata) / "Programs"
        if programs.is_dir():
            try:
                for child in programs.iterdir():
                    if child.is_dir() and child.name.casefold().startswith("claude"):
                        for exe_name in ("claude.exe", "claude.cmd"):
                            cand = child / exe_name
                            if cand.is_file():
                                candidates.append(str(cand))
            except OSError:
                pass
    for candidate in candidates:
        if Path(candidate).is_file():
            return str(Path(candidate).resolve()), "path"
    return None, ""


def find_claude_path(config=None):
    """Ищет исполняемый файл claude. Возвращает путь или None."""
    return find_claude_path_info(config)[0]


def _version_command(path):
    suffix = Path(path).suffix.lower()
    if suffix in (".cmd", ".bat"):
        return ["cmd.exe", "/d", "/c", path, "--version"]
    if suffix == ".ps1":
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path, "--version"]
    return [path, "--version"]


def _run_version(path, timeout=10):
    env = os.environ.copy()
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env.pop("CLAUDECODE", None)
    try:
        proc = subprocess.run(
            _version_command(path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return "", "Claude Code не ответил на запрос версии за 10 секунд."
    except OSError as exc:
        return "", f"Не удалось запустить Claude Code: {exc}"
    output = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    first = ""
    for line in output.splitlines():
        if line.strip():
            first = line.strip()
            break
    if not first:
        return "", "Версия не определена."
    return first[:160], ""


def get_claude_status(config=None, refresh=False):
    config = config or {}
    path, source = find_claude_path_info(config)
    bundled = source == "bundled"
    if not path:
        return {
            "installed": False,
            "bundled": False,
            "source": "",
            "path": "",
            "version": "",
            "version_error": "",
            "checked_at": time.time(),
            "message": "Claude Code не найден. Восстановите папку claude из архива рабочего места.",
        }
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        mtime = 0
    now = time.time()
    with _CACHE_LOCK:
        cached = _VERSION_CACHE.get(path)
        if cached and not refresh and cached["mtime"] == mtime and now - cached["ts"] < _CACHE_TTL:
            version, version_error = cached["version"], cached["version_error"]
        else:
            version, version_error = None, None
    if version is None:
        version, version_error = _run_version(path)
        with _CACHE_LOCK:
            _VERSION_CACHE[path] = {"version": version, "version_error": version_error, "ts": now, "mtime": mtime}
    if version:
        message = "Claude Code из комплекта рабочего места готов к работе." if bundled else "Claude Code обнаружен."
    else:
        message = "Claude Code найден, но версию определить не удалось."
    return {
        "installed": True,
        "bundled": bundled,
        "source": source,
        "path": path,
        "version": version,
        "version_error": version_error,
        "checked_at": now,
        "message": message,
    }


def build_launch_env(config, bridge_port=None):
    """Возвращает (gateway_info, env для процесса Claude Code)."""
    info = claude_gateway(config, bridge_port=bridge_port)
    if not info.get("supported"):
        raise AppError(400, info.get("reason") or "Claude Code недоступен в текущем режиме подключения.")
    if not info.get("ready"):
        raise AppError(400, info.get("reason") or "Подключение Claude Code не настроено.")
    env = os.environ.copy()
    for key, value in info["env"].items():
        env[key] = value
    if info["auth_env"] == "ANTHROPIC_AUTH_TOKEN":
        env.pop("ANTHROPIC_API_KEY", None)
    else:
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
    env.pop("CLAUDECODE", None)
    env["PATH"] = augmented_path()
    return info, env


def _launch_command(path):
    suffix = Path(path).suffix.lower()
    if suffix in (".cmd", ".bat"):
        # /c: после выхода CLI окно консоли закрывается (никаких «зависших» окон).
        return f'cmd.exe /d /c ""{path}""'
    if suffix == ".ps1":
        return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path]
    return [path]


def launch_claude(config, project_dir, project_name="", bridge_port=None, spawn=None, config_dir=None):
    status = get_claude_status(config)
    if not status.get("installed"):
        raise AppError(400, "Claude Code не найден. Восстановите папку claude из архива рабочего места и нажмите «Проверить снова».")
    info, env = build_launch_env(config, bridge_port=bridge_port)
    if config_dir:
        # Настройки и история сессий самого Claude Code хранятся в data\claude рабочего места.
        cd = Path(config_dir)
        try:
            cd.mkdir(parents=True, exist_ok=True)
            env["CLAUDE_CONFIG_DIR"] = str(cd.resolve())
        except OSError:
            pass
    path = status["path"]
    command = _launch_command(path)
    spawn_fn = spawn or subprocess.Popen
    # Окно консоли создаётся только при явном запуске из интерфейса. В автотестах и
    # headless-средах AIWS_CLAUDE_HIDDEN=1 запускает CLI без видимого окна.
    hidden = os.environ.get("AIWS_CLAUDE_HIDDEN") == "1"
    flags = _CREATE_NO_WINDOW if hidden else _CREATE_NEW_CONSOLE
    try:
        proc = spawn_fn(
            command,
            cwd=str(project_dir),
            env=env,
            creationflags=flags,
        )
    except OSError as exc:
        raise AppError(500, f"Не удалось запустить Claude Code: {exc}")
    except Exception as exc:  # неожиданная ошибка запуска не должна ронять сервер
        raise AppError(500, f"Не удалось запустить Claude Code: {exc}")
    return {
        "ok": True,
        "pid": getattr(proc, "pid", None),
        "path": path,
        "version": status.get("version") or "",
        "project_name": project_name,
        "transport": info.get("transport") or "",
    }


def write_project_settings(config, project_dir, bridge_port=None):
    """Записывает env Claude Code в <проект>/.claude/settings.local.json (сливая с существующим)."""
    info, env = build_launch_env(config, bridge_port=bridge_port)
    claude_env = dict(info["env"])
    target_dir = Path(project_dir) / ".claude"
    target = target_dir / "settings.local.json"
    existing = {}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AppError(400, f"Не удалось прочитать существующий .claude/settings.local.json: {exc}")
        if not isinstance(loaded, dict):
            raise AppError(400, "Существующий .claude/settings.local.json должен содержать JSON-объект.")
        existing = loaded
    existing_env = existing.get("env")
    if not isinstance(existing_env, dict):
        existing_env = {}
    existing_env.update(claude_env)
    existing["env"] = existing_env
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        raise AppError(400, f"Не удалось записать настройки проекта: {exc}")
    return {
        "ok": True,
        "path": ".claude/settings.local.json",
        "transport": info.get("transport") or "",
        "env_keys": sorted(claude_env.keys()),
    }
