"""Автотесты локального Anthropic-совместимого моста для Claude Code (на мок-шлюзе).

Проверяются: авторизация токеном моста, /v1/models, count_tokens, обычные и потоковые
ответы, вызовы инструментов и round-trip tool_result, преобразование моделей и ошибок,
запись статистики. Запуск: python tests/test_bridge.py
"""

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
sys.path.insert(0, str(APP))
sys.path.insert(0, str(ROOT / "tests"))

from mock_upstream import MockUpstream  # noqa: E402

KEY = "sk-test-0123456789abcdef"
PASS = 0
FAIL = []


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print("  OK:", msg)
    else:
        FAIL.append(msg)
        print("  FAIL:", msg)


def section(t):
    print("\n=== " + t + " ===")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(base, method, path, body=None, headers=None, timeout=30):
    h = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        return exc.code, dict(exc.headers), raw


def parse_sse(raw):
    events = []
    name = None
    data_lines = []
    for line in raw.replace("\r\n", "\n").split("\n"):
        if line == "":
            if data_lines:
                data = "\n".join(data_lines)
                try:
                    parsed = json.loads(data)
                except Exception:
                    parsed = data
                events.append((name, parsed))
            name = None
            data_lines = []
            continue
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        try:
            parsed = json.loads("\n".join(data_lines))
        except Exception:
            parsed = "\n".join(data_lines)
        events.append((name, parsed))
    return events


def wait_ping(base, seconds=25):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/ping", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


TOOLS = [
    {
        "name": "get_weather",
        "description": "Узнать погоду в городе",
        "input_schema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "Город"}},
            "required": ["city"],
        },
    }
]


