"""Настройки рабочего места, каталог моделей и вспомогательные функции."""

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from errors import AppError

PROVIDER_VOPROS = "vopros"
PROVIDER_OPENAI = "openai"
PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_CUSTOM = "custom"
PROVIDER_DEMO = "demo"
# Клиент работает только с Vopros API (и локальным демо-режимом): сторонние шлюзы
# отключены, чтобы исключить простую утечку клиента в другие API.
PROVIDERS = [PROVIDER_VOPROS, PROVIDER_DEMO]


def custom_gateway_allowed():
    """Разрешить нестандартный base_url/модели (только для автотестов и разработки)."""
    return os.environ.get("AIWS_ALLOW_CUSTOM_GATEWAY", "").strip().lower() in ("1", "true", "yes", "on")

PROVIDER_LABELS = {
    PROVIDER_VOPROS: "Vopros API",
    PROVIDER_OPENAI: "OpenAI-совместимый API",
    PROVIDER_ANTHROPIC: "Anthropic Messages API",
    PROVIDER_CUSTOM: "Произвольный API",
    PROVIDER_DEMO: "Демо-режим",
}

VOPROS_BASE_URL = "https://api.vopros-ii.ru"
# Модели, доступные ученику: deepseek-flash — чат и Claude Code, gpt-image-2 — изображения.
VOPROS_MODELS = ["deepseek-flash"]
VOPROS_IMAGE_MODEL = "gpt-image-2"
VOPROS_CLAUDE_MODEL = "deepseek-flash"
DEMO_MODELS = ["demo-helper"]
DEFAULT_CLAUDE_MODEL = "deepseek-flash"

# Тарифы Vopros API из документации (USD за 1 млн токенов).
# Используются только для локальной оценки, если шлюз не прислал X-Billing-Cost-USD.
PRICING = {
    "deepseek-flash": {"input": 0.60, "output": 2.40},
    "deepseek-v4-pro": {"input": 2.64, "output": 7.92},
    "gpt-5.3-codex": {"input": 3.50, "output": 28.00},
}

MODEL_CATALOG = {
    "deepseek-flash": {
        "label": "DeepSeek Flash",
        "hint": "Чат и Claude Code: быстрая модель с контекстом 1M токенов",
    },
    "gpt-image-2": {
        "label": "GPT Image 2",
        "hint": "Генерация изображений в проектах",
    },
    "deepseek-v4-pro": {
        "label": "DeepSeek V4 Pro",
        "hint": "Дополнительная модель, если подключена на шлюзе",
    },
    "gpt-5.3-codex": {
        "label": "GPT-5.3 Codex",
        "hint": "Дополнительная модель для кода (Responses API), если подключена на шлюзе",
    },
    "demo-helper": {
        "label": "Демо-помощник",
        "hint": "Локальные ответы без обращения к внешнему API",
    },
}

API_LABELS = {
    "chat": "Chat Completions",
    "responses": "Responses API",
    "anthropic": "Messages API",
    "custom": "Custom API",
    "demo": "Демо",
}

DEFAULT_SYSTEM_PROMPT = (
    "Ты — ИИ-помощник в учебном рабочем месте студента. "
    "Отвечай на русском языке, понятно и по существу. "
    "Если приводишь код, оформляй его в блоках Markdown с указанием языка."
)

DEFAULT_CUSTOM_REQUEST = """{
  "model": {{model}},
  "messages": {{messages}},
  "stream": {{stream}},
  "max_tokens": {{max_tokens}}
}"""

CUSTOM_PLACEHOLDERS = [
    ("{{model}}", "ID выбранной модели (строка JSON)"),
    ("{{messages}}", "История сообщений: [{\"role\": ..., \"content\": ...}]"),
    ("{{system}}", "Системная инструкция (строка JSON)"),
    ("{{prompt}}", "Текст последнего сообщения пользователя (строка JSON)"),
    ("{{stream}}", "true/false — потоковый ответ"),
    ("{{max_tokens}}", "Лимит токенов ответа (число)"),
    ("{{temperature}}", "Температура (число) или null"),
]


