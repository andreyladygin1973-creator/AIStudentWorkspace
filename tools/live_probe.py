import json
import os
import sys
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP))

from config import default_config, VOPROS_BASE_URL
from providers import ProviderError, get_chat_provider, test_connection
from providers.images import generate_image

KEY = os.environ.get("VOPROS_API_KEY", "").strip()
if not KEY:
    raise SystemExit("VOPROS_API_KEY is not set")

out = []


def log(*args):
    line = " ".join(str(a) for a in args)
    out.append(line)
    print(line.encode("ascii", "backslashreplace").decode("ascii"))


def cfg_for(model="deepseek-flash"):
    cfg = default_config()
    cfg.update({"api_key": KEY, "base_url": VOPROS_BASE_URL, "provider": "vopros", "default_model": model, "timeout_sec": 90})
    return cfg


def run_chat(label, cfg, model, prompt, system="", max_tokens=400, timeout=90):
    log(f"\n=== {label} ({model}) ===")
    provider = get_chat_provider(cfg, model)
    log("provider:", type(provider).__name__)
    t0 = time.time()
    text = ""
    events = []
    try:
        gen = provider.stream_chat(
            [{"role": "user", "content": prompt}],
            model=model, system=system, max_tokens=max_tokens, temperature=cfg.get("temperature"), timeout=timeout,
        )
        try:
            for ev in gen:
                events.append(ev)
                if ev.get("type") == "delta":
                    text += ev["text"]
        finally:
            gen.close()
        log("elapsed:", round(time.time() - t0, 2), "events:", len(events))
        log("usage/billing events:", [e for e in events if e.get("type") != "delta"])
        log("text:", repr(text[:600]))
    except ProviderError as e:
        log("ProviderError:", e.status, e.code, e.message[:800])
    except Exception as e:
        log("EXC:", type(e).__name__, str(e)[:800])


try:
    log("=== models list ===")
    cfg = cfg_for()
    req = urllib.request.Request(VOPROS_BASE_URL + "/v1/models", headers={"Authorization": "Bearer " + KEY, "User-Agent": "curl/8.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode("utf-8", "replace")
            log("status", r.status, "content-type", r.headers.get("content-type"))
            log("headers x-*:", {k: v for k, v in r.headers.items() if k.lower().startswith("x-")})
            log(body[:3000])
    except Exception as e:
        log("models error:", type(e).__name__, getattr(e, "code", ""), str(e)[:500])
    log("test_connection vopros:", json.dumps(test_connection(cfg), ensure_ascii=False)[:1500])

    run_chat("OpenAI chat stream", cfg, "deepseek-flash", "Ответь одним коротким предложением: что такое рекурсия?", system="Ты краткий помощник.")
    run_chat("OpenAI chat v4-pro", cfg, "deepseek-v4-pro", "Скажи ровно: тест v4 pro", max_tokens=50)
    run_chat("Responses codex", cfg_for("gpt-5.3-codex"), "gpt-5.3-codex", "Напиши на Python функцию add(a, b) и одно предложение пояснения.", max_tokens=600)
    run_chat("Anthropic messages deepseek-flash", cfg, "deepseek-flash", "Ответь одним словом: работает?", max_tokens=40)

    log("\n=== Anthropic custom raw headers check ===")
    raw_cfg = cfg_for()
    raw_cfg["auth_type"] = "bearer"
    from providers.anthropic import AnthropicProvider
    try:
        gen = AnthropicProvider(raw_cfg).stream_chat(
            [{"role": "user", "content": "Скажи: ок"}], model="deepseek-flash", system="Ты краток.", max_tokens=20, temperature=None, timeout=60
        )
        txt = ""
        evs = []
        for ev in gen:
            evs.append(ev)
            if ev.get("type") == "delta":
                txt += ev["text"]
        log("anthropic bearer raw result:", repr(txt), [e for e in evs if e.get("type") != "delta"])
    except ProviderError as e:
        log("anthropic bearer ProviderError:", e.status, e.code, e.message[:800])

    log("\n=== x-api-key auth check on /v1/messages ===")
    xcfg = cfg_for()
    xcfg["auth_type"] = "x-api-key"
    try:
        gen = AnthropicProvider(xcfg).stream_chat(
            [{"role": "user", "content": "Скажи: ок"}], model="deepseek-flash", system="", max_tokens=20, temperature=None, timeout=60
        )
        txt = ""
        for ev in gen:
            if ev.get("type") == "delta":
                txt += ev["text"]
        log("anthropic x-api-key result:", repr(txt))
    except ProviderError as e:
        log("anthropic x-api-key ProviderError:", e.status, e.code, e.message[:500])

    log("\n=== image generation ===")
    try:
        t0 = time.time()
        img = generate_image(cfg, "Минималистичный синий круг на белом фоне", size="1024x1024", quality="low", timeout=300)
        log("image elapsed:", round(time.time() - t0, 2), "bytes:", len(img["bytes"]), "ext:", img["ext"], "cost:", img.get("cost_usd"), "balance:", img.get("balance_usd"), "usage:", img.get("usage"))
        Path(__file__).resolve().parent.parent.joinpath("build", "tmp_img.bin").write_bytes(img["bytes"])
    except ProviderError as e:
        log("image ProviderError:", e.status, e.code, e.message[:800])
    except Exception as e:
        log("image EXC:", type(e).__name__, str(e)[:800])
finally:
    Path(__file__).resolve().parent.joinpath("live_probe_out.txt").write_text("\n".join(out), encoding="utf-8")
