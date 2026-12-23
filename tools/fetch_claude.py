"""Загрузка официального портативного Claude Code CLI для Windows x64 из npm registry.

Пакет @anthropic-ai/claude-code-win32-x64 содержит готовый claude.exe (Node.js не нужен).
Скрипт сверяет SHA-512 (integrity из метаданных npm) и распаковывает файлы в папку claude/
рядом с рабочим местом (или в --dest). Это позволяет собрать portable-архив с уже входящим
в комплект Claude Code — ученику ничего устанавливать не нужно.

Запуск: python tools/fetch_claude.py [--version 2.1.355] [--dest claude] [--cache build/cache/claude]
"""

import argparse
import base64
import hashlib
import io
import json
import shutil
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = "https://registry.npmjs.org"
PKG = "@anthropic-ai/claude-code-win32-x64"
USER_AGENT = "AIStudentWorkspace/1.1 (+https://api.vopros-ii.ru)"


def fetch_bytes(url, timeout=120, retries=3, progress_label=None):
    last = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                total = resp.headers.get("Content-Length")
                total = int(total) if total and total.isdigit() else None
                chunks = []
                done = 0
                last_print = 0.0
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    done += len(chunk)
                    if progress_label:
                        now = time.time()
                        if now - last_print >= 2.0 or (total and done >= total):
                            last_print = now
                            pct = f" {done * 100 // total}%" if total else ""
                            print(f"  {progress_label}: {done / (1024 * 1024):.1f} МБ{pct}", flush=True)
                return b"".join(chunks)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                print(f"  повтор {attempt + 1}/{retries} после ошибки: {type(exc).__name__}: {str(exc)[:160]}", flush=True)
                time.sleep(1.5 * attempt)
    raise RuntimeError(f"Не удалось скачать {url}: {type(last).__name__}: {last}")


def integrity_ok(data, integrity):
    if not integrity:
        return False
    for part in str(integrity).split():
        algo, _, b64 = part.partition("-")
        if algo == "sha512":
            digest = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
            return digest == b64
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description="Загрузка портативного Claude Code CLI (Windows x64)")
    parser.add_argument("--version", default="latest", help="версия npm-пакета или latest")
    parser.add_argument("--dest", default=str(ROOT / "claude"), help="папка назначения (по умолчанию claude/)")
    parser.add_argument("--cache", default=str(ROOT / "build" / "cache" / "claude"), help="папка кеша загрузок")
    parser.add_argument("--registry", default=REGISTRY)
    args = parser.parse_args(argv)

    registry = args.registry.rstrip("/")
    dest = Path(args.dest).resolve()
    cache = Path(args.cache).resolve()
    cache.mkdir(parents=True, exist_ok=True)

    print(f"Метаданные {PKG}@{args.version} из {registry} ...")
    meta = json.loads(fetch_bytes(f"{registry}/{PKG}/{args.version}", timeout=40).decode("utf-8"))
    version = meta["version"]
    dist = meta.get("dist") or {}
    tarball = dist.get("tarball") or f"{registry}/{PKG}/-/{PKG.split('/')[-1]}-{version}.tgz"
    integrity = dist.get("integrity") or ""
    print(f"Версия: {version} | tarball: {tarball}")

    cache_file = cache / f"{PKG.split('/')[-1]}-{version}.tgz"
    data = None
    if cache_file.is_file() and integrity_ok(cache_file.read_bytes(), integrity):
        print(f"Использую кеш: {cache_file} ({cache_file.stat().st_size / (1024 * 1024):.1f} МБ)")
        data = cache_file.read_bytes()
    if data is None:
        print("Скачиваю пакет с официальным claude.exe ...")
        data = fetch_bytes(tarball, timeout=300, retries=4, progress_label="claude")
        if not integrity_ok(data, integrity):
            raise SystemExit("ОШИБКА: SHA-512 загруженного файла не совпадает с integrity из npm!")
        print(f"  SHA-512 подтверждён ({len(data) / (1024 * 1024):.1f} МБ)")
        cache_file.write_bytes(data)

    dest.mkdir(parents=True, exist_ok=True)
    extracted = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = member.name
            if rel.startswith("package/"):
                rel = rel[len("package/"):]
            # Защита от выхода за пределы папки назначения.
            target = (dest / rel).resolve()
            if not str(target).lower().startswith(str(dest).lower()):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(member)
            if src is None:
                continue
            with open(target, "wb") as fh:
                shutil.copyfileobj(src, fh)
            extracted.append((rel, member.size))
    print("Распаковано в", dest)
    for rel, size in extracted:
        print(f"  {rel}: {size / (1024 * 1024):.1f} МБ")
    exe = dest / "claude.exe"
    if not exe.is_file():
        raise SystemExit("ОШИБКА: в пакете не найден claude.exe")
    print("Готово:", exe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
