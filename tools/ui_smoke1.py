import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "build" / "devtools"))
from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8799/"
OUT = ROOT / "build" / "shots"
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU")
    page = ctx.new_page()
    logs = []
    page.on("console", lambda msg: logs.append(f"[{msg.type}] {msg.text}"))
    page.on("pageerror", lambda err: logs.append(f"[pageerror] {err}"))
    page.goto(URL, wait_until="networkidle")
    page.wait_for_timeout(1200)
    print("url:", page.url)
    print("title:", page.title())
    print("body class:", page.evaluate("document.body.className"))
    print("app classes:", page.evaluate("document.getElementById('app').className"))
    print("view classes:", page.evaluate("document.getElementById('view').className"))
    print("h1/h2:", page.locator("h1, h2").all_inner_texts()[:6])
    print("console:", logs)
    page.screenshot(path=str(OUT / "01_setup.png"), full_page=True)
    # Mobile screenshot
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(300)
    page.screenshot(path=str(OUT / "01_setup_mobile.png"), full_page=True)
    browser.close()
