"""Быстрый смоук страницы баланса против мок-шлюза (без реальной сети)."""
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
    tmp = Path(tempfile.mkdtemp(prefix="aiws_bal_ui_"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "app" / "server.py"), "--port", str(port), "--data-dir", str(tmp / "data")],
        cwd=str(ROOT / "app"), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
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
            c.grant_permissions(["clipboard-read", "clipboard-write"])
            page = c.new_page()
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)
            page.goto(base + "/#/balance", wait_until="domcontentloaded")
            page.wait_for_selector("#balance-page .balance-card")
            page.wait_for_function("() => { const el = document.querySelector('#balance-value'); return el && /\\$/.test(el.textContent); }")
            page.wait_for_timeout(300)
            print("balance:", page.inner_text("#balance-value"))
            print("card:", " ".join(page.inner_text(".balance-card").split())[:220])
            page.screenshot(path=str(SHOTS / "smoke_balance_light.png"), full_page=True)
            # topup через мок-шлюз (реальный POST /api/balance/topup)
            page.click('.topup-chip[data-amount="1000"]')
            print("preview:", page.inner_text("#topup-preview"))
            page.click("#topup-submit")
            page.wait_for_selector("#payment-result", timeout=10000)
            print("result:", " ".join(page.inner_text("#payment-result").split())[:260])
            page.wait_for_timeout(200)
            page.screenshot(path=str(SHOTS / "smoke_balance_topup.png"), full_page=True)
            # ошибка: сумма 299
            page.fill("#topup-amount", "299")
            page.click("#topup-submit")
            page.wait_for_timeout(150)
            print("err 299:", page.inner_text("#topup-error"))
            # review-статус
            up.state.topup_status = "review"
            page.fill("#topup-amount", "750")
            page.click("#topup-submit")
            page.wait_for_function("() => document.querySelector('#payment-result') && document.querySelector('#payment-result').innerText.includes('review')")
            print("review:", " ".join(page.inner_text("#payment-result").split())[:220])
            # отрицательный баланс
            up.state.balance_usd = "-0.350000"
            up.state.balance_micro = -350000
            page.click(".balance-card [data-balance-action='refresh']")
            page.wait_for_function("() => document.querySelector('#balance-value').textContent.trim() === '-$0.350000'")
            page.wait_for_timeout(300)
            print("negative card:", " ".join(page.inner_text(".balance-card").split())[:260])
            page.screenshot(path=str(SHOTS / "smoke_balance_negative.png"), full_page=True)
            # низкий баланс
            up.state.balance_usd = "0.050000"
            up.state.balance_micro = 50000
            page.click(".balance-card [data-balance-action='refresh']")
            page.wait_for_function("() => document.querySelector('#balance-value').textContent.trim() === '$0.050000'")
            page.wait_for_timeout(200)
            print("low has warn:", "почти исчерпан" in page.inner_text(".balance-card"))
            # ошибка шлюза при обновлении
            up.state.topup_fail = False
            page.click("#theme-toggle")
            page.wait_for_timeout(200)
            page.screenshot(path=str(SHOTS / "smoke_balance_dark.png"), full_page=True)
            # 390px
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
            print("mobile overflow:", overflow)
            page.screenshot(path=str(SHOTS / "smoke_balance_mobile.png"), full_page=True)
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
