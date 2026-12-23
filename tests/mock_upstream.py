"""Мини-сервер, имитирующий Vopros API для автотестов (chat, responses, balance, images, models)."""

import base64
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class MockState:
    def __init__(self):
        self.requests = []
        self.chat_mode = "text"      # text | tool | error402 | bad_json
        self.balance_usd = "12.345678"
        self.balance_micro = 12345678
        self.topup_status = "pending"
        self.topup_fail = False
        self.billing_headers = True
        self.image_requests = 0
        self.valid_keys = {"sk-test", "sk-test-0123456789abcdef", "sk-real"}
        self.topup_seq = 0
        self.chat_error_status = None
        self.chat_error_obj = None
        self.bash_tool_used = False
        self.topup_return_urls = []
        self.onboarding_fail_500 = False
        self.onboarding_rate_limited = False
        self.onboarding_disabled = False
        self.device_bindings = {}
        self.redeem_seq = 0
        self.invite_codes = {
            "7K4M9QRT2XW8": {
                "id": 5,
                "label": "7А информатика",
                "uses": 1,
                "user_id": 123,
                "username": "ivan-petrov",
                "api_key": "sk-api-onboarded-key",
                "balance_micro": 1000000,
            },
        }
        self.last_redeem = None


def make_handler(state):
    class MockHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _json(self, obj, status=200, headers=None):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _read_body(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                return {"_raw": raw.decode("utf-8", "replace")}

        def _sse_start(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            if state.billing_headers:
                self.send_header("X-Billing-Cost-USD", "0.000421")
                self.send_header("X-Balance-USD", "12.345257")
            self.end_headers()

        def _sse(self, obj):
            self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def _auth_ok(self):
            auth = self.headers.get("Authorization") or ""
            key = self.headers.get("X-API-Key") or ""
            token = auth.replace("Bearer ", "").strip() if auth.startswith("Bearer ") else key
            return token in state.valid_keys

        def do_GET(self):
            state.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers), "body": None})
            if not self._auth_ok():
                self._json({"error": {"message": "Invalid API key", "type": "authentication_error", "code": "authentication_error"}}, 401)
                return
            if self.path == "/v1/models":
                self._json({"object": "list", "data": [
                    {"id": "deepseek-flash", "object": "model"},
                    {"id": "gpt-image-2", "object": "model"},
                ]})
            elif self.path == "/v1/balance":
                self._json({
                    "object": "balance", "user_id": 15, "username": "client", "currency": "USD",
                    "balance_micro_usd": state.balance_micro, "balance_usd": state.balance_usd,
                    "fx_rate": "83.4458", "balance_rub_estimate": "73.01",
                }, headers={"Cache-Control": "no-store"})
            else:
                self._json({"error": {"message": "Not found", "type": "not_found"}}, 404)

        def do_POST(self):
            body = self._read_body()
            state.requests.append({"method": "POST", "path": self.path, "headers": dict(self.headers), "body": body})
            if self.path == "/v1/chat/completions":
                self._chat(body)
            elif self.path == "/v1/responses":
                self._responses(body)
            elif self.path == "/v1/images/generations":
                self._image(body)
            elif self.path == "/v1/balance/topup":
                self._topup(body)
            elif self.path == "/v1/onboarding/redeem":
                self._redeem(body)
            else:
                self._json({"error": {"message": "Not found", "type": "not_found_error"}}, 404)

        def _chat(self, body):
            if not self._auth_ok():
                self._json({"error": {"message": "Invalid API key", "type": "authentication_error", "code": "authentication_error"}}, 401)
                return
            model = body.get("model")
            if state.chat_error_status:
                self._json(
                    state.chat_error_obj
                    or {"error": {"message": "Insufficient balance: need 0.05 USD", "type": "insufficient_quota", "code": "insufficient_quota"}},
                    state.chat_error_status,
                )
                return
            if model == "fail-402":
                self._json({"error": {"message": "Insufficient balance: need 0.05 USD", "type": "insufficient_quota", "code": "insufficient_quota"}}, 402)
                return
            if model == "fail-500":
                self._json({"error": {"message": "provider unavailable", "type": "server_error"}}, 502)
                return
            if not body.get("stream"):
                self._json({
                    "id": "chatcmpl-1", "object": "chat.completion", "model": model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": "Обычный ответ"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                })
                return
            self._sse_start()
            mode = state.chat_mode
            if mode == "bash_tool":
                if state.bash_tool_used:
                    mode = "text"
                else:
                    state.bash_tool_used = True
            base = {"id": "chatcmpl-mock", "object": "chat.completion.chunk", "model": model}
            try:
                if mode == "bash_tool":
                    # Вызов инструмента Bash (как его называет Claude Code).
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"reasoning_content": "Нужно выполнить команду"}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_bash123", "type": "function", "function": {"name": "Bash", "arguments": ""}}]}, "finish_reason": None}]))
                    for part in ['{"command":', '"echo hello-from-bash"', ',"description":"echo test"}']:
                        self._sse(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": part}}]}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]))
                    self._sse(dict(base, choices=[], usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}))
                elif mode == "tool":
                    # reasoning + tool_call (id/name, затем аргументы по частям)
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"reasoning_content": "Нужно вызвать инструмент"}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "call_abc123", "type": "function", "function": {"name": "get_weather", "arguments": ""}}]}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{\"city\":"}}]}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"Москва\"}"}}]}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]))
                    self._sse(dict(base, choices=[], usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}))
                else:
                    self._sse(dict(base, choices=[{"index": 0, "delta": {"role": "assistant", "reasoning_content": ""}, "finish_reason": None}]))
                    for part in ["Мы", " думаем", " о задаче."]:
                        self._sse(dict(base, choices=[{"index": 0, "delta": {"reasoning_content": part}, "finish_reason": None}]))
                    for part in ["Привет", ", ", "мир", "!"]:
                        self._sse(dict(base, choices=[{"index": 0, "delta": {"content": part}, "finish_reason": None}]))
                    self._sse(dict(base, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}]))
                    self._sse(dict(base, choices=[], usage={"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.close_connection = True

        def _responses(self, body):
            if not self._auth_ok():
                self._json({"error": {"message": "Invalid API key", "type": "authentication_error"}}, 401)
                return
            self._sse_start()
            self.wfile.write(b"event: response.created\ndata: {\"type\":\"response.created\",\"response\":{\"id\":\"resp_1\"}}\n\n")
            for part in ["Код", " готов", "."]:
                ev = {"type": "response.output_text.delta", "delta": part}
                self.wfile.write(("event: response.output_text.delta\ndata: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            done = {"type": "response.completed", "response": {"id": "resp_1", "usage": {"input_tokens": 30, "output_tokens": 12, "total_tokens": 42}}}
            self.wfile.write(("event: response.completed\ndata: " + json.dumps(done, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
            self.close_connection = True

        def _image(self, body):
            if not self._auth_ok():
                self._json({"error": {"message": "Invalid API key", "type": "authentication_error"}}, 401)
                return
            state.image_requests += 1
            headers = {"X-Billing-Cost-USD": "0.01193", "X-Balance-USD": "12.333327"} if state.billing_headers else {}
            self._json({
                "created": int(time.time()),
                "data": [{"b64_json": base64.b64encode(TINY_PNG).decode("ascii")}],
                "usage": {"input_tokens": 17, "output_tokens": 196, "total_tokens": 213},
            }, headers=headers)

        def _allowed_return_url(self, url):
            try:
                p = urlsplit(str(url))
                if p.scheme not in ("http", "https") or not p.hostname:
                    return False
                if p.username or p.password:
                    return False
                return p.hostname.lower() in ("127.0.0.1", "localhost", "::1")
            except Exception:
                return False

        def _redeem(self, body):
            if state.onboarding_disabled:
                self._json({"error": {"message": "Account disabled", "type": "forbidden", "code": "account_disabled"}}, 403)
                return
            if state.onboarding_fail_500:
                self._json({"error": {"message": "upstream activation error", "type": "server_error", "code": "upstream_error"}}, 500)
                return
            if state.onboarding_rate_limited:
                self._json({"error": {"message": "Too many failed attempts", "type": "rate_limit_error", "code": "rate_limited"}}, 429)
                return
            code = str(body.get("code") or "")
            device_id = str(body.get("device_id") or "").strip()
            state.last_redeem = dict(body)
            if device_id and device_id in state.device_bindings and code.strip():
                account = state.device_bindings[device_id]
                state.redeem_seq += 1
                new_key = f"sk-api-reissued-{state.redeem_seq}"
                state.valid_keys.add(new_key)
                account["last_activation"] = {"name": body.get("name") or "", "device_name": body.get("device_name") or ""}
                micro = int(account.get("balance_micro", 0))
                state.balance_micro = micro
                state.balance_usd = f"{micro / 1_000_000:.6f}"
                self._json({
                    "object": "onboarding",
                    "existing": True,
                    "user_id": account.get("user_id", 123),
                    "username": account.get("username", "student"),
                    "api_key": new_key,
                    "currency": "USD",
                    "balance_micro_usd": micro,
                    "balance_usd": f"{micro / 1_000_000:.6f}",
                    "invite": account.get("invite") or {"id": None, "label": ""},
                })
                return
            norm = re.sub(r"[\s-]+", "", code).upper()
            invite = state.invite_codes.get(norm)
            if not invite or (invite.get("uses") is not None and int(invite.get("uses") or 0) <= 0):
                self._json({"error": {"message": "Invalid or expired invite code", "type": "invalid_request_error", "code": "invalid_grant"}}, 400)
                return
            if invite.get("uses") is not None:
                invite["uses"] = int(invite["uses"]) - 1
            invite["last_activation"] = {"name": body.get("name") or "", "device_name": body.get("device_name") or ""}
            api_key = invite["api_key"]
            state.valid_keys.add(api_key)
            micro = int(invite.get("balance_micro", 0))
            state.balance_micro = micro
            state.balance_usd = f"{micro / 1_000_000:.6f}"
            invite_obj = {"id": invite.get("id"), "label": invite.get("label", "")}
            user_id = invite.get("user_id", 123)
            username = invite.get("username", "student")
            if device_id:
                state.device_bindings[device_id] = {
                    "user_id": user_id, "username": username, "balance_micro": micro, "invite": invite_obj,
                }
            self._json({
                "object": "onboarding",
                "existing": False,
                "user_id": user_id,
                "username": username,
                "api_key": api_key,
                "currency": "USD",
                "balance_micro_usd": micro,
                "balance_usd": f"{micro / 1_000_000:.6f}",
                "invite": invite_obj,
            })

        def _topup(self, body):
            if not self._auth_ok():
                self._json({"error": {"message": "Invalid API key", "type": "authentication_error", "code": "authentication_error"}}, 401)
                return
            if state.topup_fail:
                self._json({"error": {"message": "Platega unavailable", "type": "provider_error", "code": "provider_error"}}, 502)
                return
            currency = body.get("currency")
            if currency not in (None, "", "RUB"):
                self._json({"error": {"message": "Only RUB top-ups are supported", "type": "invalid_request_error", "code": "invalid_request_error"}}, 400)
                return
            for field in ("return_url", "fail_url"):
                if field in body and body.get(field) not in (None, "") and not self._allowed_return_url(body.get(field)):
                    self._json({"error": {"message": f"Invalid {field}", "type": "invalid_request_error", "code": "invalid_request_error"}}, 400)
                    return
            try:
                amount = float(body.get("amount_rub"))
            except (TypeError, ValueError):
                amount = 0
            if amount < 300 or amount > 10000:
                self._json({"error": {"message": "amount_rub must be between 300 and 10000", "type": "invalid_request_error", "code": "invalid_request_error"}}, 400)
                return
            usd = round(amount / 83.4458, 6)
            state.topup_seq += 1
            state.topup_return_urls.append({"return_url": body.get("return_url"), "fail_url": body.get("fail_url")})
            self._json({
                "object": "payment", "id": f"pay_test_{state.topup_seq:03d}", "status": state.topup_status, "currency": "RUB",
                "amount_rub": f"{amount:.2f}", "amount_rub_kopecks": int(round(amount * 100)),
                "credit_currency": "USD", "amount_usd": f"{usd:.6f}", "usd_micro": int(round(usd * 1_000_000)),
                "fx_rate": "83.4458", "payment_url": "https://payment.platega.example/inv/test",
                "provider_tx_id": "tx_test_1", "created_at": "2026-12-21T12:00:00+00:00",
            })

    return MockHandler


class MockUpstream:
    def __init__(self):
        self.state = MockState()
        self.httpd = None
        self.thread = None
        self.url = ""

    def start(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *args):
        self.stop()
