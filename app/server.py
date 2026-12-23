"""Локальный веб-сервер «Рабочего места ученика».

Только стандартная библиотека Python. Слушает 127.0.0.1, обслуживает
веб-интерфейс, локальный API и Anthropic-совместимый мост для Claude Code.
"""

import argparse
import copy
import hmac
import html as html_lib
import itertools
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bridge import (  # noqa: E402
    BridgeError,
    bridge_complete_nonstream,
    bridge_error_dict,
    build_openai_payload,
    estimate_count_tokens,
    iter_bridge_stream,
    map_provider_error,
    open_bridge_upstream,
)
from claude_code import (  # noqa: E402
    get_claude_status,
    launch_claude,
    write_project_settings,
)
from config import (  # noqa: E402
    ConfigStore,
    DEMO_MODELS,
    MODEL_CATALOG,
    PROVIDER_ANTHROPIC,
    PROVIDER_DEMO,
    PROVIDER_VOPROS,
    PROVIDERS,
    VOPROS_BASE_URL,
    VOPROS_IMAGE_MODEL,
    VOPROS_MODELS,
    api_url,
    custom_gateway_allowed,
    effective_default_model,
    effective_model_infos,
    effective_models,
    estimate_cost,
    is_configured,
    onboarding_required,
    public_claude_gateway,
    public_settings,
    public_status,
    validate_and_merge,
    validate_base_url,
)
from db import Database, utc_now  # noqa: E402
from device_id import get_device_id  # noqa: E402
from errors import AppError  # noqa: E402
from projects import (  # noqa: E402
    EXCLUDED_DIRS,
    UPLOAD_LIMIT,
    create_file,
    create_folder,
    delete_path,
    export_zip,
    list_tree,
    project_root,
    read_text_file,
    rename_path,
    resolve_existing_file,
    save_bytes,
    save_text_file,
    validate_project_name,
    validate_rel,
)
from providers import (  # noqa: E402
    ALLOWED_QUALITIES,
    ALLOWED_SIZES,
    ProviderError,
    generate_image,
    get_chat_provider,
    test_connection,
)
from providers.balance import create_topup, fetch_balance  # noqa: E402
from providers.onboarding import redeem_invite  # noqa: E402
from providers.base import (  # noqa: E402
    estimate_tokens,
    extract_billing,
    read_json_response,
)
from version import APP_ID, APP_NAME, DEFAULT_PORT, VERSION  # noqa: E402

