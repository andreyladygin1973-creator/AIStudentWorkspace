"""Стабильный идентификатор устройства для активации по коду.

Рабочее место отправляет его в POST /v1/onboarding/redeem как device_id. Наружу
уходит только необратимый SHA-256 (64 hex), без сырого MAC и без серийного номера:
шлюз сможет связать повторную активацию с тем же компьютером и не начислять
стартовый бонус повторно.
"""

import hashlib
import os
import uuid
from pathlib import Path

_SALT = "aiws-device-v1"


def _windows_machine_guid():
    if os.name != "nt":
        return ""
    try:
        import winreg  # доступен только в Windows

        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
            value, _kind = winreg.QueryValueEx(key, "MachineGuid")
        return str(value).strip()
    except Exception:
        return ""


def _unix_machine_id():
    if os.name == "nt":
        return ""
    for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            text = Path(candidate).read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            continue
    return ""


def _hardware_mac():
    """MAC из uuid.getnode(); пустая строка, если ОС вернула случайный адрес."""
    try:
        node = uuid.getnode()
    except Exception:
        return ""
    # uuid.getnode() выставляет multicast-бит, если реальный MAC получить не удалось.
    if node & 0x010000000000:
        return ""
    return f"{node:012x}"


def _fallback_id(data_dir):
    """Постоянный UUID в data/device_id — только если нет аппаратных идентификаторов."""
    if data_dir is None:
        return ""
    path = Path(data_dir) / "device_id"
    try:
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = uuid.uuid4().hex
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="utf-8")
        return value
    except OSError:
        return ""


def get_device_id(data_dir=None):
    """Возвращает стабильный SHA-256 устройства (64 hex-символа).

    Основа: Windows MachineGuid (или /etc/machine-id) + MAC; если их нет —
    MAC; если и его нет — постоянный UUID в data/device_id. Хеш не меняется
    при обновлении программы или распаковке архива в другую папку.
    """
    guid = _windows_machine_guid() or _unix_machine_id()
    mac = _hardware_mac()
    if guid:
        material = f"{_SALT}|guid|{guid}|mac|{mac}"
    elif mac:
        material = f"{_SALT}|mac|{mac}"
    else:
        material = f"{_SALT}|fallback|{_fallback_id(data_dir)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()
