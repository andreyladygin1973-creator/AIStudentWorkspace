"""Vopros API: активация по коду (POST /v1/onboarding/redeem).

Код активации заменяет регистрацию, ручное создание ключа и его ввод:
рабочее место обменивает код на аккаунт и API-ключ. Ключ возвращается один раз
и сохраняется только локально в data/config.json.
"""

import json
import socket
import urllib.error
import urllib.request

from config import api_url
from errors import AppError
from providers.balance import normalize_balance
from providers.base import USER_AGENT, ProviderError

MAX_CODE_LEN = 200
MAX_TEXT_LEN = 120


def normalize_code(value):
    """Код активации: убираем лишние пробелы по краям (регистр и дефисы API игнорирует)."""
    return " ".join(str(value or "").strip().split())


def _clean_text(value):
    return " ".join(str(value or "").strip().split())[:MAX_TEXT_LEN]


def _error_parts(raw):
    try:
        obj = json.loads(raw)
    except Exception:
        return "", " ".join(str(raw or "").split())[:400]
    if not isinstance(obj, dict):
        return "", ""
    err = obj.get("error")
    if isinstance(err, dict):
        return (
            str(err.get("code") or err.get("type") or "").strip(),
            str(err.get("message") or err.get("type") or "").strip(),
        )
    if isinstance(err, str) and err:
        return "", err
    detail = obj.get("detail")
    if isinstance(detail, str):
        return "", detail
    if isinstance(detail, list):
        parts = []
        for item in detail[:5]:
            if isinstance(item, dict):
                parts.append(str(item.get("msg") or item.get("message") or item))
            else:
                parts.append(str(item))
        return "", "; ".join(parts)
    if obj.get("message"):
        return "", str(obj["message"])
    return "", ""


def _http_error(status, raw):
    code, detail = _error_parts(raw)
    status = int(status)
    if status == 400:
        if code == "invalid_grant" or not code:
            return ProviderError(
                "Код активации неверный, истёк, исчерпан или отозван. "
                "Проверьте код или запросите новый у преподавателя.",
                status=400,
                code="invalid_grant",
            )
        message = detail or "Шлюз отклонил код активации."
        return ProviderError(message, status=400, code=code or "bad_request")
    if status == 429:
        return ProviderError(
            "Слишком много неудачных попыток активации. Повторите попытку через 10 минут.",
            status=429,
            code="rate_limited",
            retryable=True,
        )
    if status == 403:
        return ProviderError(
            "Аккаунт, привязанный к этому устройству, отключён администратором. Обратитесь к преподавателю.",
            status=403,
            code="account_disabled",
        )
    if status == 404:
        return ProviderError(
            "Шлюз не поддерживает активацию по коду. Вставьте API-ключ вручную или проверьте базовый URL.",
            status=404,
            code="not_supported",
        )
    if status in (408, 500, 502, 503, 504):
        return ProviderError(
            f"Сервис активации временно недоступен (HTTP {status}). Повторите попытку позже.",
            status=502,
            code="upstream_unavailable",
            retryable=True,
        )
    message = "Шлюз отклонил активацию"
    if detail:
        message += f": {detail}"
    return ProviderError(message, status=status, code=code or "upstream_error")


def redeem_invite(base_url, code, name="", device_name="", device_id="", timeout=30):
    """Обменивает код активации на аккаунт и API-ключ.

    device_id — стабильный SHA-256 устройства (см. device_id.py); шлюз использует
    его, чтобы повторная активация с того же компьютера не давала новый бонус.
    Возвращает {"api_key": ..., "onboarding": {...без ключа...}}.
    """
    code = normalize_code(code)
    if not code:
        raise AppError(400, "Введите код активации с карточки ученика.", "missing_code")
    if len(code) > MAX_CODE_LEN:
        raise AppError(400, "Код активации слишком длинный. Проверьте, что скопировали его полностью.", "invalid_code")

    payload = {"code": code}
    name = _clean_text(name)
    device_name = _clean_text(device_name)
    device_id = str(device_id or "").strip()[:128]
    if name:
        payload["name"] = name
    if device_name:
        payload["device_name"] = device_name
    if device_id:
        payload["device_id"] = device_id

    url = api_url(base_url, "/v1/onboarding/redeem")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(131072).decode("utf-8", "replace")
        except Exception:
            body = ""
        raise _http_error(exc.code, body) from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise ProviderError(
                f"Превышено время ожидания активации ({int(timeout)} с). Попробуйте ещё раз.",
                code="timeout",
                retryable=True,
            ) from None
        raise ProviderError(
            f"Не удалось подключиться к шлюзу для активации: {reason}. Проверьте базовый URL и доступ к интернету.",
            code="connection_error",
            retryable=True,
        ) from None
    except (TimeoutError, socket.timeout):
        raise ProviderError(
            "Сервис активации не ответил вовремя. Попробуйте ещё раз.",
            code="timeout",
            retryable=True,
        ) from None
    except OSError as exc:
        raise ProviderError(
            f"Не удалось подключиться к шлюзу для активации: {exc}",
            code="connection_error",
            retryable=True,
        ) from None

    try:
        obj = json.loads(raw) if raw.strip() else None
    except json.JSONDecodeError:
        snippet = " ".join(raw.split())[:200]
        raise ProviderError(f"Шлюз вернул не JSON при активации: {snippet}", code="bad_response") from None
    if not isinstance(obj, dict):
        raise ProviderError("Шлюз вернул неожиданный ответ при активации.", code="bad_response")
    if obj.get("error"):
        code, detail = _error_parts(raw)
        raise ProviderError(detail or "Шлюз сообщил об ошибке активации.", code=code or "provider_error")
    api_key = str(obj.get("api_key") or "").strip()
    if not api_key:
        raise ProviderError("Шлюз не вернул API-ключ после активации кода.", code="bad_response")
    if obj.get("object") not in (None, "onboarding"):
        raise ProviderError("Шлюз вернул неожиданный ответ при активации.", code="bad_response")

    public = normalize_balance(obj)
    public["existing"] = bool(obj.get("existing"))
    invite = obj.get("invite") if isinstance(obj.get("invite"), dict) else {}
    public["invite"] = {
        "id": invite.get("id"),
        "label": str(invite.get("label") or ""),
    }
    return {"api_key": api_key, "onboarding": public}
