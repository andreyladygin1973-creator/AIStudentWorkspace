import json
import urllib.error
import urllib.request

base = "https://api.vopros-ii.ru"
tests = [
    ("POST", "/v1/messages", {"model": "deepseek-flash", "max_tokens": 16, "messages": [{"role": "user", "content": "ping"}]}),
    ("POST", "/v1/messages", {"model": "deepseek-flash", "max_tokens": 16, "messages": [{"role": "user", "content": [{"type": "text", "text": "ping"}]}]}),
    ("POST", "/v1/messages/count_tokens", {"model": "deepseek-flash", "messages": [{"role": "user", "content": "ping"}]}),
    ("POST", "/v1/complete", {"model": "deepseek-flash", "prompt": "ping", "max_tokens_to_sample": 16}),
    ("POST", "/v1/responses", {"model": "gpt-5.3-codex", "input": "ping"}),
    ("GET", "/v1/models", None),
]
for method, path, payload in tests:
    headers = {"User-Agent": "curl/8.0", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["anthropic-version"] = "2023-06-01"
        headers["x-api-key"] = "sk-api-invalid"
        headers["Authorization"] = "Bearer sk-api-invalid"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read(1000)
            print(method, path, "=>", r.status, r.headers.get("content-type"))
            print("   ", body.decode("utf-8", "replace")[:500].replace("\n", " "))
    except urllib.error.HTTPError as e:
        body = e.read(1000)
        print(method, path, "=> HTTP", e.code, e.headers.get("content-type"), "allow=", e.headers.get("allow"))
        print("   ", body.decode("utf-8", "replace")[:500].replace("\n", " "))
    except Exception as e:
        print(method, path, "=> ERR", type(e).__name__, e)