def default_config():
    return {
        "provider": PROVIDER_VOPROS,
        "base_url": VOPROS_BASE_URL,
        "api_key": "",
        "auth_type": "bearer",
        "models": list(VOPROS_MODELS),
        "default_model": "deepseek-flash",
        "claude_model": VOPROS_CLAUDE_MODEL,
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "max_tokens": 4096,
        "temperature": None,
        "timeout_sec": 120,
        "extra_headers": {},
        "custom_endpoint": "/v1/chat",
        "custom_stream": True,
        "custom_request": DEFAULT_CUSTOM_REQUEST,
        "custom_text_path": "choices.0.message.content",
        "custom_delta_path": "choices.0.delta.content",
        "custom_usage_input_path": "usage.prompt_tokens",
        "custom_usage_output_path": "usage.completion_tokens",
        "claude_path": "",
        "bridge_token": "",
        "setup_complete": False,
    }


# ---------------------------------------------------------------------------
# Модели и маршрутизация
# ---------------------------------------------------------------------------

def is_responses_model(model):
    m = (model or "").strip().lower()
    return m.startswith("gpt-") or "codex" in m


def effective_models(config):
    provider = config.get("provider")
    if provider == PROVIDER_DEMO:
        return list(DEMO_MODELS)
    models = [str(m).strip() for m in (config.get("models") or []) if str(m).strip()]
    if provider == PROVIDER_VOPROS and not models:
        models = list(VOPROS_MODELS)
    if not models and config.get("default_model"):
        models = [str(config["default_model"]).strip()]
    return models


def effective_default_model(config):
    models = effective_models(config)
    configured = config.get("default_model")
    if configured in models:
        return configured
    return models[0] if models else "deepseek-flash"


def model_api_kind(config, model):
    provider = config.get("provider")
    if provider == PROVIDER_DEMO:
        return "demo"
    if provider == PROVIDER_VOPROS:
        return "responses" if is_responses_model(model) else "chat"
    if provider == PROVIDER_OPENAI:
        return "chat"
    if provider == PROVIDER_ANTHROPIC:
        return "anthropic"
    if provider == PROVIDER_CUSTOM:
        return "custom"
    return "chat"


def model_info(config, model):
    base = MODEL_CATALOG.get(model, {})
    kind = model_api_kind(config, model)
    label = base.get("label") or model
    hint = base.get("hint") or "Пользовательская модель"
    return {
        "id": model,
        "label": label,
        "hint": hint,
        "api": kind,
        "api_label": API_LABELS.get(kind, kind),
    }


def effective_model_infos(config):
    return [model_info(config, m) for m in effective_models(config)]


def supports_images(config):
    return config.get("provider") in (PROVIDER_VOPROS, PROVIDER_OPENAI)


def is_configured(config):
    """Достаточно ли настроек для реальных запросов (не demo)."""
    provider = config.get("provider")
    if provider == PROVIDER_DEMO:
        return True
    if not (config.get("api_key") or "").strip():
        return False
    if provider == PROVIDER_ANTHROPIC:
        return config.get("auth_type") in ("bearer", "x-api-key", "none")
    if provider == PROVIDER_CUSTOM:
        return config.get("auth_type") in ("bearer", "x-api-key", "none")
    return True


def api_root(base_url):
    """Корень API без завершающего /v1 (для /v1/messages, /v1/chat/completions и т.п.)."""
    url = (base_url or "").strip().rstrip("/")
    if url.lower().endswith("/v1"):
        url = url[:-3].rstrip("/")
    return url


def api_url(base_url, path):
    """Склеивает корень API и путь вида /v1/..."""
    return api_root(base_url) + path


