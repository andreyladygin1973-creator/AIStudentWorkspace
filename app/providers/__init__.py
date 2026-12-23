"""Провайдеры ИИ и маршрутизация запросов."""

from config import (
    DEMO_MODELS,
    PROVIDER_ANTHROPIC,
    PROVIDER_CUSTOM,
    PROVIDER_DEMO,
    PROVIDER_OPENAI,
    PROVIDER_VOPROS,
    effective_default_model,
    effective_models,
    estimate_cost,
    is_responses_model,
)
from providers.anthropic import AnthropicProvider
from providers.base import ProviderError, estimate_tokens
from providers.custom import CustomProvider
from providers.demo import DemoProvider
from providers.images import ALLOWED_QUALITIES, ALLOWED_SIZES, generate_image
from providers.openai_chat import OpenAIChatProvider
from providers.openai_responses import OpenAIResponsesProvider

__all__ = [
    "ProviderError",
    "ALLOWED_QUALITIES",
    "ALLOWED_SIZES",
    "get_chat_provider",
    "list_provider_models",
    "provider_label",
    "test_connection",
    "generate_image",
]


def get_chat_provider(config, model):
    provider = config.get("provider")
    if provider == PROVIDER_DEMO:
        return DemoProvider(config)
    if provider == PROVIDER_VOPROS:
        if is_responses_model(model):
            return OpenAIResponsesProvider(config)
        # Vopros API сам добавляет stream_options.include_usage=true.
        return OpenAIChatProvider(config, send_stream_options=False)
    if provider == PROVIDER_OPENAI:
        return OpenAIChatProvider(config, send_stream_options=True)
    if provider == PROVIDER_ANTHROPIC:
        return AnthropicProvider(config)
    if provider == PROVIDER_CUSTOM:
        return CustomProvider(config)
    raise ProviderError("Неизвестный режим подключения. Проверьте настройки.", code="not_configured")


def provider_label(config):
    from config import PROVIDER_LABELS

    return PROVIDER_LABELS.get(config.get("provider"), str(config.get("provider")))


def list_provider_models(config, timeout=20):
    provider = config.get("provider")
    if provider == PROVIDER_DEMO:
        return list(DEMO_MODELS)
    if provider == PROVIDER_CUSTOM:
        raise ProviderError("Для произвольного API список моделей задаётся вручную в настройках.", code="unsupported")
    inst = get_chat_provider(config, effective_default_model(config))
    return inst.list_models(config, timeout=timeout)


def _collect_text(provider, config, timeout):
    model = effective_default_model(config)
    system = "" if config.get("provider") == PROVIDER_CUSTOM else (config.get("system_prompt") or "")
    # Для проверки произвольного API системную инструкцию не отправляем.
    text = ""
    usage = (0, 0)
    gen = provider.stream_chat(
        [{"role": "user", "content": "ping"}],
        model=model,
        system=system,
        max_tokens=16,
        temperature=None,
        timeout=timeout,
    )
    try:
        for event in gen:
            if event.get("type") == "delta":
                text += event.get("text") or ""
            elif event.get("type") == "usage":
                usage = (event.get("input_tokens") or 0, event.get("output_tokens") or 0)
    finally:
        try:
            gen.close()
        except Exception:
            pass
    return text, usage, model


def test_connection(config, timeout=25):
    """Проверка подключения без сохранения настроек. Возвращает dict для UI."""
    provider = config.get("provider")
    label = provider_label(config)
    if provider == PROVIDER_DEMO:
        return {
            "ok": True,
            "warning": False,
            "message": "Демо-режим активен: ответы формируются локально, внешний шлюз не используется.",
            "models": list(DEMO_MODELS),
        }
    if provider == PROVIDER_CUSTOM:
        try:
            result = CustomProvider(config).stream_chat(
                [{"role": "user", "content": "Ответь одним словом: ok"}],
                model=effective_default_model(config),
                system="",
                max_tokens=256,
                temperature=None,
                timeout=min(int(timeout), int(config.get("timeout_sec") or 30)),
            )
            text = ""
            try:
                for event in result:
                    if event.get("type") == "delta":
                        text += event.get("text") or ""
            finally:
                try:
                    result.close()
                except Exception:
                    pass
            if not text.strip():
                return {
                    "ok": False,
                    "warning": False,
                    "message": "Шлюз ответил, но текст не найден по указанному пути. Проверьте пути к тексту ответа.",
                    "models": [],
                }
            preview = " ".join(text.split())[:120]
            return {
                "ok": True,
                "warning": False,
                "message": "Произвольный API ответил на тестовый запрос. Проверка выполнена реальным запросом (списано несколько токенов).",
                "models": [],
                "reply_preview": preview,
            }
        except ProviderError as exc:
            return {"ok": False, "warning": False, "message": exc.message, "models": []}

    try:
        models = list_provider_models(config, timeout=min(int(timeout), int(config.get("timeout_sec") or 20)))
        return {
            "ok": True,
            "warning": False,
            "message": f"Подключение работает: {label}. Доступно моделей: {len(models)}.",
            "models": models[:60],
        }
    except ProviderError as exc:
        if exc.status == 404:
            return {
                "ok": False,
                "warning": True,
                "message": (
                    "Шлюз доступен, но список моделей получить не удалось (HTTP 404). "
                    "Проверьте базовый URL; если он верный, это особенность шлюза — "
                    "сохраните настройки и отправьте пробное сообщение в чате."
                ),
                "models": [],
            }
        return {"ok": False, "warning": False, "message": exc.message, "models": []}
