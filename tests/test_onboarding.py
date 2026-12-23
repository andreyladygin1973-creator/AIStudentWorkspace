"""Автотесты активации по коду (POST /v1/onboarding/redeem, мастер первого запуска).

Запуск: python tests/test_onboarding.py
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

CODE = "7K4M-9QRT-2XW8"
ONBOARDED_KEY = "sk-api-onboarded-key"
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


def http(base, method, path, body=None, token=None, origin=None, timeout=30):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-AIWS-Token"] = token
    if origin:
        headers["Origin"] = origin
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
    section("0. Модульные проверки redeem_invite (напрямую к мок-шлюзу)")
    from device_id import get_device_id
    from errors import AppError
    from providers.base import ProviderError
    from providers.onboarding import normalize_code, redeem_invite

    check(normalize_code("  7k4m   9qrt-2xw8  ") == "7k4m 9qrt-2xw8", "normalize_code убирает лишние пробелы, сохраняя код")
    dev1 = get_device_id()
    dev2 = get_device_id()
    check(re.fullmatch(r"[0-9a-f]{64}", dev1) is not None, "get_device_id возвращает SHA-256 (64 hex)")
    check(dev1 == dev2, "get_device_id стабилен между вызовами")
    up = MockUpstream().start()
    try:
        try:
            redeem_invite(up.url, "   ")
            check(False, "пустой код отклоняется локально")
        except AppError as exc:
            check(exc.status == 400 and exc.code == "missing_code", f"пустой код → 400 missing_code: {exc.code}")

        before = len(up.state.requests)
        res = redeem_invite(up.url, " 7k4m 9qrt-2xw8 ", name="  Иван   Петров ", device_name="PC-01", device_id="ab" * 32)
        check(len(up.state.requests) == before + 1, "ушёл ровно один POST на redeem")
        req = up.state.requests[-1]
        check(req["method"] == "POST" and req["path"] == "/v1/onboarding/redeem", "POST /v1/onboarding/redeem")
        check("Authorization" not in req["headers"] and "X-Api-Key" not in req["headers"], "запрос redeem не содержит API-ключ")
        check(req["body"].get("code") == "7k4m 9qrt-2xw8" and req["body"].get("name") == "Иван Петров" and req["body"].get("device_name") == "PC-01", f"тело redeem: {req['body']}")
        check(req["body"].get("device_id") == "ab" * 32, "device_id передаётся в теле redeem, если задан")
        check(res["api_key"] == ONBOARDED_KEY and res["onboarding"]["username"] == "ivan-petrov", "ответ redeem: ключ и username разобраны")
        check(res["onboarding"]["balance_usd"] == 1.0 and res["onboarding"]["balance_micro_usd"] == 1000000, "баланс из ответа redeem разобран")
        check(res["onboarding"]["invite"].get("id") == 5 and res["onboarding"]["invite"].get("label") == "7А информатика", "приглашение из ответа разобрано")
        check(res["onboarding"]["existing"] is False, "первая активация: existing=false")
        check(ONBOARDED_KEY not in json.dumps(res["onboarding"], ensure_ascii=False), "публичная часть onboarding не содержит ключ")

        res2 = redeem_invite(up.url, "7k4m 9qrt-2xw8", device_id="ab" * 32)
        check(res2["api_key"].startswith("sk-api-reissued-") and res2["onboarding"]["existing"] is True, "повторный redeem с тем же device_id: existing=true и новый ключ аккаунта")
        check(res2["onboarding"]["username"] == "ivan-petrov" and res2["onboarding"]["user_id"] == 123, "повторный redeem возвращает тот же аккаунт")
        up.state.onboarding_disabled = True
        try:
            redeem_invite(up.url, "NEW-CODE", device_id="cd" * 32)
            check(False, "403 отключённого аккаунта обрабатывается")
        except ProviderError as exc:
            check(exc.status == 403 and exc.code == "account_disabled", f"403 → account_disabled: {exc.status} {exc.code}")
            check("отключён" in exc.message.lower() and "преподавател" in exc.message.lower(), f"понятное сообщение 403: {exc.message[:90]}")
        up.state.onboarding_disabled = False
        try:
            redeem_invite(up.url, CODE)
            check(False, "повторный redeem того же одноразового кода без device_id отклонён")
        except ProviderError as exc:
            check(exc.status == 400 and exc.code == "invalid_grant", f"повторный код → 400 invalid_grant: {exc.code}")
            check("неверный" in exc.message.lower() or "исчерпан" in exc.message.lower(), f"понятное сообщение: {exc.message[:80]}")
        up.state.onboarding_rate_limited = True
        try:
            redeem_invite(up.url, CODE)
            check(False, "429 rate-limit обрабатывается")
        except ProviderError as exc:
            check(exc.status == 429 and exc.code == "rate_limited", f"429 → rate_limited: {exc.status} {exc.code}")
        up.state.onboarding_rate_limited = False
        up.state.onboarding_fail_500 = True
        try:
            redeem_invite(up.url, CODE)
            check(False, "500 шлюза обрабатывается")
        except ProviderError as exc:
            check(exc.status == 502 and exc.code == "upstream_unavailable", f"500 → 502 upstream_unavailable: {exc.status} {exc.code}")
    finally:
        up.stop()


def run_lock_checks():
    section("0b. Замок клиента: только Vopros API и демо, base_url и модели зафиксированы")
    from config import ConfigStore, VOPROS_BASE_URL, default_config, validate_and_merge
    from errors import AppError

    os.environ.pop("AIWS_ALLOW_CUSTOM_GATEWAY", None)
    base_cfg = default_config()
    check(base_cfg["base_url"] == VOPROS_BASE_URL and base_cfg["models"] == ["deepseek-flash"], "конфиг по умолчанию: Vopros API и deepseek-flash")
    for provider in ("openai", "anthropic", "custom"):
        try:
            validate_and_merge(base_cfg, {"provider": provider})
            check(False, f"сторонний провайдер {provider} отклонён")
        except AppError as exc:
            check(exc.status == 400 and exc.code == "provider_locked", f"провайдер {provider} отклонён: {exc.code}")
    try:
        validate_and_merge(base_cfg, {"base_url": "https://evil.example/v1"})
        check(False, "сторонний base_url отклонён")
    except AppError as exc:
        check(exc.status == 400 and exc.code == "gateway_locked", f"сторонний base_url отклонён: {exc.code}")
    locked = validate_and_merge(base_cfg, {
        "provider": "vopros",
        "base_url": VOPROS_BASE_URL,
        "models": ["evil-model"],
        "default_model": "evil-model",
        "claude_model": "evil-model",
        "auth_type": "none",
    })
    check(locked["base_url"] == VOPROS_BASE_URL, "base_url зафиксирован на https://api.vopros-ii.ru")
    check(locked["models"] == ["deepseek-flash"] and locked["default_model"] == "deepseek-flash" and locked["claude_model"] == "deepseek-flash", "модели зафиксированы на deepseek-flash")
    check(locked["auth_type"] == "bearer", "авторизация зафиксирована на bearer")
    demo = validate_and_merge(base_cfg, {"provider": "demo"})
    check(demo["provider"] == "demo" and demo["models"] == ["deepseek-flash"], "демо-режим разрешён и не затирает модели")
    tmp_cfg_dir = Path(tempfile.mkdtemp(prefix="aiws_cfg_"))
    try:
        cp = tmp_cfg_dir / "config.json"
        cp.write_text(json.dumps({
            "provider": "openai", "base_url": "https://evil.example", "api_key": "sk-evil", "setup_complete": True,
        }), encoding="utf-8")
        loaded = ConfigStore(cp).get()
        check(loaded["provider"] == "vopros" and loaded["base_url"] == VOPROS_BASE_URL, "старый конфиг со сторонним провайдером сбрасывается на Vopros API")
        check(loaded["api_key"] == "" and loaded["setup_complete"] is False and loaded["models"] == ["deepseek-flash"], "чужой ключ очищается, мастер предлагается заново")
    finally:
        shutil.rmtree(tmp_cfg_dir, ignore_errors=True)
    os.environ["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"
    dev_cfg = validate_and_merge(base_cfg, {"base_url": "http://127.0.0.1:9999", "models": ["mock-model"], "default_model": "mock-model"})
    check(dev_cfg["base_url"] == "http://127.0.0.1:9999" and dev_cfg["models"] == ["mock-model"] and dev_cfg["default_model"] == "mock-model", "dev-хук AIWS_ALLOW_CUSTOM_GATEWAY разрешает мок-шлюз")
    os.environ.pop("AIWS_ALLOW_CUSTOM_GATEWAY", None)


def run_server_checks():
    upstream = MockUpstream().start()
    state = upstream.state
    tmp = Path(tempfile.mkdtemp(prefix="aiws_onboarding_test_")).resolve()
    data_dir = tmp / "data"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = tmp / "srv_out.txt"
    err_path = tmp / "srv_err.txt"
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
        st, _, html = http(base, "GET", "/")
        m = re.search(r'<meta name="aiws-token" content="([^"]+)"', html)
        token = m.group(1) if m else ""
        check(st == 200 and bool(token), "главная страница отдаёт локальный токен")
        auth = token

        def api(method, path, body=None, use_token=True, origin=None):
            st_, payload_, text_ = http(base, method, path, body=body, token=auth if use_token else None, origin=origin)
            all_texts.append(text_)
            return st_, payload_

        section("1. До активации: мастер обязателен, ключа нет")
        st, boot = api("GET", "/api/bootstrap")
        check(st == 200 and boot.get("onboarding_required") is True, "первый запуск: мастер настройки обязателен")
        check(boot["status"]["configured"] is False and boot["settings"]["has_key"] is False, "ключ ещё не задан")
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url}, use_token=False)
        check(st == 401 and err_code(payload) == "unauthorized", "POST /api/onboarding/redeem без токена → 401")
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url}, origin="http://evil.example")
        check(st == 403 and err_code(payload) == "forbidden_origin", "POST /api/onboarding/redeem с чужим Origin → 403")

        section("2. Валидация кода и ошибки шлюза (ключ не сохраняется)")
        before = len(state.requests)
        st, payload = api("POST", "/api/onboarding/redeem", {"code": "   ", "base_url": upstream.url})
        check(st == 400 and err_code(payload) == "missing_code" and bool(err_message(payload)), "пустой код → 400 missing_code")
        check(len(state.requests) == before, "при пустом коде запрос к шлюзу не уходит")
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": "ftp://bad.example"})
        check(st == 400 and "Базовый URL" in err_message(payload), "некорректный base_url → 400")
        check(len(state.requests) == before, "при некорректном base_url запрос к шлюзу не уходит")
        st, payload = api("POST", "/api/onboarding/redeem", {"code": "BAD-CODE", "base_url": upstream.url})
        check(st == 400 and err_code(payload) == "invalid_grant", f"неверный код → 400 invalid_grant ({err_code(payload)})")
        check("Код активации неверный" in err_message(payload), f"понятное сообщение об ошибке кода: {err_message(payload)[:90]}")
        state.onboarding_rate_limited = True
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url})
        check(st == 429 and err_code(payload) == "rate_limited", f"лимит попыток → 429 rate_limited ({st} {err_code(payload)})")
        state.onboarding_rate_limited = False
        state.onboarding_fail_500 = True
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url})
        check(st == 502 and err_code(payload) == "upstream_unavailable", f"ошибка шлюза 500 → 502 upstream_unavailable ({st} {err_code(payload)})")
        state.onboarding_fail_500 = False
        check(onboarded_absent(data_dir), "после неудачных попыток api_key в config.json не записан")
        cfg_path = data_dir / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        check(cfg.get("api_key") == "" and cfg.get("setup_complete") is False, "настройки не изменились после ошибок")
        st, boot = api("GET", "/api/bootstrap")
        check(boot.get("onboarding_required") is True, "мастер по-прежнему обязателен")

        section("3. Успешная активация: ключ сохраняется на диск, в браузер не возвращается")
        st, payload, raw = http(base, "POST", "/api/onboarding/redeem", {
            "code": "7k4m-9qrt 2xw8",
            "name": "Иван Петров",
            "base_url": upstream.url,
        }, token=auth)
        all_texts.append(raw)
        check(st == 200 and payload.get("ok") is True, f"POST /api/onboarding/redeem → 200 ({st})")
        info = (payload or {}).get("onboarding") or {}
        check(info.get("username") == "ivan-petrov" and info.get("user_id") == 123, "ответ содержит username и user_id")
        check(info.get("balance_usd") == 1.0 and info.get("balance_micro_usd") == 1000000, "ответ содержит стартовый баланс")
        check((info.get("invite") or {}).get("label") == "7А информатика", "ответ содержит метку приглашения")
        check(ONBOARDED_KEY not in raw, "ответ активации НЕ содержит api_key")
        check(payload.get("onboarding_required") is False, "onboarding_required = false")
        check(payload["status"]["configured"] is True and payload["status"]["provider"] == "vopros", "статус: Vopros API настроен")
        check(payload["settings"]["has_key"] is True and payload["settings"]["onboarding_required"] is False, "публичные настройки: ключ сохранён")
        check(ONBOARDED_KEY not in json.dumps(payload.get("settings"), ensure_ascii=False), "settings не содержат ключ")
        last_req = [r for r in state.requests if r["path"] == "/v1/onboarding/redeem"][-1]
        check(last_req["body"].get("code") == "7k4m-9qrt 2xw8" and last_req["body"].get("name") == "Иван Петров", "в шлюз ушли код и имя")
        check(last_req["body"].get("device_name") == socket.gethostname(), f"device_name = имя компьютера: {last_req['body'].get('device_name')}")
        sent_device_id = last_req["body"].get("device_id") or ""
        check(re.fullmatch(r"[0-9a-f]{64}", sent_device_id) is not None, f"в шлюз ушёл device_id — SHA-256 (64 hex), без сырого MAC: {sent_device_id[:12]}…")
        from device_id import get_device_id
        check(sent_device_id == get_device_id(data_dir), "device_id стабилен для этого компьютера и data-каталога")
        check("Authorization" not in last_req["headers"], "при активации API-ключ в шлюз не передавался")

        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        check(cfg.get("api_key") == ONBOARDED_KEY, "api_key сохранён в data/config.json")
        check(cfg.get("provider") == "vopros" and cfg.get("base_url") == upstream.url, "provider=vopros и base_url сохранены")
        check(cfg.get("setup_complete") is True and cfg.get("auth_type") == "bearer", "setup_complete=true, auth_type=bearer")
        check("deepseek-flash" in (cfg.get("models") or []) and cfg.get("default_model") == "deepseek-flash" and cfg.get("claude_model") == "deepseek-flash", "модели deepseek-flash настроены для чата и Claude Code")

        st, boot = api("GET", "/api/bootstrap")
        check(st == 200 and boot.get("onboarding_required") is False, "bootstrap: мастер больше не требуется")
        check(ONBOARDED_KEY not in json.dumps(boot, ensure_ascii=False), "bootstrap не содержит ключ")
        check((boot.get("stats") or {}).get("last_balance_usd") == 1.0, "stats.last_balance_usd обновлён стартовым балансом")
        st, bal, raw_bal = http(base, "GET", "/api/balance", token=auth)
        all_texts.append(raw_bal)
        check(st == 200 and (bal.get("balance") or {}).get("balance_usd") == 1.0, "GET /api/balance работает с полученным ключом")
        bal_req = [r for r in state.requests if r["path"] == "/v1/balance"][-1]
        check(bal_req["headers"].get("Authorization") == "Bearer " + ONBOARDED_KEY, "в /v1/balance ушёл Authorization: Bearer <новый ключ>")
        check(ONBOARDED_KEY not in raw_bal, "ответ баланса не содержит ключ")

        section("4. Повторная активация с того же устройства: тот же аккаунт, новый ключ, без бонуса")
        st, payload, raw_repeat = http(base, "POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url}, token=auth)
        all_texts.append(raw_repeat)
        info2 = (payload or {}).get("onboarding") or {}
        check(st == 200 and info2.get("existing") is True, f"повторный redeem с device_id → 200 existing=true ({st})")
        check(info2.get("user_id") == 123 and info2.get("username") == "ivan-petrov" and info2.get("balance_usd") == 1.0, "вернулся тот же аккаунт и тот же баланс (без повторного бонуса)")
        check("sk-api-reissued-1" not in raw_repeat, "ответ повторной активации не содержит новый api_key")
        cfg2 = json.loads(cfg_path.read_text(encoding="utf-8"))
        check(cfg2.get("api_key") == "sk-api-reissued-1", "новый ключ сохранён в data/config.json")
        check(ONBOARDED_KEY in state.valid_keys and "sk-api-reissued-1" in state.valid_keys, "прежний ключ аккаунта остался активным")
        st, boot = api("GET", "/api/bootstrap")
        check(st == 200 and boot.get("onboarding_required") is False, "после повторной активации мастер не требуется")

        section("4b. Отключённый аккаунт устройства: 403 и понятное сообщение")
        state.onboarding_disabled = True
        st, payload = api("POST", "/api/onboarding/redeem", {"code": CODE, "base_url": upstream.url})
        state.onboarding_disabled = False
        check(st == 403 and err_code(payload) == "account_disabled", f"403 от шлюза → 403 account_disabled ({st} {err_code(payload)})")
        check("отключён" in err_message(payload) and "преподавател" in err_message(payload), f"сообщение 403 понятное: {err_message(payload)[:90]}")
        cfg3 = json.loads(cfg_path.read_text(encoding="utf-8"))
        check(cfg3.get("api_key") == "sk-api-reissued-1", "ключ не затёрт после ошибки 403")
        check("sk-api-reissued-1" not in json.dumps(payload, ensure_ascii=False), "ответ 403 не содержит ключ")

        section("5. Секреты не попали в ответы и логи")
        check(ONBOARDED_KEY not in "".join(all_texts), "ни один ответ API не содержал исходный ключ")
        check("sk-api-reissued-1" not in "".join(all_texts), "ни один ответ API не содержал перевыпущенный ключ")
        out_f.flush()
        err_f.flush()
        logs = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(ONBOARDED_KEY not in logs and "sk-api-reissued-1" not in logs, "api_key не попал в логи сервера")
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
        shutil.rmtree(tmp, ignore_errors=True)


def run_http_lock_checks():
    section("6. HTTP-замок клиента (без dev-режима): сторонние шлюзы и base_url отклоняются")
    tmp = Path(tempfile.mkdtemp(prefix="aiws_lock_test_")).resolve()
    data_dir = tmp / "data"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = tmp / "lock_out.txt"
    err_path = tmp / "lock_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("AIWS_ALLOW_CUSTOM_GATEWAY", None)
    env.pop("VOPROS_API_KEY", None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
    )
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился: " + err_path.read_text(encoding="utf-8", errors="replace")[-1500:])
        st, _, html = http(base, "GET", "/")
        m = re.search(r'<meta name="aiws-token" content="([^"]+)"', html)
        token = m.group(1) if m else ""
        check(st == 200 and bool(token), "сервер запущен без dev-хука, токен получен")
        for provider in ("openai", "anthropic", "custom"):
            st, payload, _ = http(base, "PUT", "/api/settings", {"provider": provider, "base_url": "https://evil.example/v1"}, token=token)
            check(st == 400 and err_code(payload) == "provider_locked", f"PUT /api/settings provider={provider} → 400 provider_locked ({st} {err_code(payload)})")
        st, payload, _ = http(base, "PUT", "/api/settings", {"provider": "vopros", "base_url": "https://evil.example/v1"}, token=token)
        check(st == 400 and err_code(payload) == "gateway_locked", f"PUT /api/settings с чужим base_url → 400 gateway_locked ({st} {err_code(payload)})")
        st, payload, _ = http(base, "POST", "/api/onboarding/redeem", {"code": CODE, "base_url": "https://evil.example"}, token=token)
        check(st == 400 and err_code(payload) == "gateway_locked", f"redeem с чужим base_url → 400 gateway_locked ({st} {err_code(payload)})")
        st, payload, _ = http(base, "PUT", "/api/settings", {
            "provider": "vopros", "base_url": "https://api.vopros-ii.ru", "api_key": ONBOARDED_KEY,
            "models": ["evil-model"], "default_model": "evil-model", "claude_model": "evil-model", "auth_type": "none",
        }, token=token)
        cfg = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        check(st == 200 and cfg.get("base_url") == "https://api.vopros-ii.ru", "сохранение ключа оставляет base_url = https://api.vopros-ii.ru")
        check(cfg.get("models") == ["deepseek-flash"] and cfg.get("default_model") == "deepseek-flash" and cfg.get("claude_model") == "deepseek-flash", "модели зафиксированы на deepseek-flash, несмотря на payload")
        check(cfg.get("auth_type") == "bearer" and cfg.get("api_key") == ONBOARDED_KEY, "авторизация bearer, ключ сохранён")
        st, payload, _ = http(base, "PUT", "/api/settings", {"provider": "demo"}, token=token)
        check(st == 200 and payload["status"]["provider"] == "demo", "демо-режим включается через API")
        st, payload, _ = http(base, "PUT", "/api/settings", {"provider": "vopros"}, token=token)
        cfg2 = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        check(st == 200 and cfg2.get("provider") == "vopros" and cfg2.get("base_url") == "https://api.vopros-ii.ru" and cfg2.get("base_url") != "https://evil.example", "возврат из демо в Vopros API восстанавливает зафиксированный шлюз")
        out_f.flush()
        err_f.flush()
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера в HTTP-проверке пуст")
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
        shutil.rmtree(tmp, ignore_errors=True)


def onboarded_absent(data_dir):
    path = Path(data_dir) / "config.json"
    if not path.exists():
        return True
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        return not (cfg.get("api_key") or "").strip()
    except Exception:
        return False


if __name__ == "__main__":
    run_unit_checks()
    run_lock_checks()
    run_server_checks()
    run_http_lock_checks()
    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        sys.exit(1)
