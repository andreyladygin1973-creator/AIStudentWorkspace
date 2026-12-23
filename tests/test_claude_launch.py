"""Проверка обнаружения и запуска Claude Code с фиктивным claude.cmd (AIWS_CLAUDE_PATH).

Проверяются: обнаружение CLI и версии, команда запуска для .cmd, рабочий каталог проекта,
переменные окружения процесса (адрес локального моста, токен моста, модель, отсутствие ключа
Vopros API), реальный запуск фиктивного CLI без окна и ответы API /api/claude/*.
Запуск: python tests/test_claude_launch.py
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
sys.path.insert(0, str(APP))
sys.path.insert(0, str(ROOT / "tests"))

from mock_upstream import MockUpstream  # noqa: E402

KEY = "sk-test-0123456789abcdef"
PASS = 0
FAIL = []

DUMMY_CMD = r"""@echo off
setlocal EnableExtensions
if /i "%~1"=="--version" (
  echo 2.5.0 ^(dummy-claude^)
  exit /b 0
)
if "%~1"=="" (
  if defined AIWS_DUMP_FILE (
    > "%AIWS_DUMP_FILE%" echo CWD=%CD%
    >> "%AIWS_DUMP_FILE%" echo ANTHROPIC_BASE_URL=%ANTHROPIC_BASE_URL%
    >> "%AIWS_DUMP_FILE%" echo ANTHROPIC_MODEL=%ANTHROPIC_MODEL%
    >> "%AIWS_DUMP_FILE%" echo ANTHROPIC_AUTH_TOKEN=%ANTHROPIC_AUTH_TOKEN%
    >> "%AIWS_DUMP_FILE%" echo ANTHROPIC_API_KEY=%ANTHROPIC_API_KEY%
    >> "%AIWS_DUMP_FILE%" echo CLAUDECODE=%CLAUDECODE%
    >> "%AIWS_DUMP_FILE%" echo DISABLE_NONESSENTIAL=%CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC%
    >> "%AIWS_DUMP_FILE%" echo ARGS=%*
  )
)
exit /b 0
"""


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print("  OK:", msg)
    else:
        FAIL.append(msg)
        print("  FAIL:", msg)


def section(t):
    print("\n=== " + t + " ===")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(base, method, path, body=None, headers=None, timeout=20):
    h = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw.strip().startswith(("{", "[")) else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


def wait_ping(base, seconds=25):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/ping", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def read_dump(path):
    result = {}
    if not path.is_file():
        return result
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def kill_tree(pid):
    try:
        subprocess.run(["taskkill.exe", "/PID", str(int(pid)), "/T", "/F"], capture_output=True, timeout=20)
    except Exception:
        pass


def main():
    upstream = MockUpstream().start()
    tmp = Path(tempfile.mkdtemp(prefix="aiws_claude_test_")).resolve()
    data_dir = tmp / "data"
    cli_dir = tmp / "Claude Code CLI (dummy)"
    cli_dir.mkdir(parents=True)
    dummy = cli_dir / "claude.cmd"
    dummy.write_text(DUMMY_CMD.replace("\n", "\r\n"), encoding="utf-8")
    dump_file = tmp / "dump.txt"
    # Для проверок launch_claude в этом же процессе (фиктивный spawn и реальный запуск без окна).
    os.environ["AIWS_CLAUDE_PATH"] = str(dummy)
    os.environ["AIWS_DUMP_FILE"] = str(dump_file)
    for _k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDECODE", "AIWS_CLAUDE_HIDDEN"):
        os.environ.pop(_k, None)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = tmp / "srv_out.txt"
    err_path = tmp / "srv_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    env["AIWS_CLAUDE_PATH"] = str(dummy)
    env["AIWS_DUMP_FILE"] = str(dump_file)
    env["AIWS_CLAUDE_HIDDEN"] = "1"  # автотест не должен открывать видимые окна консоли
    env.pop("VOPROS_API_KEY", None)
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    env.pop("ANTHROPIC_BASE_URL", None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
    )
    spawned = []
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился")
        st, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)

        def api(method, path, body=None):
            return http(base, method, path, body=body, headers={"X-AIWS-Token": token})

        st, payload = api("PUT", "/api/settings", {"api_key": KEY, "provider": "vopros", "base_url": upstream.url})
        check(st == 200 and payload["status"]["configured"] is True, "рабочее место настроено")
        cfg = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        bridge_token = cfg.get("bridge_token") or ""
        check(bool(bridge_token) and bridge_token != KEY, "токен моста сгенерирован и отличается от ключа")

        section("1. Обнаружение CLI и версия")
        st, status = api("GET", "/api/claude/status?refresh=1")
        check(st == 200 and status.get("installed") is True, "AIWS_CLAUDE_PATH найден: installed=true")
        check(Path(status.get("path", "")).resolve() == dummy.resolve(), f"путь к CLI определён: {status.get('path')}")
        check(status.get("bundled") is False and status.get("source") == "env", "переопределение AIWS_CLAUDE_PATH имеет приоритет (source=env)")
        check(status.get("version") == "2.5.0 (dummy-claude)", f"версия прочитана: {status.get('version')!r}")
        gw = status.get("gateway") or {}
        check(gw.get("ready") is True and gw.get("transport") == "bridge", "шлюз Claude Code готов: локальный мост")
        check(gw.get("base_url") == f"http://127.0.0.1:{port}", f"ANTHROPIC_BASE_URL = {gw.get('base_url')}")
        check(gw.get("model") == "deepseek-flash" and gw.get("auth_env") == "ANTHROPIC_AUTH_TOKEN", "модель deepseek-flash, авторизация через ANTHROPIC_AUTH_TOKEN")
        prev = gw.get("preview") or {}
        check(prev.get("ANTHROPIC_AUTH_TOKEN", "").startswith("••••••") and bridge_token not in json.dumps(status, ensure_ascii=False), "токен моста в статусе замаскирован")
        check(KEY not in json.dumps(status, ensure_ascii=False), "ключ Vopros API в статусе отсутствует")

        section("2. Запуск Claude Code в проекте (POST /api/claude/launch)")
        st, projects = api("GET", "/api/projects")
        prj = projects["projects"][0]
        project_dir = (data_dir / "projects" / prj["dir"]).resolve()
        check(project_dir.is_dir(), f"проект для запуска: {prj['name']}")
        st, resp = api("POST", "/api/claude/launch", {"project_id": prj["id"]})
        check(st == 200 and resp.get("ok") is True, f"POST /api/claude/launch → 200 ok (pid={resp.get('pid')})")
        check(resp.get("transport") == "bridge" and resp.get("version") == "2.5.0 (dummy-claude)", "ответ содержит транспорт и версию CLI")
        check(resp.get("project_name") == prj["name"], "ответ содержит имя проекта")
        check(resp.get("path") == str(dummy), "ответ содержит путь к CLI")
        if resp.get("pid"):
            spawned.append(resp["pid"])
        deadline = time.time() + 20
        while time.time() < deadline and not dump_file.is_file():
            time.sleep(0.15)
        check(dump_file.is_file(), "скрытый запуск через API (AIWS_CLAUDE_HIDDEN=1) выполнил фиктивный CLI без окна")
        api_dump = read_dump(dump_file)
        check(api_dump.get("ANTHROPIC_AUTH_TOKEN") == bridge_token and api_dump.get("ANTHROPIC_MODEL") == "deepseek-flash", "скрытый запуск через API передал окружение моста")
        if resp.get("pid"):
            kill_tree(resp["pid"])
        try:
            dump_file.unlink()
        except OSError:
            pass
        check(bridge_token not in json.dumps(resp, ensure_ascii=False) and KEY not in json.dumps(resp, ensure_ascii=False), "ответ запуска не содержит ключей")

        section("3. Портативный Claude Code из комплекта и приоритеты поиска")
        import claude_code  # noqa: E402

        check((ROOT / "claude" / "claude.exe").is_file(), "в комплекте есть claude/claude.exe")
        saved_override = os.environ.pop("AIWS_CLAUDE_PATH", None)
        try:
            bundled_path = claude_code.bundled_claude_path()
            found_path, found_source = claude_code.find_claude_path_info({})
            bundled_status = claude_code.get_claude_status({}, refresh=True)
        finally:
            if saved_override:
                os.environ["AIWS_CLAUDE_PATH"] = saved_override
        expected_bundled = str((ROOT / "claude" / "claude.exe").resolve())
        check(bundled_path == expected_bundled, "bundled_claude_path() указывает на claude/claude.exe")
        check(found_path == expected_bundled and found_source == "bundled", "без переопределений выбирается CLI из комплекта (source=bundled)")
        check(bundled_status.get("installed") is True and bundled_status.get("bundled") is True and bundled_status.get("source") == "bundled", "статус портативного CLI: installed=true, bundled=true")
        check("2.1." in (bundled_status.get("version") or "") and "Claude Code" in (bundled_status.get("version") or ""), f"версия портативного CLI: {bundled_status.get('version')!r}")
        check("комплекта" in (bundled_status.get("message") or ""), "сообщение статуса говорит, что CLI из комплекта")
        check(claude_code.find_claude_path({"claude_path": str(dummy)}) == str(dummy.resolve()), "путь из настроек (claude_path) тоже учитывается")
        # API-запуск создаёт папку настроек Claude Code в data/claude
        check((data_dir / "claude").is_dir(), "при запуске через API создана папка data/claude (CLAUDE_CONFIG_DIR)")

        section("4. Команда запуска и окружение процесса (launch_claude с фиктивным spawn)")
        captured = {}

        class FakeProc:
            pid = 4242

        def fake_spawn(command, **kwargs):
            captured["command"] = command
            captured.update(kwargs)
            return FakeProc()

        claude_config_dir = tmp / "claude config"
        res = claude_code.launch_claude(cfg, project_dir, prj["name"], bridge_port=port, spawn=fake_spawn, config_dir=claude_config_dir)
        check(res["ok"] is True and res["pid"] == 4242 and res["transport"] == "bridge", "launch_claude вернул ok, pid и транспорт")
        check(claude_config_dir.is_dir(), "папка настроек Claude Code создана при запуске")
        expected_cmd = f'cmd.exe /d /c ""{dummy}""'
        check(captured.get("command") == expected_cmd, f"команда запуска .cmd: {captured.get('command')}")
        check(captured.get("cwd") == str(project_dir), "рабочий каталог процесса — папка проекта")
        check(captured.get("creationflags") == getattr(subprocess, "CREATE_NEW_CONSOLE", 0), "обычный запуск открывает одно отдельное окно консоли (CREATE_NEW_CONSOLE)")
        # В headless-режиме (AIWS_CLAUDE_HIDDEN=1) окно не создаётся — это используют автотесты.
        captured_hidden = {}

        def fake_spawn_hidden(command, **kwargs):
            captured_hidden["command"] = command
            captured_hidden.update(kwargs)
            return FakeProc()

        os.environ["AIWS_CLAUDE_HIDDEN"] = "1"
        try:
            claude_code.launch_claude(cfg, project_dir, prj["name"], bridge_port=port, spawn=fake_spawn_hidden, config_dir=claude_config_dir)
        finally:
            os.environ.pop("AIWS_CLAUDE_HIDDEN", None)
        check(captured_hidden.get("creationflags") == getattr(subprocess, "CREATE_NO_WINDOW", 0), "при AIWS_CLAUDE_HIDDEN=1 запуск без видимого окна (CREATE_NO_WINDOW)")
        check(captured_hidden.get("command") == expected_cmd, "команда запуска в скрытом режиме та же")
        lenv = captured.get("env") or {}
        check(lenv.get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{port}", "окружение: ANTHROPIC_BASE_URL на локальный мост")
        check(lenv.get("ANTHROPIC_MODEL") == "deepseek-flash", "окружение: ANTHROPIC_MODEL=deepseek-flash")
        check(lenv.get("ANTHROPIC_AUTH_TOKEN") == bridge_token, "окружение: ANTHROPIC_AUTH_TOKEN = токен моста")
        check("ANTHROPIC_API_KEY" not in lenv, "окружение: ANTHROPIC_API_KEY отсутствует")
        check("CLAUDECODE" not in lenv, "окружение: CLAUDECODE удалён")
        check(lenv.get("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC") == "1", "окружение: CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")
        check(lenv.get("CLAUDE_CONFIG_DIR") == str(claude_config_dir.resolve()), "окружение: CLAUDE_CONFIG_DIR указывает на папку настроек рабочего места")
        check(KEY not in [v for v in lenv.values() if isinstance(v, str)], "окружение: ключ Vopros API не передаётся процессу Claude Code")

        section("5. Реальное исполнение команды запуска (без окна, фиктивный claude.cmd)")
        # Запускаем ту же командную строку, что и приложение, но без создания видимого окна
        # (в тестовой среде создание нового окна консоли может занимать десятки секунд).
        run_env = dict(lenv)
        run_env["AIWS_DUMP_FILE"] = str(dump_file)
        p = subprocess.Popen(
            expected_cmd, cwd=str(project_dir), env=run_env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        spawned.append(p.pid)
        deadline = time.time() + 15
        while time.time() < deadline and not dump_file.is_file():
            time.sleep(0.15)
        check(dump_file.is_file(), "фиктивный claude.cmd выполнен по команде запуска")
        kill_tree(p.pid)
        dump = read_dump(dump_file)
        print("  dump keys:", sorted(dump.keys()))
        check(os.path.normcase(dump.get("CWD", "")) == os.path.normcase(str(project_dir)), f"рабочий каталог процесса — папка проекта: {dump.get('CWD')}")
        check(dump.get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{port}", "процесс получил ANTHROPIC_BASE_URL на локальный мост")
        check(dump.get("ANTHROPIC_MODEL") == "deepseek-flash", "процесс получил ANTHROPIC_MODEL=deepseek-flash")
        check(dump.get("ANTHROPIC_AUTH_TOKEN") == bridge_token, "процесс получил ANTHROPIC_AUTH_TOKEN = токен моста")
        check(dump.get("ANTHROPIC_API_KEY") == "", "ANTHROPIC_API_KEY отсутствует в окружении Claude Code")
        check(dump.get("CLAUDECODE") == "", "CLAUDECODE удалён из окружения Claude Code")
        check(dump.get("DISABLE_NONESSENTIAL") == "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1")
        check(dump.get("ARGS") == "", "CLI запущен без лишних аргументов")
        check(KEY not in dump_file.read_text(encoding="utf-8", errors="replace"), "ключ Vopros API не попал в окружение процесса Claude Code")

        section("6. Ошибки запуска и типы файлов CLI")
        st, err = api("POST", "/api/claude/launch", {})
        check(st == 404 and "проект" in json.dumps(err, ensure_ascii=False).lower(), "запуск без проекта → 404 с подсказкой выбрать проект")
        st, err = api("POST", "/api/claude/launch", {"project_id": "nonexistent"})
        check(st == 404, "запуск в несуществующем проекте → 404")
        st, payload = api("PUT", "/api/settings", {"provider": "demo"})
        check(st == 200 and payload["status"]["demo"] is True, "включён демо-режим")
        st, err = api("POST", "/api/claude/launch", {"project_id": prj["id"]})
        check(st == 400 and "Vopros API" in json.dumps(err, ensure_ascii=False), "в демо-режиме запуск Claude Code недоступен (400)")
        st, payload = api("PUT", "/api/settings", {"provider": "vopros"})
        check(st == 200 and payload["status"]["configured"] is True, "режим Vopros API возвращён")
        cmd_line = claude_code._launch_command(r"C:\Users\Student\AppData\Roaming\npm\claude.cmd")
        check(cmd_line == r'cmd.exe /d /c ""C:\Users\Student\AppData\Roaming\npm\claude.cmd""', f"команда для .cmd: cmd /c (окно закроется после выхода CLI): {cmd_line}")
        ps_line = claude_code._launch_command(r"C:\Users\Student\.local\bin\claude.ps1")
        check(isinstance(ps_line, list) and ps_line[0] == "powershell.exe" and "-NoExit" not in ps_line and "-File" in ps_line, "команда для .ps1: powershell без -NoExit (окно закроется после выхода)")
        exe_line = claude_code._launch_command(r"C:\Users\Student\.local\bin\claude.exe")
        check(exe_line == [r"C:\Users\Student\.local\bin\claude.exe"], "команда для .exe: прямой запуск")

        section("7. Логи и утечки")
        out_f.flush()
        err_f.flush()
        logs = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(KEY not in logs and bridge_token not in logs, "ключ и токен моста не попали в логи сервера")
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера пуст (нет трейсбеков)")
        check(KEY not in json.dumps(status, ensure_ascii=False) + json.dumps(resp, ensure_ascii=False), "ответы API не содержат ключ Vopros")
    finally:
        for pid in spawned:
            kill_tree(pid)
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except Exception:
                    proc.kill()
        except Exception:
            pass
        try:
            out_f.close()
            err_f.close()
        except Exception:
            pass
        upstream.stop()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
