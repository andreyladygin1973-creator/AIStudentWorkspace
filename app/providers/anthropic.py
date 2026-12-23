"""Anthropic Messages API: POST /v1/messages (используется Claude Code и режимом Anthropic)."""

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

ANTHROPIC_VERSION = "2023-06-01"


def _clean_messages(messages):
    result = []
    for msg in messages or []:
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


def _read_usage(usage, current_in, current_out):
    if isinstance(usage, dict):
        if usage.get("input_tokens") is not None:
            try:
                current_in = int(usage["input_tokens"])
            except (TypeError, ValueError):
                pass
        if usage.get("output_tokens") is not None:
            try:
                current_out = int(usage["output_tokens"])
            except (TypeError, ValueError):
                pass
    return current_in, current_out


class AnthropicProvider:
    kind = "anthropic"

    def __init__(self, config):
        self.config = config or {}

    def _headers(self, accept="text/event-stream"):
        return build_headers(self.config, accept=accept, extra={"anthropic-version": ANTHROPIC_VERSION})

    def _request(self, messages, model, system, max_tokens, temperature, timeout):
        ensure_key(self.config)
        url = api_url(self.config.get("base_url"), "/v1/messages")
        payload = {
            "model": model,
            "max_tokens": int(max_tokens),
            "messages": _clean_messages(messages),
            "stream": True,
        }
        if system:
            payload["system"] = system
        if temperature is not None:
            payload["temperature"] = float(temperature)
        return open_upstream(url, self._headers("text/event-stream"), payload, timeout=timeout)

    def stream_chat(self, messages, model, system="", max_tokens=4096, temperature=None, timeout=120):
        resp = self._request(messages, model, system, max_tokens, temperature, timeout)
        try:
            billing = extract_billing(resp.headers)
            if billing:
                yield {"type": "billing", **billing}

            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "application/json" in content_type and "event-stream" not in content_type:
                data = read_json_response(resp, timeout=timeout)
                if not isinstance(data, dict):
                    raise ProviderError("Шлюз вернул неожиданный формат ответа.", code="bad_response")
                if data.get("type") == "error" or data.get("error"):
                    err = data.get("error")
                    message = err.get("message") if isinstance(err, dict) else error_message_from_obj(data)
                    raise ProviderError(f"Ошибка модели: {message}", code="provider_error")
                parts = []
                for block in data.get("content") or []:
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                        parts.append(block["text"])
                if parts:
                    yield {"type": "delta", "text": "".join(parts)}
                usage_in, usage_out = _read_usage(data.get("usage"), 0, 0)
                yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
                return

            usage_in = 0
            usage_out = 0
            for ev_name, data_str in iter_sse(resp, timeout=timeout):
                if not data_str:
                    continue
                if data_str.strip() == "[DONE]":
                    break
                obj = parse_json_text(data_str)
                if not isinstance(obj, dict):
                    continue
                typ = str(obj.get("type") or ev_name or "")
                if typ == "message_start":
                    message = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    usage_in, usage_out = _read_usage(message.get("usage") or obj.get("usage"), usage_in, usage_out)
                elif typ == "content_block_start":
                    block = obj.get("content_block")
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = block.get("text")
                        if isinstance(text, str) and text:
                            yield {"type": "delta", "text": text}
                elif typ == "content_block_delta":
                    delta = obj.get("delta")
                    if isinstance(delta, dict):
                        dtype = delta.get("type")
                        if dtype in ("text_delta", "text", None) or (dtype is None and "text" in delta):
                            text = delta.get("text")
                            if isinstance(text, str) and text:
                                yield {"type": "delta", "text": text}
                elif typ == "message_delta":
                    usage_in, usage_out = _read_usage(obj.get("usage"), usage_in, usage_out)
                elif typ == "message_stop":
                    break
                elif typ == "error":
                    err = obj.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or err.get("type") or "Ошибка модели")
                    else:
                        message = str(err or "Ошибка модели")
                    raise ProviderError(f"Ошибка модели: {message}", code="provider_error")
                # ping, content_block_stop и неизвестные события игнорируем

            yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def list_models(self, config=None, timeout=20):
        return fetch_model_ids(
            config or self.config,
            timeout=timeout,
            extra_headers={"anthropic-version": ANTHROPIC_VERSION},
        )