def estimate_cost(model, input_tokens, output_tokens):
    price = PRICING.get(model)
    if not price:
        return None
    cost = (input_tokens or 0) * price["input"] / 1_000_000 + (output_tokens or 0) * price["output"] / 1_000_000
    return round(cost, 6)


# ---------------------------------------------------------------------------
# Claude Code
# ---------------------------------------------------------------------------

CLAUDE_ENV_BASE_KEYS = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
)


def _claude_env_shell(base_url, model, auth_env, token):
    env = {"ANTHROPIC_BASE_URL": base_url}
    for key in CLAUDE_ENV_BASE_KEYS:
        env[key] = model
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env[auth_env] = token
    return env


def claude_gateway(config, bridge_port=None):
    """Полное описание подключения Claude Code, включая секретный env.

    В режиме Vopros API Claude Code общается с локальным Anthropic-совместимым
    мостом (127.0.0.1:<порт>), который переводит запросы в /v1/chat/completions
    Vopros API и использует модель deepseek-flash. Ключ шлюза процессу не передаётся.
    В режиме Anthropic Messages API Claude Code идёт напрямую на внешний шлюз.
    """
    provider = config.get("provider")

    if provider == PROVIDER_VOPROS:
        if not (config.get("api_key") or "").strip():
            return {
                "supported": True,
                "ready": False,
                "transport": "bridge",
                "reason": "Не указан API-ключ. Добавьте его в настройках, чтобы подключить Claude Code.",
            }
        bridge_token = (config.get("bridge_token") or "").strip()
        if not bridge_token:
            return {
                "supported": True,
                "ready": False,
                "transport": "bridge",
                "reason": "Локальный мост ещё не инициализирован. Перезапустите рабочее место.",
            }
        model = (config.get("claude_model") or "").strip() or VOPROS_CLAUDE_MODEL
        base = f"http://127.0.0.1:{int(bridge_port)}" if bridge_port else "http://127.0.0.1:<порт>"
        env = _claude_env_shell(base, model, "ANTHROPIC_AUTH_TOKEN", bridge_token)
        return {
            "supported": True,
            "ready": True,
            "reason": "",
            "transport": "bridge",
            "base_url": base,
            "model": model,
            "auth_type": "bearer",
            "auth_env": "ANTHROPIC_AUTH_TOKEN",
            "secret": bridge_token,
            "env": env,
            "upstream_url": api_root(config.get("base_url")),
        }

    if provider == PROVIDER_ANTHROPIC:
        base = api_root(config.get("base_url"))
        if not base:
            return {"supported": True, "ready": False, "transport": "direct", "reason": "Не указан базовый URL шлюза."}
        token = (config.get("api_key") or "").strip()
        if not token:
            return {
                "supported": True,
                "ready": False,
                "transport": "direct",
                "reason": "Не указан API-ключ. Добавьте его в настройках, чтобы подключить Claude Code.",
            }
        auth = config.get("auth_type") or "bearer"
        if auth not in ("bearer", "x-api-key"):
            return {
                "supported": True,
                "ready": False,
                "transport": "direct",
                "reason": "Для Claude Code выберите авторизацию Bearer или x-api-key.",
            }
        model = (config.get("claude_model") or "").strip() or (config.get("default_model") or "deepseek-flash")
        auth_env = "ANTHROPIC_API_KEY" if auth == "x-api-key" else "ANTHROPIC_AUTH_TOKEN"
        env = _claude_env_shell(base, model, auth_env, token)
        return {
            "supported": True,
            "ready": True,
            "reason": "",
            "transport": "direct",
            "base_url": base,
            "model": model,
            "auth_type": auth,
            "auth_env": auth_env,
            "secret": token,
            "env": env,
        }

    reason = (
        "Claude Code работает в режиме «Vopros API» (через локальный мост к deepseek-flash) "
        "или в режиме «Anthropic Messages API» (напрямую через Anthropic-совместимый шлюз). "
        "Переключите режим в настройках."
    )
    return {"supported": False, "ready": False, "transport": "", "reason": reason}


