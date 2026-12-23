"""Автотесты API баланса и пополнения (на мок-шлюзе, без реальной сети).

Запуск: python tests/test_balance_api.py
"""

import json
import os
import re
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


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print("  OK:", msg)
    else:
        FAIL.append(msg)
        print("  FAIL:", msg)


def section(title):
    print("\n=== " + title + " ===")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def http(base, method, path, body=None, token=None, origin=None, timeout=30, raw_headers=None):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-AIWS-Token"] = token
    if origin:
        headers["Origin"] = origin
    for k, v in (raw_headers or {}).items():
        headers[k] = v
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
            ctype = resp.headers.get("Content-Type", "")
            payload = json.loads(text) if "json" in ctype and text else text
            return resp.status, payload, text
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(text)
        except Exception:
            payload = None
        return exc.code, payload, text


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_no_redirect(base, path, host=None):
    headers = {}
    if host:
        headers["Host"] = host
    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def err_code(payload):
    return ((payload or {}).get("error") or {}).get("code")


def err_message(payload):
    return ((payload or {}).get("error") or {}).get("message") or ""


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


def run_unit_checks():
    section("0. Модульные проверки: normalize_balance, normalize_payment, parse_amount_rub")
    from errors import AppError
    from providers.balance import normalize_balance, normalize_payment, parse_amount_rub
    from providers.base import ProviderError

    b = normalize_balance({
        "object": "balance", "user_id": 15, "username": "client", "currency": "USD",
        "balance_micro_usd": -500000, "balance_usd": "-0.500000", "fx_rate": None, "balance_rub_estimate": None,
    })
    check(b["balance_usd"] == -0.5 and b["balance_micro_usd"] == -500000, "отрицательный баланс сохраняется")
    check(b["balance_usd_exact"] == "-0.500000" and b["fx_rate"] is None and b["balance_rub_estimate"] is None, "null-курс и точная строка баланса")
    b2 = normalize_balance({"object": "balance", "balance_micro_usd": 890500})
    check(abs(b2["balance_usd"] - 0.8905) < 1e-9, "balance_usd вычисляется из micro-USD, если строки нет")
    b3 = normalize_balance({"object": "balance", "balance_usd": "1.25", "fx_rate": "83,5"})
    check(b3["balance_micro_usd"] == 1250000 and b3["fx_rate"] == 83.5, "micro-USD вычисляется из balance_usd; запятая в курсе")
    try:
        normalize_balance([])
        check(False, "normalize_balance отвергает не-объект")
    except ProviderError:
        check(True, "normalize_balance отвергает не-объект")

    p = normalize_payment({
        "id": "p1", "status": "pending", "amount_rub": "1000.50", "amount_usd": "11.993100",
        "fx_rate": "83.3782", "payment_url": "https://pay.example/x", "usd_micro": 11993100,
    })
    check(p["amount_rub"] == 1000.5 and p["amount_rub_kopecks"] == 100050, "normalize_payment: рубли и копейки")
    check(p["amount_usd"] == 11.9931 and p["usd_micro"] == 11993100, "normalize_payment: доллары и micro-USD")

    good = [300, 10000, 300.0, 1000.5, "300", "10000", "500,50", "1 000.25", "1000.50", " 999 "]
    for v in good:
        amount = parse_amount_rub(v)
        check(str(amount) not in ("", "None"), f"parse_amount_rub принимает {v!r} → {amount}")
    bad = [None, True, False, "", "  ", "abc", 299, 299.99, 10000.01, 1000.123, "1000.999", "1e5", "nan", "Infinity", [], {}]
    for v in bad:
        try:
            parse_amount_rub(v)
            check(False, f"parse_amount_rub отвергает {v!r}")
        except AppError as exc:
            check(exc.status == 400 and bool(exc.message), f"parse_amount_rub отвергает {v!r}: {exc.message}")


