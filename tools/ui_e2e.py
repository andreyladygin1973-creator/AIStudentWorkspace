"""Сквозной браузерный тест рабочего места (Playwright + установленный Edge)."""
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "build" / "devtools"))
from playwright.sync_api import sync_playwright, expect  # noqa: E402

BASE = os.environ.get("AIWS_TEST_URL", "http://127.0.0.1:8801")
DATA = Path(os.environ.get("AIWS_TEST_DATA", str(ROOT / "build" / "testdata_e2e"))).resolve()
KEY = os.environ.get("VOPROS_API_KEY", "").strip()
SHOTS = ROOT / "build" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
PORT = BASE.rsplit(":", 1)[-1]

if not KEY:
    raise SystemExit("VOPROS_API_KEY is not set")


def step(msg):
    print(f"\n=== {msg} ===", flush=True)


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("  OK:", msg, flush=True)


def disk_tree_files(project_dir):
    return sorted(p.relative_to(project_dir).as_posix() for p in project_dir.rglob("*") if p.is_file())


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server", "--disable-extensions", "--disable-background-networking"])
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ru-RU", accept_downloads=True)
    context.grant_permissions(["clipboard-read", "clipboard-write"])
    page = context.new_page()
    page.set_default_timeout(20000)
    console_logs = []
    page_errors = []
    page.on("console", lambda m: console_logs.append(f"[{m.type}] {m.text}") if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))

    # ------------------------------------------------------------------ setup
    step("1. Первый запуск: мастер настройки, ввод ключа")
    page.goto(BASE + "/", wait_until="domcontentloaded")
    page.wait_for_selector("#setup-code")
    assert_true(page.url.endswith("#/setup"), "при первом запуске открыт мастер #/setup")
    assert_true(page.locator("#setup-panel-code").is_visible() and not page.locator("#setup-panel-key").is_visible(), "по умолчанию открыта вкладка «Код активации»")
    page.screenshot(path=str(SHOTS / "01_setup_fresh.png"), full_page=True)
    page.click("#setup-tab-key")
    page.wait_for_selector("#setup-key", state="visible")
    assert_true(page.locator("#setup-panel-key").is_visible() and not page.locator("#setup-panel-code").is_visible(), "вкладка «У меня есть API-ключ» открывает поле ключа")
    page.fill("#setup-key", KEY)
    page.click("#setup-submit")
    page.wait_for_url("**/#/overview", timeout=45000)
    page.wait_for_selector("#overview-page")
    page.wait_for_timeout(500)
    cfg = json.loads((DATA / "config.json").read_text(encoding="utf-8"))
    assert_true(cfg.get("api_key") == KEY, "API-ключ сохранён на диске в data/config.json")
    assert_true(bool(cfg.get("bridge_token")), "токен локального моста сгенерирован и сохранён")
    assert_true("Vopros API" in page.inner_text("#topbar-status"), "статус в шапке: Vopros API")
    assert_true("Готовы учиться" in page.inner_text(".hero h1"), "обзор открыт с приветствием")
    page.screenshot(path=str(SHOTS / "02_overview.png"), full_page=True)
    page.screenshot(path=str(SHOTS / "02_overview_full.png"), full_page=True)

    # ------------------------------------------------------------------ chat
    step("2. Чат: реальный запрос к deepseek-flash, стриминг и размышления")
    page.click('.nav-item[data-nav="chat"]')
    page.wait_for_selector("#messages .chat-empty")
    page.screenshot(path=str(SHOTS / "03_chat_empty.png"))
    page.fill("#composer-input", "Объясни в двух предложениях, что такое рекурсия, и приведи короткий пример.")
    page.press("#composer-input", "Enter")
    page.wait_for_selector("#composer-send.streaming", timeout=5000)
    page.wait_for_timeout(900)
    page.screenshot(path=str(SHOTS / "04_chat_streaming.png"))
    page.wait_for_function(
        "() => !document.querySelector('#composer-send.streaming') && (document.querySelectorAll('.msg.assistant .md').length > 0 || document.querySelector('.chat-error'))",
        timeout=120000,
    )
    page.wait_for_timeout(400)
    assert_true(page.locator(".chat-error").count() == 0, "ошибок чата нет")
    answer = page.inner_text(".msg.assistant .md")
    assert_true(len(answer.strip()) > 20, "получен содержательный ответ модели")
    assert_true(page.locator(".msg.assistant .reasoning").count() >= 1, "блок размышлений модели сохранён в сообщении")
    meta = page.inner_text(".msg.assistant .msg-meta")
    assert_true("→" in meta and "ток." in meta, f"в метаданных ответа есть токены: {meta!r}")
    assert_true("#/chat/" in page.url, "URL переключился на созданный диалог")
    title_created = page.inner_text("#chat-title")
    assert_true(len(title_created) > 3 and title_created != "Новый чат", f"диалог получил автоназвание: {title_created!r}")
    assert_true(page.locator(".conv-item.active").count() == 1, "диалог появился в списке и активен")
    page.screenshot(path=str(SHOTS / "05_chat_done.png"))
    # Копирование ответа
    page.locator(".msg.assistant .msg-meta .msg-copy").click()
    page.wait_for_timeout(250)
    clip = page.evaluate("navigator.clipboard.readText()")
    assert_true("Рекурсия" in clip and len(clip.strip()) >= len(answer.strip()), "кнопка «Копировать» копирует ответ (Markdown) в буфер обмена")
    print("  answer preview:", answer.replace("\n", " ")[:160])

    # Переименование диалога
    step("3. Чат: переименование и перезагрузка страницы")
    page.click("#rename-conv-btn")
    page.wait_for_selector("#modal-input")
    page.fill("#modal-input", "Рекурсия — простое объяснение")
    page.click("#modal-submit")
    page.wait_for_function("() => document.querySelector('#chat-title').textContent.includes('Рекурсия')")
    assert_true("Рекурсия" in page.inner_text(".conv-item.active .conv-title"), "новое имя отображается в списке диалогов")
    chat_url = page.url
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(".msg.assistant .md", timeout=20000)
    assert_true(page.url == chat_url, "после перезагрузки открыт тот же диалог")
    assert_true(page.locator(".msg.user").count() >= 1 and page.locator(".msg.assistant .md").count() >= 1, "история сообщений загружена из локальной БД")
    assert_true(page.locator(".msg.assistant .reasoning").count() >= 1, "размышления модели загружены из БД")

    # ------------------------------------------------------------------ projects
    step("4. Проекты: дерево, редактор, сохранение, защита несохранённых изменений")
    page.click('.nav-item[data-nav="projects"]')
    page.wait_for_selector(".projects-layout #file-tree .tree-row")
    assert_true("Мой проект" in page.inner_text("#files-project-name"), "открыт стартовый проект")
    assert_true(page.locator('.tree-row[data-path="README.md"]').count() == 1, "README.md виден в дереве")
    page.screenshot(path=str(SHOTS / "06_projects_default.png"))
    page.click('.tree-row[data-path="README.md"]')
    page.wait_for_selector("#code-editor")
    assert_true("Мой проект" in page.input_value("#code-editor"), "README.md открыт в редакторе")
    page.screenshot(path=str(SHOTS / "07_editor_readme.png"))
    page.click('.tree-row[data-path="examples"]')
    page.wait_for_timeout(150)
    page.click('.tree-row[data-path="examples"]')
    page.wait_for_selector('.tree-row[data-path="examples/hello.py"]')
    page.click('.tree-row[data-path="examples/hello.py"]')
    page.wait_for_function("() => { const t = document.querySelector('#code-editor'); return t && t.value.includes('input('); }")

    # Новый файл: выбранная папка examples — возвращаемся в корень проекта
    root_btn0 = page.locator('[data-action="root-folder"]')
    if root_btn0.count():
        root_btn0.click()
    page.wait_for_function("() => { const el = document.querySelector('#folder-target'); return el && el.textContent.includes('корень проекта'); }")
    page.click('[data-toolbar="new-file"]')
    page.wait_for_selector("#modal-input")
    page.fill("#modal-input", "test.py")
    page.click("#modal-submit")
    page.wait_for_function("() => { const t = document.querySelector('#code-editor'); const n = document.querySelector('.editor-path .file-name'); return t && n && n.textContent === 'test.py' && t.value === ''; }")
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('Файл «test.py» создан')", timeout=5000)
    page.fill("#code-editor", 'print("hello")\n')
    page.wait_for_selector("#dirty-badge.dirty-badge")
    page.keyboard.press("Control+s")
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('Файл сохранён')")
    proj_dir = DATA / "projects" / "default"
    assert_true((proj_dir / "test.py").read_text(encoding="utf-8") == 'print("hello")\n', "файл test.py сохранён на диск")
    # Несохранённые изменения → попытка открыть другой файл
    page.click("#code-editor")
    page.keyboard.press("Control+End")
    page.keyboard.type("\n# unsaved")
    assert_true(page.locator("#dirty-badge.dirty-badge").count() == 1, "редактор показывает «не сохранено»")
    page.click('.tree-row[data-path="README.md"]')
    page.wait_for_selector(".modal .modal-title")
    assert_true("Несохранённые изменения" in page.inner_text(".modal .modal-title"), "появляется предупреждение о несохранённых изменениях")
    page.screenshot(path=str(SHOTS / "08_unsaved_guard.png"))
    page.click(".modal-foot [data-modal-close]")
    page.wait_for_timeout(200)
    assert_true(page.inner_text(".editor-path .file-name") == "test.py", "после отмены остаёмся в test.py")
    page.keyboard.press("Control+s")
    page.wait_for_function("() => { const b = document.querySelector('#dirty-badge'); return b && !b.classList.contains('dirty-badge'); }", timeout=8000)
    page.wait_for_timeout(150)
    assert_true((proj_dir / "test.py").read_text(encoding="utf-8").endswith("# unsaved\n") or (proj_dir / "test.py").read_text(encoding="utf-8").endswith("# unsaved"), "изменения сохранены после Ctrl+S (фокус вернулся после закрытия окна)")

    # Новая папка и загрузка файла
    step("5. Проекты: папка, загрузка, переименование, удаление, экспорт ZIP")
    page.click('[data-toolbar="new-folder"]')
    page.wait_for_selector("#modal-input")
    page.fill("#modal-input", "notes")
    page.click("#modal-submit")
    page.wait_for_selector('.tree-row[data-path="notes"]')
    assert_true((proj_dir / "notes").is_dir(), "папка notes создана на диске")
    # после создания папка выбрана как целевая — загружаем туда файл
    page.set_input_files("#file-upload-input", files=[{"name": "upload.txt", "mimeType": "text/plain", "buffer": b"uploaded content\n"}])
    page.wait_for_selector('.tree-row[data-path="notes/upload.txt"]', timeout=15000)
    page.wait_for_function("() => { const t = document.querySelector('#code-editor'); return t && t.value.includes('uploaded content'); }")
    assert_true((proj_dir / "notes" / "upload.txt").read_text(encoding="utf-8") == "uploaded content\n", "файл загружен в notes/upload.txt")
    # Переименование
    row = page.locator('.tree-row[data-path="notes/upload.txt"]')
    row.hover()
    row.locator('[data-tree-action="rename"]').click()
    page.wait_for_selector("#modal-input")
    assert_true(page.input_value("#modal-input") == "notes/upload.txt", "в окне переименования подставлен текущий путь")
    page.fill("#modal-input", "notes/renamed.txt")
    page.click("#modal-submit")
    page.wait_for_selector('.tree-row[data-path="notes/renamed.txt"]')
    page.wait_for_timeout(300)
    assert_true(page.inner_text(".editor-path .file-name") == "renamed.txt", "открытый файл обновил путь после переименования")
    assert_true((proj_dir / "notes" / "renamed.txt").is_file(), "файл переименован на диске")
    # Удаление
    row2 = page.locator('.tree-row[data-path="notes/renamed.txt"]')
    row2.hover()
    row2.locator('[data-tree-action="delete"]').click()
    page.wait_for_selector("#modal-confirm")
    page.click("#modal-confirm")
    page.wait_for_function("() => !document.querySelector('.tree-row[data-path=\"notes/renamed.txt\"]')")
    page.wait_for_selector(".editor-empty")
    assert_true(not (proj_dir / "notes" / "renamed.txt").exists(), "файл удалён с диска")
    # Корневой файл «итог.py»
    root_btn = page.locator('[data-action="root-folder"]')
    if root_btn.count():
        root_btn.click()
    page.click('[data-toolbar="new-file"]')
    page.wait_for_selector("#modal-input")
    page.fill("#modal-input", "итог.py")
    page.click("#modal-submit")
    page.wait_for_function("() => { const n = document.querySelector('.editor-path .file-name'); const t = document.querySelector('#code-editor'); return n && n.textContent === 'итог.py' && t; }")
    page.fill("#code-editor", "result = 42\nprint(result)\n")
    page.keyboard.press("Control+s")
    page.wait_for_timeout(600)
    assert_true((proj_dir / "итог.py").read_text(encoding="utf-8") == "result = 42\nprint(result)\n", "файл с русским именем сохранён")

    # Генерация изображения
    step("6. Проекты: генерация изображения gpt-image-2")
    page.click('[data-toolbar="image"]')
    page.wait_for_selector("#img-prompt")
    page.fill("#img-prompt", "Минималистичный синий круг на белом фоне, без текста")
    page.select_option("#img-size", "1024x1024")
    page.select_option("#img-quality", "low")
    page.fill("#img-filename", "circle.png")
    page.screenshot(path=str(SHOTS / "09_image_modal.png"))
    page.click("#img-submit")
    page.wait_for_selector(".image-preview img", timeout=150000)
    page.wait_for_function("() => !document.querySelector('.modal-overlay')", timeout=10000)
    page.wait_for_timeout(500)
    img_path = proj_dir / "circle.png"
    assert_true(img_path.is_file() and img_path.stat().st_size > 10000, f"изображение сохранено на диск ({img_path.stat().st_size if img_path.exists() else 0} байт)")
    assert_true(img_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "файл является PNG")
    assert_true(page.locator(".image-preview img").count() == 1, "изображение открыто в предпросмотре")
    toasts_text = page.inner_text("#toasts")
    assert_true("Изображение сохранено" in toasts_text, "уведомление о сохранении изображения показано")
    print("  toast:", " ".join(toasts_text.split())[:220])
    page.screenshot(path=str(SHOTS / "10_projects_image.png"))

    # Экспорт ZIP (до записи .claude — проверим позже отдельно)
    with page.expect_download(timeout=30000) as dl_info:
        page.click('[data-toolbar="export"]')
    download = dl_info.value
    zip_path = SHOTS / "project_export.zip"
    download.save_as(str(zip_path))
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert_true("итог.py" in names and "circle.png" in names and "test.py" in names, "ZIP содержит созданные файлы")
    assert_true(all(not n.startswith(".claude") for n in names), "служебная папка .claude не попадает в ZIP")
    print("  zip entries:", names)

    # ------------------------------------------------------------------ overview
    step("7. Обзор: статистика, расходы, баланс")
    page.click('.nav-item[data-nav="overview"]')
    page.wait_for_selector("#overview-page")
    page.wait_for_function("() => document.querySelector('#overview-page').innerText.includes('Пополнить')", timeout=30000)
    page.wait_for_timeout(300)
    overview_text = page.inner_text("#overview-page")
    assert_true("deepseek-flash" in overview_text and "gpt-image-2" in overview_text, "на обзоре показаны доступные модели и генерация изображений")
    stats = page.locator(".stats-grid .stat-value").all_inner_texts()
    print("  stats:", stats)
    assert_true(int(stats[0].replace(" ", "").replace("\u00a0", "")) >= 2, "счётчик запросов к ИИ учитывает чат и изображение")
    assert_true(stats[2] != "—" and "$" in stats[2], "расходы рассчитаны")
    assert_true("Пополнить" in overview_text and re.search(r"\$\d+\.\d{2,6}", overview_text) is not None, "на обзоре показан живой баланс из API и ссылка «Пополнить»")
    assert_true("по данным ответа" not in overview_text, "баланс на обзоре берётся из GET /v1/balance, а не из заголовков ответа")
    assert_true(page.locator(".recent-item").count() >= 1, "в последних диалогах есть запись")
    page.screenshot(path=str(SHOTS / "11_overview_active.png"), full_page=True)

    # ------------------------------------------------------------------ balance
    step("8. Баланс: живой остаток, валидация суммы, пополнение через API, история")
    page.click('.nav-item[data-nav="balance"]')
    page.wait_for_selector("#balance-page .balance-card")
    page.wait_for_function("() => { const el = document.querySelector('#balance-value'); const t = el ? el.textContent.trim() : ''; return /^-?\\$\\d+\\.\\d+$/.test(t); }", timeout=30000)
    page.wait_for_selector("#topup-amount")
    bal_value = page.inner_text("#balance-value").strip()
    print("  live balance:", bal_value)
    assert_true(re.match(r"^-?\$\d+\.\d{6}$", bal_value) is not None, f"показан остаток в долларах с точностью API: {bal_value}")
    bal_card = page.inner_text(".balance-card")
    assert_true("Курс ЦБ:" in bal_card and "₽/$" in bal_card and "≈" in bal_card and "₽" in bal_card, "показаны курс ЦБ и справочная оценка остатка в рублях")
    assert_true("micro-USD" in bal_card and "Обновлено:" in bal_card, "показаны micro-USD и время обновления")
    assert_true("Кабинет Vopros API" in bal_card and "api.vopros-ii.ru/billing" in page.locator(".balance-card a", has_text="Кабинет Vopros API").get_attribute("href"), "есть ссылка на личный кабинет Vopros API")
    assert_true("Счетов пока нет" in page.inner_text("#balance-page"), "история счетов пуста до первой операции")
    assert_true("оплата через СБП" in page.inner_text("#balance-page").lower() or "Оплата через СБП" in page.inner_text("#balance-page"), "описан способ оплаты через СБП")
    assert_true(KEY not in page.content(), "API-ключ отсутствует в DOM страницы баланса")
    page.screenshot(path=str(SHOTS / "12_balance.png"), full_page=True)

    # Быстрый выбор суммы и подсказка о курсе
    page.click('.topup-chip[data-amount="500"]')
    assert_true(page.input_value("#topup-amount") == "500", "кнопка быстрого выбора подставляет сумму 500 ₽")
    preview = page.inner_text("#topup-preview")
    assert_true("По текущему курсу" in preview and "₽/$" in preview and "примерно $" in preview, f"подсказка показывает примерный расчёт по курсу: {preview[:90]!r}")
    # Некорректные суммы: ошибка на клиенте, запрос к серверу не уходит
    topup_requests = []
    page.route("**/api/balance/topup", lambda route: topup_requests.append(json.loads(route.request.post_data or "{}")))
    page.fill("#topup-amount", "299")
    page.click("#topup-submit")
    page.wait_for_timeout(200)
    topup_err = page.inner_text("#topup-error")
    assert_true("от 300 до 10 000" in topup_err, f"сумма 299 ₽ отклонена с подсказкой: {topup_err!r}")
    page.fill("#topup-amount", "1000.123")
    page.click("#topup-submit")
    page.wait_for_timeout(200)
    assert_true("до копеек" in page.inner_text("#topup-error"), "три знака после запятой отклоняются с пояснением")
    page.fill("#topup-amount", "abc")
    page.click("#topup-submit")
    page.wait_for_timeout(200)
    assert_true("должна быть числом" in page.inner_text("#topup-error"), "нечисловая сумма отклоняется с пояснением")
    assert_true(topup_requests == [], "при некорректной сумме запрос к API не отправляется")
    assert_true(page.locator("#payment-result").count() == 0, "счёт при некорректной сумме не создаётся")
    page.unroute("**/api/balance/topup")

    # Валидная сумма: перехватываем ответ, чтобы не создавать реальный счёт в аккаунте
    fake_payment = {
        "id": "pay_e2e_0001", "status": "pending", "currency": "RUB",
        "amount_rub": 1000.0, "amount_rub_kopecks": 100000, "credit_currency": "USD",
        "amount_usd": 11.9839, "usd_micro": 11983900, "fx_rate": 83.4458,
        "payment_url": "https://payment.platega.example/e2e-invoice",
        "provider_tx_id": "tx_e2e_0001", "created_at": "2026-12-21T12:00:00+00:00", "saved_at": "2026-12-21T12:00:00.000Z",
    }
    def handle_topup(route):
        topup_requests.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=201, content_type="application/json; charset=utf-8", body=json.dumps({"payment": fake_payment, "payments": [fake_payment]}, ensure_ascii=False))
    page.route("**/api/balance/topup", handle_topup)
    page.fill("#topup-amount", "1000")
    page.click("#topup-submit")
    page.wait_for_selector("#payment-result", timeout=10000)
    assert_true(topup_requests == [{"amount_rub": 1000}], f"на сервер ушло тело {{'amount_rub': 1000}}: {topup_requests}")
    result_text = page.inner_text("#payment-result")
    result_norm = result_text.replace("\u00a0", " ")
    assert_true("Счёт на пополнение создан" in result_norm and "Ожидает оплаты" in result_norm, "показан результат создания счёта и его статус")
    assert_true("1 000,00 ₽" in result_norm and "$11.98" in result_norm and "83,4458 ₽/$" in result_norm, "показаны сумма к оплате, зачисление в USD и курс из счёта")
    assert_true("pay_e2e_0001" in result_norm and "tx_e2e_0001" in result_norm, "показаны ID счёта и транзакция")
    pay_link = page.locator("#payment-result a.btn-primary")
    assert_true(pay_link.count() == 1 and pay_link.get_attribute("href") == fake_payment["payment_url"], "кнопка «Перейти к оплате» ведёт на payment_url из API")
    assert_true(pay_link.get_attribute("target") == "_blank" and "noopener" in (pay_link.get_attribute("rel") or ""), "ссылка на оплату открывается в новой вкладке безопасно")
    history_text = page.inner_text(".payments-list").replace("\u00a0", " ")
    assert_true("1 000,00 ₽" in history_text and "Ожидает оплаты" in history_text, "созданный счёт появился в истории счетов")
    assert_true(KEY not in page.content(), "API-ключ отсутствует в DOM после создания счёта")
    page.screenshot(path=str(SHOTS / "13_balance_topup.png"), full_page=True)
    # Копирование ссылки на оплату
    page.click('[data-balance-action="copy-pay-url"]')
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('скопирована')", timeout=5000)
    clip_pay = page.evaluate("navigator.clipboard.readText()")
    assert_true(clip_pay == fake_payment["payment_url"], "кнопка «Скопировать ссылку» копирует payment_url")
    # «Проверить зачисление» → реальный GET /api/balance
    page.click('#payment-result [data-balance-action="refresh"]')
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('Баланс обновлён')", timeout=30000)
    page.wait_for_timeout(300)
    assert_true(page.locator("#payment-result").count() == 1 and "pay_e2e_0001" in page.inner_text("#payment-result"), "результат счёта остаётся на экране после обновления баланса")
    bal_value2 = page.inner_text("#balance-value").strip()
    assert_true(re.match(r"^-?\$\d+\.\d{6}$", bal_value2) is not None, f"после обновления баланс снова показан числом: {bal_value2}")

    # Ошибка создания счёта: сообщение в форме, прежний результат не теряется
    def handle_topup_fail(route):
        route.fulfill(status=502, content_type="application/json; charset=utf-8", body=json.dumps({"error": {"message": "Шлюз или провайдер временно недоступен (HTTP 502). Повторите попытку позже. Ответ шлюза: Platega unavailable", "code": "upstream_unavailable"}}, ensure_ascii=False))
    page.unroute("**/api/balance/topup", handle_topup)
    page.route("**/api/balance/topup", handle_topup_fail)
    page.fill("#topup-amount", "700")
    page.click("#topup-submit")
    page.wait_for_function("() => document.querySelector('#topup-error').textContent.includes('Platega unavailable')", timeout=10000)
    assert_true("временно недоступен" in page.inner_text("#topup-error"), "ошибка шлюза показывается в форме создания счёта")
    assert_true(page.locator("#payment-result").count() == 1, "при ошибке нового счёта прежний результат не пропадает")
    assert_true(page.input_value("#topup-amount") == "700", "сумма, на которой произошла ошибка, сохраняется в поле")
    page.screenshot(path=str(SHOTS / "13b_balance_topup_error.png"), full_page=True)
    page.unroute("**/api/balance/topup", handle_topup_fail)
    # Счёт и баланс не содержат ключ в ответах сети
    assert_true(KEY not in page.content(), "API-ключ не появился в DOM страницы баланса после операций")

    # ------------------------------------------------------------------ claude
    step("9. Claude Code: статус, локальный мост, запись настроек в проект")
    page.click('.nav-item[data-nav="claude"]')
    page.wait_for_selector(".agent-status")
    page.wait_for_timeout(500)
    claude_text = page.inner_text("#view")
    assert_true("Claude Code в комплекте" in claude_text and "Портативный" in claude_text, "страница показывает портативный Claude Code из комплекта")
    assert_true("claude.exe" in claude_text and re.search(r"2\.1\.\d+", claude_text) is not None, "показаны путь и версия встроенного Claude Code (2.1.x)")
    assert_true("claude.ai/install.ps1" not in claude_text, "нерабочая команда установки claude.ai больше не показывается")
    assert_true("npm install -g @anthropic-ai/claude-code" not in claude_text, "ручная установка через npm не предлагается, когда CLI уже в комплекте")
    assert_true("Устанавливать ничего не нужно" in claude_text, "интерфейс объясняет, что устанавливать Claude Code не нужно")
    assert_true(page.locator("#claude-launch-btn").count() == 1 and not page.locator("#claude-launch-btn").is_disabled(), "кнопка «Запустить Claude Code» активна без установки CLI")
    assert_true(page.locator(".kv-row", has_text="CLI").count() == 1 and "в комплекте" in page.locator(".kv-row", has_text="CLI").inner_text(), "в таблице подключения указано «CLI в комплекте»")
    env_text = page.inner_text(".env-preview")
    print("  env preview:", env_text.replace("\n", " | ")[:260])
    assert_true(f"ANTHROPIC_BASE_URL=http://127.0.0.1:{PORT}" in env_text, "ANTHROPIC_BASE_URL указывает на локальный мост")
    assert_true("ANTHROPIC_MODEL=deepseek-flash" in env_text, "ANTHROPIC_MODEL=deepseek-flash")
    assert_true("ANTHROPIC_AUTH_TOKEN=••••••" in env_text, "токен моста замаскирован в интерфейсе")
    html = page.content()
    assert_true(KEY not in html, "реальный API-ключ отсутствует в DOM страницы Claude Code")
    assert_true(cfg["bridge_token"] not in html, "токен моста не выводится в DOM полностью")
    page.screenshot(path=str(SHOTS / "14_claude.png"), full_page=True)
    # Запись .claude/settings.local.json
    page.click("#claude-write-settings-btn")
    page.wait_for_selector("#modal-confirm")
    page.screenshot(path=str(SHOTS / "15_claude_write_confirm.png"))
    page.click("#modal-confirm")
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('Настройки записаны')")
    settings_file = proj_dir / ".claude" / "settings.local.json"
    assert_true(settings_file.is_file(), ".claude/settings.local.json создан в проекте")
    sdata = json.loads(settings_file.read_text(encoding="utf-8"))
    senv = sdata.get("env", {})
    assert_true(senv.get("ANTHROPIC_BASE_URL") == f"http://127.0.0.1:{PORT}", "в файле проекта верный ANTHROPIC_BASE_URL")
    assert_true(senv.get("ANTHROPIC_AUTH_TOKEN") == cfg["bridge_token"], "в файле проекта токен локального моста")
    assert_true(KEY not in settings_file.read_text(encoding="utf-8"), "ключ Vopros API не записан в файл проекта")
    # .claude не отображается в дереве проектов
    page.click('.nav-item[data-nav="projects"]')
    page.wait_for_selector(".projects-layout")
    page.wait_for_timeout(500)
    assert_true(".claude" not in page.inner_text("#file-tree"), "служебная папка .claude скрыта из дерева проекта")

    # ------------------------------------------------------------------ settings
    step("10. Настройки: форма, проверка подключения, отсутствие утечки ключа")
    page.click('.nav-item[data-nav="settings"]')
    page.wait_for_selector("#settings-form")
    assert_true(page.locator("#f-api-key").input_value() == "", "поле ключа пустое — сохранённый ключ не возвращается в браузер")
    assert_true(page.locator("#f-key-clear").count() == 1 and "Ключ сохранён" in page.inner_text("#settings-form"), "показан статус «Ключ сохранён»")
    assert_true(KEY not in page.content(), "API-ключ отсутствует в DOM настроек")
    page.screenshot(path=str(SHOTS / "16_settings.png"), full_page=True)
    page.click("#test-connection-btn")
    page.wait_for_selector("#test-result.ok", timeout=30000)
    result_text = page.inner_text("#test-result")
    print("  test result:", " ".join(result_text.split())[:220])
    assert_true("Подключение работает" in result_text, "проверка подключения к Vopros API успешна")
    page.screenshot(path=str(SHOTS / "17_settings_test.png"), full_page=True)
    # Проверяем, что сохранение без изменений не ломает ключ
    page.click("#save-settings-btn")
    page.wait_for_function("() => document.querySelector('#toasts').textContent.includes('Настройки сохранены')", timeout=15000)
    cfg2 = json.loads((DATA / "config.json").read_text(encoding="utf-8"))
    assert_true(cfg2.get("api_key") == KEY, "ключ сохранился после повторного сохранения настроек")
    assert_true(cfg2.get("bridge_token") == cfg["bridge_token"], "токен моста не изменился")

    # ------------------------------------------------------------------ dark theme
    step("11. Тёмная тема")
    page.wait_for_timeout(400)
    page.click("#theme-toggle")
    assert_true(page.evaluate("document.documentElement.dataset.theme") == "dark", "тёмная тема включена")
    page.click('.nav-item[data-nav="overview"]')
    page.wait_for_selector("#overview-page")
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "18_overview_dark.png"), full_page=True)
    page.click('.nav-item[data-nav="settings"]')
    page.wait_for_selector("#settings-form")
    page.screenshot(path=str(SHOTS / "19_settings_dark.png"), full_page=True)
    page.click('.nav-item[data-nav="balance"]')
    page.wait_for_selector("#balance-page .balance-card")
    page.wait_for_function("() => { const el = document.querySelector('#balance-value'); const t = el ? el.textContent.trim() : ''; return /^-?\\$\\d+\\.\\d+$/.test(t); }", timeout=30000)
    page.wait_for_timeout(300)
    page.screenshot(path=str(SHOTS / "20_balance_dark.png"), full_page=True)
    assert_true(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "страница баланса в тёмной теме без горизонтальной прокрутки")
    page.click("#theme-toggle")

    # ------------------------------------------------------------------ mobile
    step("12. Мобильная версия (390×844)")
    mob = browser.new_context(viewport={"width": 390, "height": 844}, locale="ru-RU", device_scale_factor=2, is_mobile=True, has_touch=True)
    mp = mob.new_page()
    mp.set_default_timeout(20000)
    mob_errors = []
    mp.on("pageerror", lambda e: mob_errors.append(str(e)))
    mp.goto(BASE + "/#/overview", wait_until="domcontentloaded")
    mp.wait_for_selector("#overview-page")
    mp.wait_for_timeout(500)
    assert_true(mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "обзор на мобильном без горизонтальной прокрутки")
    mp.screenshot(path=str(SHOTS / "21_mobile_overview.png"), full_page=True)
    mp.click("#menu-toggle")
    mp.wait_for_timeout(350)
    mp.screenshot(path=str(SHOTS / "22_mobile_sidebar.png"))
    mp.click('.nav-item[data-nav="balance"]')
    mp.wait_for_selector("#balance-page .balance-card", timeout=30000)
    mp.wait_for_function("() => { const el = document.querySelector('#balance-value'); const t = el ? el.textContent.trim() : ''; return /^-?\\$\\d+\\.\\d+$/.test(t); }", timeout=30000)
    mp.wait_for_timeout(400)
    assert_true(mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "баланс на мобильном без горизонтальной прокрутки")
    mp.screenshot(path=str(SHOTS / "23_mobile_balance.png"), full_page=True)
    mp.click("#menu-toggle")
    mp.wait_for_timeout(300)
    mp.click('.nav-item[data-nav="chat"]')
    mp.wait_for_timeout(500)
    mp.wait_for_selector(".conv-item")
    mp.click("#chat-list-toggle")
    mp.wait_for_timeout(350)
    mp.screenshot(path=str(SHOTS / "24_mobile_chat_list.png"))
    mp.locator(".conv-item").first.click()
    mp.wait_for_selector(".msg.assistant .md")
    mp.wait_for_timeout(500)
    assert_true(mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "чат на мобильном без горизонтальной прокрутки")
    mp.screenshot(path=str(SHOTS / "25_mobile_chat.png"))
    mp.click("#menu-toggle")
    mp.wait_for_timeout(300)
    mp.click('.nav-item[data-nav="projects"]')
    mp.wait_for_selector(".projects-layout")
    mp.wait_for_timeout(600)
    assert_true(mp.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "проекты на мобильном без горизонтальной прокрутки")
    mp.click('.tree-row[data-path="README.md"]')
    mp.wait_for_selector("#code-editor")
    mp.wait_for_timeout(300)
    mp.screenshot(path=str(SHOTS / "26_mobile_projects.png"))
    assert_true(not mob_errors, "на мобильной версии нет JS-ошибок")
    mob.close()

    # ------------------------------------------------------------------ final checks
    step("13. Итоговые проверки")
    print("  server chat URL:", chat_url)
    print("  console warnings/errors:", console_logs[:10])
    print("  page errors:", page_errors)
    assert_true(not page_errors, "нет необработанных JS-ошибок на страницах")
    assert_true(KEY not in json.dumps(console_logs, ensure_ascii=False), "ключ не попадал в консоль браузера")
    browser.close()
    print("\nALL UI E2E CHECKS PASSED")
