"""Автотесты: открытие папки проекта в Проводнике и HTML-предпросмотр.

Запуск: python tests/test_project_tools.py
"""

import base64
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
PASS = 0
FAIL = []

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
)

INDEX_HTML = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>Результат</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <h1 id="title">Черновик</h1>
  <p id="status">статический текст</p>
  <img id="pic" src="pic.png" alt="pic">
  <script src="app.js"></script>
</body>
</html>
"""
STYLE_CSS = "#title { color: rgb(255, 0, 0); }\n"
APP_JS = "document.getElementById('title').textContent = 'Результат готов';\ndocument.getElementById('status').textContent = 'Скрипт выполнен';\n"
SUB_HTML = "<!doctype html><html><body><h1>Sub page</h1></body></html>\n"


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


def request(base, method, path, body=None, token=None, headers=None, timeout=20):
    hdrs = {"Accept": "*/*"}
    hdrs.update(headers or {})
    data = None
    if body is not None:
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
    if token:
        hdrs["X-AIWS-Token"] = token
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, raw


def json_body(raw):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def err_code(raw):
    payload = json_body(raw) or {}
    return ((payload.get("error") or {}).get("code")) or ""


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


def main():
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    tmp = Path(tempfile.mkdtemp(prefix="aiws_ptools_test_")).resolve()
    data_dir = tmp / "data"
    out_path = tmp / "srv_out.txt"
    err_path = tmp / "srv_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_NO_SHELL_OPEN"] = "1"  # не открываем реальные окна Проводника в тестах
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"
    env.pop("VOPROS_API_KEY", None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
    )
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился: " + err_path.read_text(encoding="utf-8", errors="replace")[-1500:])
        st, headers, raw = request(base, "GET", "/")
        html = raw.decode("utf-8", "replace")
        api_token = (re.search(r'<meta name="aiws-token" content="([^"]+)"', html) or [None, ""])[1]
        preview_token = (re.search(r'<meta name="aiws-preview-token" content="([^"]+)"', html) or [None, ""])[1]
        check(st == 200 and bool(api_token) and bool(preview_token) and api_token != preview_token, "страница отдаёт отдельные токены API и предпросмотра")
        check(headers.get("x-frame-options") == "DENY" and "script-src 'self'" in (headers.get("content-security-policy") or ""), "главная страница по-прежнему закрыта строгими заголовками")

        st, _, raw = request(base, "GET", "/api/projects", token=api_token)
        projects = (json_body(raw) or {}).get("projects") or []
        check(st == 200 and len(projects) >= 1 and projects[0]["name"] == "Мой проект", "стартовый проект «Мой проект» создан")
        project = projects[0]
        pid = project["id"]
        project_dir = (data_dir / "projects" / project["dir"]).resolve()

        section("1. Открытие папки проекта в Проводнике")
        st, _, raw = request(base, "POST", f"/api/projects/{pid}/open-folder", body={})
        check(st == 401 and err_code(raw) == "unauthorized", "open-folder без токена → 401")
        st, _, raw = request(base, "POST", f"/api/projects/{pid}/open-folder", body={}, token=api_token, headers={"Origin": "http://evil.example"})
        check(st == 403 and err_code(raw) == "forbidden_origin", "open-folder с чужим Origin → 403")
        st, _, raw = request(base, "POST", "/api/projects/no-such-project/open-folder", body={}, token=api_token)
        check(st == 404 and err_code(raw) == "not_found", "open-folder несуществующего проекта → 404")
        st, _, raw = request(base, "POST", f"/api/projects/{pid}/open-folder", body={}, token=api_token)
        payload = json_body(raw) or {}
        check(st == 200 and payload.get("ok") is True and payload.get("opened") is False, f"open-folder в тестовом режиме не открывает окно: {payload}")
        check(Path(payload.get("path") or "").resolve() == project_dir and project_dir.is_dir(), "open-folder возвращает путь к папке проекта и создаёт её")
        check(project_dir.name == "default" or str(project_dir).startswith(str((data_dir / "projects").resolve())), "папка проекта находится внутри data/projects")

        section("2. Подготовка файлов проекта для HTML-предпросмотра")
        for path, content in (
            ("index.html", INDEX_HTML),
            ("style.css", STYLE_CSS),
            ("app.js", APP_JS),
            ("sub/index.html", SUB_HTML),
        ):
            st, _, raw = request(base, "POST", f"/api/projects/{pid}/file", body={"path": path, "content": content}, token=api_token)
            check(st == 201, f"файл {path} создан через API")
        st, _, raw = request(base, "PUT", f"/api/projects/{pid}/upload?path=pic.png", body=PNG_1X1, token=api_token, headers={"Content-Type": "image/png"})
        check(st == 201 and (project_dir / "pic.png").is_file(), "картинка pic.png загружена в проект")

        section("3. HTML-предпросмотр: страница, относительные ресурсы, заголовки")
        st, hdrs, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/index.html")
        text = raw.decode("utf-8", "replace")
        check(st == 200 and text == INDEX_HTML, "GET /preview/<token>/<pid>/index.html отдаёт HTML файла без API-токена")
        check(hdrs.get("content-type", "").startswith("text/html") and "utf-8" in hdrs.get("content-type", ""), f"Content-Type HTML: {hdrs.get('content-type')}")
        check(hdrs.get("x-frame-options") == "SAMEORIGIN", "предпросмотр разрешён во фрейме только своему же сайту (SAMEORIGIN)")
        pcsp = hdrs.get("content-security-policy") or ""
        check("frame-ancestors 'self'" in pcsp and "'unsafe-inline'" in pcsp and "form-action 'none'" in pcsp, "CSP предпросмотра разрешает встроенные стили/скрипты и запрещает формы")
        check(hdrs.get("referrer-policy") == "no-referrer" and hdrs.get("x-content-type-options") == "nosniff", "заголовки безопасности предпросмотра на месте")
        check(hdrs.get("cache-control") == "no-store" and "content-disposition" not in hdrs, "предпросмотр не кешируется и не скачивается как вложение")

        st, hdrs, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/style.css")
        check(st == 200 and raw.decode("utf-8", "replace") == STYLE_CSS and hdrs.get("content-type", "").startswith("text/css"), "относительный style.css отдаётся с text/css")
        st, hdrs, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/app.js")
        check(st == 200 and raw.decode("utf-8", "replace") == APP_JS and "javascript" in hdrs.get("content-type", ""), "относительный app.js отдаётся как javascript")
        st, hdrs, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/pic.png")
        check(st == 200 and raw == PNG_1X1 and hdrs.get("content-type") == "image/png", "относительная картинка pic.png отдаётся как image/png")

        st, _, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/")
        check(st == 200 and raw.decode("utf-8", "replace") == INDEX_HTML, "корень проекта /preview/.../ открывает index.html")
        st, _, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/sub/")
        check(st == 200 and raw.decode("utf-8", "replace") == SUB_HTML, "/preview/.../sub/ открывает sub/index.html")
        st, _, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/sub")
        check(st == 200 and raw.decode("utf-8", "replace") == SUB_HTML, "/preview/.../sub без слэша тоже открывает sub/index.html")
        out_f.flush()
        logs_normal = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(api_token not in logs_normal, "токен API не попал в логи обычных запросов (в URL предпросмотра только отдельный токен)")
        check(f"/preview/{preview_token}/" in logs_normal, "в логах предпросмотра используется отдельный preview-токен")

        section("4. Безопасность предпросмотра и изоляция от API")
        st, _, raw = request(base, "GET", f"/preview/{api_token}/{pid}/index.html")
        check(st == 401 and err_code(raw) == "unauthorized", "токен API не подходит вместо токена предпросмотра → 401")
        st, _, raw = request(base, "GET", f"/preview/bad-token/{pid}/index.html")
        check(st == 401 and err_code(raw) == "unauthorized", "неверный токен предпросмотра → 401")
        st, _, raw = request(base, "GET", f"/preview/{preview_token}/no-such-project/index.html")
        check(st == 404 and err_code(raw) == "not_found", "несуществующий проект в предпросмотре → 404")
        st, hdrs, raw = request(base, "GET", "/preview/" + preview_token + "/" + pid + "/%2e%2e%2fconfig.json")
        text = raw.decode("utf-8", "replace")
        check(st in (400, 404) and "bridge_token" not in text and "api_key" not in text, f"переход по .. в предпросмотре запрещён ({st})")
        st, _, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/.claude/settings.local.json")
        check(st in (400, 404) and "settings.local" not in raw.decode("utf-8", "replace"), "служебная папка .claude недоступна через предпросмотр")
        st, _, raw = request(base, "GET", f"/preview/{preview_token}/{pid}/missing.html")
        check(st == 404, "несуществующий файл в предпросмотре → 404")
        st, _, raw = request(base, "GET", f"/api/projects/{pid}/file?path=index.html")
        check(st == 401, "API-файл без X-AIWS-Token по-прежнему недоступен")
        st, _, raw = request(base, "GET", f"/api/projects/{pid}/file?path=index.html", token=preview_token)
        check(st == 401 and err_code(raw) == "unauthorized", "токен предпросмотра не даёт доступа к /api/")
        st, _, raw = request(base, "GET", "/preview/" + preview_token + "/" + pid + "/index.html", headers={"Host": "evil.example"})
        # Host-проверка выполняется до маршрутизации предпросмотра.
        check(st == 403 and err_code(raw) == "forbidden_host", "чужой Host в предпросмотре → 403")

        section("5. Логи и чистота")
        out_f.flush()
        err_f.flush()
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера пуст")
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
    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    print("ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
