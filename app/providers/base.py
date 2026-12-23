"""Общие HTTP/SSE-утилиты для провайдеров."""

import http.client
import json
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlparse

from config import api_root, api_url  # noqa: F401  (реэкспорт для провайдеров)

USER_AGENT = "AIStudentWorkspace/1.0"


class ProviderError(Exception):
    def __init__(self, message, status=None, code="provider_error", retryable=False):
        super().__init__(message)
        self.message = str(message)
        self.status = status
        self.code = code
        self.retryable = bool(retryable)


def _detail_from_body(text):
    """Достаёт человекочитаемое сообщение об ошибке из тела ответа шлюза."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        obj = json.loads(text)
    except Exception:
        return " ".join(text.split())[:500]
    if isinstance(obj, dict):
        err = obj.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type") or err.get("code")
            if msg:
                return str(msg)[:600]
        if isinstance(err, str) and err:
            return err[:600]
        detail = obj.get("detail")
        if isinstance(detail, str):
            return detail[:600]
        if isinstance(detail, list):
            parts = []
            for item in detail[:5]:
                if isinstance(item, dict):
                    parts.append(str(item.get("msg") or item.get("message") or item))
                else:
                    parts.append(str(item))
            return "; ".join(parts)[:600]
        if obj.get("message"):
            return str(obj["message"])[:600]
    return ""


def friendly_http_error(status, body_text, url="", prefix=""):
    detail = _detail_from_body(body_text)
    status = int(status)
    retryable = status in (408, 425, 429, 500, 502, 503, 504)
    code = "http_error"
    if status == 400:
        base = "Шлюз отклонил запрос (HTTP 400). Проверьте модель и параметры."
        code = "bad_request"
    elif status == 401:
        base = "Неверный или отозванный API-ключ (HTTP 401). Проверьте ключ в настройках."
        code = "auth_error"
    elif status == 402:
        base = "Недостаточно средств на балансе шлюза (HTTP 402). Пополните баланс или уменьшите лимит токенов."
        code = "insufficient_balance"
    elif status == 403:
        base = "Доступ запрещён (HTTP 403)."
        code = "forbidden"
    elif status == 404:
        base = "Ресурс или модель не найдены (HTTP 404). Проверьте модель и базовый URL."
        code = "not_found"
    elif status == 413:
        base = "Слишком большой запрос (HTTP 413)."
        code = "too_large"
    elif status == 429:
        base = "Превышен лимит запросов (HTTP 429). Повторите попытку немного позже."
        code = "rate_limited"
    elif status in (500, 502, 503, 504):
        base = f"Шлюз или провайдер временно недоступен (HTTP {status}). Повторите попытку позже."
        code = "upstream_unavailable"
    else:
        base = f"Ошибка шлюза (HTTP {status})."
    message = (prefix + base) if prefix else base
    if detail:
        message += f" Ответ шлюза: {detail}"
    return ProviderError(message, status=status, code=code, retryable=retryable)


def open_upstream(url, headers, payload=None, timeout=120, method=None):
    """Открывает HTTP-соединение со шлюзом и возвращает ответ или бросает ProviderError."""
    parsed = urlparse(url)
    host = parsed.netloc or url
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method or ("POST" if data is not None else "GET"))
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(131072)
        except Exception:
            raw = b""
        text = raw.decode("utf-8", "replace")
        raise friendly_http_error(exc.code, text, url) from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise ProviderError(
                f"Превышено время ожидания ответа шлюза ({int(timeout)} с). Попробуйте ещё раз или увеличьте таймаут в настройках.",
                code="timeout",
                retryable=True,
            ) from None
        if isinstance(reason, ssl.SSLError):
            raise ProviderError(f"Ошибка TLS при подключении к шлюзу: {reason}", code="tls_error") from None
        raise ProviderError(
            f"Не удалось подключиться к шлюзу {host}: {reason}. Проверьте базовый URL в настройках и доступ к интернету.",
            code="connection_error",
            retryable=True,
        ) from None
    except (TimeoutError, socket.timeout):
        raise ProviderError(
            f"Превышено время ожидания ответа шлюза ({int(timeout)} с).", code="timeout", retryable=True
        ) from None
    except ssl.SSLError as exc:
        raise ProviderError(f"Ошибка TLS при подключении к шлюзу: {exc}", code="tls_error") from None
    except (OSError, http.client.HTTPException) as exc:
        raise ProviderError(f"Не удалось подключиться к шлюзу {host}: {exc}", code="connection_error", retryable=True) from None


def iter_sse(response, timeout=None):
    """Итерирует SSE-события ответа: возвращает (event_name, data_str)."""
    event_name = None
    data_lines = []
    while True:
        try:
            raw = response.readline()
        except (TimeoutError, socket.timeout):
            raise ProviderError(
                f"Шлюз перестал присылать данные (таймаут {int(timeout) if timeout else ''} с).",
                code="timeout",
                retryable=True,
            ) from None
        except (OSError, http.client.HTTPException) as exc:
            raise ProviderError(
                f"Соединение со шлюзом прервалось: {exc}", code="connection_error", retryable=True
            ) from None
        if not raw:
            break
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if data_lines:
                yield event_name, "\n".join(data_lines)
            event_name = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value.strip()
        elif field == "data":
            data_lines.append(value)
    if data_lines:
        yield event_name, "\n".join(data_lines)


def read_json_response(response, timeout=None):
    """Читает тело ответа как JSON с понятными ошибками."""
    try:
        raw = response.read()
    except (TimeoutError, socket.timeout):
        raise ProviderError(
            f"Превышено время ожидания ответа шлюза ({int(timeout) if timeout else ''} с).",
            code="timeout",
            retryable=True,
        ) from None
    except (OSError, http.client.HTTPException) as exc:
        raise ProviderError(f"Соединение со шлюзом прервалось: {exc}", code="connection_error", retryable=True) from None
    text = raw.decode("utf-8", "replace")
    return parse_json_text(text)


def parse_json_text(text):
    text = (text or "").strip()
    if not text:
        raise ProviderError("Шлюз вернул пустой ответ.", code="bad_response")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        snippet = " ".join(text.split())[:200]
        raise ProviderError(f"Шлюз вернул не JSON: {snippet}", code="bad_response") from None


def _parse_money(value):
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def extract_billing(headers):
    """Возвращает cost_usd/balance_usd из заголовков шлюза (если они есть)."""
    if headers is None:
        return {}
    cost = _parse_money(headers.get("X-Billing-Cost-USD"))
    balance = _parse_money(headers.get("X-Balance-USD"))
    result = {}
    if cost is not None:
        result["cost_usd"] = cost
    if balance is not None:
        result["balance_usd"] = balance
    return result


def build_headers(config, accept="application/json", extra=None):
    headers = {
        "Content-Type": "application/json",
        "Accept": accept,
        "User-Agent": USER_AGENT,
    }
    auth_type = config.get("auth_type") or "bearer"
    token = (config.get("api_key") or "").strip()
    if auth_type == "bearer":
        if token:
            headers["Authorization"] = f"Bearer {token}"
    elif auth_type == "x-api-key":
        if token:
            headers["X-API-Key"] = token
    extra_headers = config.get("extra_headers") or {}
    for name, value in extra_headers.items():
        headers[str(name)] = str(value)
    if extra:
        headers.update(extra)
    return headers


def ensure_key(config):
    auth_type = config.get("auth_type") or "bearer"
    if auth_type == "none":
        return
    if not (config.get("api_key") or "").strip():
        raise ProviderError(
            "Не указан API-ключ. Добавьте его в разделе «Настройки» или включите демо-режим.",
            code="not_configured",
        )


def content_to_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                if isinstance(part.get("text"), str):
                    parts.append(part["text"])
        return "".join(parts)
    return ""


def error_message_from_obj(obj):
    if not isinstance(obj, dict):
        return "Шлюз сообщил об ошибке."
    err = obj.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("type") or err.get("code") or "Ошибка шлюза")
    if isinstance(err, str) and err:
        return err
    if obj.get("message"):
        return str(obj["message"])
    return "Шлюз сообщил об ошибке."


def fetch_model_ids(config, timeout=20, extra_headers=None):
    """GET /v1/models — используется для проверки подключения и списка моделей."""
    ensure_key(config)
    url = api_url(config.get("base_url"), "/v1/models")
    headers = build_headers(config, accept="application/json", extra=extra_headers or {})
    resp = open_upstream(url, headers, payload=None, timeout=timeout, method="GET")
    try:
        obj = read_json_response(resp, timeout=timeout)
    finally:
        try:
            resp.close()
        except Exception:
            pass
    return parse_model_list(obj)


def parse_model_list(obj):
    items = None
    if isinstance(obj, list):
        items = obj
    elif isinstance(obj, dict):
        for key in ("data", "models", "items", "result"):
            if isinstance(obj.get(key), list):
                items = obj[key]
                break
    if items is None:
        raise ProviderError("Шлюз вернул список моделей в неожиданном формате.", code="bad_response")
    ids = []
    for item in items:
        if isinstance(item, str):
            mid = item.strip()
        elif isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
        else:
            mid = ""
        if mid and mid not in ids:
            ids.append(mid)
    return ids


def estimate_tokens(text):
    if not text:
        return 0
    return max(1, int(round(len(text) / 4.0)))


def financial_pricing_hint(config):
    """Оценка стоимости, если шлюз не прислал X-Billing-Cost-USD."""
    from config import estimate_cost  # локальный импорт, чтобы избежать циклов

    return estimate_cost
