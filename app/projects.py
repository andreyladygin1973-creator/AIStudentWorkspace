"""Файловое рабочее пространство ученика: проекты, файлы, папки, экспорт в ZIP."""

import io
import os
import re
import shutil
import uuid
import zipfile
from pathlib import Path

from errors import AppError

EXCLUDED_DIRS = {".git", ".claude", "node_modules", "__pycache__", ".venv", ".idea", ".pytest_cache", ".mypy_cache"}
EXCLUDED_FOLDERS_DISPLAY = [".git", ".claude", "node_modules", "__pycache__", ".venv", ".idea"]
INVALID_CHARS = set('<>:"|?*')
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
READ_LIMIT = 2 * 1024 * 1024
WRITE_LIMIT = 2 * 1024 * 1024
UPLOAD_LIMIT = 25 * 1024 * 1024
ZIP_TOTAL_LIMIT = 200 * 1024 * 1024
MAX_TREE_ENTRIES = 2000


def _check_component(part):
    if not isinstance(part, str) or not part:
        raise AppError(400, "Пустое имя файла или папки.")
    if part != part.strip():
        raise AppError(400, f"Имя «{part}» не должно начинаться или заканчиваться пробелом.")
    if part in (".", ".."):
        raise AppError(400, "Недопустимое имя элемента пути.")
    if len(part) > 200:
        raise AppError(400, "Слишком длинное имя файла или папки (максимум 200 символов).")
    if any(ch in INVALID_CHARS or ord(ch) < 32 for ch in part):
        raise AppError(400, f"Имя «{part}» содержит недопустимые символы (<>:\"|?*).")
    if part.endswith("."):
        raise AppError(400, f"Имя «{part}» не должно заканчиваться точкой.")
    base = part.split(".")[0].upper()
    if base in RESERVED_NAMES:
        raise AppError(400, f"Имя «{part}» зарезервировано Windows — выберите другое.")
    if part.casefold() in EXCLUDED_DIRS:
        raise AppError(400, f"Имя «{part}» зарезервировано рабочим местом — выберите другое.")


def validate_rel(rel, allow_root=False):
    if not isinstance(rel, str):
        raise AppError(400, "Путь должен быть строкой.")
    text = rel.replace("\\", "/").strip()
    if "\x00" in text:
        raise AppError(400, "Путь содержит недопустимые символы.")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise AppError(400, "Укажите путь относительно папки проекта, без диска и ведущего слэша.")
    parts = []
    for raw in text.split("/"):
        if raw == "":
            continue
        if raw == ".":
            continue
        if raw == "..":
            raise AppError(400, "Переход по «..» запрещён.")
        _check_component(raw)
        parts.append(raw)
    if not parts:
        if allow_root:
            return ""
        raise AppError(400, "Укажите путь к файлу или папке.")
    return "/".join(parts)


def validate_project_name(name):
    if not isinstance(name, str):
        raise AppError(400, "Название проекта должно быть строкой.")
    name = " ".join(name.strip().split())
    if not name:
        raise AppError(400, "Введите название проекта.")
    if len(name) > 80:
        raise AppError(400, "Название проекта слишком длинное (максимум 80 символов).")
    if name in (".", "..") or any(ch in INVALID_CHARS or ord(ch) < 32 for ch in name):
        raise AppError(400, "Название проекта содержит недопустимые символы.")
    if name.endswith("."):
        raise AppError(400, "Название проекта не должно заканчиваться точкой.")
    return name


def project_root(projects_dir, project):
    return (Path(projects_dir) / project["dir"]).resolve()


def _resolve(projects_dir, project, rel, allow_root=False):
    norm = validate_rel(rel, allow_root=allow_root)
    root = project_root(projects_dir, project)
    target = (root / norm).resolve() if norm else root
    try:
        inside = os.path.commonpath([str(root), str(target)]) == str(root)
    except ValueError:
        inside = False
    if not inside:
        raise AppError(400, "Путь выходит за пределы папки проекта.")
    return root, target, norm


