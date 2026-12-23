"""Vopros API: баланс и пополнение через API (GET /v1/balance, POST /v1/balance/topup)."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from errors import AppError
from providers.base import (
    ProviderError,
    api_url,
    build_headers,
    ensure_key,
    error_message_from_obj,
    open_upstream,
    read_json_response,
)

TOPUP_MIN_RUB = Decimal("300")
TOPUP_MAX_RUB = Decimal("10000")


def _ensure_vopros(config):
    if config.get("provider") != "vopros":
        raise ProviderError(
            "Баланс и пополнение доступны в режиме «Vopros API». Переключите режим в настройках.",
            code="not_supported",
        )
    ensure_key(config)


def _to_int(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(Decimal(str(value)))
        except (InvalidOperation, ValueError, TypeError):
            return default


def _to_float(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(Decimal(str(value).strip().replace(",", ".")))
    except (InvalidOperation, ValueError, TypeError):
        return default


def normalize_balance(raw):
    if not isinstance(raw, dict):
        raise ProviderError("Шлюз вернул баланс в неожиданном формате.", code="bad_response")
    micro = _to_int(raw.get("balance_micro_usd"))
    usd = _to_float(raw.get("balance_usd"))
    if usd is None and micro is not None:
        usd = micro / 1_000_000.0
    if micro is None and usd is not None:
        micro = int(round(usd * 1_000_000))
    return {
        "user_id": raw.get("user_id"),
        "username": str(raw.get("username") or ""),
        "currency": str(raw.get("currency") or "USD"),
        "balance_micro_usd": micro if micro is not None else 0,
        "balance_usd": usd if usd is not None else 0.0,
        "balance_usd_exact": f"{usd:.6f}" if usd is not None else "0.000000",
        "fx_rate": _to_float(raw.get("fx_rate")),
        "balance_rub_estimate": _to_float(raw.get("balance_rub_estimate")),
    }


def normalize_payment(raw):
    if not isinstance(raw, dict):
        raise ProviderError("Шлюз вернул счёт в неожиданном формате.", code="bad_response")
    amount_rub = _to_float(raw.get("amount_rub"))
    kopecks = _to_int(raw.get("amount_rub_kopecks"))
    if kopecks is None and amount_rub is not None:
        kopecks = int(round(amount_rub * 100))
    amount_usd = _to_float(raw.get("amount_usd"))
    usd_micro = _to_int(raw.get("usd_micro"))
    if amount_usd is None and usd_micro is not None:
        amount_usd = usd_micro / 1_000_000.0
    return {
        "id": str(raw.get("id") or ""),
        "status": str(raw.get("status") or "pending"),
        "currency": str(raw.get("currency") or "RUB"),
        "amount_rub": amount_rub if amount_rub is not None else 0.0,
        "amount_rub_kopecks": kopecks if kopecks is not None else 0,
        "credit_currency": str(raw.get("credit_currency") or "USD"),
        "amount_usd": amount_usd if amount_usd is not None else 0.0,
        "usd_micro": usd_micro if usd_micro is not None else 0,
        "fx_rate": _to_float(raw.get("fx_rate")),
        "payment_url": str(raw.get("payment_url") or ""),
        "provider_tx_id": str(raw.get("provider_tx_id") or ""),
        "created_at": str(raw.get("created_at") or ""),
    }


def fetch_balance(config, timeout=25):
    _ensure_vopros(config)
    url = api_url(config.get("base_url"), "/v1/balance")
    headers = build_headers(config, accept="application/json")
    resp = open_upstream(url, headers, payload=None, timeout=timeout, method="GET")
    try:
        data = read_json_response(resp, timeout=timeout)
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if not isinstance(data, dict):
        raise ProviderError("Шлюз вернул баланс в неожиданном формате.", code="bad_response")
    if data.get("error"):
        raise ProviderError(error_message_from_obj(data), code="provider_error")
    if data.get("object") not in (None, "balance"):
        raise ProviderError("Шлюз вернул не баланс.", code="bad_response")
    return normalize_balance(data)


def create_topup(config, amount_rub, return_url=None, fail_url=None, timeout=35):
    """Создаёт счёт Platega (СБП). Баланс при этом не меняется.

    return_url/fail_url — локальные адреса рабочего места, куда Platega вернёт
    браузер после оплаты (через редирект Vopros API). Внешние адреса API отклоняет.
    """
    _ensure_vopros(config)
    amount = parse_amount_rub(amount_rub)
    url = api_url(config.get("base_url"), "/v1/balance/topup")
    headers = build_headers(config, accept="application/json")
    payload = {"amount_rub": float(amount)}
    if return_url:
        payload["return_url"] = str(return_url)
    if fail_url:
        payload["fail_url"] = str(fail_url)
    resp = open_upstream(url, headers, payload, timeout=timeout)
    try:
        data = read_json_response(resp, timeout=timeout)
    finally:
        try:
            resp.close()
        except Exception:
            pass
    if not isinstance(data, dict):
        raise ProviderError("Шлюз вернул счёт в неожиданном формате.", code="bad_response")
    if data.get("error"):
        raise ProviderError(error_message_from_obj(data), code="provider_error")
    if data.get("object") not in (None, "payment") and not data.get("id"):
        raise ProviderError("Шлюз не вернул данные счёта на оплату.", code="bad_response")
    payment = normalize_payment(data)
    if not payment["id"] and not payment["payment_url"]:
        raise ProviderError("Шлюз не вернул ссылку на оплату.", code="bad_response")
    return payment


def parse_amount_rub(value):
    """Проверяет сумму пополнения: 300–10 000 ₽, не более двух знаков после запятой."""
    if value is None or isinstance(value, bool):
        raise AppError(400, "Укажите сумму пополнения в рублях (от 300 до 10 000 ₽).")
    if isinstance(value, (int, float)):
        raw = str(value)
    elif isinstance(value, str):
        raw = value.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
    else:
        raise AppError(400, "Сумма пополнения должна быть числом или строкой.")
    if not raw:
        raise AppError(400, "Укажите сумму пополнения в рублях (от 300 до 10 000 ₽).")
    try:
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        raise AppError(400, "Сумма пополнения должна быть числом, например 1000 или 1000.50.")
    if not amount.is_finite():
        raise AppError(400, "Некорректная сумма пополнения.")
    if amount != amount.quantize(Decimal("0.01")):
        raise AppError(400, "Сумму можно указать с точностью до копеек (не более двух знаков после запятой).")
    if amount < TOPUP_MIN_RUB or amount > TOPUP_MAX_RUB:
        raise AppError(400, "Сумма пополнения должна быть от 300 до 10 000 ₽.")
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
