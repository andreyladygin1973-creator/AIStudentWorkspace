"""OpenAI Responses API: POST /v1/responses (модель gpt-5.3-codex в Vopros API)."""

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


def _int_or_none(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_responses_usage(usage):
    """Возвращает (input_tokens, output_tokens) или (None, None)."""
    if not isinstance(usage, dict):
        return None, None
    inp = _int_or_none(usage.get("input_tokens"))
    if inp is None:
        inp = _int_or_none(usage.get("prompt_tokens"))
    out = _int_or_none(usage.get("output_tokens"))
    if out is None:
        out = _int_or_none(usage.get("completion_tokens"))
    return inp, out


def extract_output_text(obj):
    """Достаёт текст ответа из объекта Responses API."""
    if not isinstance(obj, dict):
        return ""
    if isinstance(obj.get("output_text"), str) and obj["output_text"]:
        return obj["output_text"]
    parts = []
    output = obj.get("output")
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict):
                        btype = block.get("type")
                        if btype in ("output_text", "text", "summary_text") and isinstance(block.get("text"), str):
                            parts.append(block["text"])
            elif item.get("type") in ("output_text", "text") and isinstance(item.get("text"), str):
                parts.append(item["text"])
    if parts:
        return "".join(parts)
    choices = obj.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        ch = choices[0]
        text = content_to_text((ch.get("message") or {}).get("content"))
        if not text:
            text = content_to_text(ch.get("text"))
        return text
    return ""


def _build_input(messages):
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


class OpenAIResponsesProvider:
    kind = "responses"

    def __init__(self, config):
        self.config = config or {}

    def _request(self, messages, model, system, max_tokens, temperature, timeout):
        ensure_key(self.config)
        url = api_url(self.config.get("base_url"), "/v1/responses")
        headers = build_headers(self.config, accept="text/event-stream")
        payload = {
            "model": model,
            "input": _build_input(messages),
            "stream": True,
            "store": False,
            "max_output_tokens": int(max_tokens),
        }
        if system:
            payload["instructions"] = system
        if temperature is not None:
            payload["temperature"] = float(temperature)
        return open_upstream(url, headers, payload, timeout=timeout)

    def _open_stream(self, messages, model, system, max_tokens, temperature, timeout):
        use_temperature = temperature is not None
        while True:
            try:
                return self._request(
                    messages, model, system, max_tokens,
                    temperature if use_temperature else None, timeout,
                )
            except ProviderError as exc:
                # gpt-5.3-codex (reasoning-модель) может не принимать temperature.
                if use_temperature and exc.status in (400, 422) and "temperature" in exc.message.lower():
                    use_temperature = False
                    continue
                raise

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
                inp, out = parse_responses_usage(data.get("usage"))
                text = extract_output_text(data)
                if text:
                    yield {"type": "delta", "text": text}
                yield {"type": "usage", "input_tokens": inp or 0, "output_tokens": out or 0}
                return

            usage_in = 0
            usage_out = 0
            saw_delta = False
            for ev_name, data_str in iter_sse(resp, timeout=timeout):
                if not data_str:
                    continue
                if data_str.strip() == "[DONE]":
                    break
                obj = parse_json_text(data_str)
                if not isinstance(obj, dict):
                    continue
                typ = str(obj.get("type") or ev_name or "")
                if typ in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
                    delta = obj.get("delta")
                    if isinstance(delta, str) and delta:
                        yield {"type": "reasoning", "text": delta}
                elif typ == "response.output_text.delta":
                    delta = obj.get("delta")
                    if isinstance(delta, str) and delta:
                        saw_delta = True
                        yield {"type": "delta", "text": delta}
                elif typ == "response.output_text.done":
                    text = obj.get("text")
                    if isinstance(text, str) and text and not saw_delta:
                        saw_delta = True
                        yield {"type": "delta", "text": text}
                elif typ == "response.completed":
                    resp_obj = obj.get("response") if isinstance(obj.get("response"), dict) else {}
                    inp, out = parse_responses_usage(resp_obj.get("usage") or obj.get("usage"))
                    if inp is not None:
                        usage_in = inp
                    if out is not None:
                        usage_out = out
                    if not saw_delta:
                        text = extract_output_text(resp_obj) or extract_output_text(obj)
                        if text:
                            saw_delta = True
                            yield {"type": "delta", "text": text}
                elif typ == "response.incomplete":
                    resp_obj = obj.get("response") if isinstance(obj.get("response"), dict) else {}
                    inp, out = parse_responses_usage(resp_obj.get("usage") or obj.get("usage"))
                    if inp is not None:
                        usage_in = inp
                    if out is not None:
                        usage_out = out
                    if not saw_delta:
                        text = extract_output_text(resp_obj)
                        if text:
                            saw_delta = True
                            yield {"type": "delta", "text": text}
                    details = resp_obj.get("incomplete_details") or obj.get("incomplete_details") or {}
                    reason = details.get("reason") if isinstance(details, dict) else str(details)
                    if not saw_delta:
                        raise ProviderError(
                            f"Модель вернула неполный ответ{f' (причина: {reason})' if reason else ''}. "
                            "Попробуйте увеличить лимит токенов или переформулировать запрос.",
                            code="incomplete",
                        )
                elif typ == "response.failed":
                    resp_obj = obj.get("response") if isinstance(obj.get("response"), dict) else {}
                    err = resp_obj.get("error") or obj.get("error")
                    if isinstance(err, dict):
                        message = str(err.get("message") or err.get("code") or "Генерация ответа не удалась.")
                    else:
                        message = str(err or "Генерация ответа не удалась.")
                    raise ProviderError(message, code="provider_error")
                elif typ in ("error", "response.error"):
                    raise ProviderError(error_message_from_obj(obj), code="provider_error")
                elif typ == "response.output_text.annotation.added":
                    continue

            yield {"type": "usage", "input_tokens": usage_in, "output_tokens": usage_out}
        finally:
            try:
                resp.close()
            except Exception:
                pass

    def list_models(self, config=None, timeout=20):
        return fetch_model_ids(config or self.config, timeout=timeout, extra_headers={})
