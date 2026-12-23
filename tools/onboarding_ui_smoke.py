"""Браузерный смоук: мастер «Код активации», возврат после оплаты и popup-ожидание (мок-шлюз)."""
import json
import os
import re
import shutil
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
CODE = "7K4M-9QRT-2XW8"
ONBOARDED_KEY = "sk-api-onboarded-key"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  OK:", msg, flush=True)


def wait_function(page, expr, timeout=12000):
    page.wait_for_function(expr, timeout=timeout)


def tracker(page):
    return page.evaluate("(() => { try { return JSON.parse(localStorage.getItem('aiws_topup_tracker') || 'null'); } catch (e) { return null; } })()")


def preset_base_url(base, url_value):
    """Тестовый хук: в dev-режиме направляет Vopros API на мок-шлюз до входа в мастер."""
    html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
    req = urllib.request.Request(
        base + "/api/settings",
        data=json.dumps({"base_url": url_value}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-AIWS-Token": token},
        method="PUT",
    )
    urllib.request.urlopen(req, timeout=10).read()


def api_call(base, method, path, body=None):
    html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"X-AIWS-Token": token}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else {}


def create_invoice(page, amount):
    page.fill("#topup-amount", str(amount))
    page.click("#topup-submit")
    page.wait_for_selector("#payment-result", timeout=10000)
    page.wait_for_function("() => document.querySelector('#topup-notice') && document.querySelector('#topup-notice').innerText.includes('Ожидаем подтверждение оплаты')", timeout=5000)


