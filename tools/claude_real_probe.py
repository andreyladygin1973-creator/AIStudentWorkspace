"""Проверка связки «настоящий claude.exe → локальный мост → шлюз» в неинтерактивном режиме.

Без --real используется мок-шлюз (без расходов), с --real — настоящий Vopros API (ключ из VOPROS_API_KEY).
Запуск: python tools/claude_real_probe.py [--real]
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
CLAUDE = ROOT / "claude" / "claude.exe"
DATA = ROOT / "build" / "testdata_claude_probe"
sys.path.insert(0, str(APP))
sys.path.insert(0, str(ROOT / "tests"))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(base, method, path, body=None, headers=None, timeout=30):
    data = None
    h = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    ap.add_argument("--prompt", default="Ответь ровно одним словом: ок")
    ap.add_argument("--tool-test", action="store_true", help="попросить Claude Code прочитать файл проекта (Read tool)")
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    if not CLAUDE.is_file():
        sys.exit(f"Не найден {CLAUDE}")
    upstream = None
    if args.real:
        key = os.environ.get("VOPROS_API_KEY", "").strip()
        if not key:
            sys.exit("VOPROS_API_KEY is not set")
        base_url = "https://api.vopros-ii.ru"
    else:
        from mock_upstream import MockUpstream
        upstream = MockUpstream().start()
        key = "sk-test-0123456789abcdef"
        base_url = upstream.url

    shutil.rmtree(DATA, ignore_errors=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_f = open(ROOT / "build" / "srv_claude_probe_out.txt", "w", encoding="utf-8")
    err_f = open(ROOT / "build" / "srv_claude_probe_err.txt", "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    for k in list(env):
        if k.startswith("ANTHROPIC_") or k in ("CLAUDECODE", "AIWS_CLAUDE_PATH"):
            env.pop(k, None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(DATA)],
        cwd=str(ROOT), env=env, stdout=out_f, stderr=err_f,
    )
    claude_proc = None
    try:
        for _ in range(120):
            try:
                if urllib.request.urlopen(base + "/api/ping", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.2)
        _, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
        http(base, "PUT", "/api/settings", {"api_key": key, "provider": "vopros", "base_url": base_url}, headers={"X-AIWS-Token": token})
        cfg = json.loads((DATA / "config.json").read_text(encoding="utf-8"))
        proj_dir = DATA / "projects" / "default"
        (proj_dir / "info.txt").write_text("Секретное слово: БЕРЁЗА\n", encoding="utf-8")

        from claude_code import build_launch_env
        info, cenv = build_launch_env(cfg, bridge_port=port)
        cenv["CLAUDE_CONFIG_DIR"] = str(DATA / "claude_config")
        cenv["ANTHROPIC_BASE_URL"] = info["base_url"]
        cenv["ANTHROPIC_AUTH_TOKEN"] = cfg["bridge_token"]
        cenv["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        cenv.pop("ANTHROPIC_API_KEY", None)

        prompt = args.prompt
        cmd = [str(CLAUDE), "-p", prompt, "--output-format", "json"]
        if args.tool_test:
            prompt = "Прочитай файл info.txt в текущей папке и назови секретное слово из него. Ответь одним словом."
            cmd = [str(CLAUDE), "-p", prompt, "--output-format", "json", "--allowedTools", "Read"]
        print("Запуск:", " ".join(cmd[:4]), "...", "| шлюз:", base_url, "| cwd:", proj_dir)
        t0 = time.time()
        cp = subprocess.run(cmd, cwd=str(proj_dir), env=cenv, capture_output=True, timeout=args.timeout, stdin=subprocess.DEVNULL)
        elapsed = time.time() - t0
        stdout = cp.stdout.decode("utf-8", "replace")
        stderr = cp.stderr.decode("utf-8", "replace")
        print(f"claude.exe rc={cp.returncode} за {elapsed:.1f} с")
        print("--- stdout ---")
        print(stdout[:4000])
        print("--- stderr (первые 1500) ---")
        print(stderr[:1500])
        # разбор JSON-результата
        try:
            res = json.loads(stdout.strip().splitlines()[-1])
            print("--- разбор ---")
            print("is_error:", res.get("is_error"), "| subtype:", res.get("subtype"), "| result:", str(res.get("result"))[:300])
            print("usage:", res.get("usage"), "| num_turns:", res.get("num_turns"), "| cost:", res.get("total_cost_usd"))
        except Exception as exc:
            print("не удалось разобрать JSON:", exc)
        out_f.flush()
        err_f.flush()
        srv_log = (ROOT / "build" / "srv_claude_probe_out.txt").read_text(encoding="utf-8", errors="replace")
        srv_err = (ROOT / "build" / "srv_claude_probe_err.txt").read_text(encoding="utf-8", errors="replace")
        print("--- запросы к локальному серверу ---")
        for line in srv_log.splitlines():
            if any(p in line for p in ("/v1/messages", "/v1/models", "/api/", "POST", "GET")):
                print(" ", line[:160])
        if srv_err.strip():
            print("--- stderr сервера ---")
            print(srv_err[-2000:])
        if upstream is not None:
            print("--- запросы к мок-шлюзу ---")
            for r in upstream.state.requests:
                body = r.get("body") or {}
                if r["path"] == "/v1/chat/completions":
                    print(" ", r["method"], r["path"], "| model:", body.get("model"), "| stream:", body.get("stream"), "| msgs:", len(body.get("messages") or []), "| tools:", len(body.get("tools") or []), "| max_tokens:", body.get("max_tokens"))
                else:
                    print(" ", r["method"], r["path"])
    finally:
        if claude_proc is not None and claude_proc.poll() is None:
            claude_proc.kill()
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=6)
                except Exception:
                    proc.kill()
        except Exception:
            pass
        out_f.close()
        err_f.close()
        if upstream is not None:
            upstream.stop()


if __name__ == "__main__":
    main()
