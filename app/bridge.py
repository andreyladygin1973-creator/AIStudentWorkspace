"""Локальный Anthropic-совместимый мост для Claude Code поверх Vopros API.

Claude Code отправляет запросы в формате Anthropic Messages API на
http://127.0.0.1:<порт>/v1/messages. Мост переводит их в OpenAI Chat Completions
(Vopros API, модель deepseek-flash), включая потоковый вывод и tool calling.
"""

import json
import uuid

from config import (
    PROVIDER_VOPROS,
    VOPROS_CLAUDE_MODEL,
    api_url,
    effective_default_model,
)
from providers.base import (
    ProviderError,
    build_headers,
    content_to_text,
    ensure_key,
    error_message_from_obj,
    estimate_tokens,
    extract_billing,
    iter_sse,
    open_upstream,
    parse_json_text,
    read_json_response,
)

BRIDGE_MAX_TOKENS = 8192
BRIDGE_CHAT_MODELS = ("deepseek-flash", "deepseek-v4-pro")
DEFAULT_TIMEOUT = 300


class BridgeError(Exception):
    def __init__(self, status, error_type, message):
        super().__init__(message)
        self.status = int(status)
        self.error_type = str(error_type)
        self.message = str(message)


def map_provider_error(exc):
    status = exc.status or 502
    if status == 400:
        return BridgeError(400, "invalid_request_error", exc.message)
    if status == 401:
        return BridgeError(401, "authentication_error", exc.message)
    if status == 402:
        return BridgeError(400, "invalid_request_error", exc.message)
    if status == 403:
        return BridgeError(403, "permission_error", exc.message)
    if status == 404:
        return BridgeError(404, "not_found_error", exc.message)
    if status == 413:
        return BridgeError(413, "request_too_large", exc.message)
    if status == 429:
        return BridgeError(429, "rate_limit_error", exc.message)
    if status in (500, 502, 503, 504, 529):
        return BridgeError(529, "overloaded_error", exc.message)
    if exc.code in ("timeout", "connection_error"):
        return BridgeError(529, "overloaded_error", exc.message)
    return BridgeError(502, "api_error", exc.message)


def bridge_error_dict(error_type, message):
    return {"type": "error", "error": {"type": error_type, "message": message}}


# ---------------------------------------------------------------------------
# Преобразование запроса Anthropic → OpenAI
# ---------------------------------------------------------------------------

def extract_system_text(system):
    if system is None:
        return ""
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        parts = []
        for block in system:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") in ("text", None):
                text = block.get("text")
                if isinstance(text, str) and text:
                    parts.append(text)
        return "\n\n".join(parts)
    return str(system)