def main():
    upstream = MockUpstream().start()
    state = upstream.state
    tmp = Path(tempfile.mkdtemp(prefix="aiws_bridge_test_"))
    data_dir = tmp / "data"
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_path = tmp / "srv_out.txt"
    err_path = tmp / "srv_err.txt"
    out_f = open(out_path, "w", encoding="utf-8")
    err_f = open(err_path, "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["AIWS_ALLOW_CUSTOM_GATEWAY"] = "1"  # автотесты используют локальный мок-шлюз
    env.pop("VOPROS_API_KEY", None)
    proc = subprocess.Popen(
        [sys.executable, str(APP / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(APP), env=env, stdout=out_f, stderr=err_f,
    )
    all_texts = []
    try:
        if not wait_ping(base):
            raise SystemExit("Сервер не запустился")
        st, _, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)

        def api(method, path, body=None, use_token=True):
            h = {"X-AIWS-Token": token} if use_token else {}
            s, hdrs, raw = http(base, method, path, body=body, headers=h)
            all_texts.append(raw)
            return s, json.loads(raw) if raw.strip().startswith(("{", "[")) else raw

        st, payload = api("PUT", "/api/settings", {"api_key": KEY, "provider": "vopros", "base_url": upstream.url})
        check(st == 200 and payload["status"]["configured"] is True, "рабочее место настроено на мок-шлюз с ключом")
        cfg = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
        bridge_token = cfg.get("bridge_token") or ""
        check(len(bridge_token) >= 20 and bridge_token != KEY, "у локального моста отдельный токен (не равен ключу Vopros)")

        def bridge(path, body=None, hdr_token=bridge_token, method="POST", extra_headers=None):
            h = {"anthropic-version": "2023-06-01"}
            if hdr_token is not None:
                h["x-api-key"] = hdr_token
            h.update(extra_headers or {})
            s, hdrs, raw = http(base, method, path, body=body, headers=h, timeout=40)
            all_texts.append(raw)
            return s, hdrs, raw

        def bridge_json(path, body=None, hdr_token=bridge_token, method="POST"):
            s, hdrs, raw = bridge(path, body=body, hdr_token=hdr_token, method=method)
            try:
                return s, hdrs, json.loads(raw)
            except Exception:
                return s, hdrs, {"_raw": raw}

        def chat_requests():
            return [r for r in state.requests if r["path"] == "/v1/chat/completions"]

        section("1. Авторизация моста")
        n0 = len(state.requests)
        st, hdrs, data = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]}, hdr_token=None)
        check(st == 401 and data.get("type") == "error" and data["error"]["type"] == "authentication_error", "без токена → 401 authentication_error в формате Anthropic")
        st, hdrs, data = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]}, hdr_token="wrong-token")
        check(st == 401 and data.get("type") == "error", "неверный токен → 401")
        st, hdrs, data = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]}, hdr_token=KEY)
        check(st == 401 and data.get("type") == "error", "ключ Vopros API вместо токена моста → 401 (ключ не принимается мостом)")
        st, hdrs, data = bridge_json("/v1/models", method="GET")
        ids = [m.get("id") for m in (data.get("data") or [])]
        check(st == 200 and "deepseek-flash" in ids, f"/v1/models с токеном моста → {ids}")
        st, hdrs, data = bridge_json("/v1/models", method="GET", hdr_token=KEY)
        check(st == 401, "/v1/models с ключом Vopros API → 401")
        st, hdrs, data = bridge_json("/v1/models", method="GET", hdr_token=None)
        check(st == 401, "/v1/models без токена → 401")
        check(len([r for r in state.requests[n0:] if r["path"].startswith("/v1/chat")]) == 0, "при отказе авторизации запросы к шлюзу не уходят")

        section("2. Оценка токенов (count_tokens)")
        st, hdrs, data = bridge_json("/v1/messages/count_tokens", {"model": "deepseek-flash", "messages": [{"role": "user", "content": "Сколько будет два плюс два?"}], "tools": TOOLS})
        check(st == 200 and isinstance(data.get("input_tokens"), int) and data["input_tokens"] > 0, f"count_tokens возвращает оценку: {data.get('input_tokens')}")
        st, hdrs, data = bridge_json("/v1/messages/count_tokens", {"messages": [{"role": "user", "content": "x"}]}, hdr_token=None)
        check(st == 401, "count_tokens без токена → 401")
        check(len(chat_requests()) == 0, "count_tokens не обращается к шлюзу")

        section("3. Обычный (non-stream) ответ")
        state.chat_mode = "text"
        body = {
            "model": "deepseek-flash", "max_tokens": 256, "stream": False,
            "system": [{"type": "text", "text": "Ты — помощник ученика.", "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": "Привет!"}],
            "temperature": 0.4, "top_p": 0.9, "stop_sequences": ["КОНЕЦ"],
            "metadata": {"user_id": "student"},
        }
        st, hdrs, msg = bridge_json("/v1/messages", body)
        check(st == 200 and hdrs.get("Content-Type", "").startswith("application/json"), "HTTP 200, JSON-ответ")
        check(msg.get("type") == "message" and msg.get("role") == "assistant" and msg.get("model") == "deepseek-flash", "тип message, роль assistant, модель deepseek-flash")
        check(isinstance(msg.get("id"), str) and msg["id"].startswith("msg_"), "есть id вида msg_…")
        check(msg.get("content") == [{"type": "text", "text": "Обычный ответ"}], "текст ответа в блоке text")
        check(msg.get("stop_reason") == "end_turn" and msg.get("stop_sequence") is None, "stop_reason = end_turn")
        check(msg.get("usage", {}).get("input_tokens") == 10 and msg["usage"].get("output_tokens") == 5, "usage из ответа шлюза: 10 → 5")
        check("cache_creation_input_tokens" in msg["usage"] and "cache_read_input_tokens" in msg["usage"], "в usage есть поля кеша Anthropic")
        req = chat_requests()[-1]
        check(req["headers"].get("Authorization") == "Bearer " + KEY, "к шлюзу ушёл ключ Vopros API из настроек")
        check(req["headers"].get("x-api-key") != bridge_token and req["headers"].get("X-Api-Key") is None and req["headers"].get("x-api-key") is None, "токен моста не передаётся шлюзу")
        up = req["body"]
        check(up.get("model") == "deepseek-flash" and up.get("stream") is False and up.get("max_tokens") == 256, "в шлюз ушло: model, stream=false, max_tokens=256")
        check(up.get("temperature") == 0.4 and up.get("top_p") == 0.9 and up.get("stop") == ["КОНЕЦ"], "temperature, top_p и stop_sequences преобразованы")
        check(up["messages"][0] == {"role": "system", "content": "Ты — помощник ученика."}, "system преобразован в system-сообщение")
        check(up["messages"][1] == {"role": "user", "content": "Привет!"}, "сообщение пользователя передано")
        check("tools" not in up, "без tools в запросе поле tools не отправляется")
        check(KEY not in json.dumps(msg, ensure_ascii=False) and bridge_token not in json.dumps(msg, ensure_ascii=False), "ответ моста не содержит ключей")

        section("4. Потоковый (stream) ответ и размышления модели")
        before = len(chat_requests())
        st, hdrs, raw = bridge("/v1/messages", {"model": "deepseek-flash", "max_tokens": 512, "stream": True, "messages": [{"role": "user", "content": "Поприветствуй"}]})
        check(st == 200 and "text/event-stream" in hdrs.get("Content-Type", ""), "HTTP 200, text/event-stream")
        evs = parse_sse(raw)
        types = [e[1].get("type") if isinstance(e[1], dict) else None for e in evs]
        check(all(en == (d.get("type") if isinstance(d, dict) else None) for en, d in evs), "имя каждого event совпадает с полем type")
        check(types[0] == "message_start" and types[-1] == "message_stop", "последовательность начинается с message_start и заканчивается message_stop")
        start = evs[0][1]["message"]
        check(start["role"] == "assistant" and start["model"] == "deepseek-flash" and start["content"] == [], "message_start: assistant, модель, пустой content")
        check(start["usage"]["input_tokens"] > 0 and start["usage"]["output_tokens"] == 0, "message_start: оценка входных токенов")
        deltas = [d for en, d in evs if isinstance(d, dict) and d.get("type") == "content_block_delta"]
        text = "".join(d["delta"]["text"] for d in deltas if d["delta"].get("type") == "text_delta")
        check(text == "Привет, мир!", f"из text_delta собран текст ответа: {text!r}")
        check(all(d["index"] == 0 for d in deltas), "все текстовые дельты относятся к блоку 0")
        starts = [d for en, d in evs if isinstance(d, dict) and d.get("type") == "content_block_start"]
        check(len(starts) == 1 and starts[0]["content_block"] == {"type": "text", "text": ""}, "один текстовый content_block_start")
        stops = [d for en, d in evs if isinstance(d, dict) and d.get("type") == "content_block_stop"]
        check(len(stops) == 1 and stops[0]["index"] == 0, "content_block_stop для блока 0")
        md = [d for en, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"]
        check(len(md) == 1 and md[0]["delta"]["stop_reason"] == "end_turn" and md[0]["usage"]["output_tokens"] == 20 and md[0]["usage"]["input_tokens"] == 50, "message_delta: stop_reason=end_turn, usage 50 → 20")
        check("думаем" not in raw and "reasoning" not in raw, "reasoning_content модели не утекает в поток Claude Code")
        req = chat_requests()[-1]
        check(req["body"].get("stream") is True and req["body"].get("model") == "deepseek-flash", "в шлюз ушёл stream=true")
        check(KEY not in raw and bridge_token not in raw, "поток не содержит ключей")
        # статистика в БД
        conn = sqlite3.connect(str(data_dir / "workspace.db"))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT provider, model, input_tokens, output_tokens, cost_usd, balance_after_usd FROM usage_log ORDER BY id").fetchall()
        conn.close()
        check(len(rows) == 2, f"в usage_log две записи (non-stream и stream): {len(rows)}")
        r_stream = dict(rows[-1])
        check(r_stream["provider"] == "claude-code" and r_stream["model"] == "deepseek-flash", "запись stream: provider=claude-code, model=deepseek-flash")
        check(r_stream["input_tokens"] == 50 and r_stream["output_tokens"] == 20, "запись stream: токены 50 → 20")
        check(abs((r_stream["cost_usd"] or 0) - 0.000421) < 1e-9 and abs((r_stream["balance_after_usd"] or 0) - 12.345257) < 1e-9, "запись stream: стоимость и баланс из заголовков X-Billing-Cost-USD / X-Balance-USD")
        r_non = dict(rows[0])
        check(r_non["input_tokens"] == 10 and r_non["output_tokens"] == 5 and (r_non["cost_usd"] or 0) > 0, "запись non-stream: токены 10 → 5 и оценка стоимости")
        st_api, stats = api("GET", "/api/stats")
        s = stats["stats"]
        check(s["requests"] == 2 and s["last_balance_usd"] == 12.345257, "статистика рабочего места учитывает запросы моста и баланс из заголовка")

        section("5. Вызов инструмента (tool_use) в потоке")
        state.chat_mode = "tool"
        tool_req = {
            "model": "deepseek-flash", "max_tokens": 1024, "stream": True,
            "tools": TOOLS, "tool_choice": {"type": "auto"},
            "messages": [{"role": "user", "content": "Какая погода в Москве?"}],
        }
        st, hdrs, raw = bridge("/v1/messages", tool_req)
        evs = parse_sse(raw)
        types = [d.get("type") for _, d in evs if isinstance(d, dict)]
        check(st == 200 and types[0] == "message_start" and types[-1] == "message_stop", "поток с tool_use корректен по краям")
        starts = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "content_block_start"]
        check(len(starts) == 1 and starts[0]["index"] == 0, "один блок tool_use с индексом 0 (текстового блока нет)")
        blk = starts[0]["content_block"]
        check(blk.get("type") == "tool_use" and blk.get("id") == "call_abc123" and blk.get("name") == "get_weather" and blk.get("input") == {}, "content_block_start: tool_use call_abc123 get_weather")
        arg_deltas = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "content_block_delta"]
        args_json = "".join(d["delta"]["partial_json"] for d in arg_deltas if d["delta"].get("type") == "input_json_delta")
        check(json.loads(args_json) == {"city": "Москва"}, f"аргументы инструмента собраны из input_json_delta: {args_json}")
        check(all(d["index"] == 0 for d in arg_deltas), "дельты аргументов относятся к блоку 0")
        stops = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "content_block_stop"]
        check(len(stops) == 1 and stops[0]["index"] == 0, "content_block_stop для блока инструмента")
        md = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"][0]
        check(md["delta"]["stop_reason"] == "tool_use" and md["usage"]["output_tokens"] == 30, "message_delta: stop_reason=tool_use, usage 120 → 30")
        check("text_delta" not in raw, "текстовых дельт нет (reasoning_content отброшен)")
        up = chat_requests()[-1]["body"]
        check(len(up.get("tools") or []) == 1, "в шлюз передан один инструмент")
        t0 = up["tools"][0]
        check(t0.get("type") == "function" and t0["function"]["name"] == "get_weather" and t0["function"]["parameters"] == TOOLS[0]["input_schema"] and t0["function"]["description"] == TOOLS[0]["description"], "инструмент преобразован в function с parameters=input_schema")
        check(up.get("tool_choice") == "auto", "tool_choice auto преобразован")
        check("metadata" not in up, "лишние поля Anthropic (metadata) не уходят в шлюз")

        section("6. Round-trip: tool_result и продолжение диалога")
        state.chat_mode = "text"
        rt_req = {
            "model": "deepseek-flash", "max_tokens": 1024, "stream": True, "tools": TOOLS,
            "tool_choice": {"type": "auto"},
            "messages": [
                {"role": "user", "content": "Какая погода в Москве?"},
                {"role": "assistant", "content": [
                    {"type": "text", "text": "Сейчас узнаю."},
                    {"type": "tool_use", "id": "call_abc123", "name": "get_weather", "input": {"city": "Москва"}},
                ]},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": "call_abc123", "content": [{"type": "text", "text": "+2 °C, небольшой снег"}]},
                    {"type": "text", "text": "Ответь кратко."},
                ]},
            ],
        }
        st, hdrs, raw = bridge("/v1/messages", rt_req)
        evs = parse_sse(raw)
        text = "".join(d["delta"]["text"] for _, d in evs if isinstance(d, dict) and d.get("type") == "content_block_delta" and d["delta"].get("type") == "text_delta")
        md = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"][0]
        check(st == 200 and text == "Привет, мир!" and md["delta"]["stop_reason"] == "end_turn", "после tool_result модель продолжила ответ (end_turn)")
        up = chat_requests()[-1]["body"]
        msgs = up["messages"]
        check(len(msgs) == 4, f"в шлюз ушло 4 сообщения: {[m['role'] for m in msgs]}")
        check(msgs[0] == {"role": "user", "content": "Какая погода в Москве?"}, "сообщение 1: вопрос пользователя")
        asst = msgs[1]
        check(asst["role"] == "assistant" and asst.get("content") == "Сейчас узнаю." and len(asst.get("tool_calls") or []) == 1, "сообщение 2: assistant с текстом и tool_calls")
        tc = asst["tool_calls"][0]
        check(tc["id"] == "call_abc123" and tc["type"] == "function" and tc["function"]["name"] == "get_weather" and json.loads(tc["function"]["arguments"]) == {"city": "Москва"}, "tool_calls: id, имя и аргументы сохранены")
        check(msgs[2] == {"role": "tool", "tool_call_id": "call_abc123", "content": "+2 °C, небольшой снег"}, "сообщение 3: role=tool с тем же tool_call_id и текстом результата")
        check(msgs[3] == {"role": "user", "content": "Ответь кратко."}, "сообщение 4: текст пользователя рядом с tool_result")

        section("7. Выбор модели и неизвестные модели")
        state.chat_mode = "text"
        state.topup_fail = False
        st, hdrs, msg = bridge_json("/v1/messages", {"model": "claude-sonnet-4-5-20250929", "max_tokens": 64, "messages": [{"role": "user", "content": "Кто ты?"}]})
        check(st == 200 and msg.get("model") == "deepseek-flash" and chat_requests()[-1]["body"]["model"] == "deepseek-flash", "неизвестная модель Claude подменяется на deepseek-flash (claude_model)")
        st, hdrs, msg = bridge_json("/v1/messages", {"model": "deepseek-v4-pro", "max_tokens": 64, "messages": [{"role": "user", "content": "Кто ты?"}]})
        check(st == 200 and msg.get("model") == "deepseek-v4-pro" and chat_requests()[-1]["body"]["model"] == "deepseek-v4-pro", "deepseek-v4-pro передаётся как запрошено")
        st, hdrs, msg = bridge_json("/v1/messages", {"max_tokens": 999999, "messages": [{"role": "user", "content": "x"}]})
        up = chat_requests()[-1]["body"]
        check(st == 200 and up["max_tokens"] == 8192 and up["model"] == "deepseek-flash", "max_tokens ограничен 8192, модель по умолчанию deepseek-flash")

        section("8. Валидация запросов")
        n_chat = len(chat_requests())
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 10, "messages": []})
        check(st == 400 and err.get("type") == "error" and err["error"]["type"] == "invalid_request_error", "пустой messages → 400 invalid_request_error")
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": "abc", "messages": [{"role": "user", "content": "x"}]})
        check(st == 400 and err["error"]["type"] == "invalid_request_error", "нечисловой max_tokens → 400")
        st, hdrs, raw = http(base, "POST", "/v1/messages", headers={"x-api-key": bridge_token, "Content-Type": "application/json"}, body=None)
        empty_err = json.loads(raw) if raw.strip().startswith("{") else {}
        check(st == 400 and empty_err.get("type") == "error" and empty_err.get("error", {}).get("type") == "invalid_request_error", f"пустое тело запроса → 400 invalid_request_error ({st})")
        check(len(chat_requests()) == n_chat, "при ошибках валидации запросы к шлюзу не уходят")

        section("9. Ошибки шлюза")
        state.chat_error_status = 402
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]})
        check(st == 400 and err.get("type") == "error" and err["error"]["type"] == "invalid_request_error", f"402 шлюза → 400 invalid_request_error с текстом Anthropic ({st})")
        check("402" in err["error"]["message"] or "Недостаточно средств" in err["error"]["message"], f"сообщение объясняет нехватку баланса: {err['error']['message'][:90]}")
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "stream": True, "messages": [{"role": "user", "content": "x"}]})
        check(st == 400 and err.get("type") == "error", "402 шлюза в stream-режиме до старта потока → HTTP 400 JSON-ошибка")
        state.chat_error_status = 502
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]})
        check(st == 529 and err["error"]["type"] == "overloaded_error", "502 шлюза → 529 overloaded_error")
        state.chat_error_status = 401
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]})
        check(st == 401 and err["error"]["type"] == "authentication_error", "401 шлюза → 401 authentication_error")
        state.chat_error_status = None

        section("10. Демо-режим и смена режима")
        st, payload = api("PUT", "/api/settings", {"provider": "demo"})
        check(st == 200 and payload["status"]["demo"] is True, "включён демо-режим")
        n0 = len(state.requests)
        st, hdrs, err = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "x"}]})
        check(st == 503 and err.get("type") == "error" and "Vopros API" in err["error"]["message"], "в демо-режиме мост отвечает 503 с пояснением")
        check(len(state.requests) == n0, "в демо-режиме запросы к шлюзу не уходят")
        st, payload = api("PUT", "/api/settings", {"provider": "vopros"})
        check(st == 200 and payload["status"]["configured"] is True, "возврат в режим Vopros API")
        st, hdrs, msg = bridge_json("/v1/messages", {"model": "deepseek-flash", "max_tokens": 64, "messages": [{"role": "user", "content": "Снова тут"}]})
        check(st == 200 and msg.get("content", [{}])[0].get("text") == "Обычный ответ", "мост снова работает после возврата режима")

        section("11. Утечки и логи")
        check(KEY not in "".join(all_texts), "ни один ответ моста и API не содержал ключ Vopros")
        check(bridge_token not in "".join(all_texts), "токен моста не попадал в ответы")
        out_f.flush()
        err_f.flush()
        logs = out_path.read_text(encoding="utf-8", errors="replace") + err_path.read_text(encoding="utf-8", errors="replace")
        check(KEY not in logs and bridge_token not in logs, "ключ и токен моста не попали в логи сервера")
        check(not err_path.read_text(encoding="utf-8", errors="replace").strip(), "stderr сервера пуст (нет трейсбеков)")
        print("  data dir:", data_dir)
    finally:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except Exception:
                    proc.kill()
        except Exception:
            pass
        try:
            out_f.close()
            err_f.close()
        except Exception:
            pass
        upstream.stop()

    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
