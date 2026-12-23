"""Проверка готового ZIP-архива: распаковка, запуск без установки, install/update/uninstall.

Запуск: python tests/test_package.py [путь-к-zip]
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from version import VERSION  # noqa: E402

ZIP = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (ROOT.parent / "dist" / f"AIStudentWorkspace-{VERSION}.zip").resolve()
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


def get(url, timeout=4):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def get_token(base):
    st, html = get(base + "/")
    m = re.search(r'<meta name="aiws-token" content="([^"]+)"', html)
    return st, html, (m.group(1) if m else "")


def api_get(base, path, token, timeout=6):
    req = urllib.request.Request(base + path, headers={"X-AIWS-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def wait_ping(base, proc=None, seconds=25):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            st, body = get(base + "/api/ping", timeout=1.5)
            if st == 200 and "ai-student-workspace" in body:
                return True
        except Exception:
            time.sleep(0.2)
    return False


def wait_exit(proc, seconds=12):
    try:
        proc.wait(timeout=seconds)
        return True
    except Exception:
        return False


def kill(proc):
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=6)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def run_bat(cwd, bat, args=(), env=None, timeout=240):
    full_env = dict(os.environ)
    full_env["PYTHONIOENCODING"] = "utf-8"
    full_env.update(env or {})
    proc = subprocess.run(
        ["cmd.exe", "/c", bat, *args], cwd=str(cwd), env=full_env,
        stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
    )
    out = (proc.stdout or b"").decode("utf-8", "replace")
    err = (proc.stderr or b"").decode("utf-8", "replace")
    return proc.returncode, out, err


def start_server(base_dir, port, data_dir, log_dir, tag):
    exe = base_dir / "runtime" / "python.exe"
    out_f = open(log_dir / f"{tag}_out.txt", "w", encoding="utf-8")
    err_f = open(log_dir / f"{tag}_err.txt", "w", encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [str(exe), str(base_dir / "app" / "server.py"), "--port", str(port), "--data-dir", str(data_dir)],
        cwd=str(base_dir), env=env, stdout=out_f, stderr=err_f,
    )
    return proc, out_f, err_f, f"http://127.0.0.1:{port}"


def read_lnk_targets(lnks):
    """Читает TargetPath ярлыков через WScript.Shell (возвращает {имя: target})."""
    tmp_ps = Path(tempfile.mkdtemp(prefix="aiws_lnk_")) / "read.ps1"
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
        "$ws = New-Object -ComObject WScript.Shell",
    ]
    for i, lnk in enumerate(lnks):
        lines.append(f"$sc = $ws.CreateShortcut('{str(lnk).replace(chr(39), chr(39) * 2)}')")
        lines.append(f"Write-Output ('{i}|' + $sc.TargetPath + '|' + $sc.IconLocation + '|' + $sc.WorkingDirectory)")
    tmp_ps.write_text("\n".join(lines), encoding="utf-8-sig")
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(tmp_ps)],
        capture_output=True, timeout=60,
    )
    text = (proc.stdout or b"").decode("utf-8", "replace")
    result = {}
    for line in text.splitlines():
        parts = line.strip().split("|")
        if len(parts) >= 4 and parts[0].isdigit():
            result[lnks[int(parts[0])]] = {"target": parts[1], "icon": "|".join(parts[2:-1]), "cwd": parts[-1]}
    return result


def norm(path):
    """Нормализует путь Windows: регистр, прямые слэши, короткие имена 8.3."""
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except Exception:
        return os.path.normcase(os.path.abspath(str(path)))


def wait_gone(path, seconds=10):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if not path.exists():
            return True
        time.sleep(0.25)
    return not path.exists()


def main():
    print(f"ZIP: {ZIP}")
    if not ZIP.is_file():
        raise SystemExit("ZIP не найден — сначала запустите python tools/build_zip.py")
    tmp = Path(tempfile.mkdtemp(prefix="aiws_pkg_")).resolve()
    procs = []
    try:
        section("1. Распаковка архива")
        extract_dir = tmp / "Курс тест" / "portable"
        extract_dir.mkdir(parents=True)
        with zipfile.ZipFile(ZIP) as zf:
            bad = zf.testzip()
            check(bad is None, "целостность ZIP (CRC) в порядке")
            names = zf.namelist()
            zf.extractall(extract_dir)
        prefix = f"AIStudentWorkspace-{VERSION}"
        src = extract_dir / prefix
        check(src.is_dir(), f"корневая папка архива: {prefix}/")
        check(all(n.startswith(prefix + "/") for n in names), "все файлы лежат внутри корневой папки")
        check(not any("__pycache__" in n or n.endswith(".pyc") for n in names), "в архиве нет __pycache__ и .pyc")
        check(not any(x in n for n in names for x in ("/tools/", "/tests/", "/build/", "testdata", "/data/")), "в архиве нет тестовых и служебных файлов")
        check(not any(n.endswith("config.json") or n.endswith("workspace.db") for n in names), "в архиве нет данных ученика и ключей")
        check(len(names) >= 74, f"файлов в архиве: {len(names)}")
        size_mb = ZIP.stat().st_size / (1024 * 1024)
        check(100 < size_mb < 260, f"размер архива {size_mb:.2f} МБ (включая портативный Claude Code)")
        check(f"{prefix}/claude/claude.exe" in names and f"{prefix}/claude/LICENSE.md" in names and f"{prefix}/claude/package.json" in names, "в архиве есть папка claude с портативным Claude Code")

        for name in ("install.bat", "start.bat", "stop.bat", "uninstall.bat", "README.txt", "VERSION", "app/server.py", "app/providers/balance.py", "app/providers/onboarding.py", "app/device_id.py", "runtime/python.exe", "app/web/assets/js/app.js", "claude/claude.exe"):
            check((src / name).is_file(), f"в архиве есть {name}")
        check((src / "VERSION").read_text(encoding="utf-8").strip() == VERSION, f"VERSION = {VERSION}")
        check((src / "claude" / "claude.exe").stat().st_size > 100 * 1024 * 1024, "claude.exe — полноценный официальный бинарник")
        ver = subprocess.run([str(src / "claude" / "claude.exe"), "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
        check(ver.returncode == 0 and ver.stdout.strip().startswith("2.1.") and "Claude Code" in ver.stdout, f"claude.exe из архива запускается без Node.js: {ver.stdout.strip()!r}")
        for name in ("install.bat", "start.bat", "stop.bat", "uninstall.bat"):
            raw = (src / name).read_bytes()
            check(b"\r\n" in raw and raw.count(b"\r\n") == raw.count(b"\n") and not raw.startswith(b"\xef\xbb\xbf"), f"{name}: переводы строк CRLF, UTF-8 без BOM")
        readme = (src / "README.txt").read_text(encoding="utf-8")
        check("Баланс" in readme and "GET /v1/balance" in readme and "POST /v1/balance/topup" in readme and "СБП" in readme, "README описывает баланс и пополнение через API")
        check("Код активации" in readme and "POST /v1/onboarding/redeem" in readme and "Активировать и начать" in readme, "README описывает первый запуск по коду активации")
        check("return_url" in readme and "/pay/return" in readme and "автоматически" in readme, "README описывает автоматический возврат в рабочее место после оплаты")
        check("install.bat" in readme and "start.bat" in readme and "uninstall.bat" in readme, "README описывает установку, запуск и удаление")
        check("портативный Claude Code" in readme.lower() or "портативный Claude Code CLI" in readme, "README описывает портативный Claude Code в комплекте")
        check("Node.js" in readme and "claude\\" in readme, "README поясняет, что Node.js и установка не требуются")
        check("установщик для Windows (PowerShell)" not in readme and "не используется" in readme, "README не предлагает нерабочую команду install.ps1 как способ установки")
        check("https://api.vopros-ii.ru/#feedback" in readme and "обратной связи" in readme, "README указывает ссылку для запроса кода активации (#feedback)")
        check("только с Vopros API" in readme and "Сторонние API-шлюзы отключены" in readme, "README описывает фиксацию на Vopros API и отключение сторонних шлюзов")
        js_src = (src / "app" / "web" / "assets" / "js" / "app.js").read_text(encoding="utf-8")
        check('https://api.vopros-ii.ru/#feedback' in js_src, "в интерфейсе есть ссылка на форму запроса кода активации")
        check("setup-feedback-link" in js_src and "setup-base-url" not in js_src, "ссылка в мастере активации есть, поле базового URL скрыто")
        check("Шлюз и модель по умолчанию" not in js_src and 'data-mode="${m.id}"' in js_src, "блок «Шлюз и модель по умолчанию» удалён из интерфейса")
        check('id: "openai"' not in js_src and 'id: "anthropic"' not in js_src and 'id: "custom"' not in js_src, "в настройках нет режимов сторонних шлюзов")
        check("Проводник" in readme and "предпросмотр" in readme.lower() and "HTML" in readme, "README описывает переход в папку проекта через Проводник и предпросмотр HTML")
        projects_js = (src / "app" / "web" / "assets" / "js" / "projects.js").read_text(encoding="utf-8")
        check("/open-folder" in projects_js and "data-toolbar=\"open-folder\"" in projects_js, "в интерфейсе проектов есть кнопка открытия папки в Проводнике")
        check("html-preview-frame" in projects_js and "html-preview-tab" in projects_js and "/preview/" in projects_js, "в интерфейсе проектов есть HTML-предпросмотр")
        index_html = (src / "app" / "web" / "index.html").read_text(encoding="utf-8")
        check('name="aiws-preview-token"' in index_html, "страница передаёт отдельный токен предпросмотра")
        server_py = (src / "app" / "server.py").read_text(encoding="utf-8")
        check("_serve_preview" in server_py and "/preview/" in server_py and "PREVIEW_CSP" in server_py, "сервер отдаёт HTML-предпросмотр через отдельный защищённый маршрут")

        section("2. Запуск без установки (портативная копия)")
        logs = tmp / "logs"
        logs.mkdir()
        port = free_port()
        data_dir = src / "data"
        proc, out_f, err_f, base = start_server(src, port, data_dir, logs, "portable")
        procs.append((proc, out_f, err_f))
        check(wait_ping(base, proc), "сервер из распакованного архива запустился")
        st, html, token = get_token(base)
        check(st == 200 and "Рабочее место ученика" in html and bool(token), "веб-интерфейс отдаётся")
        st, body = api_get(base, "/api/bootstrap", token)
        boot = json.loads(body)
        check(st == 200 and boot.get("onboarding_required") is True, "первый запуск требует мастер настройки")
        check(boot["status"]["provider"] == "vopros" and boot["app"]["version"] == VERSION, "режим по умолчанию Vopros API, версия совпадает")
        check(boot["status"]["configured"] is False, "ключ ещё не задан")
        try:
            api_get(base, "/api/balance", token)
            check(False, "без ключа баланс недоступен")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            check(exc.code == 400 and "not_configured" in body, "без ключа GET /api/balance отвечает 400 not_configured")
        rc, out, err = run_bat(src, "stop.bat")
        check(rc == 0, "stop.bat завершился с кодом 0")
        check(wait_exit(proc, 10), "stop.bat остановил сервер")
        check("остановлено" in out, "stop.bat сообщил об остановке")
        err_text = (logs / "portable_err.txt").read_text(encoding="utf-8", errors="replace").strip()
        check(not err_text, "при работе портативной копии нет ошибок в stderr")
        shutil.rmtree(data_dir, ignore_errors=True)

        section("3. Установка install.bat (ярлыки, копирование, --no-launch)")
        install_dir = tmp / "Установка ученика" / "AIStudentWorkspace"
        shortcuts_root = tmp / "shortcuts"
        env_inst = {
            "AIWS_INSTALL_DIR": str(install_dir),
            "AIWS_SHORTCUTS_DIR": str(shortcuts_root),
            "AIWS_NO_LAUNCH": "1",
        }
        rc, out, err = run_bat(src, "install.bat", ["--no-launch"], env=env_inst)
        check(rc == 0, f"install.bat завершился с кодом 0 (rc={rc})")
        check("Готово" in out and "Установка" in out, "install.bat вывел отчёт об установке")
        for name in ("install.bat", "start.bat", "stop.bat", "uninstall.bat", "README.txt", "VERSION", "app/server.py", "app/providers/balance.py", "app/web/index.html", "runtime/python.exe", "claude/claude.exe", "claude/LICENSE.md"):
            check((install_dir / name).is_file(), f"установлено: {name}")
        check((install_dir / "claude" / "claude.exe").read_bytes()[:2] == b"MZ", "установленный claude.exe — исполняемый файл Windows")
        check("Claude Code уже входит в комплект" in out, "установщик сообщает, что Claude Code уже в комплекте")
        check(not (install_dir / "data").exists(), "после установки папка data ещё не создана (мастер покажется при первом запуске)")
        app_pycache = list((install_dir / "app").rglob("__pycache__"))
        check(not app_pycache, "в установленную папку app не попали __pycache__")
        check("Автозапуск пропущен" in out, "флаг --no-launch соблюдён")

        desktop_lnk = shortcuts_root / "Desktop" / "Рабочее место ученика.lnk"
        start_lnk = shortcuts_root / "StartMenu" / "Рабочее место ученика" / "Рабочее место ученика.lnk"
        uninst_lnk = shortcuts_root / "StartMenu" / "Рабочее место ученика" / "Удалить рабочее место ученика.lnk"
        check(desktop_lnk.is_file(), "ярлык на рабочем столе создан")
        check(start_lnk.is_file() and uninst_lnk.is_file(), "ярлыки в меню «Пуск» созданы (запуск и удаление)")
        targets = read_lnk_targets([desktop_lnk, start_lnk, uninst_lnk])
        check(norm(targets.get(desktop_lnk, {}).get("target", "")) == norm(install_dir / "start.bat"), "ярлык на рабочем столе ведёт на установленный start.bat")
        check(norm(targets.get(start_lnk, {}).get("target", "")) == norm(install_dir / "start.bat"), "ярлык в «Пуск» ведёт на установленный start.bat")
        check(norm(targets.get(uninst_lnk, {}).get("target", "")) == norm(install_dir / "uninstall.bat"), "ярлык удаления ведёт на uninstall.bat")
        icon_path = norm(targets.get(start_lnk, {}).get("icon", ""))
        check("icon.ico" in icon_path and norm(install_dir) in icon_path, f"у ярлыка иконка приложения: {targets.get(start_lnk, {}).get('icon', '')}")
        check(norm(targets.get(start_lnk, {}).get("cwd", "")) == norm(install_dir), "рабочая папка ярлыка — папка установки")

        section("4. Запуск установленной копии и обновление поверх работающей")
        port2 = free_port()
        proc, out_f, err_f, base = start_server(install_dir, port2, install_dir / "data", logs, "installed")
        procs.append((proc, out_f, err_f))
        check(wait_ping(base, proc), "установленная копия запустилась")
        st, html, token = get_token(base)
        check(st == 200 and bool(token), "установленная копия отдаёт веб-интерфейс")
        st, body = api_get(base, "/api/bootstrap", token)
        check(st == 200 and json.loads(body).get("onboarding_required") is True, "установленная копия открывает мастер настройки")
        st, body = api_get(base, "/api/claude/status?refresh=1", token, timeout=30)
        cl = json.loads(body)
        check(st == 200 and cl.get("installed") is True and cl.get("bundled") is True and cl.get("source") == "bundled", "установленная копия находит портативный Claude Code (bundled)")
        check(norm(cl.get("path", "")) == norm(install_dir / "claude" / "claude.exe"), f"путь к CLI в установленной копии: {cl.get('path')}")
        check(str(cl.get("version") or "").startswith("2.1.") and "Claude Code" in str(cl.get("version")), f"версия CLI из установленной копии: {cl.get('version')!r}")
        (install_dir / "data" / "marker.txt").write_text("keep-me", encoding="utf-8")
        rc, out, err = run_bat(src, "install.bat", ["--no-launch"], env=env_inst)
        check(rc == 0, "повторный install.bat (обновление) завершился с кодом 0")
        check("остановлен" in out, "установщик остановил работающий сервер для обновления")
        check(wait_exit(proc, 12), "процесс установленной копии остановлен")
        check((install_dir / "data" / "marker.txt").read_text(encoding="utf-8") == "keep-me", "данные ученика сохранены при обновлении")
        check((install_dir / "start.bat").is_file() and (install_dir / "app" / "server.py").is_file() and (install_dir / "claude" / "claude.exe").is_file(), "файлы программы, включая Claude Code, обновлены")
        check(not list((install_dir / "app").rglob("__pycache__")), "после обновления в app нет __pycache__")
        check(desktop_lnk.is_file() and start_lnk.is_file(), "ярлыки на месте после обновления")

        section("5. Удаление с сохранением данных (uninstall.bat --yes)")
        rc, out, err = run_bat(install_dir, "uninstall.bat", ["--yes"], env=env_inst)
        check(rc in (0, 10), f"uninstall.bat завершился (rc={rc})")
        time.sleep(1.0)
        check("Данные ученика сохранены" in out or "Данные сохранены" in out, "uninstall сообщил о сохранении данных")
        check((install_dir / "data" / "marker.txt").is_file(), "данные ученика остались на месте")
        leftover = sorted(p.name for p in install_dir.iterdir())
        check(leftover == ["data"], f"в папке установки осталась только data: {leftover}")
        check(not desktop_lnk.exists() and not (shortcuts_root / "StartMenu" / "Рабочее место ученика").exists(), "ярлыки удалены")

        section("6. Переустановка и полное удаление (uninstall.bat --yes --purge)")
        rc, out, err = run_bat(src, "install.bat", ["--no-launch"], env=env_inst)
        check(rc == 0, "переустановка после частичного удаления успешна")
        check((install_dir / "data" / "marker.txt").read_text(encoding="utf-8") == "keep-me", "переустановка сохранила старые данные (и предложит их при первом запуске)")
        check(desktop_lnk.is_file() and start_lnk.is_file(), "ярлыки созданы заново")
        rc, out, err = run_bat(install_dir, "uninstall.bat", ["--yes", "--purge"], env=env_inst)
        check(rc in (0, 10), f"uninstall.bat --purge завершился (rc={rc})")
        check(wait_gone(install_dir, 10), "папка установки удалена полностью вместе с данными")
        check("Данные ученика удалены" in out, "uninstall сообщил об удалении данных")
        check(not desktop_lnk.exists() and not (shortcuts_root / "StartMenu" / "Рабочее место ученика").exists(), "ярлыки удалены при полном удалении")
        check((src / "runtime" / "python.exe").is_file() and (src / "start.bat").is_file(), "исходная распакованная папка не затронута удалением установленной копии")

        section("7. Запуск из папки установки (install.bat в самой папке установки)")
        rc, out, err = run_bat(src, "install.bat", ["--no-launch"], env=env_inst)
        check(rc == 0, "установка для проверки запуска из папки установки")
        rc, out, err = run_bat(install_dir, "install.bat", ["--no-launch"], env=env_inst)
        check(rc == 0 and "копирование не требуется" in out, "install.bat внутри папки установки не копирует файлы повторно")
        rc, out, err = run_bat(install_dir, "uninstall.bat", ["--yes", "--purge"], env=env_inst)
        check(rc in (0, 10), "очистка после проверки")
        check(wait_gone(install_dir, 10), "папка установки удалена после очистки")
    finally:
        for proc, out_f, err_f in procs:
            kill(proc)
            try:
                out_f.close()
                err_f.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nИТОГ: успешно {PASS}, провалено {len(FAIL)}")
    if FAIL:
        for f in FAIL:
            print("  -", f)
        return 1
    print("ВСЕ ПРОВЕРКИ АРХИВА ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