def main():
    up = MockUpstream().start()
    state = up.state
    tmp = Path(tempfile.mkdtemp(prefix="aiws_onb_ui_"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    env["AIWS_NO_SHELL_OPEN"] = "1"  # не открываем реальные окна Проводника
    for k in ("VOPROS_API_KEY", "AIWS_CLAUDE_HIDDEN"):
        env.pop(k, None)
    srv = subprocess.Popen(
        [sys.executable, str(ROOT / "app" / "server.py"), "--port", str(port), "--data-dir", str(tmp / "data")],
        cwd=str(ROOT / "app"), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    srv2 = None
    tmp2 = None
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen(base + "/api/ping", timeout=1).read()
                break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("Сервер не запустился")
        preset_base_url(base, up.url)

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server", "--disable-extensions", "--disable-background-networking"])
            context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU")
            page = context.new_page()
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda e: errors.append("pageerror:" + str(e)))
            page.on("console", lambda m: errors.append("console:" + m.text) if m.type == "error" else None)

            print("=== 1. Мастер: вкладка «Код активации» по умолчанию и переключение вкладок ===", flush=True)
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector("#setup-code")
            check(page.url.endswith("#/setup"), "открыт мастер #/setup")
            check(page.locator("#setup-panel-code").is_visible() and not page.locator("#setup-panel-key").is_visible(), "по умолчанию открыта вкладка «Код активации»")
            check("Активировать и начать" in page.inner_text("#setup-submit"), "кнопка призывает активировать код")
            check(page.locator("#setup-name").count() == 1 and page.locator("#setup-name").is_visible(), "есть необязательное поле имени")
            feedback = page.locator("#setup-feedback-link")
            check(feedback.count() == 1 and feedback.is_visible(), "ссылка запроса кода активации видна в мастере")
            check(feedback.get_attribute("href") == "https://api.vopros-ii.ru/#feedback" and feedback.get_attribute("target") == "_blank", "ссылка ведёт на форму обратной связи Vopros API")
            check(page.locator("#setup-base-url").count() == 0 and "Шлюз и модель по умолчанию" not in page.inner_text("#view"), "блок «Шлюз и модель по умолчанию» скрыт из мастера")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_setup.png"), full_page=True)
            page.click("#setup-tab-key")
            page.wait_for_selector("#setup-key", state="visible")
            check(page.locator("#setup-panel-key").is_visible() and not page.locator("#setup-panel-code").is_visible(), "вкладка API-ключа показывает поле ключа")
            check("Проверить ключ и начать" in page.inner_text("#setup-submit"), "кнопка меняется на проверку ключа")
            page.click("#setup-tab-code")
            page.wait_for_selector("#setup-code", state="visible")
            check(page.locator("#setup-code").is_visible() and not page.locator("#setup-panel-key").is_visible(), "возврат на вкладку кода")

            print("=== 2. Неверный код: ошибка invalid_grant, ключ не сохраняется ===", flush=True)
            before = len([r for r in state.requests if r["path"] == "/v1/onboarding/redeem"])
            page.fill("#setup-code", "BAD-CODE")
            page.click("#setup-submit")
            wait_function(page, "() => document.querySelector('#setup-error').classList.contains('show') && document.querySelector('#setup-error-text').textContent.includes('Код активации неверный')")
            check(page.url.endswith("#/setup"), "после ошибки мастер остаётся открыт")
            cfg_path = tmp / "data" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            check((cfg.get("api_key") or "") == "", "ключ не записан в config.json")
            redeem_reqs = [r for r in state.requests if r["path"] == "/v1/onboarding/redeem"]
            check(len(redeem_reqs) == before + 1 and redeem_reqs[-1]["body"].get("code") == "BAD-CODE", "неверный код ушёл на шлюз")
            check("Authorization" not in redeem_reqs[-1]["headers"], "запрос redeem без заголовка Authorization")
            # Ожидаемый HTTP 400 в браузере пишется в консоль как ошибка загрузки ресурса —
            # это штатная проверка неверного кода, а не ошибка JS.
            page.wait_for_timeout(150)
            errors[:] = [e for e in errors if "status of 400" not in e]

            print("=== 3. Верный код (регистр/пробелы) + имя: ключ сохранён, показаны username и баланс ===", flush=True)
            page.fill("#setup-code", "7k4m-9qrt 2xw8")
            page.fill("#setup-name", "Иван Петров")
            page.click("#setup-submit")
            page.wait_for_url("**/#/overview", timeout=20000)
            wait_function(page, "() => document.querySelector('#toasts').textContent.includes('Код активирован')", timeout=8000)
            page.wait_for_selector("#overview-page")
            toast_text = page.inner_text("#toasts")
            check("ivan-petrov" in toast_text and "$1.000000" in toast_text, f"тост показывает логин и стартовый баланс: {toast_text[:140]!r}")
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            check(cfg.get("api_key") == ONBOARDED_KEY, "api_key сохранён в data/config.json")
            check(cfg.get("provider") == "vopros" and cfg.get("base_url") == up.url and cfg.get("setup_complete") is True, "provider/base_url/setup_complete сохранены")
            check("deepseek-flash" in cfg.get("models", []) and cfg.get("claude_model") == "deepseek-flash", "модели для чата и Claude Code настроены")
            check(ONBOARDED_KEY not in page.content(), "ключ отсутствует в DOM")
            redeem_reqs = [r for r in state.requests if r["path"] == "/v1/onboarding/redeem"]
            last_redeem = redeem_reqs[-1]
            check(last_redeem["body"].get("code") == "7k4m-9qrt 2xw8" and last_redeem["body"].get("name") == "Иван Петров", "код и имя переданы как введены")
            check(bool(last_redeem["body"].get("device_name")), "device_name передан автоматически")
            check(re.fullmatch(r"[0-9a-f]{64}", last_redeem["body"].get("device_id") or "") is not None, "device_id передан как SHA-256 (64 hex) без сырого MAC")
            check("Authorization" not in last_redeem["headers"], "при активации ключ в шлюз не отправлялся")
            page.wait_for_timeout(400)
            check("Vopros API" in page.inner_text("#topbar-status"), "статус в шапке: Vopros API")
            check("1.000000" in page.inner_text("#view"), "обзор показывает стартовый баланс")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_overview.png"), full_page=True)

            print("=== 3b. Настройки: только Vopros API/демо, без базового URL, моделей и авторизации ===", flush=True)
            page.click('.nav-item[data-nav="settings"]')
            page.wait_for_selector("#settings-form")
            modes = [el.get_attribute("data-mode") for el in page.locator(".mode-card").all()]
            check(modes == ["vopros", "demo"], f"в настройках только Vopros API и демо-режим: {modes}")
            check(page.locator("#f-base-url").count() == 0 and page.locator("#f-models").count() == 0 and page.locator("#f-default-model").count() == 0 and page.locator("#f-auth-type").count() == 0, "поля базового URL, моделей и авторизации скрыты")
            check("Шлюз и модель по умолчанию" not in page.inner_text("#view"), "блок «Шлюз и модель по умолчанию» отсутствует в настройках")
            check(page.locator('#settings-form a[href="https://api.vopros-ii.ru/#feedback"]').count() >= 1, "в настройках видна ссылка на обратную связь для запроса кода")
            page.click("#test-connection-btn")
            page.wait_for_selector("#test-result.ok", timeout=15000)
            check("Подключение работает" in page.inner_text("#test-result"), "проверка подключения Vopros API работает после упрощения настроек")
            page.click("#save-settings-btn")
            wait_function(page, "() => document.querySelector('#toasts').textContent.includes('Настройки сохранены')", timeout=10000)
            cfg_after = json.loads(cfg_path.read_text(encoding="utf-8"))
            check(cfg_after.get("api_key") == ONBOARDED_KEY and cfg_after.get("base_url") == up.url, "сохранение настроек не меняет ключ и base_url (dev-режим)")
            check(cfg_after.get("models") == ["deepseek-flash"] and cfg_after.get("default_model") == "deepseek-flash" and cfg_after.get("claude_model") == "deepseek-flash", "модели зафиксированы на deepseek-flash")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_settings.png"), full_page=True)

            print("=== 3c. Проекты: кнопка «Проводник» и предпросмотр HTML ===", flush=True)
            page.click('.nav-item[data-nav="projects"]')
            page.wait_for_selector(".projects-layout")
            page.wait_for_function("() => { const b = document.querySelector('[data-toolbar=\"open-folder\"]'); return b && !b.disabled; }")
            check(page.inner_text("#files-project-name") == "Мой проект", "в разделе «Проекты» открыт «Мой проект»")
            folder_btn = page.locator('[data-toolbar="open-folder"]')
            check(folder_btn.count() == 1 and folder_btn.is_visible(), "кнопка «Проводник» видна на панели проекта")
            folder_btn.click()
            wait_function(page, "() => document.querySelector('#toasts').textContent.includes('Папка проекта «Мой проект»')", timeout=6000)
            check("открытие Проводника отключено в тестовом режиме" in page.inner_text("#toasts"), "кнопка «Проводник» вызывает API открытия папки проекта")
            projects_data = api_call(base, "GET", "/api/projects")
            project = [p for p in projects_data.get("projects", []) if p["name"] == "Мой проект"][0]
            pid = project["id"]
            project_dir = tmp / "data" / "projects" / project["dir"]
            check(project_dir.is_dir(), "папка проекта существует на диске")
            html_doc = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Результат</title><link rel="stylesheet" href="style.css"></head>
<body><h1 id="title">Черновик</h1><p id="status">статический текст</p><p id="note">Заметка</p><script src="app.js"></script></body></html>"""
            css_doc = "#title { color: rgb(255, 0, 0); }"
            js_doc = "document.getElementById('title').textContent = 'Результат готов'; document.getElementById('status').textContent = 'Скрипт выполнен';"
            api_call(base, "POST", f"/api/projects/{pid}/file", {"path": "index.html", "content": html_doc})
            api_call(base, "POST", f"/api/projects/{pid}/file", {"path": "style.css", "content": css_doc})
            api_call(base, "POST", f"/api/projects/{pid}/file", {"path": "app.js", "content": js_doc})
            page.click('[data-toolbar="refresh"]')
            page.wait_for_selector('.tree-row[data-path="index.html"]')
            page.click('.tree-row[data-path="index.html"]')
            page.wait_for_selector("#code-editor")
            check(page.locator("#html-preview-tab").count() == 1 and page.locator("#html-preview-tab").is_visible(), "для HTML-файла доступна вкладка «Предпросмотр»")
            page.click("#html-preview-tab")
            page.wait_for_selector("#html-preview-frame")
            frame_src = page.get_attribute("#html-preview-frame", "src") or ""
            check(frame_src.startswith("/preview/") and f"/{pid}/index.html" in frame_src, f"iframe предпросмотра использует защищённую ссылку: {frame_src[:56]}…")
            frame = page.frame_locator("#html-preview-frame")
            frame.locator("#status", has_text="Скрипт выполнен").wait_for(state="visible", timeout=10000)
            check(frame.locator("#title").inner_text() == "Результат готов", "скрипт app.js выполнился в предпросмотре")
            check(frame.locator("#status").inner_text() == "Скрипт выполнен", "внешний JS отработал в предпросмотре")
            color = frame.locator("#title").evaluate("el => getComputedStyle(el).color")
            check(color == "rgb(255, 0, 0)", f"относительный style.css применился: {color}")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_projects_preview.png"), full_page=True)
            page.click("#html-code-tab")
            page.wait_for_selector("#code-editor")
            new_html = html_doc.replace("Заметка", "Новый текст")
            page.fill("#code-editor", new_html)
            page.click("#html-preview-tab")
            page.wait_for_selector("#html-preview-frame")
            frame2 = page.frame_locator("#html-preview-frame")
            frame2.locator("#note", has_text="Новый текст").wait_for(state="visible", timeout=10000)
            check(frame2.locator("#note").inner_text() == "Новый текст", "несохранённые правки автоматически сохранились перед предпросмотром")
            check((project_dir / "index.html").read_text(encoding="utf-8") == new_html, "обновлённый index.html записан на диск")
            page.click("#html-code-tab")
            page.wait_for_selector("#code-editor")
            check("Новый текст" in page.input_value("#code-editor"), "возврат на вкладку «Код» показывает сохранённый текст")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_projects.png"), full_page=True)

            print("=== 4. Баланс: счёт с return_url/fail_url, ожидание и popup-вариант ===", flush=True)
            page.click('.nav-item[data-nav="balance"]')
            page.wait_for_selector("#balance-page .balance-card")
            wait_function(page, "() => document.querySelector('#balance-value').textContent.trim() === '$1.000000'")
            page.evaluate("""() => {
              window.__opened = [];
              window.__closed = false;
              window.open = function (u) {
                window.__opened.push(String(u));
                return { closed: false, focus: function () {}, close: function () { window.__closed = true; this.closed = true; } };
              };
            }""")
            topups_before = len([r for r in state.requests if r["path"] == "/v1/balance/topup"])
            create_invoice(page, 1000)
            topup_reqs = [r for r in state.requests if r["path"] == "/v1/balance/topup"]
            check(len(topup_reqs) == topups_before + 1, "создан один счёт через POST /v1/balance/topup")
            body = topup_reqs[-1]["body"]
            check(body.get("return_url") == f"{base}/pay/return" and body.get("fail_url") == f"{base}/pay/fail", f"в шлюз ушли локальные return_url/fail_url фактического порта: {body}")
            check("Ожидаем подтверждение оплаты" in page.inner_text("#topup-notice"), "показан статус ожидания оплаты")
            check("Ожидаем оплату" in page.inner_text("#payment-result"), "в карточке счёта есть индикатор ожидания")
            tr = tracker(page)
            check(tr and tr.get("paymentId") == "pay_test_001" and tr.get("baselineMicro") == 1000000, f"ожидание сохранено в localStorage: {tr}")
            check(tr.get("usdMicro", 0) > 0, "в ожидании сохранена сумма зачисления usd_micro")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_waiting.png"), full_page=True)
            page.click('[data-balance-action="pay"]')
            wait_function(page, "() => window.__opened.length === 1")
            check(page.evaluate("window.__opened[0]") == "https://payment.platega.example/inv/test", "«Перейти к оплате» открывает payment_url в popup-окне")
            check(page.locator("#payment-result").count() == 1, "исходная страница баланса осталась на месте")
            new_balance = tr["baselineMicro"] + tr["usdMicro"]
            state.balance_micro = new_balance
            state.balance_usd = f"{new_balance / 1_000_000:.6f}"
            wait_function(page, "() => document.querySelector('#topup-notice') && document.querySelector('#topup-notice').innerText.includes('Оплата получена')", timeout=9000)
            check(page.evaluate("window.__closed") is True, "после зачисления popup-окно оплаты закрыто автоматически")
            check(page.inner_text("#balance-value").strip() == f"${new_balance / 1_000_000:.6f}", f"баланс обновился без ручного действия: {page.inner_text('#balance-value').strip()}")
            check(tracker(page) is None, "ожидание снято из localStorage после успеха")
            check("Оплачен" in page.inner_text(".payments-list"), "счёт в истории отмечен как оплаченный")
            wait_function(page, "() => !document.querySelector('#payment-wait')", timeout=3000)
            page.screenshot(path=str(SHOTS / "smoke_onboarding_popup_paid.png"), full_page=True)

            print("=== 5. Возврат /pay/return?status=success: редирект в UI и опрос баланса ===", flush=True)
            page.fill("#topup-amount", "500")
            page.click("#topup-submit")
            page.wait_for_function("() => document.querySelector('#payment-result') && document.querySelector('#payment-result').innerText.includes('500,00')", timeout=10000)
            tr2 = tracker(page)
            check(tr2 and tr2.get("paymentId") == "pay_test_002" and tr2.get("baselineMicro") == new_balance, f"второй счёт ждёт оплаты: {tr2}")
            page.goto(base + "/pay/return?payment_id=pay_test_002&status=success", wait_until="domcontentloaded")
            page.wait_for_selector("#balance-page .balance-card")
            wait_function(page, "() => location.hash === '#/balance'")
            check(page.url == base + "/#/balance", "локальный /pay/return переадресовал в #/balance и очистил параметры")
            check("Ожидаем подтверждение оплаты" in page.inner_text("#topup-notice"), "после возврата показано ожидание подтверждения")
            check(page.inner_text("#balance-value").strip() == f"${new_balance / 1_000_000:.6f}", "до webhook баланс ещё прежний")
            new_balance2 = new_balance + tr2["usdMicro"]
            state.balance_micro = new_balance2
            state.balance_usd = f"{new_balance2 / 1_000_000:.6f}"
            wait_function(page, "() => document.querySelector('#topup-notice') && document.querySelector('#topup-notice').innerText.includes('Оплата получена')", timeout=9000)
            check(page.inner_text("#balance-value").strip() == f"${new_balance2 / 1_000_000:.6f}", "баланс обновился автоматически после подтверждения")
            check(tracker(page) is None, "ожидание снято после успеха")
            check("Начать занятие" in page.inner_text("#topup-notice"), "в уведомлении есть кнопка «Начать занятие»")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_return_paid.png"), full_page=True)

            print("=== 6. Возврат /pay/fail: «Оплата не завершена», баланс не меняется ===", flush=True)
            create_invoice(page, 700)
            tr3 = tracker(page)
            check(tr3 and tr3.get("paymentId") == "pay_test_003", "третий счёт создан")
            page.goto(base + "/pay/fail?payment_id=pay_test_003&status=failed", wait_until="domcontentloaded")
            page.wait_for_selector("#balance-page .balance-card")
            wait_function(page, "() => location.hash === '#/balance'")
            wait_function(page, "() => document.querySelector('#topup-notice') && document.querySelector('#topup-notice').innerText.includes('Оплата не завершена')", timeout=6000)
            check(page.inner_text("#balance-value").strip() == f"${new_balance2 / 1_000_000:.6f}", "баланс после неуспешной оплаты не изменился")
            check(tracker(page) is None, "ожидание снято после failed")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_return_failed.png"), full_page=True)

            print("=== 7. Возврат без сохранённого baseline (localStorage очищен) ===", flush=True)
            page.evaluate("localStorage.removeItem('aiws_topup_tracker')")
            page.goto(base + "/pay/return?payment_id=pay_test_999&status=success", wait_until="domcontentloaded")
            page.wait_for_selector("#balance-page .balance-card")
            wait_function(page, "() => document.querySelector('#topup-notice') && document.querySelector('#topup-notice').innerText.includes('Оплата получена')", timeout=8000)
            check(page.url == base + "/#/balance", "возврат без baseline: показ успеха и очистка URL")
            check("Оплата получена" in page.inner_text("#topup-notice"), "сообщение об оплате показано")

            print("=== 8. Повторная активация с того же устройства (новый каталог data): existing=true ===", flush=True)
            tmp2 = Path(tempfile.mkdtemp(prefix="aiws_onb_ui2_"))
            port2 = free_port()
            base2 = f"http://127.0.0.1:{port2}"
            srv2 = subprocess.Popen(
                [sys.executable, str(ROOT / "app" / "server.py"), "--port", str(port2), "--data-dir", str(tmp2 / "data")],
                cwd=str(ROOT / "app"), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            for _ in range(120):
                try:
                    urllib.request.urlopen(base2 + "/api/ping", timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.15)
            else:
                raise RuntimeError("Второй сервер не запустился")
            preset_base_url(base2, up.url)
            page.goto(base2 + "/", wait_until="domcontentloaded")
            page.wait_for_selector("#setup-code")
            page.fill("#setup-code", "ANY-NEW-CODE")
            page.click("#setup-submit")
            page.wait_for_url("**/#/overview", timeout=20000)
            wait_function(page, "() => document.querySelector('#toasts').textContent.includes('Устройство уже активировано')", timeout=8000)
            toast2 = page.inner_text("#toasts")
            check("ivan-petrov" in toast2 and "Ключ обновлён" in toast2, f"тост повторной активации: {toast2[:160]!r}")
            cfg2 = json.loads((tmp2 / "data" / "config.json").read_text(encoding="utf-8"))
            check(str(cfg2.get("api_key") or "").startswith("sk-api-reissued-"), "новый ключ существующего аккаунта сохранён на диск")
            check(ONBOARDED_KEY not in page.content() and "sk-api-reissued-" not in page.content(), "ключи отсутствуют в DOM")
            last_again = [r for r in state.requests if r["path"] == "/v1/onboarding/redeem"][-1]
            check(last_again["body"].get("device_id") == last_redeem["body"].get("device_id"), "device_id совпал между запусками в разных папках")
            page.screenshot(path=str(SHOTS / "smoke_onboarding_existing.png"), full_page=True)

            check(not errors, f"нет ошибок JS/консоли: {errors[:3]}")
            print("errors:", errors)
            browser.close()
    finally:
        for p_ in (srv, srv2):
            if p_ is None:
                continue
            try:
                p_.terminate()
                p_.wait(timeout=8)
            except Exception:
                p_.kill()
        up.stop()
        shutil.rmtree(tmp, ignore_errors=True)
        if tmp2 is not None:
            shutil.rmtree(tmp2, ignore_errors=True)
    print("ГОТОВО: смоук мастера активации и возврата после оплаты пройден.", flush=True)


if __name__ == "__main__":
    main()
