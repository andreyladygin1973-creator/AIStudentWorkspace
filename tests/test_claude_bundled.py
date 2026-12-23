"""Сквозной автотест: настоящий портативный claude.exe из комплекта → локальный мост → мок-шлюз.

Node.js, npm и интернет не нужны. Проверяется, что Claude Code CLI 2.1.x из папки claude/
запускается в неинтерактивном режиме (-p), получает ответ через локальный мост, а рабочее
место учитывает токены и стоимость запроса. Запуск: python tests/test_claude_bundled.py
"""

import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
CLAUDE = ROOT / "claude" / "claude.exe"
DATA_DIR = ROOT / "build" / "testdata_claude_bundled"
KEY = "sk-test-0123456789abcdef"
PASS = 0
FAIL = []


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


def http(base, method, path, body=None, headers=None, timeout=30):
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


def main():
    if not CLAUDE.is_file():
        raise SystemExit(f"Не найден портативный Claude Code: {CLAUDE}")
    sys.path.insert(0, str(APP))
    sys.path.insert(0, str(ROOT / "tests"))
    from mock_upstream import MockUpstream  # noqa: E402

    upstream = MockUpstream().start()
    shutil.rmtree(DATA_DIR, ignore_errors=True)
    DATA_DIR.mkdir(parents=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = DATA_DIR / "srv_out.txt"
    err_path = DATA_DIR / "srv_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    env.pop("VOPROS_API_KEY", None)
    env.pop("AIWS_CLAUDE_PATH", None)
    for k in list(env):
        if k.startswith("ANTHROPIC_") or k == "CLAUDECODE":
            env.pop(k, None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(DATA_DIR / "data")],
        cwd=str(ROOT), env=env, stdout=out_f, stderr=err_f,
    )
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился")
        st, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)

        def api(method, path, body=None, timeout=30):
            return http(base, method, path, body=body, headers={"X-AIWS-Token": token}, timeout=timeout)

        section("1. Настройка и статус портативного Claude Code")
        st, payload = api("PUT", "/api/settings", {"api_key": KEY, "provider": "vopros", "base_url": upstream.url})
        check(st == 200 and payload["status"]["configured"] is True, "рабочее место настроено на мок-шлюз")
        cfg = json.loads((DATA_DIR / "data" / "config.json").read_text(encoding="utf-8"))
        bridge_token = cfg.get("bridge_token") or ""
        check(bool(bridge_token) and bridge_token != KEY, "токен локального моста сгенерирован")
        st, status = api("GET", "/api/claude/status?refresh=1")
        check(st == 200 and status.get("installed") is True and status.get("bundled") is True and status.get("source") == "bundled", "статус: installed=true, bundled=true, source=bundled")
        check(Path(status.get("path", "")).resolve() == CLAUDE.resolve(), "путь к CLI — claude/claude.exe из комплекта")
        version = status.get("version") or ""
        check(version.startswith("2.1.") and "Claude Code" in version, f"версия портативного Claude Code: {version!r}")
        gw = status.get("gateway") or {}
        check(gw.get("ready") is True and gw.get("transport") == "bridge" and gw.get("model") == "deepseek-flash", "шлюз: локальный мост, модель deepseek-flash")
        check(KEY not in json.dumps(status, ensure_ascii=False) and bridge_token not in json.dumps(status, ensure_ascii=False), "статус не содержит ключей")

        section("2. Запуск claude.exe -p через локальный мост (без Node.js и интернета)")
        import claude_code  # noqa: E402

        info, cenv = claude_code.build_launch_env(cfg, bridge_port=port)
        config_dir = DATA_DIR / "claude_config"
        config_dir.mkdir(parents=True, exist_ok=True)
        cenv["CLAUDE_CONFIG_DIR"] = str(config_dir)
        cenv["ANTHROPIC_BASE_URL"] = info["base_url"]
        cenv["ANTHROPIC_AUTH_TOKEN"] = cfg["bridge_token"]
        cenv["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        cenv.pop("ANTHROPIC_API_KEY", None)
        cenv.pop("CLAUDECODE", None)
        project_dir = DATA_DIR / "data" / "projects" / "default"
        project_dir.mkdir(parents=True, exist_ok=True)
        prompt = "Ответь приветствием"
        t0 = time.time()
        cp = subprocess.run(
            [str(CLAUDE), "-p", prompt, "--output-format", "json"],
            cwd=str(project_dir), env=cenv, capture_output=True, timeout=150, stdin=subprocess.DEVNULL,
        )
        elapsed = time.time() - t0
        stdout = cp.stdout.decode("utf-8", "replace").strip()
        stderr = cp.stderr.decode("utf-8", "replace")
        check(cp.returncode == 0, f"claude.exe завершился с кодом 0 за {elapsed:.1f} с")
        res = {}
        try:
            res = json.loads(stdout.splitlines()[-1]) if stdout else {}
        except Exception:
            res = {}
        check(isinstance(res, dict) and res.get("type") == "result" and res.get("subtype") == "success", "получен результат -p в JSON (subtype=success)")
        check(res.get("is_error") is False, "is_error=false")
        check("Привет, мир!" in str(res.get("result") or ""), f"ответ модели через мост: {str(res.get('result'))[:80]!r}")
        usage = res.get("usage") or {}
        check(usage.get("input_tokens") == 50 and usage.get("output_tokens") == 20, f"usage из моста: {usage.get('input_tokens')} → {usage.get('output_tokens')}")
        check(KEY not in stdout and bridge_token not in stdout and KEY not in stderr and bridge_token not in stderr, "вывод claude.exe не содержит ключей")
        if stderr.strip():
            print("  claude stderr:", " | ".join(stderr.strip().splitlines()[:2])[:220])

        section("3. Запросы к шлюзу и учёт в рабочем месте")
        chats = [r for r in upstream.state.requests if r["path"] == "/v1/chat/completions"]
        check(len(chats) == 1, f"к шлюзу ушёл один запрос /v1/chat/completions (получено {len(chats)})")
        req = chats[-1]
        body = req["body"]
        check(body.get("model") == "deepseek-flash" and body.get("stream") is True, "запрос: model=deepseek-flash, stream=true")
        check(len(body.get("tools") or []) >= 10, f"Claude Code передал инструменты: {len(body.get('tools') or [])}")
        msgs = body.get("messages") or []
        roles = [m.get("role") for m in msgs]
        check(len(msgs) >= 2 and roles[0] == "system" and "user" in roles and set(roles) <= {"system", "user", "assistant", "tool"}, f"сообщения преобразованы: {roles[:6]}…")
        check(any("Ответь приветствием" in json.dumps(m, ensure_ascii=False) for m in msgs), "текст запроса пользователя дошёл до шлюза")
        check(req["headers"].get("Authorization") == "Bearer " + KEY, "мост использовал ключ Vopros API из настроек")
        check(KEY not in cenv.values() and cenv.get("ANTHROPIC_AUTH_TOKEN") == bridge_token, "процесс claude.exe получил только токен моста, а не ключ Vopros")
        conn = sqlite3.connect(str(DATA_DIR / "data" / "workspace.db"))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT provider, model, input_tokens, output_tokens, cost_usd, balance_after_usd FROM usage_log ORDER BY id").fetchall()
        conn.close()
        check(len(rows) == 1, "в usage_log ровно одна запись")
        r0 = dict(rows[0]) if rows else {}
        check(r0.get("provider") == "claude-code" and r0.get("model") == "deepseek-flash", "запись: provider=claude-code, model=deepseek-flash")
        check(r0.get("input_tokens") == 50 and r0.get("output_tokens") == 20, "запись: токены 50 → 20")
        check(abs((r0.get("cost_usd") or 0) - 0.000421) < 1e-9 and abs((r0.get("balance_after_usd") or 0) - 12.345257) < 1e-9, "запись: стоимость и баланс из заголовков шлюза")
        st, stats = api("GET", "/api/stats")
        s = (stats or {}).get("stats") or {}
        check(s.get("requests") == 1 and s.get("last_balance_usd") == 12.345257, "статистика рабочего места показывает запрос Claude Code и баланс")

        section("4. Логи и чистота")
        out_f.flush()
        err_f.flush()
        logs = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(KEY not in logs and bridge_token not in logs, "ключ и токен моста не попали в логи сервера")
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера пуст (нет трейсбеков)")
    finally:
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
        shutil.rmtree(DATA_DIR, ignore_errors=True)

    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