def public_claude_gateway(config, bridge_port=None):
    info = claude_gateway(config, bridge_port=bridge_port)
    public = {
        "supported": info["supported"],
        "ready": info["ready"],
        "reason": info["reason"],
        "transport": info.get("transport") or "",
    }
    if info["ready"]:
        secret = info.get("secret") or ""
        transport = info["transport"]
        public.update(
            {
                "base_url": info["base_url"],
                "model": info["model"],
                "auth_type": info["auth_type"],
                "auth_env": info["auth_env"],
                "auth_var": info["auth_env"],
                "upstream_url": info.get("upstream_url") or info["base_url"],
                "transport_label": (
                    "локальный мост → Vopros API (/v1/chat/completions)"
                    if transport == "bridge"
                    else "напрямую → Anthropic Messages API (/v1/messages)"
                ),
                "preview": {
                    "ANTHROPIC_BASE_URL": info["base_url"],
                    "ANTHROPIC_MODEL": info["model"],
                    info["auth_env"]: "••••••" + secret[-4:],
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                },
            }
        )
    return public


# ---------------------------------------------------------------------------
# Публичные представления
# ---------------------------------------------------------------------------

def onboarding_required(config):
    """Первый запуск: ключ ещё не задан и мастер настройки не пройден."""
    return not bool(config.get("setup_complete")) and not (config.get("api_key") or "").strip()


def public_settings(config, bridge_port=None):
    """Настройки без секретов — для формы и API."""
    data = copy.deepcopy(config)
    key = data.pop("api_key", "") or ""
    data.pop("bridge_token", None)
    data["has_key"] = bool(key.strip())
    data["onboarding_required"] = onboarding_required(config)
    data["key_tail"] = key[-4:] if len(key) >= 4 else ""
    data["effective_models"] = effective_model_infos(config)
    data["effective_default_model"] = effective_default_model(config)
    data["claude_gateway"] = public_claude_gateway(config, bridge_port=bridge_port)
    data["provider_labels"] = PROVIDER_LABELS
    data["pricing"] = PRICING
    data["custom_placeholders"] = [{"token": t, "description": d} for t, d in CUSTOM_PLACEHOLDERS]
    data["workspace_port"] = bridge_port
    data["presets"] = {
        PROVIDER_VOPROS: {
            "base_url": VOPROS_BASE_URL,
            "models": list(VOPROS_MODELS),
            "default_model": "deepseek-flash",
            "claude_model": VOPROS_CLAUDE_MODEL,
        }
    }
    return data


def public_status(config, bridge_port=None):
    provider = config.get("provider")
    configured = is_configured(config)
    base_url = config.get("base_url") or ""
    if provider == PROVIDER_DEMO:
        message = "Демо-режим: ответы формируются локально, без обращения к шлюзу."
    elif configured:
        message = f"Подключение: {PROVIDER_LABELS.get(provider, provider)}."
    else:
        message = "API-ключ не указан — добавьте его в настройках или включите демо-режим."
    return {
        "provider": provider,
        "provider_label": PROVIDER_LABELS.get(provider, provider),
        "base_url": base_url,
        "configured": configured,
        "needs_key": provider != PROVIDER_DEMO and not configured,
        "demo": provider == PROVIDER_DEMO,
        "message": message,
        "models": [m for m in effective_model_infos(config) if m["id"] != VOPROS_IMAGE_MODEL],
        "default_model": effective_default_model(config),
        "claude_gateway": public_claude_gateway(config, bridge_port=bridge_port),
        "supports_images": supports_images(config),
        "image_model": VOPROS_IMAGE_MODEL if supports_images(config) else "",
        "key_tail": (config.get("api_key") or "")[-4:] if config.get("api_key") else "",
        "onboarding_required": onboarding_required(config),
    }


# ---------------------------------------------------------------------------
# Валидация и сохранение настроек
# ---------------------------------------------------------------------------