def tool_result_content_to_text(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type")
                if btype == "text" and isinstance(block.get("text"), str):
                    parts.append(block["text"])
                elif btype == "image":
                    parts.append("[изображение]")
                elif isinstance(block.get("content"), str):
                    parts.append(block["content"])
        return "\n".join(parts)
    if isinstance(content, dict) and isinstance(content.get("text"), str):
        return content["text"]
    return str(content)


def _image_block_to_openai_part(block):
    source = block.get("source")
    if not isinstance(source, dict):
        return None
    stype = source.get("type")
    if stype == "base64" and source.get("data"):
        media = source.get("media_type") or "image/png"
        return {"type": "image_url", "image_url": {"url": f"data:{media};base64,{source['data']}"}}
    if stype == "url" and source.get("url"):
        return {"type": "image_url", "image_url": {"url": str(source["url"])}}
    return None


def anthropic_to_openai_messages(body):
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise BridgeError(400, "invalid_request_error", "messages: требуется непустой массив сообщений.")
    result = []
    for msg in messages:
        if not isinstance(msg, dict):
            raise BridgeError(400, "invalid_request_error", "Некорректный элемент messages.")
        role = msg.get("role")
        content = msg.get("content")
        if role == "assistant":
            if isinstance(content, str):
                if content:
                    result.append({"role": "assistant", "content": content})
                continue
            texts = []
            tool_calls = []
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "text" and isinstance(block.get("text"), str):
                        texts.append(block["text"])
                    elif btype == "tool_use":
                        name = str(block.get("name") or "tool")
                        tool_id = str(block.get("id") or ("call_" + uuid.uuid4().hex[:20]))
                        raw_input = block.get("input")
                        if raw_input is None:
                            raw_input = {}
                        try:
                            arguments = json.dumps(raw_input, ensure_ascii=False, separators=(",", ":"))
                        except (TypeError, ValueError):
                            arguments = "{}"
                        tool_calls.append(
                            {
                                "id": tool_id,
                                "type": "function",
                                "function": {"name": name, "arguments": arguments},
                            }
                        )
                    # thinking / redacted_thinking не передаём в OpenAI-модель
            text = "\n".join(t for t in texts if t)
            if not text and not tool_calls:
                continue
            out_msg = {"role": "assistant", "content": text}
            if tool_calls:
                out_msg["tool_calls"] = tool_calls
            result.append(out_msg)
        elif role == "user":
            if isinstance(content, str):
                if content:
                    result.append({"role": "user", "content": content})
                continue
            tool_results = []
            texts = []
            image_parts = []
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, str):
                        texts.append(block)
                        continue
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "tool_result":
                        tool_use_id = str(block.get("tool_use_id") or "")
                        text = tool_result_content_to_text(block.get("content"))
                        if not text:
                            text = "(пустой результат инструмента)"
                        if tool_use_id:
                            tool_results.append({"role": "tool", "tool_call_id": tool_use_id, "content": text})
                    elif btype == "text" and isinstance(block.get("text"), str):
                        texts.append(block["text"])
                    elif btype == "image":
                        part = _image_block_to_openai_part(block)
                        if part:
                            image_parts.append(part)
                    elif btype == "document":
                        # Документы не поддерживаются моделью в этом мосте — сообщаем текстом.
                        texts.append("[документ не передан в модель]")
            result.extend(tool_results)
            text = "\n".join(t for t in texts if t)
            if image_parts:
                parts = []
                if text:
                    parts.append({"type": "text", "text": text})
                parts.extend(image_parts)
                result.append({"role": "user", "content": parts})
            elif text:
                result.append({"role": "user", "content": text})
        elif role == "system":
            # Системные сообщения внутри messages встречаются редко; добавим как system.
            text = extract_system_text(content)
            if text:
                result.append({"role": "system", "content": text})
    return result


def convert_tools(body):
    tools = body.get("tools")
    if not isinstance(tools, list):
        return []
    result = []
    seen = set()
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = tool.get("name")
        schema = tool.get("input_schema")
        # Встроенные серверные инструменты Anthropic (без input_schema) пропускаем.
        if not isinstance(name, str) or not name or not isinstance(schema, dict):
            continue
        if name in seen:
            continue
        seen.add(name)
        result.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": str(tool.get("description") or ""),
                    "parameters": schema,
                },
            }
        )
    return result


def convert_tool_choice(tool_choice):
    if not isinstance(tool_choice, dict):
        return None
    t = tool_choice.get("type")
    if t == "auto":
        return "auto"
    if t == "any":
        return "required"
    if t == "none":
        return "none"
    if t == "tool" and isinstance(tool_choice.get("name"), str):
        return {"type": "function", "function": {"name": tool_choice["name"]}}
    return None


def target_model(config, requested):
    requested = str(requested or "").strip()
    if requested in BRIDGE_CHAT_MODELS:
        return requested
    configured = (config.get("claude_model") or "").strip()
    if configured in BRIDGE_CHAT_MODELS:
        return configured
    return VOPROS_CLAUDE_MODEL


