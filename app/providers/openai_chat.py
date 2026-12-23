"""OpenAI-совместимый провайдер: POST /v1/chat/completions."""

from providers.base import (
    ProviderError,
    api_url,
    build_headers,
    content_to_text,
    ensure_key,
    error_message_from_obj,
    extract_billing,
    fetch_model_ids,
    iter_sse,
    open_upstream,
    parse_json_text,
    read_json_response,
)


def build_chat_messages(messages, system=""):
    result = []
    if system:
        result.append({"role": "system", "content": system})
    for msg in messages:
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue
        content = msg.get("content")
        if not isinstance(content, str):
            content = str(content or "")
        if not content:
            continue
        result.append({"role": role, "content": content})
    return result


def _parse_usage(usage, current_in, current_out):
    got = False
    if isinstance(usage, dict):
        got = True
        if usage.get("prompt_tokens") is not None:
            current_in = _to_int(usage.get("prompt_tokens"), current_in)
        elif usage.get("input_tokens") is not None:
            current_in = _to_int(usage.get("input_tokens"), current_in)
        if usage.get("completion_tokens") is not None:
            current_out = _to_int(usage.get("completion_tokens"), current_out)
        elif usage.get("output_tokens") is not None:
            current_out = _to_int(usage.get("output_tokens"), current_out)
    return current_in, current_out, got


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class OpenAIChatProvider:
    kind = "chat"

    def __init__(self, config, send_stream_options=True):
        self.config = config or {}
        self.send_stream_options = bool(send_stream_options)

    # -- запросы ---------------------------------------------------------
    def _request(self, messages, model, system, max_tokens, temperature, timeout, stream, include_stream_options):
        ensure_key(self.config)
        url = api_url(self.config.get("base_url"), "/v1/chat/completions")
        headers = build_headers(self.config, accept="text/event-stream" if stream else "application/json")
        payload = {
            "model": model,
            "messages": build_chat_messages(messages, system),
            "stream": bool(stream),
            "max_tokens": int(max_tokens),
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if stream and include_stream_options:
            payload["stream_options"] = {"include_usage": True}
        return open_upstream(url, headers, payload, timeout=timeout)

    def _open_stream(self, messages, model, system, max_tokens, temperature, timeout):
        include = self.send_stream_options
        while True:
            try:
                return self._request(
                    messages, model, system, max_tokens, temperature, timeout,
                    stream=True, include_stream_options=include,
                )
            except ProviderError as exc:
                # Некоторые OpenAI-совместимые шлюзы не понимают stream_options.
                if include and exc.status in (400, 422):
                    include = False
                    continue
                raise

    # -- потоковый чат ---------------------------------------------------
    def stream_chat(self, messages, model, system="", max_tokens=4096, temperature=None, timeout=120):
        resp = self._open_stream(messages, model, system, max_tokens, temperature, timeout)
        try:
            billing = extract_billing(resp.headers)
            if billing:
                yield {"type": "billing", **billing}

            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "application/json" in content_type and "event-stream" not in content_type:
                data = read_json_response(resp, timeout=timeout)
                if not isinstance(data, dict):
                    raise ProviderError("Шлюз вернул неожиданный формат ответа.", code="bad_response")
                if data.get("error"):
                    raise ProviderError(error_message_from_obj(data), code="provider_error")
                usage_in, usage_out, _ = _parse_usage(data.get("usage"), 0, 0)
                reasoning = ""
                text = ""
                choices = data.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    message = choices[0].get("message") or {}
                    reasoning = content_to_text(message.get("reasoning_content"))
                    text = content_to_text(message.get("content"))
                    if not text:
                        text = content_to_text(choices[0].get("text"))
                if reasoning:
                    yield {"type": "reasoning", "text": reasoning}
                if text:
                    yield {"type": "delta", "text": text}
                yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
                return

            usage_in = 0
            usage_out = 0
            for _ev_name, data_str in iter_sse(resp, timeout=timeout):
                if not data_str:
                    continue
                if data_str.strip() == "[DONE]":
                    break
                obj = parse_json_text(data_str)
                if not isinstance(obj, dict):
                    continue
                if obj.get("error") or obj.get("type") == "error":
                    raise ProviderError(error_message_from_obj(obj), code="provider_error")
                usage = obj.get("usage")
                if not isinstance(usage, dict):
                    choices = obj.get("choices")
                    if isinstance(choices, list):
                        for ch in choices:
                            if isinstance(ch, dict) and isinstance(ch.get("usage"), dict):
                                usage = ch["usage"]
                                break
                usage_in, usage_out, _ = _parse_usage(usage, usage_in, usage_out)
                choices = obj.get("choices") or []
                if not isinstance(choices, list):
                    continue
                for ch in choices:
                    if not isinstance(ch, dict):
                        continue
                    delta = ch.get("delta")
                    text = ""
                    reasoning = ""
                    if isinstance(delta, dict):
                        # «Думающие» модели (DeepSeek Flash/Pro) сначала присылают reasoning_content.
                        reasoning = content_to_text(delta.get("reasoning_content"))
                        text = content_to_text(delta.get("content"))
                        if not text and not delta.get("content") and isinstance(delta.get("text"), str):
                            text = delta["text"]
                    elif isinstance(ch.get("message"), dict):
                        message = ch["message"]
                        reasoning = content_to_text(message.get("reasoning_content"))
                        text = content_to_text(message.get("content"))
                    elif isinstance(ch.get("text"), str):
                        text = ch["text"]
                    if reasoning:
                        yield {"type": "reasoning", "text": reasoning}
                    if text:
                        yield {"type": "delta", "text": text}

            yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
        finally:
            try:
                resp.close()
            except Exception:
                pass

    # -- список моделей --------------------------------------------------
    def list_models(self, config=None, timeout=20):
        return fetch_model_ids(config or self.config, timeout=timeout, extra_headers={})
