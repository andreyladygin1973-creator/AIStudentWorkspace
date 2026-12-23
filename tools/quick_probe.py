import json
import sys
import urllib.request
from pathlib import Path

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
data_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else None
base = f"http://127.0.0.1:{PORT}"
inst = json.loads((data_dir / "instance.json").read_text(encoding="utf-8")) if data_dir else {"token": ""}
token = inst.get("token", "")

for path in ["/", "/assets/app.css", "/assets/js/util.js", "/assets/js/chat.js", "/assets/js/projects.js", "/assets/js/app.js", "/assets/favicon.svg"]:
    try:
        with urllib.request.urlopen(base + path, timeout=5) as r:
            body = r.read()
        print(path, r.status, len(body), r.headers.get("content-type"))
    except Exception as e:
        print(path, "ERR", e)

for path in ["/api/bootstrap"]:
    req = urllib.request.Request(base + path, headers={"X-AIWS-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        print("bootstrap keys:", list(data.keys()))
        print("onboarding_required:", data.get("onboarding_required"))
        print("status:", json.dumps(data.get("status"), ensure_ascii=False)[:500])
        print("app:", json.dumps(data.get("app"), ensure_ascii=False))
        print("projects:", [p["name"] for p in data.get("projects", [])])
        print("conv:", data.get("conversations"))
    except Exception as e:
        print("bootstrap ERR", e)