def build_openai_payload(config, body):
    if config.get("provider") != PROVIDER_VOPROS:
        raise BridgeError(
            503,
            "api_error",
            "Локальный мост Claude Code работает только в режиме «Vopros API». Переключите режим в настройках.",
        )
    try:
        ensure_key(config)
    except ProviderError as exc:
        raise BridgeError(503, "api_error", exc.message) from None

    messages = anthropic_to_openai_messages(body)
    system_text = extract_system_text(body.get("system"))
    if system_text:
        messages.insert(0, {"role": "system", "content": system_text})
    if not messages:
        raise BridgeError(400, "invalid_request_error", "После преобразования запроса не осталось сообщений.")

    raw_max = body.get("max_tokens")
    try:
        max_tokens = int(raw_max) if raw_max is not None else BRIDGE_MAX_TOKENS
    except (TypeError, ValueError):
        raise BridgeError(400, "invalid_request_error", "max_tokens должен быть целым числом.") from None
    max_tokens = max(1, min(max_tokens, BRIDGE_MAX_TOKENS))

    model = target_model(config, body.get("model"))
    stream = bool(body.get("stream", False))
    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "max_tokens": max_tokens,
    }
    for src, dst in (("temperature", "temperature"), ("top_p", "top_p")):
        value = body.get(src)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            payload[dst] = value
    stop = body.get("stop_sequences")
    if isinstance(stop, str) and stop:
        payload["stop"] = [stop]
    elif isinstance(stop, list) and stop:
        payload["stop"] = [str(s) for s in stop if isinstance(s, str)][:4]

    tools = convert_tools(body)
    if tools:
        payload["tools"] = tools
        choice = convert_tool_choice(body.get("tool_choice"))
        if choice is not None:
            payload["tool_choice"] = choice

    estimate_source = json.dumps({"messages": messages, "tools": tools, "system": system_text}, ensure_ascii=False)
    estimated_input = max(1, estimate_tokens(estimate_source) + 12)
    return model, payload, estimated_input


def open_bridge_upstream(config, payload, timeout=None, stream=None):
    """Открывает /v1/chat/completions Vopros API. Бросает ProviderError."""
    if timeout is None:
        try:
            timeout = max(DEFAULT_TIMEOUT, int(config.get("timeout_sec") or 120))
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        timeout = min(timeout, 600)
    if stream is None:
        stream = bool(payload.get("stream"))
    url = api_url(config.get("base_url"), "/v1/chat/completions")
    headers = build_headers(config, accept="text/event-stream" if stream else "application/json")
    return open_upstream(url, headers, payload, timeout=timeout), timeout


def _finish_to_stop_reason(finish_reason, has_tool_calls):
    if finish_reason == "length":
        return "max_tokens"
    if has_tool_calls or finish_reason in ("tool_calls", "function_call"):
        return "tool_use"
    return "end_turn"


def _safe_usage_int(usage, *keys):
    if not isinstance(usage, dict):
        return None
    for key in keys:
        if usage.get(key) is not None:
            try:
                return int(usage[key])
            except (TypeError, ValueError):
                return None
    return None


def _new_message_id():
    return "msg_" + uuid.uuid4().hex[:24]