BASE_DIR = APP_DIR.parent
WEB_DIR = APP_DIR / "web"

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)
# HTML-предпросмотр открывается в песочнице iframe: разрешаем встроенные скрипты и стили,
# чтобы учебные страницы работали, но не даём им доступ к API рабочего места.
PREVIEW_CSP = (
    "default-src 'self' data: blob: https:; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob: https:; "
    "style-src 'self' 'unsafe-inline' data: blob: https:; "
    "img-src 'self' data: blob: https:; "
    "font-src 'self' data: blob: https:; "
    "media-src 'self' data: blob: https:; "
    "connect-src 'self' data: blob: https:; "
    "frame-src 'self' data: blob: https:; "
    "object-src 'none'; base-uri 'self'; form-action 'none'; "
    "frame-ancestors 'self'"
)
MIME_OVERRIDES = {
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".py": "text/x-python; charset=utf-8",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".zip": "application/zip",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

DEFAULT_README = """# Мой проект

Это папка для ваших учебных файлов. Всё, что вы создаёте в разделе «Проекты», хранится на этом компьютере.

## С чего начать

1. Создайте файл или загрузите свои материалы.
2. Откройте чат и задайте вопрос модели `deepseek-flash`.
3. Сгенерируйте изображение и сохраните его прямо в проект.
4. Запустите Claude Code в этом проекте — он будет работать с файлами в этой папке.

## Полезно знать

- `Ctrl+S` в редакторе сохраняет открытый файл.
- Кнопка «Проводник» на панели файлов открывает папку проекта в Проводнике Windows.
- HTML-файлы можно открыть во вкладке «Предпросмотр» редактора: страница показывается как в браузере, вместе со стилями, скриптами и картинками из папки проекта.
- Проект можно скачать одним ZIP-архивом.
- Служебные папки (`.git`, `.claude`, `node_modules`, `__pycache__`) не показываются в дереве и не попадают в ZIP.
"""

DEFAULT_HELLO = """name = input("Как вас зовут? ")
print(f"Привет, {name}! Добро пожаловать в рабочее место ученика.")
"""


# ---------------------------------------------------------------------------
# Контекст приложения
# ---------------------------------------------------------------------------

class AppContext:
    def __init__(self, base_dir, data_dir=None):
        self.base_dir = Path(base_dir).resolve()
        self.app_dir = self.base_dir / "app"
        self.web_dir = self.app_dir / "web"
        self.data_dir = Path(data_dir or (self.base_dir / "data")).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.projects_dir = self.data_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "config.json"
        self.db_path = self.data_dir / "workspace.db"
        self.instance_path = self.data_dir / "instance.json"

        first_run = not self.config_path.exists()
        self.config_store = ConfigStore(self.config_path)
        cfg = self.config_store.get()
        if not (cfg.get("bridge_token") or "").strip():
            cfg["bridge_token"] = "aiws-" + secrets.token_urlsafe(24)
            self.config_store.save(cfg)
        if first_run:
            self._bootstrap_default_project()
        self.db = Database(self.db_path)
        self.token = secrets.token_urlsafe(32)
        # Отдельный токен для ссылок предпросмотра HTML: он попадает в URL iframe,
        # поэтому не совпадает с токеном API и не даёт доступа к /api/.
        self.preview_token = secrets.token_urlsafe(24)
        self.port = None
        self.started_at = time.time()
        self.server = None

    def _bootstrap_default_project(self):
        existing = self.db.list_projects() if hasattr(self, "db") and self.db else []
        if existing:
            return
        # db мог ещё не быть создан — создаём временно для начального проекта.
        if not hasattr(self, "db") or self.db is None:
            self.db = Database(self.db_path)
        try:
            project = self.db.create_project("Мой проект", "default")
        except Exception:
            return
        (self.projects_dir / project["dir"]).mkdir(parents=True, exist_ok=True)
        try:
            create_file(self.projects_dir, project, "README.md", DEFAULT_README)
            create_file(self.projects_dir, project, "examples/hello.py", DEFAULT_HELLO)
        except Exception as exc:
            print(f"[startup] Не удалось создать стартовые файлы: {exc}")

    def get_config(self):
        return self.config_store.get()

    def get_status(self):
        cfg = self.get_config()
        status = public_status(cfg, bridge_port=self.port)
        status["onboarding_required"] = onboarding_required(cfg)
        return status

    def get_public_settings(self):
        return public_settings(self.get_config(), bridge_port=self.port)


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def auto_title(text):
    clean = " ".join((text or "").split())
    if len(clean) > 52:
        clean = clean[:51].rstrip() + "…"
    return clean or "Новый чат"


def build_context(history, max_messages=40, max_chars=90000):
    """Готовит историю для модели: последние сообщения, без пустых и с чередованием ролей."""
    msgs = [
        {"role": m["role"], "content": m["content"]}
        for m in history
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()
    ]
    msgs = msgs[-max_messages:]
    selected = []
    total = 0
    for m in reversed(msgs):
        if selected and total + len(m["content"]) > max_chars:
            break
        selected.append(m)
        total += len(m["content"])
    selected.reverse()
    while selected and selected[0]["role"] != "user":
        selected.pop(0)
    # Склеиваем подряд идущие сообщения одной роли (например, после ошибки без ответа).
    merged = []
    for m in selected:
        if merged and merged[-1]["role"] == m["role"]:
            merged[-1]["content"] += "\n\n" + m["content"]
        else:
            merged.append({"role": m["role"], "content": m["content"]})
    return merged


def content_disposition(filename, inline=False):
    name = str(filename or "file")
    fallback = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip() or "file"
    fallback = fallback.replace('"', "_")
    disposition = "inline" if inline else "attachment"
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def guess_mime(path_or_name):
    name = str(path_or_name)
    _, ext = os.path.splitext(name.lower())
    if ext in MIME_OVERRIDES:
        return MIME_OVERRIDES[ext]
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if ctype.startswith("text/") and "charset" not in ctype:
        ctype += "; charset=utf-8"
    return ctype


def _parse_path(raw_path):
    parsed = urlsplit(raw_path)
    path = unquote(parsed.path)
    query = parse_qs(parsed.query, keep_blank_values=True)
    return path, query


def _q(query, key, default=""):
    vals = query.get(key)
    return vals[0] if vals else default


class ClientDisconnected(Exception):
    pass


# ---------------------------------------------------------------------------
# HTTP-обработчик
# ---------------------------------------------------------------------------

class WorkspaceHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


class Handler(BaseHTTPRequestHandler):
    server_version = f"AIStudentWorkspace/{VERSION}"
    sys_version = ""

    # -- инфраструктура --------------------------------------------------
    @property
    def ctx(self):
        return self.server.ctx

    def log_message(self, fmt, *args):
        try:
            stamp = time.strftime("%H:%M:%S")
            print(f"[{stamp}] {self.client_address[0]} {fmt % args}", flush=True)
        except Exception:
            pass

    def version_string(self):
        return self.server_version

    def _allowed_hosts(self):
        port = self.ctx.port
        return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _allowed_origins(self):
        port = self.ctx.port
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}

    def _host_ok(self):
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self._allowed_hosts()

    def _origin_ok(self):
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        return origin in self._allowed_origins()

    def _check_host(self):
        if not self._host_ok():
            self._send_error(403, "Недопустимый заголовок Host. Откройте рабочее место по локальному адресу.", "forbidden_host")
            return False
        return True

    def _check_api_access(self):
        if not self._origin_ok():
            self._send_error(403, "Запрос с другого источника отклонён.", "forbidden_origin")
            return False
        token = self.headers.get("X-AIWS-Token") or ""
        if not hmac.compare_digest(token, self.ctx.token):
            self._send_error(401, "Сессия устарела. Обновите страницу в браузере.", "unauthorized")
            return False
        return True

    def _common_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _discard_unread_body(self):
        """Дочитывает тело запроса перед ответом об ошибке.

        На Windows закрытие сокета с непрочитанным телом отправляет RST, и браузер
        (или HTTP-клиент) может не увидеть ответ 400/401/403/413. Поэтому тело
        небольшого запроса вычитывается, а слишком большое — соединение закрывается.
        """
        if getattr(self, "_body_consumed", False):
            return
        self._body_consumed = True
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return
        try:
            length = int(raw_len)
        except ValueError:
            self.close_connection = True
            return
        if length <= 0:
            return
        if length > 64 * 1024 * 1024:
            self.close_connection = True
            return
        remaining = length
        try:
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
        except Exception:
            self.close_connection = True
            return
        if remaining > 0:
            self.close_connection = True

    def _send_bytes(self, data, status=200, content_type="application/octet-stream", extra_headers=None):
        if getattr(self, "_headers_sent", False):
            return
        self._discard_unread_body()
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self._common_headers()
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self._headers_sent = True
            if self.command != "HEAD" and data:
                self.wfile.write(data)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            self.close_connection = True

    def _send_json(self, obj, status=200, extra_headers=None):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, status=status, content_type="application/json; charset=utf-8", extra_headers=extra_headers)

    def _send_error(self, status, message, code="error", extra=None):
        error = {"message": message, "code": code}
        if extra:
            error.update(extra)
        self._send_json({"error": error}, status=status)

    def _send_anthropic_error(self, status, error_type, message):
        self._send_json(bridge_error_dict(error_type, message), status=status)

    def _start_sse(self, anthropic=False):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self._common_headers()
        self.end_headers()
        self._headers_sent = True
        self._anthropic_sse = anthropic
        self.wfile.flush()

    def _write_raw(self, text):
        try:
            self.wfile.write(text.encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            raise ClientDisconnected() from None

    def _write_sse(self, obj):
        self._write_raw("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n")

    def _write_anthropic_sse(self, event_name, obj):
        self._write_raw(f"event: {event_name}\ndata: " + json.dumps(obj, ensure_ascii=False) + "\n\n")

    def _read_json(self, max_len=2_000_000):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._body_consumed = True
            return {}
        try:
            length = int(raw_len)
        except ValueError:
            self.close_connection = True
            raise AppError(400, "Некорректный заголовок Content-Length.")
        if length < 0 or length > max_len:
            self.close_connection = True
            raise AppError(413, "Слишком большой запрос.", "too_large")
        if length == 0:
            self._body_consumed = True
            return {}
        self._body_consumed = True
        data = self.rfile.read(length)
        try:
            obj = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise AppError(400, "Некорректный JSON в теле запроса.")
        if not isinstance(obj, dict):
            raise AppError(400, "Ожидался JSON-объект.")
        return obj

    def _read_raw_body(self, limit):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self.close_connection = True
            raise AppError(411, "Не указан размер файла (Content-Length).")
        try:
            length = int(raw_len)
        except ValueError:
            self.close_connection = True
            raise AppError(400, "Некорректный Content-Length.")
        if length < 0:
            self.close_connection = True
            raise AppError(400, "Некорректный Content-Length.")
        if length > limit:
            self.close_connection = True
            raise AppError(413, f"Файл больше {limit // (1024 * 1024)} МБ.", "too_large")
        self._body_consumed = True
        data = self.rfile.read(length)
        if len(data) != length:
            raise AppError(400, "Файл передан не полностью.")
        return data

    def _send_file(self, path, download_name=None, content_type=None, inline=False):
        path = Path(path)
        if not path.is_file():
            raise AppError(404, "Файл не найден.", "not_found")
        size = path.stat().st_size
        ctype = content_type or guess_mime(path.name)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        if download_name is not None:
            self.send_header("Content-Disposition", content_disposition(download_name, inline=inline))
        self._common_headers()
        self.end_headers()
        self._headers_sent = True
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            self.close_connection = True

    # -- диспетчеризация методов ----------------------------------------
    def do_GET(self):
        self._safe(self._dispatch_get)

    def do_POST(self):
        self._safe(self._dispatch_post)

    def do_PUT(self):
        self._safe(self._dispatch_put)

    def do_PATCH(self):
        self._safe(self._dispatch_patch)

    def do_DELETE(self):
        self._safe(self._dispatch_delete)

    def do_OPTIONS(self):
        self._headers_sent = False
        self._body_consumed = False
        if not self._host_ok():
            self._send_error(403, "Недопустимый Host.", "forbidden_host")
            return
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Allow", "GET, POST, PUT, PATCH, DELETE")
        self._common_headers()
        self.end_headers()

    def _safe(self, fn):
        self._headers_sent = False
        self._body_consumed = False
        try:
            fn()
        except ClientDisconnected:
            self.close_connection = True
        except AppError as exc:
            if not self._headers_sent:
                self._send_error(exc.status, exc.message, exc.code, exc.extra)
        except ProviderError as exc:
            if not self._headers_sent:
                self._send_error(502, exc.message, exc.code)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            if not self._headers_sent:
                self._send_error(500, f"Внутренняя ошибка сервера: {exc}", "internal_error")
            else:
                self.close_connection = True

    # -- GET -------------------------------------------------------------
    def _dispatch_get(self):
        path, query = _parse_path(self.path)
        if not self._check_host():
            return
        if path == "/api/ping":
            self._send_json({"app": APP_ID, "version": VERSION, "pid": os.getpid(), "time": time.time()})
            return
        if path in ("/pay/return", "/pay/fail"):
            self._pay_redirect(path, query)
            return
        if path.startswith("/preview/"):
            self._serve_preview(path)
            return
        if path.startswith("/api/"):
            if not self._check_api_access():
                return
            self._api_get(path, query)
            return
        if path in ("/v1/models", "/v1/models/"):
            self._bridge_models()
            return
        self._serve_static(path)

    def _api_get(self, path, query):
        ctx = self.ctx
        parts = [p for p in path.split("/") if p]
        # ['api', ...]
        rest = parts[1:]
        if rest == ["bootstrap"]:
            cfg = ctx.get_config()
            conversations = ctx.db.list_conversations()
            projects = ctx.db.list_projects()
            stats = ctx.db.stats(conversations_count=len(conversations), projects_count=len(projects))
            self._send_json(
                {
                    "app": {
                        "id": APP_ID,
                        "name": APP_NAME,
                        "version": VERSION,
                        "data_dir": str(ctx.data_dir),
                        "base_dir": str(ctx.base_dir),
                        "port": ctx.port,
                    },
                    "status": ctx.get_status(),
                    "settings": ctx.get_public_settings(),
                    "stats": stats,
                    "conversations": conversations,
                    "projects": projects,
                    "onboarding_required": onboarding_required(cfg),
                }
            )
            return
        if rest == ["status"]:
            self._send_json({"status": ctx.get_status(), "onboarding_required": onboarding_required(ctx.get_config())})
            return
        if rest == ["stats"]:
            projects = ctx.db.list_projects()
            self._send_json({"stats": ctx.db.stats(projects_count=len(projects))})
            return
        if rest == ["settings"]:
            self._send_json({"settings": ctx.get_public_settings()})
            return
        if rest == ["conversations"]:
            self._send_json({"conversations": ctx.db.list_conversations()})
            return
        if len(rest) == 2 and rest[0] == "conversations":
            conv = ctx.db.get_conversation(rest[1], include_messages=True)
            if not conv:
                raise AppError(404, "Диалог не найден.", "not_found")
            self._send_json({"conversation": conv})
            return
        if rest == ["projects"]:
            self._send_json({"projects": ctx.db.list_projects()})
            return
        if len(rest) >= 3 and rest[0] == "projects":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            sub = rest[2]
            if sub == "files" and len(rest) == 3:
                tree = list_tree(ctx.projects_dir, project)
                self._send_json({"project": project, **tree})
                return
            if sub == "file" and len(rest) == 3:
                rel = _q(query, "path")
                if _q(query, "download") in ("1", "true", "yes"):
                    _root, target, norm = resolve_existing_file(ctx.projects_dir, project, rel)
                    self._send_file(target, download_name=os.path.basename(norm), inline=False)
                else:
                    data = read_text_file(ctx.projects_dir, project, rel)
                    self._send_json(data)
                return
            if sub == "export" and len(rest) == 3:
                data = export_zip(ctx.projects_dir, project)
                safe = re.sub(r'[\\/:*?"<>|]+', "_", project["name"]).strip() or "project"
                self._send_bytes(
                    data,
                    content_type="application/zip",
                    extra_headers={"Content-Disposition": content_disposition(safe + ".zip")},
                )
                return
        if rest == ["claude", "status"]:
            cfg = ctx.get_config()
            refresh = _q(query, "refresh") in ("1", "true", "yes")
            status = get_claude_status(cfg, refresh=refresh)
            status["gateway"] = public_claude_gateway(cfg, bridge_port=ctx.port)
            status["claude_model"] = (cfg.get("claude_model") or "deepseek-flash")
            self._send_json(status)
            return
        if rest == ["balance"]:
            self._api_balance_get()
            return
        if rest == ["payments"]:
            self._send_json({"payments": ctx.db.list_payments(12)})
            return
        raise AppError(404, "Метод API не найден.", "not_found")

    # -- POST ------------------------------------------------------------
    def _dispatch_post(self):
        path, query = _parse_path(self.path)
        if not self._check_host():
            return
        if path in ("/v1/messages", "/v1/messages/count_tokens"):
            self._bridge_post(path)
            return
        if not path.startswith("/api/"):
            raise AppError(404, "Метод не найден.", "not_found")
        if not self._check_api_access():
            return
        parts = [p for p in path.split("/") if p]
        rest = parts[1:]
        ctx = self.ctx
        if rest == ["chat"]:
            self._handle_chat()
            return
        if rest == ["conversations"]:
            body = self._read_json()
            cfg = ctx.get_config()
            models = effective_models(cfg)
            model = body.get("model") or effective_default_model(cfg)
            if model not in models:
                raise AppError(400, "Указанная модель недоступна в текущем режиме.")
            title = " ".join(str(body.get("title") or "Новый чат").split())[:120] or "Новый чат"
            conv = ctx.db.create_conversation(title=title, model=model)
            self._send_json({"conversation": conv}, status=201)
            return
        if rest == ["onboarding", "redeem"]:
            self._api_onboarding_redeem()
            return
        if rest == ["settings", "test"]:
            body = self._read_json()
            candidate = validate_and_merge(ctx.get_config(), body)
            result = test_connection(candidate)
            self._send_json({"result": result})
            return
        if rest == ["projects"]:
            self._create_project()
            return
        if len(rest) == 3 and rest[0] == "projects":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            if rest[2] == "file":
                body = self._read_json()
                result = create_file(ctx.projects_dir, project, body.get("path", ""), body.get("content", ""))
                self._send_json({"ok": True, **result}, status=201)
                return
            if rest[2] == "folder":
                body = self._read_json()
                result = create_folder(ctx.projects_dir, project, body.get("path", ""))
                self._send_json({"ok": True, **result}, status=201)
                return
            if rest[2] == "rename":
                body = self._read_json()
                result = rename_path(ctx.projects_dir, project, body.get("from", ""), body.get("to", ""))
                self._send_json({"ok": True, **result})
                return
            if rest[2] == "generate-image":
                self._generate_image(project)
                return
            if rest[2] == "open-folder":
                self._open_project_folder(project)
                return
        if rest == ["claude", "launch"]:
            self._claude_launch()
            return
        if rest == ["claude", "write-settings"]:
            self._claude_write_settings()
            return
        if rest == ["balance", "topup"]:
            self._api_balance_topup()
            return
        if rest == ["shutdown"]:
            self._send_json({"ok": True, "message": "Сервер остановлен."})
            try:
                self.wfile.flush()
            except Exception:
                pass
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if rest == ["open-data-folder"]:
            try:
                if hasattr(os, "startfile"):
                    os.startfile(str(ctx.data_dir))  # noqa: S606
                else:
                    raise OSError("Открытие папки поддерживается только в Windows.")
            except OSError as exc:
                raise AppError(500, f"Не удалось открыть папку данных: {exc}")
            self._send_json({"ok": True})
            return
        raise AppError(404, "Метод API не найден.", "not_found")

    # -- PUT / PATCH / DELETE --------------------------------------------
    def _dispatch_put(self):
        path, query = _parse_path(self.path)
        if not self._check_host():
            return
        if not path.startswith("/api/"):
            raise AppError(404, "Метод не найден.", "not_found")
        if not self._check_api_access():
            return
        rest = [p for p in path.split("/") if p][1:]
        ctx = self.ctx
        if rest == ["settings"]:
            body = self._read_json()
            cfg = ctx.config_store.update(body)
            self._send_json(
                {
                    "settings": ctx.get_public_settings(),
                    "status": ctx.get_status(),
                    "onboarding_required": onboarding_required(cfg),
                }
            )
            return
        if len(rest) == 3 and rest[0] == "projects" and rest[2] == "file":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            body = self._read_json()
            result = save_text_file(ctx.projects_dir, project, body.get("path", ""), body.get("content", ""))
            self._send_json({"ok": True, **result})
            return
        if len(rest) == 3 and rest[0] == "projects" and rest[2] == "upload":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            rel = _q(query, "path")
            if not rel:
                raise AppError(400, "Не указан путь для загрузки файла.")
            overwrite = _q(query, "overwrite", "1") not in ("0", "false", "no")
            data = self._read_raw_body(UPLOAD_LIMIT)
            result = save_bytes(ctx.projects_dir, project, rel, data, overwrite=overwrite)
            self._send_json({"ok": True, **result}, status=201)
            return
        raise AppError(404, "Метод API не найден.", "not_found")

    def _dispatch_patch(self):
        path, _query = _parse_path(self.path)
        if not self._check_host():
            return
        if not path.startswith("/api/") or not self._check_api_access():
            if not path.startswith("/api/"):
                raise AppError(404, "Метод не найден.", "not_found")
            return
        rest = [p for p in path.split("/") if p][1:]
        ctx = self.ctx
        body = self._read_json()
        if len(rest) == 2 and rest[0] == "conversations":
            conv = ctx.db.get_conversation(rest[1])
            if not conv:
                raise AppError(404, "Диалог не найден.", "not_found")
            cfg = ctx.get_config()
            title = None
            model = None
            if "title" in body:
                title = " ".join(str(body.get("title") or "").split())
                if not title:
                    raise AppError(400, "Название диалога не может быть пустым.")
                if len(title) > 120:
                    raise AppError(400, "Название диалога слишком длинное (максимум 120 символов).")
            if "model" in body and body.get("model") is not None:
                model = str(body["model"])
                if model not in effective_models(cfg):
                    raise AppError(400, "Модель недоступна в текущем режиме.")
            updated = ctx.db.update_conversation(conv["id"], title=title, model=model)
            self._send_json({"conversation": updated})
            return
        if len(rest) == 2 and rest[0] == "projects":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            name = validate_project_name(body.get("name"))
            other = ctx.db.find_project_by_name(name)
            if other and other["id"] != project["id"]:
                raise AppError(409, f"Проект «{name}» уже существует.", "exists")
            updated = ctx.db.rename_project(project["id"], name)
            self._send_json({"project": updated})
            return
        raise AppError(404, "Метод API не найден.", "not_found")

    def _dispatch_delete(self):
        path, query = _parse_path(self.path)
        if not self._check_host():
            return
        if not path.startswith("/api/"):
            raise AppError(404, "Метод не найден.", "not_found")
        if not self._check_api_access():
            return
        rest = [p for p in path.split("/") if p][1:]
        ctx = self.ctx
        if len(rest) == 2 and rest[0] == "conversations":
            if not ctx.db.delete_conversation(rest[1]):
                raise AppError(404, "Диалог не найден.", "not_found")
            self._send_json({"ok": True})
            return
        if len(rest) == 3 and rest[0] == "projects" and rest[2] == "file":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            rel = _q(query, "path")
            result = delete_path(ctx.projects_dir, project, rel)
            self._send_json({"ok": True, **result})
            return
        if len(rest) == 2 and rest[0] == "projects":
            project = ctx.db.get_project(rest[1])
            if not project:
                raise AppError(404, "Проект не найден.", "not_found")
            root = (ctx.projects_dir / project["dir"]).resolve()
            if root.exists():
                try:
                    shutil.rmtree(root)
                except OSError as exc:
                    raise AppError(400, f"Не удалось удалить файлы проекта: {exc}")
            ctx.db.delete_project(project["id"])
            self._send_json({"ok": True})
            return
        raise AppError(404, "Метод API не найден.", "not_found")

    # -- Проекты ---------------------------------------------------------
    def _create_project(self):
        ctx = self.ctx
        body = self._read_json()
        name = validate_project_name(body.get("name"))
        if ctx.db.find_project_by_name(name):
            raise AppError(409, f"Проект «{name}» уже существует.", "exists")
        project = ctx.db.create_project(name, "pending")
        directory = project["id"]
        try:
            (ctx.projects_dir / directory).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            ctx.db.delete_project(project["id"])
            raise AppError(400, f"Не удалось создать папку проекта: {exc}")
        # Обновляем dir (используем id как имя папки).
        conn = ctx.db.connect()
        try:
            with conn:
                conn.execute("UPDATE projects SET dir = ? WHERE id = ?", (directory, project["id"]))
        finally:
            conn.close()
        project = ctx.db.get_project(project["id"])
        self._send_json({"project": project}, status=201)

    def _generate_image(self, project):
        ctx = self.ctx
        body = self._read_json()
        cfg = ctx.get_config()
        if not is_configured(cfg):
            raise AppError(400, "Шлюз не настроен: укажите API-ключ в настройках.", "not_configured")
        prompt = str(body.get("prompt") or "").strip()
        size = str(body.get("size") or "1024x1024")
        quality = str(body.get("quality") or "medium")
        rel = str(body.get("path") or "").strip()
        if not rel:
            raise AppError(400, "Укажите имя файла для сохранения изображения.")
        try:
            rel = validate_rel(rel)
        except AppError as exc:
            raise AppError(400, f"Некорректный путь сохранения: {exc.message}")
        if not prompt:
            raise AppError(400, "Опишите изображение, которое нужно сгенерировать.")
        if size not in ALLOWED_SIZES:
            raise AppError(400, "Недопустимый размер изображения.")
        if quality not in ALLOWED_QUALITIES:
            raise AppError(400, "Недопустимое качество изображения.")
        timeout = max(300, int(cfg.get("timeout_sec") or 120))
        try:
            img = generate_image(cfg, prompt, size=size, quality=quality, timeout=timeout)
        except ProviderError as exc:
            raise AppError(502, exc.message, exc.code, {"upstream_status": exc.status}) from None
        ext = img["ext"]
        root_name, suffix = os.path.splitext(rel)
        suffix_low = suffix.lower()
        if suffix_low in (".png", ".jpg", ".jpeg", ".webp"):
            if not (ext == ".jpg" and suffix_low in (".jpg", ".jpeg")):
                rel = root_name + ext
        elif not suffix_low or suffix_low not in IMAGE_EXTENSIONS:
            rel = rel + ext
        try:
            saved = save_bytes(ctx.projects_dir, project, rel, img["bytes"], overwrite=True, limit=30 * 1024 * 1024)
        except AppError as exc:
            raise exc
        usage = img.get("usage") if isinstance(img.get("usage"), dict) else {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        ctx.db.log_usage(
            None, cfg.get("provider") or "", VOPROS_IMAGE_MODEL, in_tok, out_tok,
            img.get("cost_usd"), img.get("balance_usd"),
        )
        self._send_json(
            {
                "ok": True,
                "path": saved["path"],
                "size": saved["size"],
                "mime": img["mime"],
                "model": VOPROS_IMAGE_MODEL,
                "cost_usd": img.get("cost_usd"),
                "balance_usd": img.get("balance_usd"),
            },
            status=201,
        )

    # -- Активация по коду (Vopros API) ----------------------------------
    def _api_onboarding_redeem(self):
        ctx = self.ctx
        body = self._read_json()
        cfg = ctx.get_config()
        raw_base = body.get("base_url")
        if custom_gateway_allowed():
            if raw_base is None or str(raw_base).strip() == "":
                raw_base = cfg.get("base_url") or VOPROS_BASE_URL
            base_url = validate_base_url(raw_base, required=True)
        else:
            requested = str(raw_base or "").strip().rstrip("/")
            if requested and requested != VOPROS_BASE_URL:
                raise AppError(400, "Базовый URL шлюза зафиксирован: https://api.vopros-ii.ru.", "gateway_locked")
            base_url = VOPROS_BASE_URL
        try:
            result = redeem_invite(
                base_url,
                str(body.get("code") or ""),
                name=str(body.get("name") or ""),
                device_name=str(body.get("device_name") or "").strip() or socket.gethostname(),
                device_id=get_device_id(ctx.data_dir),
            )
        except AppError:
            raise
        except ProviderError as exc:
            if exc.code in ("invalid_grant", "invalid_code", "missing_code", "not_supported", "bad_request"):
                status = 400
            elif exc.code == "rate_limited":
                status = 429
            elif exc.code == "account_disabled" or exc.status == 403:
                status = 403
            else:
                status = 502
            extra = {"upstream_status": exc.status} if exc.status is not None else None
            raise AppError(status, exc.message, exc.code, extra) from None
        api_key = result["api_key"]
        info = result["onboarding"]
        updated = ctx.config_store.update(
            {
                "provider": PROVIDER_VOPROS,
                "base_url": base_url,
                "api_key": api_key,
                "auth_type": "bearer",
                "models": list(VOPROS_MODELS),
                "default_model": "deepseek-flash",
                "claude_model": "deepseek-flash",
                "setup_complete": True,
            }
        )
        try:
            now = utc_now()
            ctx.db.set_meta("last_balance_usd", f"{float(info.get('balance_usd') or 0):.6f}")
            ctx.db.set_meta("last_balance_at", now)
        except Exception:
            traceback.print_exc()
        self._send_json(
            {
                "ok": True,
                "onboarding": info,
                "settings": ctx.get_public_settings(),
                "status": ctx.get_status(),
                "onboarding_required": onboarding_required(updated),
            }
        )

    # -- Баланс и пополнение (Vopros API) --------------------------------
    def _ensure_balance_available(self, cfg):
        if cfg.get("provider") != PROVIDER_VOPROS:
            raise AppError(
                400,
                "Баланс и пополнение доступны в режиме «Vopros API». Переключите режим в настройках.",
                "not_supported",
            )
        if not (cfg.get("api_key") or "").strip():
            raise AppError(
                400,
                "Не указан API-ключ — добавьте его в настройках, чтобы видеть баланс и пополнять его.",
                "not_configured",
            )

    def _api_balance_get(self):
        ctx = self.ctx
        cfg = ctx.get_config()
        self._ensure_balance_available(cfg)
        try:
            balance = fetch_balance(cfg)
        except ProviderError as exc:
            raise AppError(502, exc.message, exc.code, {"upstream_status": exc.status}) from None
        now = utc_now()
        try:
            ctx.db.set_meta("last_balance_usd", f"{float(balance.get('balance_usd') or 0):.6f}")
            ctx.db.set_meta("last_balance_at", now)
        except Exception:
            traceback.print_exc()
        payments = ctx.db.list_payments(12)
        self._send_json({"balance": balance, "fetched_at": now, "payments": payments})

    def _api_balance_topup(self):
        ctx = self.ctx
        cfg = ctx.get_config()
        self._ensure_balance_available(cfg)
        body = self._read_json()
        currency = body.get("currency")
        if currency not in (None, "", "RUB", "rub"):
            raise AppError(400, "Поддерживается только пополнение в рублях (RUB).")
        base = f"http://127.0.0.1:{ctx.port}"
        try:
            payment = create_topup(
                cfg,
                body.get("amount_rub"),
                return_url=f"{base}/pay/return",
                fail_url=f"{base}/pay/fail",
            )
        except ProviderError as exc:
            raise AppError(502, exc.message, exc.code, {"upstream_status": exc.status}) from None
        try:
            ctx.db.add_payment(payment)
        except Exception:
            traceback.print_exc()
        payments = ctx.db.list_payments(12)
        self._send_json({"payment": payment, "payments": payments}, status=201)

    def _open_project_folder(self, project):
        ctx = self.ctx
        target = project_root(ctx.projects_dir, project)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise AppError(500, f"Не удалось создать папку проекта: {exc}")
        no_shell = os.environ.get("AIWS_NO_SHELL_OPEN", "").strip().lower() in ("1", "true", "yes", "on")
        if no_shell:
            self._send_json({"ok": True, "opened": False, "path": str(target)})
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(str(target))  # noqa: S606
            else:
                raise OSError("Открытие папки поддерживается только в Windows.")
        except OSError as exc:
            raise AppError(500, f"Не удалось открыть папку проекта: {exc}")
        self._send_json({"ok": True, "opened": True, "path": str(target)})

    # -- Claude Code -----------------------------------------------------
    def _claude_launch(self):
        ctx = self.ctx
        body = self._read_json()
        project = ctx.db.get_project(str(body.get("project_id") or ""))
        if not project:
            raise AppError(404, "Выберите проект: он не найден.", "not_found")
        project_dir = (ctx.projects_dir / project["dir"]).resolve()
        project_dir.mkdir(parents=True, exist_ok=True)
        cfg = ctx.get_config()
        result = launch_claude(
            cfg, project_dir, project["name"], bridge_port=ctx.port, config_dir=ctx.data_dir / "claude"
        )
        self._send_json(result)

    def _claude_write_settings(self):
        ctx = self.ctx
        body = self._read_json()
        project = ctx.db.get_project(str(body.get("project_id") or ""))
        if not project:
            raise AppError(404, "Выберите проект: он не найден.", "not_found")
        project_dir = (ctx.projects_dir / project["dir"]).resolve()
        project_dir.mkdir(parents=True, exist_ok=True)
        cfg = ctx.get_config()
        result = write_project_settings(cfg, project_dir, bridge_port=ctx.port)
        self._send_json(result)

    # -- Чат (SSE) -------------------------------------------------------
    def _handle_chat(self):
        ctx = self.ctx
        body = self._read_json()
        cfg = ctx.get_config()
        db = ctx.db
        message = body.get("message")
        if not isinstance(message, str) or not message.strip():
            raise AppError(400, "Введите сообщение.")
        message = message.strip()
        if len(message) > 60000:
            raise AppError(400, "Сообщение слишком длинное (максимум 60 000 символов).")
        if not is_configured(cfg):
            raise AppError(400, "Шлюз не настроен: укажите API-ключ в настройках или включите демо-режим.", "not_configured")
        models = effective_models(cfg)
        if not models:
            raise AppError(400, "В настройках не указано ни одной модели.")
        conv_id = body.get("conversation_id")
        conv = None
        if conv_id:
            conv = db.get_conversation(str(conv_id))
            if not conv:
                raise AppError(404, "Диалог не найден. Возможно, он был удалён.", "not_found")
        requested_model = body.get("model")
        if requested_model:
            model = str(requested_model)
            if model not in models:
                raise AppError(400, "Выбранная модель недоступна в текущем режиме. Обновите страницу или выберите другую модель.")
        elif conv and conv.get("model") in models:
            model = conv["model"]
        else:
            model = effective_default_model(cfg)

        if conv is None:
            conv = db.create_conversation(title=auto_title(message), model=model)
        elif conv.get("model") != model or not conv.get("model"):
            conv = db.update_conversation(conv["id"], model=model) or conv

        db.add_message(conv["id"], "user", message, model=model)
        history = db.list_messages(conv["id"])
        context = build_context(history)
        system_prompt = cfg.get("system_prompt") or ""

        provider = get_chat_provider(cfg, model)
        gen = provider.stream_chat(
            context,
            model=model,
            system=system_prompt,
            max_tokens=int(cfg.get("max_tokens") or 4096),
            temperature=cfg.get("temperature"),
            timeout=int(cfg.get("timeout_sec") or 120),
        )

        # SSE-поток начинается сразу: сначала meta с диалогом, затем контент.
        # Ошибки шлюза (включая ошибку первого запроса) приходят событием error.
        self._start_sse()

        assistant_text = ""
        reasoning_text = ""
        usage_in = 0
        usage_out = 0
        cost_usd = None
        balance_usd = None
        stream_error = None
        client_gone = False
        status = "done"

        try:
            self._write_sse({"type": "meta", "conversation": conv})
            for ev in gen:
                etype = ev.get("type")
                if etype == "delta":
                    text = ev.get("text") or ""
                    if text:
                        assistant_text += text
                        self._write_sse({"type": "delta", "text": text})
                elif etype == "reasoning":
                    text = ev.get("text") or ""
                    if text:
                        reasoning_text += text
                        self._write_sse({"type": "reasoning", "text": text})
                elif etype == "billing":
                    if ev.get("cost_usd") is not None:
                        cost_usd = float(ev["cost_usd"])
                    if ev.get("balance_usd") is not None:
                        balance_usd = float(ev["balance_usd"])
                elif etype == "usage":
                    try:
                        usage_in = max(usage_in, int(ev.get("input_tokens") or 0))
                        usage_out = max(usage_out, int(ev.get("output_tokens") or 0))
                    except (TypeError, ValueError):
                        pass
        except ClientDisconnected:
            client_gone = True
            status = "stopped"
        except ProviderError as exc:
            stream_error = exc.message
        except Exception:
            traceback.print_exc()
            stream_error = "Внутренняя ошибка при получении ответа. Подробности — в окне сервера."
        finally:
            try:
                gen.close()
            except Exception:
                pass

        # Если модель не выдала финальный текст — объясняем причину.
        if not stream_error and not client_gone and not assistant_text.strip():
            if reasoning_text.strip():
                stream_error = (
                    "Модель израсходовала лимит токенов на размышления и не успела дать ответ. "
                    f"Увеличьте «Лимит токенов ответа» в настройках (сейчас {cfg.get('max_tokens')}) и повторите запрос."
                )
            else:
                stream_error = "Модель вернула пустой ответ. Попробуйте переформулировать запрос или увеличить лимит токенов."

        if stream_error and status == "done":
            status = "error"

        # Оценки токенов, если шлюз не прислал usage.
        if not usage_in:
            usage_in = max(1, estimate_tokens(system_prompt + "".join(m["content"] for m in context)))
        if not usage_out:
            usage_out = max(1, estimate_tokens(assistant_text + reasoning_text)) if (assistant_text or reasoning_text) else 0

        is_demo = cfg.get("provider") == PROVIDER_DEMO
        cost_for_log = None if is_demo else cost_usd
        if cost_for_log is None and not is_demo and (usage_in or usage_out):
            cost_for_log = estimate_cost(model, usage_in, usage_out)

        saved_message = None
        has_partial = bool(assistant_text or reasoning_text)
        if has_partial or (status == "done" and not stream_error):
            saved_message = db.add_message(
                conv["id"], "assistant", assistant_text, model=model,
                input_tokens=usage_in, output_tokens=usage_out, status=status,
                reasoning=reasoning_text,
            )
        if (usage_in or usage_out) and (saved_message is not None or status == "error" and has_partial):
            db.log_usage(conv["id"], cfg.get("provider") or "", model, usage_in, usage_out, cost_for_log, balance_usd)

        conv_final = db.get_conversation(conv["id"]) or conv
        if client_gone:
            return
        if stream_error:
            payload = {
                "type": "error",
                "message": stream_error,
                "partial": has_partial,
                "conversation": conv_final,
                "message_saved": saved_message,
                "usage": {"input_tokens": usage_in, "output_tokens": usage_out},
                "cost_usd": cost_for_log,
                "balance_usd": balance_usd,
            }
            try:
                self._write_sse(payload)
            except ClientDisconnected:
                pass
            return
        try:
            self._write_sse(
                {
                    "type": "done",
                    "conversation": conv_final,
                    "message": saved_message,
                    "usage": {"input_tokens": usage_in, "output_tokens": usage_out},
                    "cost_usd": cost_for_log,
                    "balance_usd": balance_usd,
                }
            )
        except ClientDisconnected:
            pass

    # -- Локальный мост Claude Code --------------------------------------
    def _bridge_token_from_request(self):
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        if auth:
            return auth.strip()
        return (self.headers.get("X-API-Key") or "").strip()

    def _bridge_auth_ok(self):
        expected = (self.ctx.get_config().get("bridge_token") or "").strip()
        provided = self._bridge_token_from_request()
        if not expected or not provided:
            return False
        return hmac.compare_digest(provided, expected)

    def _bridge_models(self):
        if not self._host_ok():
            self._send_error(403, "Недопустимый Host.", "forbidden_host")
            return
        if not self._bridge_auth_ok():
            self._send_anthropic_error(401, "authentication_error", "Неверный токен локального моста Claude Code.")
            return
        cfg = self.ctx.get_config()
        ids = []
        for m in ["deepseek-flash"] + ([cfg.get("claude_model")] if cfg.get("claude_model") else []):
            if m in ("deepseek-flash", "deepseek-v4-pro") and m not in ids:
                ids.append(m)
        data = []
        for m in ids:
            info = MODEL_CATALOG.get(m, {})
            data.append({"id": m, "type": "model", "display_name": info.get("label") or m, "created_at": "2025-01-01T00:00:00Z"})
        self._send_json({"data": data, "has_more": False, "first_id": ids[0] if ids else None, "last_id": ids[-1] if ids else None})

    def _log_bridge_usage(self, stats, model):
        try:
            inp = int(stats.get("input_tokens") or 0)
            out = int(stats.get("output_tokens") or 0)
            if not inp and not out:
                return
            cost = stats.get("cost_usd")
            if cost is None:
                cost = estimate_cost(model, inp, out)
            self.ctx.db.log_usage(None, "claude-code", model, inp, out, cost, stats.get("balance_usd"))
        except Exception:
            traceback.print_exc()

    def _bridge_post(self, path):
        ctx = self.ctx
        if not self._bridge_auth_ok():
            self._send_anthropic_error(401, "authentication_error", "Неверный токен локального моста Claude Code.")
            return
        try:
            body = self._read_json(max_len=25_000_000)
        except AppError as exc:
            self._send_anthropic_error(exc.status, "invalid_request_error", exc.message)
            return
        if not isinstance(body, dict):
            self._send_anthropic_error(400, "invalid_request_error", "Ожидался JSON-объект.")
            return
        if path == "/v1/messages/count_tokens":
            self._send_json({"input_tokens": estimate_count_tokens(body)})
            return

        cfg = ctx.get_config()
        try:
            if body.get("stream"):
                model, payload, estimated = build_openai_payload(cfg, body)
                try:
                    resp, _timeout = open_bridge_upstream(cfg, payload, stream=True)
                except ProviderError as exc:
                    raise map_provider_error(exc) from None
                stats = {
                    "input_tokens": estimated, "output_tokens": 0,
                    "finish_reason": None, "tool_calls": 0,
                    "cost_usd": None, "balance_usd": None,
                }
                billing = extract_billing(resp.headers)
                if billing:
                    stats["cost_usd"] = billing.get("cost_usd")
                    stats["balance_usd"] = billing.get("balance_usd")
                self._start_sse(anthropic=True)
                try:
                    try:
                        for ev_name, data in iter_bridge_stream(resp, model, estimated, stats):
                            self._write_anthropic_sse(ev_name, data)
                    except ClientDisconnected:
                        raise
                    except ProviderError as exc:
                        try:
                            self._write_anthropic_sse("error", bridge_error_dict("api_error", exc.message))
                        except ClientDisconnected:
                            pass
                    except Exception as exc:  # noqa: BLE001
                        traceback.print_exc()
                        try:
                            self._write_anthropic_sse(
                                "error", bridge_error_dict("api_error", f"Внутренняя ошибка моста: {exc}")
                            )
                        except ClientDisconnected:
                            pass
                finally:
                    try:
                        resp.close()
                    except Exception:
                        pass
                    self._log_bridge_usage(stats, model)
                return

            message, stats = bridge_complete_nonstream(cfg, body)
            self._log_bridge_usage(stats, message.get("model") or "deepseek-flash")
            self._send_json(message)
        except BridgeError as exc:
            if self._headers_sent:
                try:
                    self._write_anthropic_sse("error", bridge_error_dict(exc.error_type, exc.message))
                except ClientDisconnected:
                    pass
            else:
                self._send_anthropic_error(exc.status, exc.error_type, exc.message)
        except ClientDisconnected:
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            if self._headers_sent:
                try:
                    self._write_anthropic_sse("error", bridge_error_dict("api_error", f"Внутренняя ошибка моста: {exc}"))
                except ClientDisconnected:
                    pass
            else:
                self._send_anthropic_error(500, "api_error", f"Внутренняя ошибка моста: {exc}")

    # -- Возврат из платёжной страницы -----------------------------------
    def _pay_redirect(self, path, query):
        """Переадресация с /billing/return (Platega -> Vopros API -> сюда) в UI.

        Ничего не меняет и не требует токена: только перенаправляет браузер на
        локальную страницу баланса, где UI опрашивает /v1/balance. Баланс
        зачисляется исключительно по webhook Platega.
        """
        status = (_q(query, "status") or "").strip().lower()
        if status not in ("success", "failed"):
            status = "failed" if path == "/pay/fail" else "success"
        payment_id = re.sub(r"[^A-Za-z0-9_.:-]", "", _q(query, "payment_id") or "")[:80]
        params = {"topup": status}
        if payment_id:
            params["payment_id"] = payment_id
        self._discard_unread_body()
        self.send_response(302)
        self.send_header("Location", "/#/balance?" + urlencode(params))
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self._common_headers()
        self.end_headers()
        self._headers_sent = True

    # -- Предпросмотр HTML ------------------------------------------------
    def _serve_preview(self, path):
        """Отдаёт файл проекта для iframe-предпросмотра (ссылка содержит preview_token)."""
        ctx = self.ctx
        rest = path[len("/preview/"):]
        parts = rest.split("/", 2)
        if len(parts) < 3:
            raise AppError(404, "Файл предпросмотра не найден.", "not_found")
        token, project_id, rel = parts
        if not hmac.compare_digest(token, ctx.preview_token):
            raise AppError(401, "Ссылка предпросмотра устарела. Обновите страницу.", "unauthorized")
        project = ctx.db.get_project(project_id)
        if not project:
            raise AppError(404, "Проект не найден.", "not_found")
        # Каталог (например, sub/ или корень проекта) открывается по index.html.
        if not rel or rel.endswith("/"):
            rel += "index.html"
        try:
            _root, target, _norm = resolve_existing_file(ctx.projects_dir, project, rel)
        except AppError as exc:
            # Если запрошен каталог без слэша (например, /preview/token/id/sub), пробуем sub/index.html.
            if exc.status in (400, 404):
                try:
                    _root, target, _norm = resolve_existing_file(ctx.projects_dir, project, rel + "/index.html")
                except AppError:
                    raise exc from None
            else:
                raise
        self._send_preview_file(target)

    def _send_preview_file(self, path):
        path = Path(path)
        if not path.is_file():
            raise AppError(404, "Файл не найден.", "not_found")
        size = path.stat().st_size
        ctype = guess_mime(path.name)
        self._discard_unread_body()
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Content-Security-Policy", PREVIEW_CSP)
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.end_headers()
            self._headers_sent = True
            if self.command == "HEAD":
                return
            with open(path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, OSError):
            self.close_connection = True

    # -- Статика ---------------------------------------------------------
    def _serve_static(self, path):
        ctx = self.ctx
        if path in ("/", "/index.html"):
            index_path = ctx.web_dir / "index.html"
            try:
                html = index_path.read_text(encoding="utf-8")
            except OSError:
                raise AppError(500, "Не найден файл интерфейса index.html.")
            html = (
                html.replace("__AIWS_TOKEN__", html_lib.escape(ctx.token, quote=True))
                .replace("__AIWS_PREVIEW_TOKEN__", html_lib.escape(ctx.preview_token, quote=True))
                .replace("__AIWS_VERSION__", html_lib.escape(VERSION, quote=True))
                .replace("__AIWS_NAME__", html_lib.escape(APP_NAME))
            )
            self._send_bytes(html.encode("utf-8"), content_type="text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            icon = ctx.app_dir / "icon.ico"
            if icon.is_file():
                self._send_bytes(icon.read_bytes(), content_type="image/x-icon")
                return
            raise AppError(404, "Файл не найден.", "not_found")
        if path.startswith("/assets/"):
            rel = path[len("/assets/"):]
            if not rel or ".." in rel.replace("\\", "/").split("/"):
                raise AppError(404, "Файл не найден.", "not_found")
            assets_dir = (ctx.web_dir / "assets").resolve()
            target = (assets_dir / rel).resolve()
            try:
                inside = os.path.commonpath([str(assets_dir), str(target)]) == str(assets_dir)
            except ValueError:
                inside = False
            if not inside or not target.is_file():
                raise AppError(404, "Файл не найден.", "not_found")
            self._send_bytes(target.read_bytes(), content_type=guess_mime(target.name))
            return
        raise AppError(404, "Страница не найдена.", "not_found")


# ---------------------------------------------------------------------------
# Запуск, поиск уже работающего экземпляра, остановка
# ---------------------------------------------------------------------------

def _instance_info(data_dir):
    path = Path(data_dir) / "instance.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def find_running_instance(data_dir):
    info = _instance_info(data_dir)
    if not info or not info.get("url"):
        return None
    try:
        with urllib.request.urlopen(info["url"].rstrip("/") + "/api/ping", timeout=1.2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("app") == APP_ID:
            return info
    except Exception:
        return None
    return None


def _write_instance(ctx, port):
    info = {
        "app": APP_ID,
        "version": VERSION,
        "pid": os.getpid(),
        "port": port,
        "url": f"http://127.0.0.1:{port}",
        "token": ctx.token,
        "started_at": utc_now(),
    }
    tmp = ctx.instance_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, ctx.instance_path)


def _remove_instance(ctx):
    try:
        info = _instance_info(ctx.data_dir)
        if info and int(info.get("pid") or -1) == os.getpid():
            ctx.instance_path.unlink(missing_ok=True)
    except Exception:
        pass


def create_server(ctx, preferred_port, attempts=50):
    handler_cls = type("BoundHandler", (Handler,), {})
    last_exc = None
    for port in range(int(preferred_port), int(preferred_port) + attempts):
        try:
            server = WorkspaceHTTPServer(("127.0.0.1", port), handler_cls)
        except OSError as exc:
            last_exc = exc
            continue
        ctx.port = port
        server.ctx = ctx
        ctx.server = server
        return server, port
    raise RuntimeError(f"Не удалось занять локальный порт: {last_exc}")


def _configure_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _print_banner(ctx, url):
    cfg = ctx.get_config()
    provider = cfg.get("provider")
    print("=" * 64, flush=True)
    print(f"  {APP_NAME} — версия {VERSION}", flush=True)
    print(f"  Адрес:      {url}", flush=True)
    print(f"  Данные:     {ctx.data_dir}", flush=True)
    print(f"  Режим ИИ:   {cfg.get('provider')} (ключ {'сохранён' if cfg.get('api_key') else 'не задан'})", flush=True)
    if provider == PROVIDER_DEMO:
        print("  Демо-режим: ответы формируются локально.", flush=True)
    print("-" * 64, flush=True)
    print("  Не закрывайте это окно, пока работаете в браузере.", flush=True)
    print("  Остановить сервер: Ctrl+C или stop.bat.", flush=True)
    print("=" * 64, flush=True)


def main(argv=None):
    _configure_console()
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--open", action="store_true", help="Открыть браузер после запуска")
    parser.add_argument("--port", type=int, default=int(os.environ.get("AIWS_PORT") or DEFAULT_PORT))
    parser.add_argument("--data-dir", default=os.environ.get("AIWS_DATA_DIR") or None)
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)
    if args.version:
        print(VERSION)
        return 0
    data_dir = Path(args.data_dir).resolve() if args.data_dir else (BASE_DIR / "data").resolve()

    existing = find_running_instance(data_dir)
    if existing:
        url = existing["url"]
        print(f"{APP_NAME} уже запущено: {url}", flush=True)
        if args.open:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        return 0

    # Удаляем устаревший instance.json
    stale = Path(data_dir) / "instance.json"
    if stale.exists():
        try:
            stale.unlink()
        except OSError:
            pass

    ctx = AppContext(BASE_DIR, data_dir)
    try:
        server, port = create_server(ctx, args.port)
    except RuntimeError as exc:
        print(f"[Ошибка] {exc}", file=sys.stderr, flush=True)
        return 1
    ctx.port = port
    url = f"http://127.0.0.1:{port}"
    _write_instance(ctx, port)
    _print_banner(ctx, url)

    def _handle_signal(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig_name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except Exception:
                pass

    if args.open:
        def _open():
            time.sleep(0.45)
            try:
                webbrowser.open(url)
            except Exception as exc:
                print(f"[browser] Не удалось открыть браузер автоматически: {exc}. Откройте {url} вручную.", flush=True)
        threading.Thread(target=_open, daemon=True).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nОстановка сервера...", flush=True)
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        _remove_instance(ctx)
        print("Сервер остановлен.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