def _clean_models(value):
    if value is None:
        return None
    if isinstance(value, str):
        parts = re.split(r"[\n,]+", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(p) for p in value]
    else:
        raise AppError(400, "Список моделей должен быть строкой или массивом.")
    result = []
    for part in parts:
        m = part.strip()
        if not m:
            continue
        if len(m) > 200 or any(ch.isspace() or ord(ch) < 32 for ch in m):
            raise AppError(400, f"Недопустимое имя модели: «{m[:60]}».")
        if m not in result:
            result.append(m)
    if len(result) > 60:
        raise AppError(400, "Слишком много моделей в списке (максимум 60).")
    return result


def _validate_base_url(value, required):
    url = str(value or "").strip().rstrip("/")
    if not url:
        if required:
            raise AppError(400, "Укажите базовый URL шлюза (например, https://api.vopros-ii.ru).")
        return url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AppError(400, "Базовый URL должен начинаться с http:// или https:// и содержать адрес сервера.")
    if any(ch.isspace() for ch in url):
        raise AppError(400, "Базовый URL не должен содержать пробелы.")
    return url


def validate_base_url(value, required=False):
    """Публичная проверка базового URL шлюза (используется мастером активации)."""
    return _validate_base_url(value, required)


def _validate_extra_headers(value):
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise AppError(400, "Дополнительные заголовки должны быть JSON-объектом.")
    if len(value) > 30:
        raise AppError(400, "Слишком много дополнительных заголовков (максимум 30).")
    forbidden = {"authorization", "x-api-key", "host", "content-length", "content-type", "connection", "transfer-encoding"}
    result = {}
    for raw_name, raw_val in value.items():
        name = str(raw_name).strip()
        val = str(raw_val)
        if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", name):
            raise AppError(400, f"Некорректное имя HTTP-заголовка: «{name[:40]}».")
        if name.lower() in forbidden:
            raise AppError(
                400,
                f"Заголовок «{name}» задаётся автоматически. Уберите его из дополнительных заголовков.",
            )
        if "\r" in val or "\n" in val or len(val) > 2000:
            raise AppError(400, f"Некорректное значение заголовка «{name}».")
        result[name] = val
    return result


def _validate_custom_template(template):
    from providers.custom import validate_custom_template

    try:
        validate_custom_template(template)
    except Exception as exc:  # ProviderError или JSONDecodeError
        message = getattr(exc, "message", None) or str(exc)
        raise AppError(400, f"Шаблон запроса произвольного API некорректен: {message}")


