"""Быстрый смоук страницы Claude Code с портативным CLI (мок-шлюз, без реальной сети)."""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "build" / "devtools"))
from mock_upstream import MockUpstream  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

SHOTS = ROOT / "build" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    up = MockUpstream().start()
    tmp = Path(tempfile.mkdtemp(prefix="aiws_cl_ui_"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    for k in list(env):
        if k == "AIWS_CLAUDE_PATH":
            env.pop(k, None)
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "app" / "server.py"), "--port", str(port), "--data-dir", str(tmp / "data")],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(base + "/api/ping", timeout=1).read()
                break
            except Exception:
                time.sleep(0.15)
        html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
        req = urllib.request.Request(
            base + "/api/settings",
            data=json.dumps({"api_key": "sk-test-0123456789abcdef", "base_url": up.url, "provider": "vopros"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-AIWS-Token": token},
            method="PUT",
        )
        urllib.request.urlopen(req, timeout=10).read()
        with sync_playwright() as p:
            b = p.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server", "--disable-extensions", "--disable-background-networking"])
            c = b.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU")
            page = c.new_page()
            page.set_default_timeout(20000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)
            page.goto(base + "/#/claude", wait_until="domcontentloaded")
            page.wait_for_selector(".agent-status")
            page.wait_for_function("() => document.querySelector('#view').innerText.includes('Claude Code в комплекте')", timeout=20000)
            page.wait_for_timeout(400)
            print("hero:", " ".join(page.inner_text(".agent-hero").split())[:300])
            print("launch disabled:", page.locator("#claude-launch-btn").is_disabled())
            print("download block present:", "Способ 1" in page.inner_text("#view"))
            print("kv CLI:", " ".join(page.locator(".kv-row", has_text="CLI").inner_text().split()))
            page.screenshot(path=str(SHOTS / "smoke_claude_bundled.png"), full_page=True)
            # мобильный вид
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            print("mobile overflow:", page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"))
            page.screenshot(path=str(SHOTS / "smoke_claude_mobile.png"), full_page=True)
            # овервью: шаг чек-листа
            page.set_viewport_size({"width": 1440, "height": 900})
            page.goto(base + "/#/overview", wait_until="domcontentloaded")
            page.wait_for_selector("#overview-page")
            page.wait_for_timeout(600)
            print("overview claude text ok:", "Claude Code уже в комплекте" in page.inner_text("#overview-page"))
            print("errors:", errors)
            b.close()
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        up.stop()


if __name__ == "__main__":
    main()