# ---------------------------------------------------------------------------
# Дерево файлов
# ---------------------------------------------------------------------------

def list_tree(projects_dir, project):
    root = project_root(projects_dir, project)
    root.mkdir(parents=True, exist_ok=True)
    state = {"entries": 0, "files": 0, "folders": 0, "size": 0, "truncated": False}

    def scan(directory, prefix, depth):
        nodes = []
        if depth > 24:
            return nodes
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return nodes
        entries.sort(key=lambda e: (0 if (not e.is_symlink() and e.is_dir(follow_symlinks=False)) else 1, e.name.casefold()))
        for entry in entries:
            if state["entries"] >= MAX_TREE_ENTRIES:
                state["truncated"] = True
                break
            try:
                if entry.is_symlink():
                    continue
                rel = f"{prefix}/{entry.name}" if prefix else entry.name
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.casefold() in EXCLUDED_DIRS:
                        continue
                    state["entries"] += 1
                    state["folders"] += 1
                    children = scan(Path(entry.path), rel, depth + 1)
                    nodes.append({"name": entry.name, "path": rel, "type": "folder", "children": children})
                elif entry.is_file(follow_symlinks=False):
                    size = entry.stat(follow_symlinks=False).st_size
                    state["entries"] += 1
                    state["files"] += 1
                    state["size"] += size
                    nodes.append({"name": entry.name, "path": rel, "type": "file", "size": size})
            except OSError:
                continue
        return nodes

    tree = scan(root, "", 0)
    return {
        "tree": tree,
        "truncated": state["truncated"],
        "files": state["files"],
        "folders": state["folders"],
        "size": state["size"],
    }


# ---------------------------------------------------------------------------
# Чтение и запись
# ---------------------------------------------------------------------------

def read_text_file(projects_dir, project, rel):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if not target.exists():
        raise AppError(404, f"Файл «{norm}» не найден.", code="not_found")
    if target.is_dir():
        raise AppError(400, "Это папка, а не файл.")
    size = target.stat().st_size
    if size > READ_LIMIT:
        raise AppError(
            413,
            f"Файл больше {READ_LIMIT // (1024 * 1024)} МБ — откройте его внешним редактором или скачайте.",
            code="too_large",
        )
    try:
        data = target.read_bytes()
    except OSError as exc:
        raise AppError(400, f"Не удалось прочитать файл: {exc}")
    result = {"path": norm, "name": target.name, "size": size}
    if b"\x00" in data[:8192]:
        result.update({"binary": True, "editable": False})
        return result
    content = None
    encoding = None
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            content = data.decode(enc)
            encoding = "utf-8" if enc in ("utf-8-sig", "utf-8") else enc
            break
        except UnicodeDecodeError:
            continue
    if content is None:
        result.update({"binary": True, "editable": False})
        return result
    result.update({"binary": False, "editable": True, "content": content, "encoding": encoding})
    return result


def _encode_text(content):
    if not isinstance(content, str):
        raise AppError(400, "Содержимое файла должно быть текстом.")
    data = content.encode("utf-8")
    if len(data) > WRITE_LIMIT:
        raise AppError(413, "Файл слишком большой для редактора (максимум 2 МБ).", code="too_large")
    return data