def validate_and_merge(current, payload):
    """Возвращает новую конфигурацию, полученную слиянием current и payload."""
    if not isinstance(payload, dict):
        raise AppError(400, "Ожидался JSON-объект с настройками.")
    cfg = copy.deepcopy(current)
    defaults = default_config()
    for k, v in defaults.items():
        cfg.setdefault(k, copy.deepcopy(v))

    if "provider" in payload:
        provider = str(payload.get("provider") or "").strip()
        if provider not in PROVIDERS:
            raise AppError(400, "Сторонние API-шлюзы отключены. Используйте Vopros API или демо-режим.", "provider_locked")
        cfg["provider"] = provider
    provider = cfg["provider"]
    locked_vopros = provider == PROVIDER_VOPROS and not custom_gateway_allowed()

    if payload.get("clear_key") is True:
        cfg["api_key"] = ""
    if isinstance(payload.get("api_key"), str) and payload["api_key"].strip():
        cfg["api_key"] = payload["api_key"].strip()
    if len(cfg.get("api_key") or "") > 500:
        raise AppError(400, "API-ключ слишком длинный.")

    if "auth_type" in payload and payload.get("auth_type") not in (None, ""):
        auth = str(payload["auth_type"]).strip()
        if auth not in ("bearer", "x-api-key", "none"):
            raise AppError(400, "Недопустимый способ авторизации.")
        cfg["auth_type"] = auth
    if provider == PROVIDER_VOPROS:
        cfg["auth_type"] = "bearer"

    if "base_url" in payload:
        requested_base = _validate_base_url(payload.get("base_url"), required=False)
        if locked_vopros and requested_base.rstrip("/") != VOPROS_BASE_URL:
            raise AppError(400, "Базовый URL шлюза зафиксирован: https://api.vopros-ii.ru.", "gateway_locked")
    else:
        requested_base = None
    if locked_vopros:
        cfg["base_url"] = VOPROS_BASE_URL
    elif "base_url" in payload:
        cfg["base_url"] = requested_base
    else:
        cfg["base_url"] = _validate_base_url(cfg.get("base_url"), required=False)
    if provider != PROVIDER_DEMO and not cfg["base_url"]:
        raise AppError(400, "Укажите базовый URL шлюза.")

    if provider == PROVIDER_DEMO:
        # В демо-режиме не затираем список моделей реального шлюза,
        # чтобы после выключения демо настройки восстановились.
        kept = current.get("models") if isinstance(current.get("models"), list) else []
        cfg["models"] = _clean_models(kept or cfg.get("models") or list(VOPROS_MODELS)) or list(VOPROS_MODELS)
    elif locked_vopros:
        cfg["models"] = list(VOPROS_MODELS)
    elif "models" in payload:
        cleaned = _clean_models(payload.get("models"))
        if cleaned is None:
            cleaned = []
        if not cleaned:
            raise AppError(400, "Укажите хотя бы одну модель.")
        cfg["models"] = cleaned
    else:
        cfg["models"] = _clean_models(cfg.get("models") or []) or []

    if provider == PROVIDER_VOPROS and not cfg["models"]:
        cfg["models"] = list(VOPROS_MODELS)

    if provider == PROVIDER_DEMO:
        cfg["default_model"] = DEMO_MODELS[0]
    elif locked_vopros:
        cfg["default_model"] = "deepseek-flash"
    else:
        if "default_model" in payload and payload.get("default_model") not in (None, ""):
            cfg["default_model"] = str(payload["default_model"]).strip()
        eff = effective_models({"provider": provider, "models": cfg["models"], "default_model": cfg.get("default_model")})
        if "default_model" in payload and payload.get("default_model") not in (None, "") and cfg["default_model"] not in eff:
            raise AppError(400, "Модель по умолчанию отсутствует в списке моделей.")
        if cfg.get("default_model") not in eff:
            cfg["default_model"] = eff[0] if eff else ""

    if locked_vopros:
        cfg["claude_model"] = VOPROS_CLAUDE_MODEL
    else:
        if "claude_model" in payload:
            cfg["claude_model"] = str(payload.get("claude_model") or "").strip() or DEFAULT_CLAUDE_MODEL
        else:
            cfg["claude_model"] = str(cfg.get("claude_model") or DEFAULT_CLAUDE_MODEL).strip() or DEFAULT_CLAUDE_MODEL
        if len(cfg["claude_model"]) > 200 or any(ch.isspace() for ch in cfg["claude_model"]):
            raise AppError(400, "Некорректное имя модели для Claude Code.")

    if "system_prompt" in payload:
        sp = payload.get("system_prompt")
        if sp is None:
            sp = ""
        if not isinstance(sp, str):
            raise AppError(400, "Системная инструкция должна быть строкой.")
        sp = sp.strip()
        if len(sp) > 20000:
            raise AppError(400, "Системная инструкция слишком длинная (максимум 20 000 символов).")
        cfg["system_prompt"] = sp
    else:
        cfg["system_prompt"] = str(cfg.get("system_prompt") or "")

    if "max_tokens" in payload:
        raw = payload.get("max_tokens")
        try:
            if isinstance(raw, bool):
                raise ValueError
            mt = int(raw)
        except (TypeError, ValueError):
            raise AppError(400, "Поле «Лимит токенов ответа» должно быть целым числом.")
        if mt < 16 or mt > 32768:
            raise AppError(400, "Лимит токенов ответа должен быть от 16 до 32 768.")
        cfg["max_tokens"] = mt
    else:
        try:
            cfg["max_tokens"] = int(cfg.get("max_tokens") or 4096)
        except (TypeError, ValueError):
            cfg["max_tokens"] = 4096

    if "temperature" in payload:
        raw = payload.get("temperature")
        if raw in (None, ""):
            cfg["temperature"] = None
        else:
            try:
                if isinstance(raw, bool):
                    raise ValueError
                temp = float(raw)
            except (TypeError, ValueError):
                raise AppError(400, "Температура должна быть числом от 0 до 2 или пустой.")
            if temp < 0 or temp > 2:
                raise AppError(400, "Температура должна быть в диапазоне от 0 до 2.")
            cfg["temperature"] = temp
    else:
        temp = cfg.get("temperature")
        if temp in ("", None):
            cfg["temperature"] = None
        else:
            try:
                cfg["temperature"] = float(temp)
            except (TypeError, ValueError):
                cfg["temperature"] = None

    if "timeout_sec" in payload:
        raw = payload.get("timeout_sec")
        try:
            if isinstance(raw, bool):
                raise ValueError
            timeout = int(raw)
        except (TypeError, ValueError):
            raise AppError(400, "Таймаут должен быть целым числом секунд.")
        if timeout < 10 or timeout > 600:
            raise AppError(400, "Таймаут должен быть от 10 до 600 секунд.")
        cfg["timeout_sec"] = timeout
    else:
        try:
            cfg["timeout_sec"] = int(cfg.get("timeout_sec") or 120)
        except (TypeError, ValueError):
            cfg["timeout_sec"] = 120

    if "extra_headers" in payload:
        headers = payload.get("extra_headers")
        if isinstance(headers, str):
            text = headers.strip()
            if not text:
                headers = {}
            else:
                try:
                    headers = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise AppError(400, f"Дополнительные заголовки: некорректный JSON ({exc.msg}).")
        cfg["extra_headers"] = _validate_extra_headers(headers)
    else:
        cfg["extra_headers"] = _validate_extra_headers(cfg.get("extra_headers") or {})

    if provider == PROVIDER_CUSTOM:
        endpoint = str(payload.get("custom_endpoint", cfg.get("custom_endpoint")) or "").strip()
        if not endpoint:
            raise AppError(400, "Укажите эндпоинт произвольного API (например, /v1/chat).")
        if not re.match(r"^https?://", endpoint, re.I) and not endpoint.startswith("/"):
            endpoint = "/" + endpoint
        parsed = urlparse(endpoint)
        if parsed.scheme and parsed.scheme not in ("http", "https"):
            raise AppError(400, "Эндпоинт произвольного API должен начинаться с http(s):// или /.")
        cfg["custom_endpoint"] = endpoint[:500]

        stream = payload.get("custom_stream", cfg.get("custom_stream", True))
        if isinstance(stream, str):
            stream = stream.strip().lower() in ("1", "true", "yes", "on")
        cfg["custom_stream"] = bool(stream)

        template = payload.get("custom_request", cfg.get("custom_request"))
        if not isinstance(template, str) or not template.strip():
            raise AppError(400, "Шаблон запроса произвольного API не может быть пустым.")
        if len(template) > 30000:
            raise AppError(400, "Шаблон запроса слишком длинный (максимум 30 000 символов).")
        _validate_custom_template(template)
        cfg["custom_request"] = template

        for key in ("custom_text_path", "custom_delta_path", "custom_usage_input_path", "custom_usage_output_path"):
            if key in payload:
                cfg[key] = str(payload.get(key) or "").strip()
            else:
                cfg[key] = str(cfg.get(key) or "").strip()
        if "custom_text_path" in payload or "custom_delta_path" in payload:
            if not cfg.get("custom_text_path") and not cfg.get("custom_delta_path"):
                raise AppError(400, "Укажите путь к тексту ответа (например, choices.0.message.content).")
            if cfg.get("custom_stream") and not (cfg.get("custom_delta_path") or cfg.get("custom_text_path")):
                raise AppError(400, "Укажите путь к тексту в потоковом ответе.")
    else:
        # Сохраняем значения, но проверяем длину, чтобы не раздувать config.json.
        for key in ("custom_endpoint", "custom_request", "custom_text_path", "custom_delta_path",
                    "custom_usage_input_path", "custom_usage_output_path"):
            if key in payload and isinstance(payload[key], str):
                cfg[key] = payload[key][:30000]
        if "custom_stream" in payload:
            cfg["custom_stream"] = bool(payload["custom_stream"])

    if "claude_path" in payload:
        cfg["claude_path"] = str(payload.get("claude_path") or "").strip()[:1000]
    else:
        cfg["claude_path"] = str(cfg.get("claude_path") or "").strip()[:1000]

    setup_complete = bool(cfg.get("setup_complete"))
    if "setup_complete" in payload:
        setup_complete = bool(payload.get("setup_complete"))
    # Если ключ задан или включён демо-режим, мастер первого запуска считается пройденным.
    if (cfg.get("api_key") or "").strip() or provider == PROVIDER_DEMO:
        setup_complete = True
    cfg["setup_complete"] = setup_complete

    return cfg


