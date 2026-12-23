import json
import os
import urllib.error
import urllib.request

KEY = os.environ.get("VOPROS_API_KEY", "").strip()
BASE = "https://api.vopros-ii.ru"
headers = {"Authorization": "Bearer " + KEY, "User-Agent": "curl/8.0"}


def call(method, path, payload=None):
    h = dict(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode("utf-8", "replace")
            print(method, path, "=>", r.status, "cache:", r.headers.get("cache-control"))
            print("  ", body[:1500])
            return r.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        print(method, path, "=> HTTP", e.code, body[:700])
        return e.code, body
    except Exception as e:
        print(method, path, "=> ERR", type(e).__name__, str(e)[:300])
        return 0, ""


call("GET", "/v1/balance")
call("POST", "/v1/balance/topup", {"amount_rub": 100})
call("POST", "/v1/balance/topup", {"amount_rub": 300, "currency": "USD"})
