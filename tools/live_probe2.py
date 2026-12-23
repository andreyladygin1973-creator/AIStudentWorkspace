import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

KEY = os.environ.get("VOPROS_API_KEY", "").strip()
BASE = "https://api.vopros-ii.ru"
out = []


def log(*args):
    line = " ".join(str(a) for a in args)
    out.append(line)


def sse_raw(path, payload, headers, limit=14):
    req = urllib.request.Request(BASE + path, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    lines = []
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            log(path, "status", r.status, "ctype", r.headers.get("content-type"), "x-*:", {k: v for k, v in r.headers.items() if k.lower().startswith("x-")})
            n = 0
            while True:
                raw = r.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    continue
                n += 1
                if len(lines) < limit:
                    lines.append(line[:500])
            log("total lines:", n)
            for l in lines:
                log("  ", l)
    except urllib.error.HTTPError as e:
        log(path, "HTTP", e.code, e.read(800).decode("utf-8", "replace"))
    except Exception as e:
        log(path, "ERR", type(e).__name__, str(e)[:500])


log("=== v4-pro raw stream (max_tokens 600) ===")
sse_raw(
    "/v1/chat/completions",
    {"model": "deepseek-v4-pro", "stream": True, "max_tokens": 600, "messages": [{"role": "user", "content": "Скажи ровно: тест v4 pro"}]},
    {"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Accept": "text/event-stream"},
    limit=10,
)

log("\n=== flash raw stream (max_tokens 40) ===")
sse_raw(
    "/v1/chat/completions",
    {"model": "deepseek-flash", "stream": True, "max_tokens": 40, "messages": [{"role": "user", "content": "Ответь одним словом: работает?"}]},
    {"Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Accept": "text/event-stream"},
    limit=12,
)

log("\n=== /v1/messages model candidates (non-stream, max_tokens=1) ===")
candidates = [
    "deepseek-flash", "deepseek-v4-pro", "gpt-5.3-codex", "gpt-image-2",
    "claude-sonnet-4-5", "claude-sonnet-4-5-20250929", "claude-sonnet-4-20250514",
    "claude-opus-4-1", "claude-opus-4-5", "claude-haiku-4-5", "claude-haiku-4-5-20251001",
    "claude-3-5-sonnet-20241022", "claude-3-5-haiku-20241022", "claude-sonnet-4-6",
]
for model in candidates:
    payload = {"model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]}
    req = urllib.request.Request(
        BASE + "/v1/messages",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + KEY,
            "x-api-key": KEY,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "curl/8.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read(600).decode("utf-8", "replace")
            log(model, "=>", r.status, body[:500])
    except urllib.error.HTTPError as e:
        body = e.read(600).decode("utf-8", "replace")
        log(model, "=> HTTP", e.code, body[:400])
    except Exception as e:
        log(model, "=> ERR", type(e).__name__, str(e)[:300])

log("\n=== port 8443 models with key ===")
for url in ["https://api.vopros-ii.ru:8443/v1/models", "https://api.vopros-ii.ru:8443/v1/chat/completions"]:
    try:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + KEY, "User-Agent": "curl/8.0"})
        if url.endswith("completions"):
            req = urllib.request.Request(url, data=b'{"model":"deepseek-flash","max_tokens":5,"messages":[{"role":"user","content":"ping"}]}', headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            log(url, "=>", r.status, r.read(400).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        log(url, "=> HTTP", e.code, e.read(300).decode("utf-8", "replace"))
    except Exception as e:
        log(url, "=> ERR", type(e).__name__, str(e)[:300])

Path(__file__).resolve().parent.joinpath("live_probe2_out.txt").write_text("\n".join(out), encoding="utf-8")