class ConfigStore:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._config = None
        self.load()

    def load(self):
        with self._lock:
            defaults = default_config()
            data = {}
            if self.path.exists():
                try:
                    with open(self.path, "r", encoding="utf-8") as fh:
                        loaded = json.load(fh)
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception as exc:  # повреждённый файл не должен блокировать запуск
                    backup = self.path.with_suffix(self.path.suffix + f".broken-{int(time.time())}")
                    try:
                        os.replace(self.path, backup)
                    except OSError:
                        pass
                    print(f"[config] Не удалось прочитать {self.path.name}: {exc}. Созданы настройки по умолчанию.")
            cfg = copy.deepcopy(defaults)
            for key, value in data.items():
                if key in defaults:
                    cfg[key] = value
            if cfg.get("provider") not in PROVIDERS:
                cfg["provider"] = defaults["provider"]
                cfg["base_url"] = defaults["base_url"]
                cfg["models"] = list(VOPROS_MODELS)
                cfg["default_model"] = "deepseek-flash"
                cfg["claude_model"] = VOPROS_CLAUDE_MODEL
                cfg["auth_type"] = "bearer"
                cfg["api_key"] = ""
                cfg["setup_complete"] = False
            if cfg.get("provider") == PROVIDER_VOPROS and not custom_gateway_allowed():
                cfg["base_url"] = VOPROS_BASE_URL
                cfg["models"] = list(VOPROS_MODELS)
                cfg["default_model"] = "deepseek-flash"
                cfg["claude_model"] = VOPROS_CLAUDE_MODEL
                cfg["auth_type"] = "bearer"
            if not isinstance(cfg.get("extra_headers"), dict):
                cfg["extra_headers"] = {}
            if not isinstance(cfg.get("models"), list):
                cfg["models"] = list(VOPROS_MODELS)
            self._config = cfg
            return copy.deepcopy(cfg)

    def get(self):
        with self._lock:
            return copy.deepcopy(self._config)

    def save(self, config):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + f".tmp-{os.getpid()}")
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(config, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp, self.path)
            self._config = copy.deepcopy(config)

    def update(self, payload):
        with self._lock:
            merged = validate_and_merge(self._config, payload)
            self.save(merged)
            return copy.deepcopy(merged)

    def ensure_exists(self):
        with self._lock:
            if not self.path.exists():
                self.save(copy.deepcopy(self._config))
                return True
            return False