def _atomic_write(target, data):
    tmp = target.with_name(f".{target.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def save_text_file(projects_dir, project, rel, content):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if not target.exists():
        raise AppError(404, f"Файл «{norm}» не найден.", code="not_found")
    if target.is_dir():
        raise AppError(400, "Нельзя сохранить текст в папку.")
    data = _encode_text(content)
    try:
        _atomic_write(target, data)
    except OSError as exc:
        raise AppError(400, f"Не удалось сохранить файл: {exc}")
    return {"path": norm, "size": len(data)}


def create_file(projects_dir, project, rel, content=""):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if target.exists():
        raise AppError(409, f"Файл или папка «{norm}» уже существует.", code="exists")
    data = _encode_text(content or "")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as fh:
            fh.write(data)
    except FileExistsError:
        raise AppError(409, f"Файл или папка «{norm}» уже существует.", code="exists") from None
    except OSError as exc:
        raise AppError(400, f"Не удалось создать файл: {exc}")
    return {"path": norm, "size": len(data)}


def create_folder(projects_dir, project, rel):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if target.exists():
        raise AppError(409, f"Папка или файл «{norm}» уже существует.", code="exists")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.mkdir()
    except FileExistsError:
        raise AppError(409, f"Папка или файл «{norm}» уже существует.", code="exists") from None
    except OSError as exc:
        raise AppError(400, f"Не удалось создать папку: {exc}")
    return {"path": norm}


def delete_path(projects_dir, project, rel):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if not target.exists():
        raise AppError(404, f"Элемент «{norm}» не найден.", code="not_found")
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    except OSError as exc:
        raise AppError(400, f"Не удалось удалить «{norm}»: {exc}")
    return {"path": norm}


def rename_path(projects_dir, project, old_rel, new_rel):
    _root, src, old_norm = _resolve(projects_dir, project, old_rel)
    root, dst, new_norm = _resolve(projects_dir, project, new_rel)
    if not src.exists():
        raise AppError(404, f"Элемент «{old_norm}» не найден.", code="not_found")
    if src == dst:
        return {"from": old_norm, "to": new_norm}
    if dst.exists():
        raise AppError(409, f"Элемент «{new_norm}» уже существует.", code="exists")
    if src.is_dir() and (new_norm == old_norm or new_norm.startswith(old_norm + "/")):
        raise AppError(400, "Нельзя переместить папку внутрь самой себя.")
    if not dst.parent.exists() or not dst.parent.is_dir():
        raise AppError(400, "Папка назначения не существует.")
    try:
        os.rename(src, dst)
    except OSError as exc:
        raise AppError(400, f"Не удалось переименовать: {exc}")
    return {"from": old_norm, "to": new_norm}


def save_bytes(projects_dir, project, rel, data, overwrite=True, limit=UPLOAD_LIMIT):
    _root, target, norm = _resolve(projects_dir, project, rel)
    if len(data) > limit:
        raise AppError(413, f"Файл «{target.name}» больше {limit // (1024 * 1024)} МБ.", code="too_large")
    if target.exists() and target.is_dir():
        raise AppError(409, f"Папка «{norm}» уже существует — выберите другое имя файла.", code="exists")
    if target.exists() and not overwrite:
        raise AppError(409, f"Файл «{norm}» уже существует.", code="exists")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(target, data)
    except OSError as exc:
        raise AppError(400, f"Не удалось записать файл: {exc}")
    return {"path": norm, "size": len(data)}


def resolve_existing_file(projects_dir, project, rel):
    root, target, norm = _resolve(projects_dir, project, rel)
    if not target.exists():
        raise AppError(404, f"Файл «{norm}» не найден.", code="not_found")
    if target.is_dir():
        raise AppError(400, "Нельзя скачать папку как файл. Используйте экспорт проекта в ZIP.")
    return root, target, norm


def export_zip(projects_dir, project):
    root = project_root(projects_dir, project)
    root.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for current, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(
                [d for d in dirs if d.casefold() not in EXCLUDED_DIRS and not (Path(current) / d).is_symlink()],
                key=str.casefold,
            )
            files = sorted(files, key=str.casefold)
            current_path = Path(current)
            for filename in files:
                full = current_path / filename
                if full.is_symlink() or not full.is_file():
                    continue
                rel = full.relative_to(root).as_posix()
                total += full.stat().st_size
                if total > ZIP_TOTAL_LIMIT:
                    raise AppError(413, "Проект слишком большой для экспорта в ZIP (больше 200 МБ).", code="too_large")
                zf.write(full, rel)
    return buf.getvalue()