def run_api_checks():
    upstream = MockUpstream().start()
    state = upstream.state
    tmp = tempfile.mkdtemp(prefix="aiws_balance_test_")
    data_dir = Path(tmp) / "data"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = Path(tmp) / "srv_out.txt"
    err_path = Path(tmp) / "srv_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    env.pop("VOPROS_API_KEY", None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
    )
    all_texts = []
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился: " + err_path.read_text(encoding="utf-8", errors="replace")[-1500:])

        status, _, html = http(base, "GET", "/")
        m = re.search(r'<meta name="aiws-token" content="([^"]+)"', html)
        token = m.group(1) if m else ""
        check(status == 200 and bool(token), "главная страница отдаёт локальный токен")
        auth = token

        def api(method, path, body=None, use_token=True, origin=None):
            st, payload, text = http(base, method, path, body=body, token=auth if use_token else None, origin=origin)
            all_texts.append(text)
            return st, payload

        section("1. До настройки ключа баланс недоступен")
        st, boot = api("GET", "/api/bootstrap")
        check(st == 200 and boot.get("onboarding_required") is True, "первый запуск: мастер настройки обязателен")
        st, payload = api("GET", "/api/balance")
        check(st == 400 and err_code(payload) == "not_configured", f"GET /api/balance без ключа → 400 not_configured ({err_code(payload)})")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000})
        check(st == 400 and err_code(payload) == "not_configured", "POST /api/balance/topup без ключа → 400 not_configured")
        check(not any("/v1/balance" in r["path"] for r in state.requests), "без ключа запросы к шлюзу не уходят")

        section("2. Настройка ключа и base_url (мок-шлюз)")
        st, payload = api("PUT", "/api/settings", {"api_key": KEY, "provider": "vopros", "base_url": upstream.url})
        check(st == 200 and payload["status"]["configured"] is True, "PUT /api/settings сохраняет ключ и базовый URL")
        check(KEY not in json.dumps(payload, ensure_ascii=False), "ответ сохранения настроек не содержит ключ")

        section("3. GET /api/balance — реальный остаток через GET /v1/balance")
        st, payload = api("GET", "/api/balance")
        bal = (payload or {}).get("balance") or {}
        check(st == 200 and bal.get("balance_usd") == 12.345678, f"баланс получен: {bal.get('balance_usd')}")
        check(bal.get("balance_micro_usd") == 12345678 and bal.get("balance_usd_exact") == "12.345678", "micro-USD и точная строка баланса")
        check(bal.get("fx_rate") == 83.4458 and bal.get("balance_rub_estimate") == 73.01, "курс ЦБ и оценка в рублях переданы")
        check(bal.get("username") == "client" and bal.get("user_id") == 15, "логин и ID клиента переданы")
        check(payload.get("fetched_at") and payload.get("payments") == [], "в ответе есть fetched_at и пустая история счетов")
        req = [r for r in state.requests if r["path"] == "/v1/balance"]
        check(len(req) == 1 and req[0]["method"] == "GET", "к шлюзу ушёл ровно один GET /v1/balance")
        check(req[0]["headers"].get("Authorization") == "Bearer " + KEY, "ключ передан в заголовке Authorization: Bearer")
        check(KEY not in json.dumps(payload, ensure_ascii=False), "ответ баланса не содержит API-ключ")

        st, stats = api("GET", "/api/stats")
        s = (stats or {}).get("stats") or {}
        check(st == 200 and s.get("last_balance_usd") == 12.345678, "stats.last_balance_usd обновлён из /v1/balance")
        check(s.get("balance_checked_at") == payload.get("fetched_at"), "stats.balance_checked_at = fetched_at")

        section("4. Отрицательный и нулевой баланс")
        state.balance_usd = "-0.250000"
        state.balance_micro = -250000
        st, payload = api("GET", "/api/balance")
        check(st == 200 and payload["balance"]["balance_usd"] == -0.25 and payload["balance"]["balance_micro_usd"] == -250000, "отрицательный баланс отдаётся без ошибки")
        state.balance_usd = "0.000000"
        state.balance_micro = 0
        st, payload = api("GET", "/api/balance")
        check(st == 200 and payload["balance"]["balance_usd"] == 0.0, "нулевой баланс отдаётся без ошибки")
        state.balance_usd = "12.345678"
        state.balance_micro = 12345678

        section("5. Валидация пополнения (локально, без запросов к шлюзу)")
        before = len(state.requests)
        cases = [
            ({}, "пустое тело"),
            ({"amount_rub": None}, "null"),
            ({"amount_rub": 299}, "299 ₽"),
            ({"amount_rub": 299.99}, "299.99 ₽"),
            ({"amount_rub": 10000.01}, "10000.01 ₽"),
            ({"amount_rub": 1000.123}, "три знака после запятой"),
            ({"amount_rub": "abc"}, "не число"),
            ({"amount_rub": True}, "bool"),
            ({"amount_rub": -500}, "отрицательная сумма"),
            ({"amount_rub": 1000, "currency": "USD"}, "валюта USD"),
            ({"amount_rub": 1000, "currency": "EUR"}, "валюта EUR"),
        ]
        for body, label in cases:
            st, payload = api("POST", "/api/balance/topup", body)
            check(st == 400 and err_code(payload) == "error" and bool(err_message(payload)), f"отклонено: {label} → {err_message(payload)}")
        check(len(state.requests) == before, "при ошибках валидации запрос к шлюзу не отправляется")

        section("6. POST /api/balance/topup — создание счёта")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000})
        pay = (payload or {}).get("payment") or {}
        check(st == 201 and pay.get("id") == "pay_test_001", "счёт создан, HTTP 201")
        check(pay.get("status") == "pending" and pay.get("amount_rub") == 1000.0 and pay.get("amount_rub_kopecks") == 100000, "поля счёта: статус, рубли, копейки")
        check(abs(pay.get("amount_usd", 0) - round(1000 / 83.4458, 6)) < 1e-6 and pay.get("usd_micro", 0) > 0, "сумма зачисления в USD и micro-USD")
        check(pay.get("fx_rate") == 83.4458 and pay.get("payment_url", "").startswith("https://payment.platega."), "курс и ссылка на оплату переданы")
        check(pay.get("provider_tx_id") == "tx_test_1" and pay.get("created_at"), "транзакция и дата создания переданы")
        check(len(payload.get("payments") or []) == 1, "счёт попал в историю")
        req = [r for r in state.requests if r["path"] == "/v1/balance/topup"]
        check(len(req) == 1 and req[0]["method"] == "POST", "к шлюзу ушёл POST /v1/balance/topup")
        local_return = f"http://127.0.0.1:{port}/pay/return"
        local_fail = f"http://127.0.0.1:{port}/pay/fail"
        expected_body = {"amount_rub": 1000.0, "return_url": local_return, "fail_url": local_fail}
        check(req[0]["body"] == expected_body, f"тело запроса к шлюзу: {req[0]['body']}")
        check(state.topup_return_urls[-1] == {"return_url": local_return, "fail_url": local_fail}, "return_url и fail_url указывают на фактический порт рабочего места")
        check(req[0]["headers"].get("Authorization") == "Bearer " + KEY, "ключ передан при создании счёта")
        check(KEY not in json.dumps(payload, ensure_ascii=False), "ответ пополнения не содержит API-ключ")
        bal_after = [r for r in state.requests if r["path"] == "/v1/balance"]
        check(len(bal_after) == 3, "создание счёта не вызывает GET /v1/balance (баланс не меняется)")

        st, payload2 = api("POST", "/api/balance/topup", {"amount_rub": "500,50", "currency": "RUB"})
        pay2 = (payload2 or {}).get("payment") or {}
        check(st == 201 and pay2.get("amount_rub") == 500.5 and pay2.get("amount_rub_kopecks") == 50050, "сумма строкой с запятой и копейками (500,50 ₽)")
        check(pay2.get("id") == "pay_test_002" and pay2.get("id") != pay.get("id"), "каждый счёт получает свой ID")
        req = [r for r in state.requests if r["path"] == "/v1/balance/topup"]
        check(req[-1]["body"] == {"amount_rub": 500.5, "return_url": local_return, "fail_url": local_fail}, f"в шлюз ушло число 500.5 и локальные URL возврата: {req[-1]['body']}")
        check(len(payload2.get("payments") or []) == 2 and payload2["payments"][0]["amount_rub"] == 500.5, "новый счёт первый в истории")
        st, p3 = api("POST", "/api/balance/topup", {"amount_rub": 300})
        check(st == 201 and p3["payment"]["amount_rub"] == 300.0, "минимальная сумма 300 ₽ принимается")
        st, p4 = api("POST", "/api/balance/topup", {"amount_rub": 10000})
        check(st == 201 and p4["payment"]["amount_rub"] == 10000.0, "максимальная сумма 10 000 ₽ принимается")
        st, p_inj = api("POST", "/api/balance/topup", {
            "amount_rub": 300,
            "return_url": "https://evil.example/pay",
            "fail_url": "http://evil.example/fail",
        })
        body_inj = [r for r in state.requests if r["path"] == "/v1/balance/topup"][-1]["body"]
        check(st == 201 and body_inj == {"amount_rub": 300.0, "return_url": local_return, "fail_url": local_fail}, "клиент не может подменить return_url/fail_url в запросе к шлюзу")

        section("7. Статус review и ошибки шлюза")
        state.topup_status = "review"
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 750})
        check(st == 201 and payload["payment"]["status"] == "review", "статус review сохраняется в ответе и истории")
        state.topup_status = "pending"
        n_pay = len(payload.get("payments") or [])
        state.topup_fail = True
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000})
        check(st == 502 and "Platega unavailable" in err_message(payload), f"ошибка шлюза 502 пробрасывается с текстом: {err_message(payload)[:110]}")
        check(KEY not in json.dumps(payload, ensure_ascii=False), "ответ с ошибкой не содержит API-ключ")
        state.topup_fail = False
        st, payload = api("GET", "/api/payments")
        check(st == 200 and len(payload.get("payments") or []) == n_pay, f"неудачная попытка не добавила счёт в историю ({n_pay})")
        check(payload["payments"][0]["status"] == "review", "история отсортирована: свежий счёт первым")

        section("8. Ошибка авторизации шлюза и смена ключа")
        st, payload = api("PUT", "/api/settings", {"api_key": "sk-test-wrong-key"})
        check(st == 200, "ключ изменён на неверный")
        st, payload = api("GET", "/api/balance")
        check(st == 502 and err_code(payload) == "auth_error", f"401 шлюза → понятная ошибка auth_error (HTTP {st})")
        check("401" in err_message(payload) and "API-ключ" in err_message(payload), f"сообщение подсказывает проверить ключ: {err_message(payload)[:90]}")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000})
        check(st == 502 and err_code(payload) == "auth_error", "401 шлюза при пополнении → auth_error")
        check(KEY not in json.dumps(payload, ensure_ascii=False), "ошибка не раскрывает ключ")
        st, payload = api("PUT", "/api/settings", {"api_key": KEY})
        check(st == 200, "вернули правильный ключ")
        st, payload = api("GET", "/api/balance")
        check(st == 200 and payload["balance"]["balance_usd"] == 12.345678, "баланс снова доступен")

        section("9. Демо-режим: баланс недоступен")
        st, payload = api("PUT", "/api/settings", {"provider": "demo"})
        check(st == 200 and payload["status"]["demo"] is True, "включён демо-режим")
        before = len(state.requests)
        st, payload = api("GET", "/api/balance")
        check(st == 400 and err_code(payload) == "not_supported", "в демо-режиме GET /api/balance → 400 not_supported")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000})
        check(st == 400 and err_code(payload) == "not_supported", "в демо-режиме пополнение → 400 not_supported")
        check(len(state.requests) == before, "в демо-режиме запросы к шлюзу не уходят")
        st, payload = api("PUT", "/api/settings", {"provider": "vopros"})
        check(st == 200 and payload["status"]["configured"] is True, "возврат в режим Vopros API сохранённым ключом")
        st, payload = api("GET", "/api/balance")
        check(st == 200 and payload["balance"]["balance_usd"] == 12.345678, "после возврата баланс снова доступен")

        section("10. Защита API и отсутствие утечек ключа")
        st, payload = api("GET", "/api/balance", use_token=False)
        check(st == 401 and err_code(payload) == "unauthorized", "GET /api/balance без токена → 401")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000}, use_token=False)
        check(st == 401 and err_code(payload) == "unauthorized", "POST /api/balance/topup без токена → 401")
        st, payload = api("GET", "/api/balance", origin="http://evil.example")
        check(st == 403 and err_code(payload) == "forbidden_origin", "чужой Origin → 403 forbidden_origin")
        st, payload = api("POST", "/api/balance/topup", {"amount_rub": 1000}, origin="http://evil.example")
        check(st == 403 and err_code(payload) == "forbidden_origin", "POST с чужим Origin → 403")
        st, payload = api("GET", "/api/bootstrap")
        st2, payload2 = api("GET", "/api/settings")
        st3, payload3 = api("GET", "/api/stats")
        st4, payload4 = api("GET", "/api/payments")
        check(all(st_ == 200 for st_ in (st, st2, st3, st4)), "bootstrap/settings/stats/payments отвечают 200")
        for name, data in [("bootstrap", payload), ("settings", payload2), ("stats", payload3), ("payments", payload4)]:
            check(KEY not in json.dumps(data, ensure_ascii=False), f"{name} не содержит API-ключ")
        check(KEY not in "".join(all_texts), "ни один ответ API в этом прогоне не содержал API-ключ")
        check("sk-test-wrong-key" not in "".join(all_texts), "неверный ключ тоже не отражается в ответах")

        section("10b. Возврат из платёжной страницы: /pay/return и /pay/fail")
        before_upstream = len(state.requests)
        st, headers, body = http_no_redirect(base, "/pay/return?payment_id=pay_test_001&status=success")
        loc = headers.get("Location") or headers.get("location") or ""
        check(st == 302 and loc == "/#/balance?topup=success&payment_id=pay_test_001", f"/pay/return → 302 в UI: {st} {loc}")
        check(not any(k.lower() == "set-cookie" for k in headers.keys()), "редирект возврата не выставляет cookie и не требует входа")
        check(body == "", "редирект возврата не содержит тела и секретов")
        st, headers, _ = http_no_redirect(base, "/pay/fail?payment_id=pay_test_002&status=failed")
        loc = headers.get("Location") or headers.get("location") or ""
        check(st == 302 and loc == "/#/balance?topup=failed&payment_id=pay_test_002", f"/pay/fail → 302 в UI: {st} {loc}")
        st, headers, _ = http_no_redirect(base, "/pay/return?status=failed&payment_id=pay_test_003")
        loc = headers.get("Location") or ""
        check(st == 302 and loc == "/#/balance?topup=failed&payment_id=pay_test_003", "status=failed в /pay/return даёт failed")
        st, headers, _ = http_no_redirect(base, "/pay/return?payment_id=%3Cscript%3E%22x%22&status=weird")
        loc = headers.get("Location") or ""
        check(st == 302 and loc == "/#/balance?topup=success&payment_id=scriptx", f"payment_id очищается, неизвестный статус → success: {loc}")
        st, headers, _ = http_no_redirect(base, "/pay/fail")
        loc = headers.get("Location") or ""
        check(st == 302 and loc == "/#/balance?topup=failed", f"/pay/fail без параметров → failed: {loc}")
        st, headers, raw = http_no_redirect(base, "/pay/return", host="evil.example")
        check(st == 403 and "forbidden_host" in raw, "чужой Host на /pay/return → 403")
        check(len(state.requests) == before_upstream, "редиректы возврата не обращаются к шлюзу (баланс зачисляет только webhook)")

        section("11. Перезапуск сервера: история и последний баланс сохраняются")
        st, payload = api("GET", "/api/balance")
        seen = payload["balance"]["balance_usd"]
        seen_at = payload["fetched_at"]
        # мягко останавливаем сервер
        req = urllib.request.Request(base + "/api/shutdown", data=b"{}", headers={"X-AIWS-Token": auth, "Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass
        proc.wait(timeout=15)
        out_f.close()
        err_f.close()
        out_f = open(out_path, "a", encoding="utf-8")
        err_f = open(err_path, "a", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
            cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
        )
        check(wait_ping(base), "сервер перезапущен на том же порту и с теми же данными")
        st, _, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
        auth = token
        st, boot = api("GET", "/api/bootstrap")
        check(st == 200 and boot.get("onboarding_required") is False, "после перезапуска мастер не требуется")
        s = boot.get("stats") or {}
        check(s.get("last_balance_usd") == seen, f"stats.last_balance_usd сохранился ({s.get('last_balance_usd')})")
        check(s.get("balance_checked_at") == seen_at, "stats.balance_checked_at сохранился")
        st, payload = api("GET", "/api/payments")
        check(st == 200 and len(payload.get("payments") or []) == 6, f"история счетов сохранилась ({len(payload.get('payments') or [])})")

        out_f.flush()
        err_f.flush()
        logs = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(KEY not in logs and "sk-test-wrong-key" not in logs, "API-ключ не попал в логи сервера")
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера пуст (нет трейсбеков)")
        print("  data dir:", data_dir)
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


if __name__ == "__main__":
    run_unit_checks()
    run_api_checks()
    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        sys.exit(1)
