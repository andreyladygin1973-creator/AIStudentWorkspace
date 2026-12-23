"""Произвольный HTTP API, описанный JSON-шаблоном запроса и путями к ответу."""

import json

from providers.base import (
    ProviderError,
    build_headers,
    ensure_key,
    error_message_from_obj,
    extract_billing,
    iter_sse,
    open_upstream,
    parse_json_text,
    read_json_response,
)


def render_custom_request(template, model, messages, system, prompt, stream, max_tokens, temperature):
    values = {
        "{{model}}": json.dumps(model, ensure_ascii=False),
        "{{messages}}": json.dumps(messages, ensure_ascii=False),
        "{{system}}": json.dumps(system or "", ensure_ascii=False),
        "{{prompt}}": json.dumps(prompt or "", ensure_ascii=False),
        "{{stream}}": "true" if stream else "false",
        "{{max_tokens}}": str(int(max_tokens)),
        "{{temperature}}": "null" if temperature is None else json.dumps(float(temperature)),
    }
    text = template
    for token, value in values.items():
        text = text.replace(token, value)
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProviderError(
            f"некорректный JSON после подстановки значений (строка {exc.lineno}, столбец {exc.colno}: {exc.msg})",
            code="bad_template",
        ) from None
    if not isinstance(obj, (dict, list)):
        raise ProviderError("после подстановки значений должен получиться JSON-объект или массив.", code="bad_template")
    return obj


def validate_custom_template(template):
    return render_custom_request(
        template,
        model="example-model",
        messages=[{"role": "user", "content": "ping"}],
        system="system prompt",
        prompt="ping",
        stream=True,
        max_tokens=64,
        temperature=None,
    )


def extract_path(obj, path):
    """Достаёт значение по пути вида choices.0.message.content."""
    if not path:
        return None
    current = obj
    for part in str(path).split("."):
        if part == "":
            return None
        if isinstance(current, list):
            try:
                idx = int(part)
            except (ValueError, TypeError):
                return None
            if idx < 0 or idx >= len(current):
                return None
            current = current[idx]
        elif isinstance(current, dict):
            if part not in current:
                return None
            current = current[part]
        else:
            return None
    return current


def _to_int(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class CustomProvider:
    kind = "custom"

    def __init__(self, config):
        self.config = config or {}

    def _url(self):
        cfg = self.config
        endpoint = (cfg.get("custom_endpoint") or "").strip()
        if endpoint.lower().startswith(("http://", "https://")):
            return endpoint
        base = (cfg.get("base_url") or "").strip().rstrip("/")
        if not endpoint.startswith("/"):
            endpoint = "/" + endpoint
        return base + endpoint

    def _request(self, messages, model, system, max_tokens, temperature, timeout, stream):
        ensure_key(self.config)
        cfg = self.config
        prompt = ""
        for msg in reversed(messages or []):
            if msg.get("role") == "user":
                prompt = str(msg.get("content") or "")
                break
        clean_messages = [
            {"role": m.get("role"), "content": str(m.get("content") or "")}
            for m in (messages or [])
            if m.get("role") in ("user", "assistant") and str(m.get("content") or "")
        ]
        payload = render_custom_request(
            cfg.get("custom_request") or "",
            model=model,
            messages=clean_messages,
            system=system,
            prompt=prompt,
            stream=bool(stream),
            max_tokens=max_tokens,
            temperature=temperature,
        )
        headers = build_headers(cfg, accept="text/event-stream" if stream else "application/json")
        return open_upstream(self._url(), headers, payload, timeout=timeout)

    def _usage_from(self, obj):
        cfg = self.config
        inp = _to_int(extract_path(obj, cfg.get("custom_usage_input_path") or ""))
        out = _to_int(extract_path(obj, cfg.get("custom_usage_output_path") or ""))
        return inp, out

    def stream_chat(self, messages, model, system="", max_tokens=4096, temperature=None, timeout=120):
        cfg = self.config
        want_stream = bool(cfg.get("custom_stream", True))
        resp = self._request(messages, model, system, max_tokens, temperature, timeout, stream=want_stream)
        try:
            billing = extract_billing(resp.headers)
            if billing:
                yield {"type": "billing", **billing}
            content_type = (resp.headers.get("Content-Type") or "").lower()
            text_path = (cfg.get("custom_text_path") or "").strip()
            delta_path = (cfg.get("custom_delta_path") or "").strip()
            streamed_json = want_stream and not ("application/json" in content_type and "event-stream" not in content_type)

            if not streamed_json:
                data = read_json_response(resp, timeout=timeout)
                if isinstance(data, dict) and data.get("error"):
                    raise ProviderError(error_message_from_obj(data), code="provider_error")
                path = text_path or delta_path
                text = extract_path(data, path)
                if not isinstance(text, str):
                    if text is not None and not isinstance(text, (dict, list)):
                        text = str(text)
                    else:
                        raise ProviderError(
                            f"Текст ответа не найден по пути «{path}». Проверьте настройки произвольного API.",
                            code="bad_response",
                        )
                if text:
                    yield {"type": "delta", "text": text}
                inp, out = self._usage_from(data)
                yield {"type": "usage", "input_tokens": inp or 0, "output_tokens": out or 0}
                return

            usage_in = 0
            usage_out = 0
            read_path = delta_path or text_path
            for ev_name, data_str in iter_sse(resp, timeout=timeout):
                if not data_str:
                    continue
                if data_str.strip() == "[DONE]":
                    break
                try:
                    obj = parse_json_text(data_str)
                except ProviderError:
                    if (ev_name or "").lower() == "error":
                        raise ProviderError(f"Ошибка шлюза: {data_str[:400]}", code="provider_error") from None
                    raise
                if isinstance(obj, str):
                    if obj:
                        yield {"type": "delta", "text": obj}
                    continue
                if not isinstance(obj, dict):
                    continue
                if (ev_name or "").lower() == "error" or (obj.get("error") and extract_path(obj, read_path) is None):
                    raise ProviderError(error_message_from_obj(obj), code="provider_error")
                text = extract_path(obj, read_path)
                if isinstance(text, str) and text:
                    yield {"type": "delta", "text": text}
                inp = _to_int(extract_path(obj, cfg.get("custom_usage_input_path") or ""))
                out = _to_int(extract_path(obj, cfg.get("custom_usage_output_path") or ""))
                if inp is not None:
                    usage_in = inp
                if out is not None:
                    usage_out = out

            yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def list_models(self, config=None, timeout=20):
        raise ProviderError("Для произвольного API список моделей задаётся вручную в настройках.", code="unsupported")
