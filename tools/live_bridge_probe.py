"""Живая проверка локального моста Claude Code на реальном Vopros API.

Запускает временный экземпляр рабочего места (данные в build/testdata_bridge_live,
после проверки удаляются), настраивает ключ из VOPROS_API_KEY и отправляет
Anthropic-запросы на /v1/messages с токеном моста:
  1) обычный ответ;
  2) потоковый ответ;
  3) вызов инструмента (tool_use) и продолжение после tool_result.
Ключ и токен моста не печатаются. Запуск: python tools/live_bridge_probe.py
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
DATA_DIR = ROOT / "build" / "testdata_bridge_live"
RUNTIME = ROOT / "build" / "runtime" / "python.exe"
KEY = os.environ.get("VOPROS_API_KEY", "").strip()
if not KEY:
    sys.exit("VOPROS_API_KEY is not set")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(base, method, path, body=None, headers=None, timeout=120):
    h = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def parse_sse(raw):
    events, name, data = [], None, []
    for line in raw.replace("\r\n", "\n").split("\n"):
        if line == "":
            if data:
                txt = "\n".join(data)
                try:
                    obj = json.loads(txt)
                except Exception:
                    obj = txt
                events.append((name, obj))
            name, data = None, []
            continue
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        try:
            obj = json.loads("\n".join(data))
        except Exception:
            obj = "\n".join(data)
        events.append((name, obj))
    return events


def stream_text(events):
    parts = []
    for _, d in events:
        if isinstance(d, dict) and d.get("type") == "content_block_delta" and d["delta"].get("type") == "text_delta":
            parts.append(d["delta"].get("text") or "")
    return "".join(parts)


def stream_tools(events):
    tools, current = [], {}
    for _, d in events:
        if not isinstance(d, dict):
            continue
        t = d.get("type")
        if t == "content_block_start" and d["content_block"].get("type") == "tool_use":
            current[d["index"]] = {"id": d["content_block"].get("id"), "name": d["content_block"].get("name"), "args": ""}
        elif t == "content_block_delta" and d["delta"].get("type") == "input_json_delta":
            current.setdefault(d["index"], {"id": "", "name": "", "args": ""})["args"] += d["delta"].get("partial_json") or ""
        elif t == "content_block_stop" and d["index"] in current:
            tools.append(current.pop(d["index"]))
    return tools


def main():
    shutil.rmtree(DATA_DIR, ignore_errors=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out_f = open(ROOT / "build" / "srv_bridge_live_out.txt", "w", encoding="utf-8")
    err_f = open(ROOT / "build" / "srv_bridge_live_err.txt", "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("VOPROS_API_KEY", None)
    proc = subprocess.Popen(
        [str(RUNTIME), str(APP_DIR / "server.py"), "--port", str(port), "--data-dir", str(DATA_DIR)],
        cwd=str(ROOT), env=env, stdout=out_f, stderr=err_f,
    )
    failed = []
    try:
        for _ in range(120):
            try:
                if urllib.request.urlopen(base + "/api/ping", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.2)
        st, _, html = http(base, "GET", "/")
        token = re.search(r'<meta name="aiws-token" content="([^"]+)"', html).group(1)
        st, _, raw = http(base, "PUT", "/api/settings", {"api_key": KEY, "provider": "vopros"}, headers={"X-AIWS-Token": token})
        cfg_status = json.loads(raw)["status"]
        print("1. Настройка рабочего места:", "OK" if cfg_status.get("configured") else "FAIL")
        cfg = json.loads((DATA_DIR / "config.json").read_text(encoding="utf-8"))
        bridge_token = cfg["bridge_token"]
        assert bridge_token != KEY

        def bridge(body, timeout=120):
            return http(base, "POST", "/v1/messages", body, headers={"x-api-key": bridge_token, "anthropic-version": "2023-06-01"}, timeout=timeout)

        # 1. non-stream
        st, hdrs, raw = bridge({"model": "deepseek-flash", "max_tokens": 48, "messages": [{"role": "user", "content": "Ответь одним словом: ок"}]})
        ok = st == 200
        msg = json.loads(raw) if ok else {}
        text = "".join(b.get("text", "") for b in msg.get("content", []) if b.get("type") == "text").strip() if ok else ""
        print("2. Обычный ответ /v1/messages:", "OK" if ok and bool(text) else "FAIL", "| HTTP", st, "| stop_reason:", msg.get("stop_reason"), "| usage:", msg.get("usage", {}).get("input_tokens"), "→", msg.get("usage", {}).get("output_tokens"), "| text:", repr(text[:120]))
        if not (ok and text):
            failed.append("non-stream")
            if not ok:
                print("   error:", raw[:400])

        # 2. stream
        st, hdrs, raw = bridge({"model": "deepseek-flash", "max_tokens": 64, "stream": True, "messages": [{"role": "user", "content": "Назови столицу Франции одним словом."}]})
        evs = parse_sse(raw)
        types = [d.get("type") for _, d in evs if isinstance(d, dict)]
        txt = stream_text(evs)
        md = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"]
        ok = st == 200 and types[:1] == ["message_start"] and types[-1:] == ["message_stop"] and bool(txt.strip())
        print("3. Потоковый ответ:", "OK" if ok else "FAIL", "| HTTP", st, "| events:", len(evs), "| stop_reason:", md[0]["delta"]["stop_reason"] if md else None, "| usage:", md[0]["usage"]["input_tokens"] if md else None, "→", md[0]["usage"]["output_tokens"] if md else None, "| text:", repr(txt.strip()[:120]))
        if not ok:
            failed.append("stream")
            if st != 200:
                print("   error:", raw[:400])

        # 3. tool call + tool_result
        tools = [{
            "name": "get_weather",
            "description": "Узнать текущую погоду в городе",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string", "description": "Название города"}}, "required": ["city"]},
        }]
        st, hdrs, raw = bridge({
            "model": "deepseek-flash", "max_tokens": 300, "stream": True, "tools": tools,
            "tool_choice": {"type": "tool", "name": "get_weather"},
            "messages": [{"role": "user", "content": "Какая сейчас погода в Москве? Используй инструмент get_weather."}],
        })
        evs = parse_sse(raw)
        md = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"]
        calls = stream_tools(evs)
        tool_ok = False
        tool_input = None
        tool_id = ""
        if calls:
            tool_id = calls[0]["id"] or ""
            try:
                tool_input = json.loads(calls[0]["args"] or "{}")
                tool_ok = calls[0]["name"] == "get_weather" and isinstance(tool_input, dict) and bool(tool_input.get("city"))
            except Exception:
                tool_ok = False
        ok = st == 200 and bool(calls) and md and md[0]["delta"]["stop_reason"] == "tool_use" and tool_ok
        print("4. Вызов инструмента tool_use:", "OK" if ok else "FAIL", "| HTTP", st, "| stop_reason:", md[0]["delta"]["stop_reason"] if md else None, "| tool:", calls[0]["name"] if calls else None, "| input:", json.dumps(tool_input, ensure_ascii=False) if tool_input is not None else None, "| id present:", bool(tool_id))
        if not ok:
            failed.append("tool_use")
            print("   raw tail:", raw[-500:])

        if calls and tool_id:
            st, hdrs, raw = bridge({
                "model": "deepseek-flash", "max_tokens": 200, "stream": True, "tools": tools,
                "messages": [
                    {"role": "user", "content": "Какая сейчас погода в Москве? Используй инструмент get_weather."},
                    {"role": "assistant", "content": [{"type": "tool_use", "id": tool_id, "name": "get_weather", "input": tool_input}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "В Москве −4 °C, небольшой снег"}]},
                ],
            })
            evs = parse_sse(raw)
            txt = stream_text(evs)
            md = [d for _, d in evs if isinstance(d, dict) and d.get("type") == "message_delta"]
            ok = st == 200 and bool(txt.strip()) and md and md[0]["delta"]["stop_reason"] == "end_turn"
            print("5. Продолжение после tool_result:", "OK" if ok else "FAIL", "| HTTP", st, "| stop_reason:", md[0]["delta"]["stop_reason"] if md else None, "| usage:", (md[0]["usage"]["input_tokens"], md[0]["usage"]["output_tokens"]) if md else None, "| text:", repr(txt.strip()[:240]))
            if not ok:
                failed.append("tool_result")
                if st != 200:
                    print("   error:", raw[:400])

        # 4. safety: wrong token
        st, _, raw = http(base, "POST", "/v1/messages", {"model": "deepseek-flash", "max_tokens": 10, "messages": [{"role": "user", "content": "x"}]}, headers={"x-api-key": KEY})
        print("6. Ключ Vopros вместо токена моста:", "OK (401)" if st == 401 else f"FAIL ({st})")
        if st != 401:
            failed.append("key-as-bridge-token")

        st, _, stats_raw = http(base, "GET", "/api/stats", headers={"X-AIWS-Token": token})
        s = json.loads(stats_raw)["stats"]
        print("7. Статистика рабочего места: запросов", s.get("requests"), "| токенов", s.get("total_tokens"), "| расход ≈ $", s.get("cost_usd"), "| баланс из заголовков:", s.get("last_balance_usd"))

        out_f.flush()
        err_f.flush()
        err_text = (ROOT / "build" / "srv_bridge_live_err.txt").read_text(encoding="utf-8", errors="replace").strip()
        print("8. stderr сервера пуст:", "OK" if not err_text else "FAIL")
        if err_text:
            failed.append("stderr")
            print(err_text[-1000:])
        logs = (ROOT / "build" / "srv_bridge_live_out.txt").read_text(encoding="utf-8", errors="replace") + err_text
        print("9. Ключи не попали в логи:", "OK" if KEY not in logs and bridge_token not in logs else "FAIL")
        if KEY in logs or bridge_token in logs:
            failed.append("leak")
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
        out_f.close()
        err_f.close()
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print("\nИТОГ:", "ВСЕ ЖИВЫЕ ПРОВЕРКИ МОСТА ПРОЙДЕНЫ" if not failed else f"ОШИБКИ: {failed}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