def iter_bridge_stream(resp, model, estimated_input_tokens, stats):
    """Генератор Anthropic SSE-событий (event_name, data_dict) из потока OpenAI.

    Блоки отдаются последовательно, как в настоящем Anthropic API: сначала
    текстовый блок, затем блоки tool_use (аргументы инструментов буферизуются
    до завершения потока). stats заполняется input_tokens/output_tokens/tool_calls.
    """
    message_id = _new_message_id()
    started = False
    text_started = False
    tool_map = {}
    tool_order = []
    finish_reason = None
    usage_in = None
    usage_out = None
    output_chars = 0
    final_sent = False

    def message_start_event(inp):
        return {
            "type": "message_start",
            "message": {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": int(inp),
                    "output_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            },
        }

    def process_obj(obj, pending):
        nonlocal started, text_started, finish_reason, usage_in, usage_out, output_chars
        if not isinstance(obj, dict):
            return
        if obj.get("error") or obj.get("type") == "error":
            raise ProviderError(error_message_from_obj(obj), code="provider_error")
        usage = obj.get("usage")
        if isinstance(usage, dict):
            u_in = _safe_usage_int(usage, "prompt_tokens", "input_tokens")
            u_out = _safe_usage_int(usage, "completion_tokens", "output_tokens")
            if u_in is not None:
                usage_in = u_in
            if u_out is not None:
                usage_out = u_out
        choices = obj.get("choices") or []
        if not isinstance(choices, list):
            return
        for ch in choices:
            if not isinstance(ch, dict):
                continue
            if ch.get("finish_reason"):
                finish_reason = ch["finish_reason"]
            delta = ch.get("delta")
            if not isinstance(delta, dict):
                continue
            # reasoning_content намеренно не передаём Claude Code.
            text = content_to_text(delta.get("content"))
            if text:
                if not started:
                    started = True
                    pending.append((
                        "message_start",
                        message_start_event(usage_in if usage_in is not None else estimated_input_tokens),
                    ))
                if not text_started:
                    text_started = True
                    pending.append((
                        "content_block_start",
                        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    ))
                output_chars += len(text)
                pending.append((
                    "content_block_delta",
                    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                ))
            for tc_pos, tc in enumerate(delta.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                idx = tc.get("index", tc_pos)
                try:
                    idx = int(idx)
                except (TypeError, ValueError):
                    idx = tc_pos
                entry = tool_map.get(idx)
                if entry is None:
                    entry = {"id": "", "name": "", "args": ""}
                    tool_map[idx] = entry
                    tool_order.append(idx)
                if not started:
                    started = True
                    pending.append((
                        "message_start",
                        message_start_event(usage_in if usage_in is not None else estimated_input_tokens),
                    ))
                if tc.get("id"):
                    entry["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                name = fn.get("name")
                if isinstance(name, str) and name and not entry["name"]:
                    entry["name"] = name
                if "arguments" in fn and fn.get("arguments") is not None:
                    frag = fn["arguments"] if isinstance(fn["arguments"], str) else json.dumps(fn["arguments"], ensure_ascii=False)
                    entry["args"] += frag
        # Промежуточная статистика на случай обрыва соединения клиентом до finalize().
        if output_chars or tool_map:
            approx_chars = output_chars + sum(len(e.get("args") or "") for e in tool_map.values())
            stats["input_tokens"] = int(usage_in) if usage_in is not None else int(estimated_input_tokens)
            stats["output_tokens"] = max(1, int(round(approx_chars / 4.0))) if approx_chars else 0

    def finalize(pending):
        nonlocal started, final_sent
        if final_sent:
            return
        final_sent = True
        if not started:
            started = True
            pending.append((
                "message_start",
                message_start_event(usage_in if usage_in is not None else estimated_input_tokens),
            ))
        if text_started:
            pending.append(("content_block_stop", {"type": "content_block_stop", "index": 0}))
        block_index = 1 if text_started else 0
        valid_tools = 0
        for idx in tool_order:
            entry = tool_map[idx]
            if not entry["name"]:
                continue
            valid_tools += 1
            tool_id = entry["id"] or ("toolu_" + uuid.uuid4().hex[:20])
            args_text = entry["args"].strip() or "{}"
            output_chars_local = len(args_text)
            pending.append((
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": block_index,
                    "content_block": {"type": "tool_use", "id": tool_id, "name": entry["name"], "input": {}},
                },
            ))
            pending.append((
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": block_index,
                    "delta": {"type": "input_json_delta", "partial_json": args_text},
                },
            ))
            pending.append(("content_block_stop", {"type": "content_block_stop", "index": block_index}))
            block_index += 1
            # учитываем аргументы инструментов в оценке вывода, если usage не пришёл
            pending_chars[0] += output_chars_local
        if not text_started and valid_tools == 0:
            pending.append((
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            ))
            pending.append(("content_block_stop", {"type": "content_block_stop", "index": 0}))
        actual_in = usage_in if usage_in is not None else estimated_input_tokens
        actual_out = usage_out if usage_out is not None else max(1, int(round((output_chars + pending_chars[0]) / 4.0)))
        stop_reason = _finish_to_stop_reason(finish_reason, valid_tools > 0)
        stats["input_tokens"] = int(actual_in)
        stats["output_tokens"] = int(actual_out)
        stats["finish_reason"] = finish_reason
        stats["tool_calls"] = valid_tools
        stats["stop_reason"] = stop_reason
        pending.append((
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {
                    "input_tokens": int(actual_in),
                    "output_tokens": int(actual_out),
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            },
        ))
        pending.append(("message_stop", {"type": "message_stop"}))

    pending_chars = [0]
    try:
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type and "event-stream" not in content_type:
            data = read_json_response(resp)
            if not isinstance(data, dict):
                raise ProviderError("Шлюз вернул неожиданный формат ответа.", code="bad_response")
            if data.get("error"):
                raise ProviderError(error_message_from_obj(data), code="provider_error")
            pending = []
            for ch in data.get("choices") or []:
                if not isinstance(ch, dict):
                    continue
                msg = ch.get("message") or {}
                process_obj(
                    {
                        "choices": [
                            {
                                "delta": {"content": msg.get("content"), "tool_calls": msg.get("tool_calls")},
                                "finish_reason": ch.get("finish_reason"),
                            }
                        ],
                        "usage": data.get("usage"),
                    },
                    pending,
                )
            finalize(pending)
            for ev in pending:
                yield ev
            return

        for _ev_name, data_str in iter_sse(resp):
            if not data_str:
                continue
            if data_str.strip() == "[DONE]":
                break
            obj = parse_json_text(data_str)
            if not isinstance(obj, dict):
                continue
            pending = []
            process_obj(obj, pending)
            for ev in pending:
                yield ev
        pending = []
        finalize(pending)
        for ev in pending:
            yield ev
    finally:
        try:
            resp.close()
        except Exception:
            pass


def openai_complete_to_anthropic_message(data, model, estimated_input_tokens, stats):
    """Преобразует полный JSON-ответ OpenAI Chat Completions в сообщение Anthropic."""
    if not isinstance(data, dict):
        raise BridgeError(502, "api_error", "Шлюз вернул неожиданный формат ответа.")
    if data.get("error"):
        raise BridgeError(502, "api_error", error_message_from_obj(data))
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise BridgeError(502, "api_error", "Шлюз вернул ответ без choices.")
    choice = choices[0]
    msg = choice.get("message") or {}
    content_blocks = []
    text = content_to_text(msg.get("content"))
    if text:
        content_blocks.append({"type": "text", "text": text})
    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments")
        try:
            parsed_input = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else {}
        except json.JSONDecodeError:
            parsed_input = {}
        if not isinstance(parsed_input, dict):
            parsed_input = {"value": parsed_input}
        content_blocks.append(
            {
                "type": "tool_use",
                "id": str(tc.get("id") or ("toolu_" + uuid.uuid4().hex[:20])),
                "name": str(fn.get("name") or "tool"),
                "input": parsed_input,
            }
        )
    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})
    usage = data.get("usage") or {}
    in_tok = _safe_usage_int(usage, "prompt_tokens", "input_tokens")
    out_tok = _safe_usage_int(usage, "completion_tokens", "output_tokens")
    if in_tok is None:
        in_tok = estimated_input_tokens
    if out_tok is None:
        out_tok = max(1, estimate_tokens(text))
    stats["input_tokens"] = int(in_tok)
    stats["output_tokens"] = int(out_tok)
    stats["finish_reason"] = choice.get("finish_reason")
    stats["tool_calls"] = len([b for b in content_blocks if b["type"] == "tool_use"])
    return {
        "id": _new_message_id(),
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content_blocks,
        "stop_reason": _finish_to_stop_reason(choice.get("finish_reason"), stats["tool_calls"] > 0),
        "stop_sequence": None,
        "usage": {
            "input_tokens": int(in_tok),
            "output_tokens": int(out_tok),
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 0,
        },
    }


