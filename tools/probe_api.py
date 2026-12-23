import json
import sys
import urllib.error
import urllib.request

base = "https://api.vopros-ii.ru"
for path in ["/v1/models", "/v1/messages", "/v1/responses", "/v1/chat/completions", "/"]:
    headers = {"User-Agent": "curl/8.0", "Accept": "application/json"}
    data = None
    method = "GET"
    if path in ("/v1/responses", "/v1/chat/completions"):
        data = b"{}"
        headers["Content-Type"] = "application/json"
        method = "POST"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read(1200)
            print(path, "=>", r.status, r.headers.get("content-type"), r.headers.get("server"))
            print("   ", body.decode("utf-8", "replace")[:700].replace("\n", " "))
    except urllib.error.HTTPError as e:
        body = e.read(800)
        print(path, "=> HTTP", e.code, e.headers.get("content-type"), e.headers.get("server"))
        print("   ", body.decode("utf-8", "replace")[:600].replace("\n", " "))
    except Exception as e:
        print(path, "=> ERR", type(e).__name__, e)
