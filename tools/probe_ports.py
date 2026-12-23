import ssl
import urllib.error
import urllib.request

for url in [
    "https://api.vopros-ii.ru:8443/v1/models",
    "https://api.vopros-ii.ru:8443/",
    "https://api.vopros-ii.ru:8443/v1/messages",
]:
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8.0"})
    if url.endswith("/messages"):
        req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json", "User-Agent": "curl/8.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            print(url, "=>", r.status, r.read(200))
    except urllib.error.HTTPError as e:
        print(url, "=> HTTP", e.code, e.read(300).decode("utf-8", "replace"))
    except Exception as e:
        print(url, "=> ERR", type(e).__name__, e)
