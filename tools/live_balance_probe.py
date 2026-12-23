"""Живая проверка API баланса Vopros (GET /v1/balance и один POST /v1/balance/topup на 300 ₽).

Ключ берётся только из переменной окружения VOPROS_API_KEY и не печатается.
Счёт на 300 ₽ не оплачивается: создание счёта не меняет баланс.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

KEY = os.environ.get("VOPROS_API_KEY", "").strip()
BASE = "https://api.vopros-ii.ru"
if not KEY:
    sys.exit("VOPROS_API_KEY is not set")


def call(method, path, payload=None):
    headers = {"Authorization": "Bearer " + KEY, "Accept": "application/json", "User-Agent": "AIStudentWorkspace/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=35) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, json.loads(raw), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"raw": raw[:300]}
        return e.code, body, dict(e.headers)


def main():
    st, bal, hdrs = call("GET", "/v1/balance")
    print("GET /v1/balance =>", st, "| cache-control:", hdrs.get("Cache-Control"))
    print("  object:", bal.get("object"), "| user_id:", bal.get("user_id"), "| currency:", bal.get("currency"))
    print("  balance_micro_usd:", bal.get("balance_micro_usd"), "| balance_usd:", bal.get("balance_usd"))
    print("  fx_rate:", bal.get("fx_rate"), "| balance_rub_estimate:", bal.get("balance_rub_estimate"))
    assert st == 200 and bal.get("object") == "balance", "balance endpoint failed"

    st, pay, hdrs = call("POST", "/v1/balance/topup", {"amount_rub": 300})
    print("POST /v1/balance/topup {amount_rub: 300} =>", st, "| cache-control:", hdrs.get("Cache-Control"))
    if st != 200 and st != 201:
        print("  error:", json.dumps(pay, ensure_ascii=False)[:500])
        return 1
    url = str(pay.get("payment_url") or "")
    parsed = urllib.parse.urlsplit(url)
    print("  object:", pay.get("object"), "| id:", pay.get("id"), "| status:", pay.get("status"))
    print("  amount_rub:", pay.get("amount_rub"), "| amount_rub_kopecks:", pay.get("amount_rub_kopecks"))
    print("  amount_usd:", pay.get("amount_usd"), "| usd_micro:", pay.get("usd_micro"), "| fx_rate:", pay.get("fx_rate"))
    print("  payment_url host:", parsed.netloc, "| path prefix:", "/".join(parsed.path.split("/")[:2]), "| len:", len(url))
    print("  provider_tx_id present:", bool(pay.get("provider_tx_id")), "| created_at:", pay.get("created_at"))
    expected_keys = {
        "object", "id", "status", "currency", "amount_rub", "amount_rub_kopecks", "credit_currency",
        "amount_usd", "usd_micro", "fx_rate", "payment_url", "provider_tx_id", "created_at",
    }
    missing = sorted(k for k in expected_keys if k not in pay)
    print("  missing fields vs docs:", missing)

    st2, bal2, _ = call("GET", "/v1/balance")
    print("GET /v1/balance after invoice =>", st2, "| balance_usd:", bal2.get("balance_usd"), "| unchanged:", bal2.get("balance_usd") == bal.get("balance_usd"))
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
        from providers.balance import normalize_balance, normalize_payment

        nb = normalize_balance(bal)
        np_ = normalize_payment(pay)
        print("  normalize_balance ->", {k: nb[k] for k in ("balance_usd", "balance_micro_usd", "fx_rate", "balance_rub_estimate")})
        print("  normalize_payment ->", {k: np_[k] for k in ("id", "status", "amount_rub", "amount_rub_kopecks", "amount_usd", "usd_micro", "fx_rate")})
    except Exception as exc:  # noqa: BLE001
        print("  normalize check failed:", type(exc).__name__, exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
