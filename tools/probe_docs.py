import re
import urllib.request

for path in ["/static/app.js", "/", "/docs"]:
    try:
        req = urllib.request.Request("https://api.vopros-ii.ru" + path, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=25) as r:
            text = r.read().decode("utf-8", "replace")
        print("=====", path, len(text))
        for kw in ["8443", "claude", "anthropic", "messages", "responses", "openai", "base_url", "models"]:
            hits = [m.start() for m in re.finditer(kw, text, re.I)]
            if hits:
                print(kw, len(hits))
                for pos in hits[:3]:
                    print("   ...", text[max(0, pos - 120):pos + 180].replace("\n", " "))
    except Exception as e:
        print("ERR", path, e)