def bridge_complete_nonstream(config, body):
    """Неполный (non-stream) запрос Claude Code. Возвращает (message_dict, stats)."""
    payload_frame = dict(body)
    payload_frame["stream"] = False
    model, payload, estimated = build_openai_payload(config, payload_frame)
    try:
        resp, _timeout = open_bridge_upstream(config, payload, stream=False)
    except ProviderError as exc:
        raise map_provider_error(exc) from None
    stats = {"input_tokens": estimated, "output_tokens": 0, "finish_reason": None, "tool_calls": 0, "cost_usd": None, "balance_usd": None}
    try:
        billing = extract_billing(resp.headers)
        if billing:
            stats["cost_usd"] = billing.get("cost_usd")
            stats["balance_usd"] = billing.get("balance_usd")
        data = read_json_response(resp)
    except ProviderError as exc:
        raise map_provider_error(exc) from None
    finally:
        try:
            resp.close()
        except Exception:
            pass
    message = openai_complete_to_anthropic_message(data, model, estimated, stats)
    message["model"] = model
    return message, stats


def estimate_count_tokens(body):
    """Оценка числа входных токенов для POST /v1/messages/count_tokens."""
    if not isinstance(body, dict):
        return 0
    parts = []
    system = extract_system_text(body.get("system"))
    if system:
        parts.append(system)
    try:
        msgs = anthropic_to_openai_messages(body)
        parts.append(json.dumps(msgs, ensure_ascii=False))
        tools = convert_tools(body)
        if tools:
            parts.append(json.dumps(tools, ensure_ascii=False))
    except BridgeError:
        parts.append(json.dumps(body.get("messages") or [], ensure_ascii=False))
    return max(1, estimate_tokens("\n".join(parts)) + len(body.get("tools") or []) * 8)
