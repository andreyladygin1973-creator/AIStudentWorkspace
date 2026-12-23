"""Генерация изображений Vopros API: POST /v1/images/generations (gpt-image-2)."""

import base64
import binascii
import urllib.error
import urllib.request

from providers.base import (
    USER_AGENT,
    ProviderError,
    api_url,
    build_headers,
    ensure_key,
    error_message_from_obj,
    extract_billing,
    open_upstream,
    parse_json_text,
    read_json_response,
)

IMAGE_MODEL = "gpt-image-2"
ALLOWED_SIZES = ["1024x1024", "1536x1024", "1024x1536"]
ALLOWED_QUALITIES = ["low", "medium", "high", "auto"]


def sniff_image_ext(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".png"


def generate_image(config, prompt, size="1024x1024", quality="medium", timeout=300):
    provider = config.get("provider")
    if provider not in ("vopros", "openai"):
        raise ProviderError(
            "Генерация изображений доступна в режиме Vopros API или OpenAI-совместимого API.",
            code="not_configured",
        )
    ensure_key(config)
    prompt = (prompt or "").strip()
    if not prompt:
        raise ProviderError("Опишите изображение, которое нужно сгенерировать.", code="bad_request")
    if len(prompt) > 4000:
        raise ProviderError("Описание изображения слишком длинное (максимум 4000 символов).", code="bad_request")
    if size not in ALLOWED_SIZES:
        raise ProviderError("Недопустимый размер изображения.", code="bad_request")
    if quality not in ALLOWED_QUALITIES:
        raise ProviderError("Недопустимое качество изображения.", code="bad_request")

    url = api_url(config.get("base_url"), "/v1/images/generations")
    headers = build_headers(config, accept="application/json")
    payload = {"model": IMAGE_MODEL, "prompt": prompt, "size": size, "quality": quality}
    resp = open_upstream(url, headers, payload, timeout=timeout)
    try:
        billing = extract_billing(resp.headers)
        data = read_json_response(resp, timeout=timeout)
    finally:
        try:
            resp.close()
        except Exception:
            pass

    if not isinstance(data, dict):
        raise ProviderError("Шлюз вернул неожиданный формат ответа генерации изображения.", code="bad_response")
    if data.get("error"):
        raise ProviderError(error_message_from_obj(data), code="provider_error")
    items = data.get("data")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise ProviderError("В ответе шлюза нет данных изображения.", code="bad_response")
    item = items[0]
    raw = None
    if isinstance(item.get("b64_json"), str) and item["b64_json"]:
        try:
            raw = base64.b64decode(item["b64_json"], validate=False)
        except (binascii.Error, ValueError):
            raise ProviderError("Шлюз вернул повреждённые данные изображения (base64).", code="bad_response") from None
    elif isinstance(item.get("url"), str) and item["url"]:
        raw = _download_image(item["url"], timeout=min(120, timeout))
    if not raw:
        raise ProviderError("Шлюз не вернул изображение.", code="bad_response")
    if len(raw) > 30 * 1024 * 1024:
        raise ProviderError("Изображение получилось слишком большим (больше 30 МБ).", code="too_large")
    ext = sniff_image_ext(raw)
    result = {
        "bytes": raw,
        "ext": ext,
        "mime": "image/png" if ext == ".png" else ("image/jpeg" if ext == ".jpg" else "image/webp"),
        "cost_usd": billing.get("cost_usd"),
        "balance_usd": billing.get("balance_usd"),
    }
    usage = data.get("usage")
    if isinstance(usage, dict):
        result["usage"] = usage
    return result


def _download_image(url, timeout=120):
    if not url.lower().startswith(("http://", "https://")):
        raise ProviderError("Шлюз вернул ссылку на изображение с недопустимой схемой.", code="bad_response")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(30 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        raise ProviderError(f"Не удалось скачать изображение по ссылке шлюза (HTTP {exc.code}).", code="download_error") from None
    except Exception as exc:
        raise ProviderError(f"Не удалось скачать изображение по ссылке шлюза: {exc}", code="download_error") from None
    if len(raw) > 30 * 1024 * 1024:
        raise ProviderError("Изображение получилось слишком большим (больше 30 МБ).", code="too_large")
    return raw
