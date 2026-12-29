from __future__ import annotations

"""Monitoring Launcher v4.7

A local-first duty dashboard for Windows and Python 3.10+.
Uses only the Python standard library: tkinter, socket, ctypes, json, pathlib, etc.
Adds supervised Firefox launching and KeePass 2.x keyboard workflow without
coordinate calibration. After each page opens, the launcher activates KeePass,
optionally selects the next entry with Down, and sends Ctrl+V.

Network scope is intentionally narrow:
- Opens only URLs explicitly saved by the operator.
- KeePass receives only the requested Down and Ctrl+V keystrokes; the launcher never reads the database or credentials.
- TCP checks are manual, one connection attempt per explicitly configured URL.
- No HTTP requests, credentials, payloads, port ranges, subnet scans, or background polling.
- All configuration, checklist state, notes and logs are stored locally in AppData.

Compatible data files from PowerShell v2.x/v3.x:
  links.json, checklist.json, events.jsonl
"""

import csv
import ctypes
import json
import os
import queue
import re
import socket
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import (
    BOTH,
    END,
    LEFT,
    RIGHT,
    VERTICAL,
    X,
    Y,
    BooleanVar,
    Canvas,
    Checkbutton,
    Entry,
    Frame,
    Label,
    Menu,
    StringVar,
    Text,
    Tk,
    Toplevel,
    filedialog,
    messagebox,
    ttk,
)
from urllib.parse import urlsplit, urlunsplit

APP_NAME = "Monitoring Launcher"
APP_VERSION = "4.7"
CHECK_TIMEOUT_SECONDS = 2.0
MAX_JOURNAL_ROWS = 500
JOURNAL_ROTATE_BYTES = 2 * 1024 * 1024

CATEGORY_ORDER = ("Charts", "NSD", "SVBO")
CATEGORY_INFO = {
    "Charts": {
        "title": "Графики и мониторинг",
        "short": "CHARTS",
        "subtitle": "Zabbix · Grafana · другие адреса",
        "accent": "#818cf8",
    },
    "SVBO": {
        # Keep the legacy storage key "SVBO" so existing links.json files
        # from PowerShell v2/v3 and Python v4.0 remain compatible.
        "title": "Транзакции",
        "short": "TRANSACTIONS",
        "subtitle": "SVBO · Transaction monitoring",
        "accent": "#34d399",
    },
    "NSD": {
        "title": "НСД",
        "short": "NSD",
        "subtitle": "Система НСД",
        "accent": "#f472b6",
    },
}

CHECKLIST_ITEMS = (
    "Проверить доступность мониторинговых систем",
    "Проверить доступность транзакционных систем",
    "Проверить доступность НСД",
    "Ознакомиться с журналом предыдущей смены",
    "Зафиксировать замечания и незакрытые вопросы",
    "Подготовить информацию для передачи следующей смене",
)

COLORS = {
    "background": "#0b1020",
    "sidebar": "#0e1628",
    "panel": "#131e32",
    "card": "#18253b",
    "card_alt": "#1c2b43",
    "input": "#0d1729",
    "border": "#293852",
    "text": "#edf2ff",
    "muted": "#9aa9c2",
    "subtle": "#71819d",
    "accent": "#7c83ff",
    "accent_hover": "#6972ef",
    "green": "#36c995",
    "amber": "#f3b84f",
    "red": "#ff667d",
    "white": "#ffffff",
}


def get_data_directory() -> Path:
    """Return the legacy-compatible local data directory."""
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "MonitoringLauncher"
        return Path.home() / "AppData" / "Roaming" / "MonitoringLauncher"
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "MonitoringLauncher"
    return Path.home() / ".config" / "MonitoringLauncher"


def normalize_url(value: str) -> str:
    """Validate and normalize a user-entered HTTP(S) URL.

    Missing schemes default to https. Embedded credentials and control
    characters are rejected. The returned value is suitable for storage.
    """
    candidate = str(value).strip()
    if not candidate:
        raise ValueError("Пустой адрес.")
    if any(ord(ch) < 32 for ch in candidate):
        raise ValueError("Адрес содержит управляющие символы.")
    if any(ch.isspace() for ch in candidate):
        raise ValueError("В адресе не должно быть пробелов.")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
        candidate = "https://" + candidate

    try:
        parsed = urlsplit(candidate)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError("Разрешены только HTTP и HTTPS.")
        if not parsed.netloc or not parsed.hostname:
            raise ValueError("Не найдено имя сервера.")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("Не указывайте логин или пароль внутри URL.")
        # Accessing .port validates syntax and the 1..65535 range.
        port = parsed.port
        host = parsed.hostname
        if not host or any(ch.isspace() for ch in host):
            raise ValueError("Некорректное имя сервера.")
        if not (host.startswith("[") and host.endswith("]")):
            try:
                host.encode("idna")
            except UnicodeError as exc:
                raise ValueError("Некорректное доменное имя.") from exc
        if port is not None and not (1 <= port <= 65535):
            raise ValueError("Порт должен быть от 1 до 65535.")
        # Force a parse of brackets/authority, and preserve path/query/fragment.
        return urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        raise
    except Exception as exc:  # urllib can raise on malformed IPv6 authorities
        raise ValueError("Некорректный адрес.") from exc


def endpoint_from_url(url: str) -> tuple[str, int]:
    parsed = urlsplit(normalize_url(url))
    host = parsed.hostname
    if not host:
        raise ValueError("Не найдено имя сервера.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, port


def check_tcp_endpoint(host: str, port: int, timeout: float = CHECK_TIMEOUT_SECONDS) -> dict[str, object]:
    """Make one bounded TCP connection attempt to one configured endpoint."""
    started = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            elapsed_ms = round((time.perf_counter() - started) * 1000)
        return {
            "success": True,
            "milliseconds": elapsed_ms,
            "details": "TCP-соединение установлено",
        }
    except (OSError, TimeoutError) as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        # Avoid exposing full user URLs or any query-string material.
        details = str(exc).replace("\r", " ").replace("\n", " ")[:180]
        return {"success": False, "milliseconds": elapsed_ms, "details": details or "Нет соединения"}


def atomic_write_json(path: Path, data: object) -> None:
    """Write JSON safely without destroying the previous file on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass



def _windows_user32():
    if os.name != "nt":
        raise RuntimeError("Автоматизация мыши и горячих клавиш KeePass доступна только в Windows.")
    return ctypes.WinDLL("user32", use_last_error=True)


def find_firefox_executable() -> str | None:
    """Find a Firefox executable without changing Windows configuration."""
    candidates = [shutil.which("firefox")]
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            if root:
                candidates.append(str(Path(root) / "Mozilla Firefox" / "firefox.exe"))
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\firefox.exe") as key:
                        value, _ = winreg.QueryValueEx(key, "")
                        candidates.append(str(value).strip().strip('"'))
                except OSError:
                    continue
        except ImportError:
            pass
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def open_in_firefox(url: str) -> None:
    """Open an address in Firefox only; never silently switch to another browser."""
    executable = find_firefox_executable()
    if executable:
        subprocess.Popen([executable, url], close_fds=True)
        return
    if os.name != "nt":
        try:
            browser = webbrowser.get("firefox")
            if browser.open(url, new=2, autoraise=True):
                return
        except webbrowser.Error:
            pass
    raise RuntimeError("Не найден Firefox (firefox.exe). Обратитесь к IT для проверки установки браузера.")


def list_firefox_windows() -> list[dict[str, object]]:
    """List visible Firefox top-level windows without reading browser contents."""
    user32 = _windows_user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    from ctypes import wintypes

    results: list[dict[str, object]] = []
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    user32.GetClientRect.restype = wintypes.BOOL

    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, length + 1)
        title = title_buffer.value
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return True
        try:
            image_buffer = ctypes.create_unicode_buffer(32768)
            image_size = wintypes.DWORD(len(image_buffer))
            if not kernel32.QueryFullProcessImageNameW(process, 0, image_buffer, ctypes.byref(image_size)):
                return True
            if Path(image_buffer.value).name.lower() != "firefox.exe":
                return True
        finally:
            kernel32.CloseHandle(process)
        rect = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return True
        width = max(0, rect.right - rect.left)
        height = max(0, rect.bottom - rect.top)
        if width < 200 or height < 150:
            return True
        results.append({"hwnd": hwnd, "title": title, "width": width, "height": height})
        return True

    callback_ref = callback_type(callback)
    if not user32.EnumWindows(callback_ref, 0):
        raise OSError(ctypes.get_last_error(), "Не удалось перечислить окна Firefox")
    # Prefer the largest visible Firefox window; this is only a candidate selector,
    # not proof of the website's identity. The title fragment is checked separately.
    results.sort(key=lambda item: int(item["width"]) * int(item["height"]), reverse=True)
    return results


# ----------------------------- KEEPASS SEQUENCE -----------------------------

def find_keepass_executable() -> str | None:
    """Find the installed KeePass 2 executable without assuming one install path."""
    candidates = [shutil.which("KeePass"), shutil.which("KeePass.exe")]
    if os.name == "nt":
        roots = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA"))
        for root in roots:
            if root:
                candidates.extend((
                    str(Path(root) / "KeePass Password Safe 2" / "KeePass.exe"),
                    str(Path(root) / "KeePass" / "KeePass.exe"),
                ))
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for key_path in (
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\KeePass.exe",
                    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\KeePass.exe",
                ):
                    try:
                        with winreg.OpenKey(hive, key_path) as key:
                            value, _ = winreg.QueryValueEx(key, "")
                            candidates.append(str(value).strip().strip('"'))
                    except OSError:
                        continue
        except ImportError:
            pass
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def list_keepass_windows() -> list[dict[str, object]]:
    """Find visible KeePass windows by their owning executable, not window title."""
    user32 = _windows_user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    from ctypes import wintypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    results: list[dict[str, object]] = []

    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return True
        try:
            image_buffer = ctypes.create_unicode_buffer(32768)
            image_size = wintypes.DWORD(len(image_buffer))
            if not kernel32.QueryFullProcessImageNameW(process, 0, image_buffer, ctypes.byref(image_size)):
                return True
            if Path(image_buffer.value).name.lower() != "keepass.exe":
                return True
        finally:
            kernel32.CloseHandle(process)
        length = user32.GetWindowTextLengthW(hwnd)
        title_buffer = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        results.append({"hwnd": hwnd, "title": title_buffer.value or "KeePass"})
        return True

    callback_ref = callback_type(callback)
    if not user32.EnumWindows(callback_ref, 0):
        raise OSError(ctypes.get_last_error(), "Не удалось найти окно KeePass")
    return results


def _send_keepass_keys(hwnd: object, move_to_next: bool) -> str:
    """Activate KeePass despite Windows foreground-lock rules, then send keys.

    Firefox is normally foreground after each URL launch. Windows may reject a
    direct SetForegroundWindow call from the launcher's delayed callback. This
    routine first restores KeePass, briefly attaches the current and target
    input queues, and uses the documented foreground activation sequence. It
    verifies the foreground HWND before sending any keystrokes.
    """
    user32 = _windows_user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    from ctypes import wintypes

    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = (wintypes.HWND,)
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
    user32.keybd_event.restype = None

    hwnd_value = int(hwnd if isinstance(hwnd, int) else getattr(hwnd, "value", 0) or 0)
    if not hwnd_value or not user32.IsWindow(hwnd_value):
        raise RuntimeError("Окно KeePass больше недоступно. Откройте KeePass и повторите.")

    target = wintypes.HWND(hwnd_value)
    user32.ShowWindow(target, 9)  # SW_RESTORE
    time.sleep(0.15)

    def foreground_is_keepass() -> bool:
        current = user32.GetForegroundWindow()
        current_value = int(current if isinstance(current, int) else getattr(current, "value", 0) or 0)
        return current_value == hwnd_value

    # First try the normal activation path.
    user32.BringWindowToTop(target)
    user32.SetForegroundWindow(target)
    deadline = time.monotonic() + 0.45
    while time.monotonic() < deadline and not foreground_is_keepass():
        time.sleep(0.03)

    # If Windows' foreground lock rejected it, attach the input queues of the
    # foreground and KeePass threads and retry while they share input state.
    attached_pair: tuple[int, int] | None = None
    if not foreground_is_keepass():
        current = user32.GetForegroundWindow()
        current_pid = wintypes.DWORD(0)
        target_pid = wintypes.DWORD(0)
        current_thread = user32.GetWindowThreadProcessId(current, ctypes.byref(current_pid)) if current else 0
        target_thread = user32.GetWindowThreadProcessId(target, ctypes.byref(target_pid))
        if current_thread and target_thread and current_thread != target_thread:
            if user32.AttachThreadInput(current_thread, target_thread, True):
                attached_pair = (current_thread, target_thread)
        try:
            # Press/release ALT to satisfy Windows' foreground activation rule.
            VK_MENU = 0x12
            KEYEVENTF_KEYUP = 0x0002
            user32.keybd_event(VK_MENU, 0, 0, 0)
            user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            user32.BringWindowToTop(target)
            user32.SetForegroundWindow(target)
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and not foreground_is_keepass():
                time.sleep(0.04)
        finally:
            if attached_pair:
                user32.AttachThreadInput(attached_pair[0], attached_pair[1], False)

    if not foreground_is_keepass():
        raise RuntimeError(
            "Windows не разрешила активировать KeePass. Проверьте, что KeePass и лаунчер "
            "запущены с одинаковыми правами (оба обычно без «Запуск от имени администратора»), "
            "и что окно базы KeePass разблокировано. Клавиши не отправлены."
        )

    # Give KeePass time to receive focus before moving its entry selection.
    time.sleep(0.18)
    if not foreground_is_keepass():
        raise RuntimeError("Фокус KeePass потерян до отправки клавиш. Клавиши не отправлены.")

    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL, VK_V, VK_DOWN = 0x11, 0x56, 0x28
    if move_to_next:
        user32.keybd_event(VK_DOWN, 0, 0, 0)
        user32.keybd_event(VK_DOWN, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.15)
        if not foreground_is_keepass():
            raise RuntimeError("KeePass потерял фокус при выборе следующей записи. Ctrl+V не отправлен.")
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_V, 0, 0, 0)
    user32.keybd_event(VK_V, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    return "KeePass"


def run_keepass_sequence_step(move_to_next: bool) -> tuple[bool, str]:
    """Ensure KeePass is running, then optionally select the next entry and send Ctrl+V."""
    if os.name != "nt":
        raise RuntimeError("Автоматизация KeePass доступна только в Windows.")
    windows = list_keepass_windows()
    if not windows:
        executable = find_keepass_executable()
        if not executable:
            raise RuntimeError("Не найден KeePass.exe. Установите KeePass 2 или откройте его вручную.")
        subprocess.Popen([executable], close_fds=True)
        return False, "KeePass запущен. Разблокируйте базу и нажмите «KeePass разблокирован — продолжить»."
    if len(windows) > 1:
        raise RuntimeError("Обнаружено несколько окон KeePass. Оставьте одно окно с нужной базой, чтобы не выбрать запись не из той базы.")
    title = _send_keepass_keys(windows[0]["hwnd"], move_to_next)
    return True, title


# ----------------------- FIREFOX ACCESSIBILITY DIAGNOSTICS ------------------

# This diagnostic uses the Windows MSAA/IAccessible client API exposed by
# oleacc.dll. It is read-only: it queries role, accessible name and state only.
# It intentionally never queries accValue, never focuses/clicks elements, and
# never triggers KeePass or sends keyboard/mouse input.

MSAA_ROLE_NAMES = {
    0x09: "Окно",
    0x0A: "Клиентская область",
    0x0F: "Документ",
    0x10: "Панель",
    0x14: "Группа",
    0x1E: "Ссылка",
    0x21: "Список",
    0x22: "Элемент списка",
    0x29: "Статический текст",
    0x2A: "Текстовое поле",
    0x2B: "Кнопка",
    0x2C: "Флажок",
    0x2E: "Поле со списком",
    0x30: "Строка меню",
    0x31: "Панель инструментов",
    0x3C: "Вкладка",
}

MSAA_STATE_FLAGS = (
    (0x00000004, "в фокусе"),
    (0x00000008, "доступно для редактирования"),
    (0x00000040, "только чтение"),
    (0x00100000, "может получать фокус"),
    (0x00200000, "защищённое поле"),
    (0x00000001, "недоступно"),
)


def msaa_role_name(role: object) -> str:
    """Convert an MSAA numeric role to a safe human-readable label."""
    try:
        numeric = int(role)
    except (TypeError, ValueError):
        return str(role or "Неизвестно")[:80]
    return MSAA_ROLE_NAMES.get(numeric, f"Роль MSAA {numeric}")


def msaa_state_names(state: int) -> list[str]:
    return [label for bit, label in MSAA_STATE_FLAGS if state & bit]


def is_possible_input_role(role: object, state: int = 0) -> bool:
    """Heuristic only; a role is not proof that a page field is a login field."""
    try:
        numeric = int(role)
    except (TypeError, ValueError):
        numeric = -1
    return numeric in (0x2A, 0x2E) or bool(state & 0x00000008)


def _scan_msaa_window(hwnd: int, window_title: str, max_nodes: int = 350) -> dict[str, object]:
    """Read a bounded IAccessible tree for one HWND without reading field values."""
    if os.name != "nt":
        raise RuntimeError("Диагностика MSAA доступна только в Windows.")

    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", wintypes.BYTE * 8),
        ]

    class VARIANT_UNION(ctypes.Union):
        _fields_ = [
            ("lVal", wintypes.LONG),
            ("ulVal", wintypes.ULONG),
            ("llVal", ctypes.c_longlong),
            ("bstrVal", ctypes.c_void_p),
            ("punkVal", ctypes.c_void_p),
            ("pdispVal", ctypes.c_void_p),
            ("byref", ctypes.c_void_p),
        ]

    class VARIANT(ctypes.Structure):
        _anonymous_ = ("value",)
        _fields_ = [
            ("vt", wintypes.WORD),
            ("wReserved1", wintypes.WORD),
            ("wReserved2", wintypes.WORD),
            ("wReserved3", wintypes.WORD),
            ("value", VARIANT_UNION),
        ]

    oleacc = ctypes.OleDLL("oleacc")
    oleaut32 = ctypes.OleDLL("oleaut32")
    ole32 = ctypes.OleDLL("ole32")

    # Each worker thread initializes its own COM apartment.
    ole32.CoInitializeEx.argtypes = (ctypes.c_void_p, wintypes.DWORD)
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = ()
    ole32.CoUninitialize.restype = None
    co_result = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    if co_result < 0 and (co_result & 0xFFFFFFFF) != 0x80010106:  # RPC_E_CHANGED_MODE
        raise OSError(co_result, "Не удалось инициализировать COM для диагностики")
    co_initialized = co_result >= 0

    iid = GUID(0x618736E0, 0x3C3D, 0x11CF, (wintypes.BYTE * 8)(0x81, 0x0C, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71))
    accessible = ctypes.c_void_p()
    oleacc.AccessibleObjectFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
    oleacc.AccessibleObjectFromWindow.restype = ctypes.c_long
    HRESULT = ctypes.c_long
    OBJID_CLIENT = 0xFFFFFFFC
    VT_I4 = 3
    VT_BSTR = 8

    def com_method(pointer: int, index: int, restype, argtypes):
        vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return prototype(vtable[index])

    def child_variant(child_id: int) -> VARIANT:
        value = VARIANT()
        value.vt = VT_I4
        value.lVal = child_id
        return value

    def safe_bstr(pointer: ctypes.c_void_p) -> str:
        address = pointer.value if isinstance(pointer, ctypes.c_void_p) else int(pointer or 0)
        if not address:
            return ""
        try:
            return ctypes.wstring_at(address)[:120]
        finally:
            oleaut32.SysFreeString.argtypes = (ctypes.c_void_p,)
            oleaut32.SysFreeString.restype = None
            oleaut32.SysFreeString(address)

    def read_name(pointer: int, child_id: int = 0) -> str:
        output = ctypes.c_void_p()
        method = com_method(pointer, 10, HRESULT, (VARIANT, ctypes.POINTER(ctypes.c_void_p)))
        hr = method(pointer, child_variant(child_id), ctypes.byref(output))
        if hr < 0 or not output.value:
            return ""
        return safe_bstr(output)

    def read_numeric_property(pointer: int, method_index: int, child_id: int = 0) -> int | None:
        output = VARIANT()
        method = com_method(pointer, method_index, HRESULT, (VARIANT, ctypes.POINTER(VARIANT)))
        hr = method(pointer, child_variant(child_id), ctypes.byref(output))
        if hr < 0:
            return None
        try:
            if output.vt in (3, 22):  # VT_I4 / VT_I8 (roles/states are normally VT_I4)
                return int(output.lVal if output.vt == 3 else output.llVal)
            if output.vt == VT_BSTR and output.bstrVal:
                # Role names may be returned as text by some providers.
                return None
            return None
        finally:
            oleaut32.VariantClear.argtypes = (ctypes.POINTER(VARIANT),)
            oleaut32.VariantClear.restype = HRESULT
            oleaut32.VariantClear(ctypes.byref(output))

    def get_child_count(pointer: int) -> int:
        count = wintypes.LONG(0)
        method = com_method(pointer, 8, HRESULT, (ctypes.POINTER(wintypes.LONG),))
        hr = method(pointer, ctypes.byref(count))
        if hr < 0:
            return 0
        return max(0, min(int(count.value), 500))

    def get_child_object(pointer: int, child_id: int) -> int | None:
        output = ctypes.c_void_p()
        method = com_method(pointer, 9, HRESULT, (VARIANT, ctypes.POINTER(ctypes.c_void_p)))
        hr = method(pointer, child_variant(child_id), ctypes.byref(output))
        if hr < 0 or not output.value:
            return None
        return int(output.value)

    def release(pointer: int) -> None:
        try:
            method = com_method(pointer, 2, wintypes.ULONG, ())
            method(pointer)
        except Exception:
            pass

    rows: list[dict[str, object]] = []
    stats = {"visited": 0, "containers": 0, "truncated": False}

    def walk(pointer: int, depth: int = 0, simple_child_id: int = 0) -> None:
        if not pointer or len(rows) >= max_nodes or depth > 18:
            if len(rows) >= max_nodes:
                stats["truncated"] = True
            return
        stats["visited"] += 1
        try:
            name = read_name(pointer, simple_child_id)
            role = read_numeric_property(pointer, 13, simple_child_id)
            state = read_numeric_property(pointer, 14, simple_child_id) or 0
            if role is not None:
                is_input = is_possible_input_role(role, state)
                # Keep structural nodes and all possible edit controls. Never query accValue.
                if name or is_input or role in (0x09, 0x0A, 0x0F, 0x10, 0x14):
                    rows.append({
                        "window": window_title[:100],
                        "role": msaa_role_name(role),
                        "name": name or ("(без доступного имени)" if is_input else ""),
                        "state": ", ".join(msaa_state_names(state)) or "—",
                        "possible_input": bool(is_input),
                        "depth": depth,
                    })
            count = get_child_count(pointer)
            if count:
                stats["containers"] += 1
            for child_id in range(1, count + 1):
                if len(rows) >= max_nodes:
                    stats["truncated"] = True
                    break
                child = get_child_object(pointer, child_id)
                if child:
                    try:
                        walk(child, depth + 1)
                    finally:
                        release(child)
                else:
                    # Some MSAA providers expose simple children rather than
                    # separate IAccessible objects; query metadata on the parent.
                    role_simple = read_numeric_property(pointer, 13, child_id)
                    state_simple = read_numeric_property(pointer, 14, child_id) or 0
                    name_simple = read_name(pointer, child_id)
                    if role_simple is not None:
                        simple_is_input = is_possible_input_role(role_simple, state_simple)
                        if name_simple or simple_is_input or role_simple in (0x09, 0x0A, 0x0F, 0x10, 0x14):
                            rows.append({
                                "window": window_title[:100],
                                "role": msaa_role_name(role_simple),
                                "name": name_simple or ("(без доступного имени)" if simple_is_input else ""),
                                "state": ", ".join(msaa_state_names(state_simple)) or "—",
                                "possible_input": bool(simple_is_input),
                                "depth": depth + 1,
                            })
        except Exception:
            # Accessibility providers may expose partial trees. Skip a bad node
            # rather than aborting the entire diagnostic pass.
            return

    try:
        hr = oleacc.AccessibleObjectFromWindow(hwnd, OBJID_CLIENT, ctypes.byref(iid), ctypes.byref(accessible))
        if hr < 0 or not accessible.value:
            raise OSError(hr, "Firefox не предоставил MSAA-объект для клиентской области окна")
        root_pointer = int(accessible.value)
        walk(root_pointer)
        release(root_pointer)
        accessible = ctypes.c_void_p()
        return {"rows": rows, "stats": stats, "error": ""}
    except Exception as exc:
        if accessible.value:
            release(int(accessible.value))
        return {"rows": rows, "stats": stats, "error": f"{type(exc).__name__}: {str(exc)[:180]}"}
    finally:
        if co_initialized:
            ole32.CoUninitialize()


def scan_firefox_accessibility() -> dict[str, object]:
    """Scan visible Firefox windows through MSAA only; never inspect input values."""
    if os.name != "nt":
        raise RuntimeError("Диагностика Firefox MSAA доступна только в Windows.")
    windows = list_firefox_windows()
    if not windows:
        return {"windows": [], "rows": [], "errors": ["Не найдено видимое окно firefox.exe."]}

    all_rows: list[dict[str, object]] = []
    errors: list[str] = []
    window_summaries: list[dict[str, object]] = []
    for window in windows[:5]:
        title = str(window.get("title", "Firefox"))[:100]
        hwnd_value = window.get("hwnd")
        hwnd = int(hwnd_value if isinstance(hwnd_value, int) else getattr(hwnd_value, "value", 0) or 0)
        if not hwnd:
            errors.append(f"{title}: некорректный HWND")
            continue
        result = _scan_msaa_window(hwnd, title)
        rows = result["rows"]
        all_rows.extend(rows)
        stats = result["stats"]
        window_summaries.append({
            "title": title,
            "elements": len(rows),
            "possible_inputs": sum(1 for row in rows if row["possible_input"]),
            "visited": int(stats["visited"]),
            "truncated": bool(stats["truncated"]),
        })
        if result["error"]:
            errors.append(f"{title}: {result['error']}")

    return {"windows": window_summaries, "rows": all_rows[:1000], "errors": errors}


class LocalStore:
    """Local persistence with compatibility for PowerShell v2/v3 data."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or get_data_directory()
        self.links_path = self.directory / "links.json"
        self.checklist_path = self.directory / "checklist.json"
        self.journal_path = self.directory / "events.jsonl"
        self.notes_path = self.directory / "handover.json"

    def ensure(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)

    def load_links(self) -> dict[str, list[str]]:
        result = {key: [] for key in CATEGORY_ORDER}
        if not self.links_path.exists():
            return result
        try:
            with self.links_path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict):
                raise ValueError("Ожидался JSON-объект с разделами Charts, SVBO и NSD.")
            for key in CATEGORY_ORDER:
                value = payload.get(key, [])
                if isinstance(value, str):
                    value = [value]
                if not isinstance(value, list):
                    continue
                unique: list[str] = []
                for item in value:
                    if not isinstance(item, str) or not item.strip():
                        continue
                    try:
                        normalized = normalize_url(item)
                    except ValueError:
                        # Preserve older entries in the editor for correction.
                        normalized = item.strip()
                    if normalized not in unique:
                        unique.append(normalized)
                result[key] = unique
            return result
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise RuntimeError(f"Не удалось прочитать {self.links_path}: {exc}") from exc

    def save_links(self, links: dict[str, list[str]]) -> None:
        payload = {key: list(links.get(key, [])) for key in CATEGORY_ORDER}
        atomic_write_json(self.links_path, payload)

    def load_checklist(self) -> dict[str, bool]:
        state = {item: False for item in CHECKLIST_ITEMS}
        if not self.checklist_path.exists():
            return state
        try:
            with self.checklist_path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
            # PowerShell v3 format: {"Date":"YYYY-MM-DD","Items":[{"Name":...,"Done":...}]}
            if not isinstance(payload, dict) or payload.get("Date") != datetime.now().strftime("%Y-%m-%d"):
                return state
            entries = payload.get("Items", [])
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        name = entry.get("Name")
                        if name in state:
                            state[name] = bool(entry.get("Done", False))
            elif isinstance(entries, dict):
                for name, done in entries.items():
                    if name in state:
                        state[name] = bool(done)
            return state
        except (OSError, json.JSONDecodeError):
            return state

    def save_checklist(self, state: dict[str, bool]) -> None:
        payload = {
            "Date": datetime.now().strftime("%Y-%m-%d"),
            "Items": [{"Name": name, "Done": bool(state.get(name, False))} for name in CHECKLIST_ITEMS],
        }
        atomic_write_json(self.checklist_path, payload)

    def load_notes(self) -> str:
        if not self.notes_path.exists():
            return ""
        try:
            with self.notes_path.open("r", encoding="utf-8-sig") as handle:
                payload = json.load(handle)
            if isinstance(payload, dict) and payload.get("Date") == datetime.now().strftime("%Y-%m-%d"):
                return str(payload.get("Notes", ""))
        except (OSError, json.JSONDecodeError):
            pass
        return ""

    def save_notes(self, notes: str) -> None:
        atomic_write_json(self.notes_path, {"Date": datetime.now().strftime("%Y-%m-%d"), "Notes": notes})

    def append_event(self, event: dict[str, str]) -> None:
        self.ensure()
        # Bound journal growth and retain one local backup.
        try:
            if self.journal_path.exists() and self.journal_path.stat().st_size >= JOURNAL_ROTATE_BYTES:
                backup = self.journal_path.with_suffix(self.journal_path.suffix + ".1")
                try:
                    if backup.exists():
                        backup.unlink()
                    os.replace(self.journal_path, backup)
                except OSError:
                    pass
            with self.journal_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        except OSError:
            # A journal failure must never block basic launcher functions.
            return

    def read_events(self, limit: int = MAX_JOURNAL_ROWS) -> list[dict[str, str]]:
        events: deque[dict[str, str]] = deque(maxlen=limit)
        # Read the rotated file first, then the active file, so newest events remain at the end.
        sources = (self.journal_path.with_suffix(self.journal_path.suffix + ".1"), self.journal_path)
        for source in sources:
            if not source.exists():
                continue
            try:
                with source.open("r", encoding="utf-8-sig", errors="replace") as handle:
                    for line in handle:
                        if not line.strip():
                            continue
                        try:
                            item = json.loads(line)
                            if isinstance(item, dict):
                                # Accept both PowerShell casing and Python casing.
                                events.append({
                                    "time": str(item.get("Time", item.get("time", ""))),
                                    "category": str(item.get("Category", item.get("category", ""))),
                                    "host": str(item.get("Host", item.get("host", ""))),
                                    "port": str(item.get("Port", item.get("port", ""))),
                                    "result": str(item.get("Result", item.get("result", ""))),
                                    "details": str(item.get("Details", item.get("details", ""))),
                                })
                        except json.JSONDecodeError:
                            continue
            except OSError:
                continue
        return list(reversed(events))


class MonitoringLauncher(Tk):
    """Tk dashboard built entirely with the Python standard library."""

    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION} · Duty Dashboard")
        self.geometry("1260x830")
        self.minsize(1080, 720)
        self.configure(bg=COLORS["background"])

        self.store = LocalStore()
        self.links = {key: [] for key in CATEGORY_ORDER}
        self.checklist_state = {item: False for item in CHECKLIST_ITEMS}
        self.last_checks: dict[str, dict[str, object]] = {}
        self.status_vars: dict[str, StringVar] = {}
        self.count_vars: dict[str, StringVar] = {}
        self.metric_vars: dict[str, StringVar] = {}
        self.nav_buttons: dict[str, object] = {}
        self.pages: dict[str, Frame] = {}
        self.current_page = "Обзор"
        self.event_queue: queue.Queue[dict[str, object]] = queue.Queue()
        self.accessibility_queue: queue.Queue[dict[str, object]] = queue.Queue()
        self.accessibility_scan_active = False
        self.accessibility_tree = None
        self.accessibility_status = None
        self.accessibility_scan_button = None
        self.check_worker_active = False
        self.check_cancel = threading.Event()
        self.note_save_job: str | None = None
        self.sequence_dialog: Toplevel | None = None
        self.sequence_state: dict[str, object] | None = None
        self._build_styles()
        self._load_data()
        self._build_shell()
        self._build_pages()
        self._show_page("Обзор")
        self.refresh_everything()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._poll_event_queue)
        self.after(150, self._poll_accessibility_queue)

    # ------------------------- theme and layout -------------------------

    def _build_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Treeview",
                        background=COLORS["card"],
                        fieldbackground=COLORS["card"],
                        foreground=COLORS["text"],
                        borderwidth=0,
                        relief="flat",
                        rowheight=29,
                        font=("Segoe UI", 9))
        style.configure("Treeview.Heading",
                        background=COLORS["panel"],
                        foreground=COLORS["muted"],
                        relief="flat",
                        font=("Segoe UI Semibold", 9))
        style.map("Treeview", background=[("selected", "#34466a")], foreground=[("selected", COLORS["white"])])
        style.configure("TNotebook", background=COLORS["background"], borderwidth=0)
        style.configure("TNotebook.Tab", background=COLORS["panel"], foreground=COLORS["muted"], padding=(14, 8))
        style.map("TNotebook.Tab", background=[("selected", COLORS["accent"])], foreground=[("selected", COLORS["white"])])
        style.configure("Duty.Horizontal.TProgressbar", troughcolor=COLORS["card"], background=COLORS["green"], bordercolor=COLORS["card"], lightcolor=COLORS["green"], darkcolor=COLORS["green"])
        style.configure("TScrollbar", background=COLORS["panel"], troughcolor=COLORS["background"], bordercolor=COLORS["background"], arrowcolor=COLORS["muted"])

    def _load_data(self) -> None:
        self.store.ensure()
        try:
            self.links = self.store.load_links()
        except RuntimeError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
        self.checklist_state = self.store.load_checklist()
        self.saved_notes = self.store.load_notes()

    def _build_shell(self) -> None:
        shell = Frame(self, bg=COLORS["background"])
        shell.pack(fill=BOTH, expand=True)
        shell.grid_rowconfigure(0, weight=1)
        shell.grid_columnconfigure(1, weight=1)

        self.sidebar = Frame(shell, bg=COLORS["sidebar"], width=228)
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)

        content = Frame(shell, bg=COLORS["background"])
        content.grid(row=0, column=1, sticky="nsew")
        content.grid_rowconfigure(1, weight=1)
        content.grid_columnconfigure(0, weight=1)
        self.content = content

        self._build_sidebar()
        self._build_header()

        self.page_host = Frame(content, bg=COLORS["background"])
        self.page_host.grid(row=1, column=0, sticky="nsew", padx=26, pady=(6, 14))
        self.page_host.grid_rowconfigure(0, weight=1)
        self.page_host.grid_columnconfigure(0, weight=1)

        footer = Frame(content, bg=COLORS["sidebar"], height=34)
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_propagate(False)
        self.footer_status = Label(footer, text="Готово", bg=COLORS["sidebar"], fg=COLORS["muted"], font=("Segoe UI", 8), anchor="w")
        self.footer_status.pack(side=LEFT, fill=X, expand=True, padx=18)
        Label(footer, text=f"PYTHON {sys.version_info.major}.{sys.version_info.minor}  ·  v{APP_VERSION}", bg=COLORS["sidebar"], fg=COLORS["subtle"], font=("Segoe UI", 8)).pack(side=RIGHT, padx=18)

    def _build_sidebar(self) -> None:
        brand = Frame(self.sidebar, bg=COLORS["sidebar"])
        brand.pack(fill=X, padx=18, pady=(24, 28))
        logo = Label(brand, text="ML", bg=COLORS["accent"], fg="white", font=("Segoe UI Semibold", 17), width=3, height=1, pady=8)
        logo.pack(side=LEFT, padx=(0, 11))
        brand_text = Frame(brand, bg=COLORS["sidebar"])
        brand_text.pack(side=LEFT, fill=X, expand=True)
        Label(brand_text, text="MONITORING", bg=COLORS["sidebar"], fg=COLORS["text"], font=("Segoe UI Semibold", 12)).pack(anchor="w")
        Label(brand_text, text="DUTY DASHBOARD", bg=COLORS["sidebar"], fg=COLORS["subtle"], font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 0))

        Label(self.sidebar, text="РАБОЧЕЕ ПРОСТРАНСТВО", bg=COLORS["sidebar"], fg=COLORS["subtle"], font=("Segoe UI Semibold", 8)).pack(anchor="w", padx=22, pady=(0, 9))
        nav_items = [
            ("Обзор", "◈"),
            ("Системы", "▣"),
            ("Чек-лист", "✓"),
            ("Передача смены", "⇢"),
            ("Журнал", "≡"),
            ("Диагностика Firefox", "⌕"),
        ]
        for name, symbol in nav_items:
            button = self._make_nav_button(name, symbol)
            button.pack(fill=X, padx=12, pady=3)
            self.nav_buttons[name] = button

        spacer = Frame(self.sidebar, bg=COLORS["sidebar"])
        spacer.pack(fill=BOTH, expand=True)
        info = Frame(self.sidebar, bg=COLORS["panel"], padx=13, pady=12)
        info.pack(fill=X, padx=13, pady=(0, 14))
        Label(info, text="ЛОКАЛЬНЫЙ РЕЖИМ", bg=COLORS["panel"], fg=COLORS["green"], font=("Segoe UI Semibold", 8)).pack(anchor="w")
        Label(info, text="Без фоновых запросов\nи изменения настроек ПК.", bg=COLORS["panel"], fg=COLORS["muted"], justify="left", font=("Segoe UI", 8)).pack(anchor="w", pady=(5, 0))

        settings = self._make_button(self.sidebar, "⚙  Настроить ссылки", self.open_settings, secondary=True)
        settings.pack(fill=X, padx=13, pady=(0, 8), ipady=7)

    def _make_nav_button(self, name: str, symbol: str):
        button = __import__("tkinter").Button(
            self.sidebar,
            text=f"  {symbol}     {name}",
            command=lambda selected=name: self._show_page(selected),
            anchor="w",
            bg=COLORS["sidebar"],
            fg=COLORS["muted"],
            activebackground=COLORS["card_alt"],
            activeforeground=COLORS["text"],
            relief="flat",
            bd=0,
            padx=12,
            pady=11,
            cursor="hand2",
            font=("Segoe UI Semibold", 10),
            highlightthickness=0,
        )
        return button

    def _build_header(self) -> None:
        header = Frame(self.content, bg=COLORS["background"], height=104)
        header.grid(row=0, column=0, sticky="ew", padx=28, pady=(20, 0))
        header.grid_columnconfigure(0, weight=1)
        self.header_eyebrow = Label(header, text="OPERATIONS / OVERVIEW", bg=COLORS["background"], fg=COLORS["accent"], font=("Segoe UI Semibold", 8))
        self.header_eyebrow.grid(row=0, column=0, sticky="w")
        self.header_title = Label(header, text="Панель дежурного", bg=COLORS["background"], fg=COLORS["text"], font=("Segoe UI Semibold", 23))
        self.header_title.grid(row=1, column=0, sticky="w", pady=(3, 1))
        self.header_subtitle = Label(header, text="Основные системы и инструменты смены в одном окне.", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI", 9))
        self.header_subtitle.grid(row=2, column=0, sticky="w")
        self.header_clock = Label(header, text="", bg=COLORS["card"], fg=COLORS["muted"], padx=12, pady=8, font=("Segoe UI Semibold", 9))
        self.header_clock.grid(row=1, column=1, rowspan=2, sticky="e")
        self._update_clock()

    def _update_clock(self) -> None:
        if not self.winfo_exists():
            return
        self.header_clock.configure(text=datetime.now().astimezone().strftime("%d.%m.%Y   %H:%M:%S"))
        self.after(1000, self._update_clock)

    def _make_button(self, parent, text: str, command, *, secondary: bool = False, danger: bool = False, compact: bool = False):
        bg = COLORS["red"] if danger else (COLORS["card_alt"] if secondary else COLORS["accent"])
        active = COLORS["border"] if secondary else ("#e45b73" if danger else COLORS["accent_hover"])
        fg = COLORS["text"]
        button = __import__("tkinter").Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active,
            activeforeground=COLORS["white"],
            relief="flat",
            bd=0,
            padx=13 if not compact else 9,
            pady=9 if not compact else 6,
            cursor="hand2",
            font=("Segoe UI Semibold", 9 if not compact else 8),
            highlightthickness=0,
        )
        button.bind("<Enter>", lambda _event, w=button, c=active: w.configure(bg=c))
        button.bind("<Leave>", lambda _event, w=button, c=bg: w.configure(bg=c))
        return button

    def _make_card(self, parent, title: str, subtitle: str = "", accent: str | None = None) -> Frame:
        outer = Frame(parent, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1)
        if accent:
            strip = Frame(outer, bg=accent, height=3)
            strip.pack(fill=X)
        body = Frame(outer, bg=COLORS["card"], padx=16, pady=13)
        body.pack(fill=BOTH, expand=True)
        Label(body, text=title, bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 10)).pack(anchor="w")
        if subtitle:
            Label(body, text=subtitle, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=500, justify="left").pack(anchor="w", pady=(4, 0))
        return outer

    def _make_tree(self, parent, columns: tuple[tuple[str, str, int], ...], height: int = 7):
        wrapper = Frame(parent, bg=COLORS["card"])
        names = [item[0] for item in columns]
        tree = ttk.Treeview(wrapper, columns=names, show="headings", height=height)
        for name, heading, width in columns:
            tree.heading(name, text=heading)
            tree.column(name, width=width, minwidth=70, stretch=True, anchor="w")
        scrollbar = ttk.Scrollbar(wrapper, orient=VERTICAL, command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side=LEFT, fill=BOTH, expand=True)
        scrollbar.pack(side=RIGHT, fill=Y)
        tree.tag_configure("ok", foreground=COLORS["green"])
        tree.tag_configure("bad", foreground=COLORS["red"])
        tree.tag_configure("warn", foreground=COLORS["amber"])
        return wrapper, tree

    # ------------------------------ pages ------------------------------

    def _build_pages(self) -> None:
        for name in ("Обзор", "Системы", "Чек-лист", "Передача смены", "Журнал", "Диагностика Firefox"):
            page = Frame(self.page_host, bg=COLORS["background"])
            page.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = page
        self._build_overview_page()
        self._build_systems_page()
        self._build_checklist_page()
        self._build_handover_page()
        self._build_journal_page()
        self._build_accessibility_page()

    def _build_accessibility_page(self) -> None:
        """Build a read-only Firefox MSAA inspector page."""
        page = self.pages["Диагностика Firefox"]
        intro = Frame(page, bg=COLORS["card"], padx=17, pady=14,
                      highlightbackground=COLORS["border"], highlightthickness=1)
        intro.pack(fill=X, pady=(0, 12))
        Label(intro, text="FIREFOX ACCESSIBILITY INSPECTOR", bg=COLORS["card"],
              fg=COLORS["accent"], font=("Segoe UI Semibold", 9)).pack(anchor="w")
        Label(intro, text="Проверяем, какие элементы Firefox видны Windows через MSAA / IAccessible.",
              bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 12)).pack(anchor="w", pady=(5, 3))
        Label(intro,
              text="Диагностика только читает роли, доступные подписи и состояния элементов. Значения полей, пароли, содержимое форм и cookies не читаются. Никакие клики, фокусировка или KeePass Auto-Type не выполняются.",
              bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8),
              justify="left", wraplength=850).pack(anchor="w")

        toolbar = Frame(page, bg=COLORS["background"])
        toolbar.pack(fill=X, pady=(0, 10))
        self.accessibility_scan_button = self._make_button(
            toolbar, "Сканировать Firefox", self.start_accessibility_scan, compact=True
        )
        self.accessibility_scan_button.pack(side=LEFT)
        self._make_button(
            toolbar, "Очистить результат",
            lambda: self.accessibility_tree.delete(*self.accessibility_tree.get_children()) if self.accessibility_tree else None,
            secondary=True, compact=True,
        ).pack(side=LEFT, padx=(8, 0))
        self.accessibility_status = StringVar(value="Ожидание проверки. Откройте в Firefox тестовую страницу входа, если хотите проверить форму.")
        Label(page, textvariable=self.accessibility_status, bg=COLORS["background"],
              fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=900,
              justify="left").pack(anchor="w", pady=(0, 8))

        wrapper, tree = self._make_tree(
            page,
            (("window", "Окно Firefox", 210), ("role", "Роль элемента", 170),
             ("name", "Доступная подпись", 300), ("state", "Состояние", 210),
             ("candidate", "Оценка", 150)),
            height=16,
        )
        wrapper.pack(fill=BOTH, expand=True)
        self.accessibility_tree = tree
        tree.tag_configure("candidate", foreground=COLORS["green"])

        foot = Label(page,
                     text="Подсказка: откройте разрешённую тестовую форму входа в Firefox и оставьте её активной. Результат покажет только доступные метаданные, а не гарантирует, что элемент является именно полем логина.",
                     bg=COLORS["background"], fg=COLORS["subtle"], font=("Segoe UI", 8),
                     justify="left", wraplength=900)
        foot.pack(anchor="w", pady=(8, 0))

    def start_accessibility_scan(self) -> None:
        if os.name != "nt":
            messagebox.showwarning(APP_NAME, "Диагностика Firefox MSAA доступна только в Windows.")
            return
        if self.accessibility_scan_active:
            self.set_status("Диагностика Firefox уже выполняется.", "amber")
            return
        if self.accessibility_tree is not None:
            self.accessibility_tree.delete(*self.accessibility_tree.get_children())
        self.accessibility_scan_active = True
        if self.accessibility_scan_button is not None:
            self.accessibility_scan_button.configure(state="disabled")
        self.accessibility_status.set("Сканирование MSAA/IAccessible… Значения полей не запрашиваются.")
        self.set_status("Выполняется read-only диагностика Firefox.", "amber")

        def worker() -> None:
            try:
                result = scan_firefox_accessibility()
                self.accessibility_queue.put({"ok": True, "result": result})
            except Exception as exc:
                self.accessibility_queue.put({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:220]}"})

        threading.Thread(target=worker, name="firefox-msaa-diagnostic", daemon=True).start()

    def _poll_accessibility_queue(self) -> None:
        try:
            while True:
                item = self.accessibility_queue.get_nowait()
                self.accessibility_scan_active = False
                if self.accessibility_scan_button is not None:
                    self.accessibility_scan_button.configure(state="normal")
                if not item.get("ok"):
                    message = str(item.get("error", "Неизвестная ошибка"))
                    self.accessibility_status.set("Ошибка диагностики: " + message)
                    self.set_status("Диагностика Firefox завершилась ошибкой.", "red")
                    continue

                result = item["result"]
                rows = result.get("rows", [])
                errors = result.get("errors", [])
                windows = result.get("windows", [])
                input_count = sum(1 for row in rows if row.get("possible_input"))
                if self.accessibility_tree is not None:
                    for row in rows:
                        candidate = bool(row.get("possible_input"))
                        self.accessibility_tree.insert(
                            "", END,
                            values=(row.get("window", ""), row.get("role", ""),
                                    row.get("name", ""), row.get("state", ""),
                                    "Возможное поле" if candidate else "—"),
                            tags=("candidate",) if candidate else (),
                        )
                window_text = ", ".join(
                    f"{w['title'][:55]}: элементов {w['elements']}, возможных полей {w['possible_inputs']}"
                    for w in windows
                ) or "Окна Firefox не найдены"
                tail = (" Ошибки: " + " | ".join(errors[:3])) if errors else ""
                self.accessibility_status.set(
                    f"Готово. Окон: {len(windows)} · элементов: {len(rows)} · возможных полей: {input_count}. {window_text}.{tail}"
                )
                if input_count:
                    self.set_status(f"Найдены элементы-кандидаты: {input_count}. Это не подтверждение поля логина.", "green")
                elif rows:
                    self.set_status("Дерево MSAA доступно, но очевидные поля ввода не обнаружены.", "amber")
                else:
                    self.set_status("Firefox не предоставил элементы через MSAA или окно недоступно.", "amber")
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(180, self._poll_accessibility_queue)

    def _show_page(self, name: str) -> None:
        self.current_page = name
        titles = {
            "Обзор": ("OPERATIONS / OVERVIEW", "Панель дежурного", "Основные системы и инструменты смены в одном окне."),
            "Системы": ("OPERATIONS / SYSTEMS", "Рабочие системы", "Открытие сохранённых адресов и ручные TCP-проверки."),
            "Чек-лист": ("SHIFT / CHECKLIST", "Чек-лист смены", "Контроль основных действий при приёме и ведении смены."),
            "Передача смены": ("SHIFT / HANDOVER", "Передача смены", "Сохраните замечания и сформируйте локальный отчёт."),
            "Журнал": ("OPERATIONS / EVENT LOG", "Журнал событий", "Локальная история открытий, проверок и отчётов."),
            "Диагностика Firefox": ("DIAGNOSTICS / ACCESSIBILITY", "Диагностика Firefox", "Проверка доступности элементов формы через встроенный Windows MSAA / IAccessible."),
        }
        eyebrow, title, subtitle = titles[name]
        self.header_eyebrow.configure(text=eyebrow)
        self.header_title.configure(text=title)
        self.header_subtitle.configure(text=subtitle)
        self.pages[name].tkraise()
        for key, button in self.nav_buttons.items():
            selected = key == name
            button.configure(bg=COLORS["card_alt"] if selected else COLORS["sidebar"],
                             fg=COLORS["text"] if selected else COLORS["muted"])
        if name == "Журнал":
            self.refresh_journal()
        if name == "Обзор":
            self.refresh_overview()

    def _build_overview_page(self) -> None:
        page = self.pages["Обзор"]
        metrics = Frame(page, bg=COLORS["background"])
        metrics.pack(fill=X, pady=(0, 16))
        for column in range(4):
            metrics.grid_columnconfigure(column, weight=1, uniform="metrics")
        metric_specs = [
            ("systems", "РАЗДЕЛЫ", "3", COLORS["accent"]),
            ("links", "СОХРАНЕНО АДРЕСОВ", "0", COLORS["green"]),
            ("checks", "ПРОВЕРОК В СЕССИИ", "0", COLORS["amber"]),
            ("events", "СОБЫТИЙ В ЖУРНАЛЕ", "0", COLORS["red"]),
        ]
        for index, (key, label, value, accent) in enumerate(metric_specs):
            card = Frame(metrics, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1, padx=15, pady=13)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 7, 0 if index == 3 else 7))
            Label(card, text=label, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(anchor="w")
            variable = StringVar(value=value)
            self.metric_vars[key] = variable
            Label(card, textvariable=variable, bg=COLORS["card"], fg=accent, font=("Segoe UI Semibold", 24)).pack(anchor="w", pady=(4, 0))

        Label(page, text="БЫСТРЫЙ ДОСТУП", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 8))
        cards = Frame(page, bg=COLORS["background"])
        cards.pack(fill=X, pady=(0, 16))
        for index, key in enumerate(CATEGORY_ORDER):
            cards.grid_columnconfigure(index, weight=1, uniform="systems")
            card = Frame(cards, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1, padx=14, pady=13)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 7, 0 if index == 2 else 7))
            accent = CATEGORY_INFO[key]["accent"]
            Label(card, text=CATEGORY_INFO[key]["short"], bg=COLORS["card"], fg=accent, font=("Segoe UI Semibold", 8)).pack(anchor="w")
            Label(card, text=CATEGORY_INFO[key]["title"], bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 11)).pack(anchor="w", pady=(7, 2))
            count_var = StringVar(value="0 ссылок")
            self.count_vars[key] = count_var
            Label(card, textvariable=count_var, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w")
            state_var = StringVar(value="Проверка не выполнялась")
            self.status_vars[key] = state_var
            Label(card, textvariable=state_var, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=220, justify="left").pack(anchor="w", pady=(10, 6))
            self._make_button(card, "Открыть все сразу" if key in ("Charts", "NSD") else "Открыть по очереди", lambda selected=key: self.open_category(selected), compact=True).pack(fill=X, pady=(2, 0))

        recent_header = Frame(page, bg=COLORS["background"])
        recent_header.pack(fill=X, pady=(0, 8))
        Label(recent_header, text="ПОСЛЕДНИЕ СОБЫТИЯ", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(side=LEFT)
        self._make_button(recent_header, "Открыть журнал", lambda: self._show_page("Журнал"), secondary=True, compact=True).pack(side=RIGHT)
        recent_wrap, self.overview_tree = self._make_tree(page, (("time", "Время", 145), ("category", "Раздел", 120), ("host", "Сервер", 190), ("result", "Событие", 150), ("details", "Описание", 300)), height=5)
        recent_wrap.pack(fill=BOTH, expand=True)

    def _build_systems_page(self) -> None:
        page = self.pages["Системы"]
        toolbar = Frame(page, bg=COLORS["background"])
        toolbar.pack(fill=X, pady=(0, 12))
        Label(toolbar, text="Проверяются только адреса, которые вы сами сохранили. Каждая проверка — одна TCP-попытка.", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side=LEFT, fill=X, expand=True)
        self._make_button(toolbar, "Проверить все", self.check_all_categories, secondary=True, compact=True).pack(side=RIGHT, padx=(8, 0))
        self._make_button(toolbar, "Настройки", self.open_settings, compact=True).pack(side=RIGHT)

        self.system_cards: dict[str, dict[str, object]] = {}
        for key in CATEGORY_ORDER:
            card = Frame(page, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1, padx=14, pady=10)
            card.pack(fill=X, pady=5)
            left = Frame(card, bg=COLORS["card"])
            left.pack(side=LEFT, fill=X, expand=True)
            Label(left, text=CATEGORY_INFO[key]["title"], bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 10)).pack(anchor="w")
            count = StringVar(value="Ссылок: 0")
            Label(left, textvariable=count, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
            state = StringVar(value="Не проверялось")
            Label(left, textvariable=state, bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
            actions = Frame(card, bg=COLORS["card"])
            actions.pack(side=RIGHT, padx=(12, 0))
            self._make_button(actions, "Открыть все сразу" if key in ("Charts", "NSD") else "Открыть по очереди", lambda selected=key: self.open_category(selected), compact=True).pack(side=LEFT, padx=4)
            self._make_button(actions, "Проверить TCP", lambda selected=key: self.start_checks([selected]), secondary=True, compact=True).pack(side=LEFT, padx=4)
            self.system_cards[key] = {"count": count, "state": state}

        Label(page, text="РЕЗУЛЬТАТЫ ПРОВЕРКИ", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(12, 7))
        wrapper, self.results_tree = self._make_tree(page, (("category", "Раздел", 110), ("host", "Сервер", 180), ("port", "Порт", 75), ("state", "Результат", 130), ("time", "Время", 75), ("details", "Примечание", 300)), height=8)
        wrapper.pack(fill=BOTH, expand=True)
        self.results_tree.tag_configure("ok", foreground=COLORS["green"])
        self.results_tree.tag_configure("bad", foreground=COLORS["red"])

    def _build_checklist_page(self) -> None:
        page = self.pages["Чек-лист"]
        intro = Frame(page, bg=COLORS["card"], padx=18, pady=15, highlightbackground=COLORS["border"], highlightthickness=1)
        intro.pack(fill=X, pady=(0, 14))
        Label(intro, text="КОНТРОЛЬНЫЕ ДЕЙСТВИЯ", bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 11)).pack(anchor="w")
        Label(intro, text="Отметки автоматически сохраняются локально для текущей даты.", bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 10))
        self.checklist_progress = StringVar(value="Выполнено: 0 из 6")
        Label(intro, textvariable=self.checklist_progress, bg=COLORS["card"], fg=COLORS["green"], font=("Segoe UI Semibold", 9)).pack(anchor="w", pady=(0, 7))
        self.progressbar = ttk.Progressbar(intro, style="Duty.Horizontal.TProgressbar", maximum=len(CHECKLIST_ITEMS), mode="determinate")
        self.progressbar.pack(fill=X)

        list_card = Frame(page, bg=COLORS["card"], padx=18, pady=12, highlightbackground=COLORS["border"], highlightthickness=1)
        list_card.pack(fill=X)
        self.check_vars: dict[str, BooleanVar] = {}
        for item in CHECKLIST_ITEMS:
            variable = BooleanVar(value=self.checklist_state.get(item, False))
            self.check_vars[item] = variable
            row = Frame(list_card, bg=COLORS["card"])
            row.pack(fill=X, pady=5)
            check = Checkbutton(row, text=item, variable=variable, command=lambda name=item, var=variable: self.on_checklist_change(name, var.get()),
                                bg=COLORS["card"], fg=COLORS["text"], activebackground=COLORS["card"], activeforeground=COLORS["text"],
                                selectcolor=COLORS["input"], font=("Segoe UI", 9), anchor="w", padx=8, pady=4)
            check.pack(fill=X)

        bottom = Frame(page, bg=COLORS["background"])
        bottom.pack(fill=X, pady=12)
        self._make_button(bottom, "Сбросить отметки на сегодня", self.reset_checklist, secondary=True, compact=True).pack(side=LEFT)
        self._update_checklist_progress()

    def _build_handover_page(self) -> None:
        page = self.pages["Передача смены"]
        intro = Frame(page, bg=COLORS["card"], padx=16, pady=12, highlightbackground=COLORS["border"], highlightthickness=1)
        intro.pack(fill=X, pady=(0, 12))
        Label(intro, text="ЗАМЕЧАНИЯ И НЕЗАКРЫТЫЕ ВОПРОСЫ", bg=COLORS["card"], fg=COLORS["text"], font=("Segoe UI Semibold", 10)).pack(anchor="w")
        Label(intro, text="Текст автоматически сохраняется на этом компьютере. Не включайте в отчёт пароли, токены и персональные данные.", bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 0))

        note_frame = Frame(page, bg=COLORS["card"], padx=12, pady=12, highlightbackground=COLORS["border"], highlightthickness=1)
        note_frame.pack(fill=BOTH, expand=True)
        self.notes_text = Text(note_frame, wrap="word", bg=COLORS["input"], fg=COLORS["text"], insertbackground=COLORS["text"],
                               selectbackground="#34466a", relief="flat", bd=0, padx=12, pady=10, font=("Segoe UI", 10), undo=True)
        notes_scroll = ttk.Scrollbar(note_frame, orient=VERTICAL, command=self.notes_text.yview)
        self.notes_text.configure(yscrollcommand=notes_scroll.set)
        self.notes_text.pack(side=LEFT, fill=BOTH, expand=True)
        notes_scroll.pack(side=RIGHT, fill=Y)
        self.notes_text.insert("1.0", self.saved_notes)
        self.notes_text.bind("<KeyRelease>", self._schedule_notes_save)
        self.notes_text.bind("<FocusOut>", lambda _event: self.save_notes())

        actions = Frame(page, bg=COLORS["background"])
        actions.pack(fill=X, pady=(12, 0))
        self._make_button(actions, "Сформировать TXT-отчёт", self.export_handover, compact=False).pack(side=LEFT)
        self._make_button(actions, "Сохранить заметки", self.save_notes, secondary=True, compact=True).pack(side=LEFT, padx=(8, 0))

    def _build_journal_page(self) -> None:
        page = self.pages["Журнал"]
        toolbar = Frame(page, bg=COLORS["background"])
        toolbar.pack(fill=X, pady=(0, 10))
        Label(toolbar, text="Локальная история действий. URL целиком, query-параметры и учётные данные в журнал не записываются.", bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side=LEFT, fill=X, expand=True)
        self._make_button(toolbar, "Экспорт CSV", self.export_journal_csv, secondary=True, compact=True).pack(side=RIGHT, padx=(8, 0))
        self._make_button(toolbar, "Обновить", self.refresh_journal, compact=True).pack(side=RIGHT)
        wrapper, self.journal_tree = self._make_tree(page, (("time", "Время", 145), ("category", "Раздел", 120), ("host", "Сервер", 170), ("port", "Порт", 65), ("result", "Событие", 130), ("details", "Описание", 330)), height=18)
        wrapper.pack(fill=BOTH, expand=True)

    # ------------------------------ actions -----------------------------

    def set_status(self, text: str, color: str = "muted") -> None:
        self.footer_status.configure(text=text, fg=COLORS.get(color, color))

    def _log_event(self, category: str, host: str, port: str, result: str, details: str) -> None:
        event = {
            "Time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            "Category": category,
            "Host": host,
            "Port": port,
            "Result": result,
            "Details": details[:200],
        }
        self.store.append_event(event)

    def open_category(self, key: str) -> None:
        """Start a supervised, one-at-a-time Firefox launch sequence.

        Each URL opens in Firefox. The operator clicks the username field,
        switches back to the launcher, and invokes the KeePass global hotkey.
        No coordinates or credentials are stored by this app.
        """
        if self.sequence_dialog is not None and self.sequence_dialog.winfo_exists():
            self.sequence_dialog.lift()
            self.sequence_dialog.focus_force()
            self.set_status("Последовательное открытие уже выполняется.", "amber")
            return

        urls = list(self.links.get(key, []))
        if not urls:
            messagebox.showinfo(APP_NAME, f"Для раздела «{CATEGORY_INFO[key]['title']}» ещё не сохранены адреса.")
            self.open_settings()
            return

        # Charts and NSD are informational dashboards: open every saved page
        # immediately and never invoke KeePass. SVBO keeps the supervised
        # one-at-a-time KeePass workflow below without changing its behavior.
        if key in ("Charts", "NSD"):
            opened = 0
            failed = 0
            for raw_url in urls:
                ok, host, port, details = self._launch_saved_url(raw_url)
                if ok:
                    opened += 1
                    self._log_event(key, host, port, "OPEN_REQUESTED", "Ссылка передана браузеру без авторизации KeePass")
                else:
                    failed += 1
                    self._log_event(key, host, port, "OPEN_ERROR", details)
            summary = f"{CATEGORY_INFO[key]['title']}: открыто {opened} из {len(urls)} ссылок."
            if failed:
                summary += f" Не удалось открыть: {failed}. Проверьте сохранённые адреса и Firefox."
            self.set_status(summary, "green" if failed == 0 else "amber")
            messagebox.showinfo(APP_NAME, summary)
            self.refresh_journal()
            self.refresh_overview()
            return

        dialog = Toplevel(self)
        self.sequence_dialog = dialog
        self.sequence_state = {
            "key": key,
            "urls": urls,
            "index": 0,
            "opened": 0,
            "skipped": 0,
            "failed": 0,
            "current_host": "",
            "current_port": "",
            "current_opened": False,
            "finished": False,
            "keepass_attempt": 0,
            "keepass_entries_used": 0,
            "keepass_retry_same_record": False,
        }
        dialog.title(f"Последовательный запуск · {CATEGORY_INFO[key]['title']}")
        dialog.geometry("760x470")
        dialog.minsize(700, 440)
        dialog.configure(bg=COLORS["background"])
        dialog.transient(self)
        dialog.protocol("WM_DELETE_WINDOW", self._finish_sequence)

        outer = Frame(dialog, bg=COLORS["background"], padx=22, pady=20)
        outer.pack(fill=BOTH, expand=True)

        Label(outer, text="ПОСЛЕДОВАТЕЛЬНОЕ ОТКРЫТИЕ", bg=COLORS["background"], fg=COLORS["accent"], font=("Segoe UI Semibold", 9)).pack(anchor="w")
        Label(outer, text=CATEGORY_INFO[key]["title"], bg=COLORS["background"], fg=COLORS["text"], font=("Segoe UI Semibold", 19)).pack(anchor="w", pady=(4, 12))

        self.sequence_progress = StringVar(value=f"Ссылка 1 из {len(urls)}")
        Label(outer, textvariable=self.sequence_progress, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI Semibold", 10), padx=12, pady=10).pack(fill=X)

        self.sequence_host = StringVar(value="Подготовка адреса…")
        Label(outer, textvariable=self.sequence_host, bg=COLORS["background"], fg=COLORS["text"], font=("Segoe UI Semibold", 11)).pack(anchor="w", pady=(15, 4))

        self.sequence_message = StringVar(value="Сейчас откроется первая ссылка в браузере.")
        Label(outer, textvariable=self.sequence_message, bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI", 9), justify="left", wraplength=640).pack(anchor="w", pady=(0, 8))

        notice = (
            "Автоматический режим: после открытия страницы лаунчер ждёт 2 секунды, "
            "активирует KeePass и отправляет Ctrl+V. Начиная со второй страницы "
            "перед Ctrl+V выбирается следующая запись клавишей ↓. "
            "Поле логина в Firefox должно быть заранее в фокусе, а KeePass — разблокирован. "
            "Пароли лаунчеру недоступны."
        )
        Label(outer, text=notice, bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 9), justify="left", wraplength=690, padx=12, pady=12).pack(fill=X, pady=(5, 10))

        self.sequence_autotype_button = self._make_button(outer, "Повторить действие KeePass", self._authorize_current, compact=True)
        self.sequence_autotype_button.pack(fill=X, pady=(0, 9))
        self.sequence_autotype_button.configure(state="disabled")

        actions = Frame(outer, bg=COLORS["background"])
        actions.pack(fill=X, side="bottom")
        self.sequence_retry_button = self._make_button(actions, "Повторить", self._retry_sequence_current, secondary=True, compact=True)
        self.sequence_retry_button.pack(side=LEFT)
        self.sequence_skip_button = self._make_button(actions, "Без входа / пропустить", self._skip_sequence_current, secondary=True, compact=True)
        self.sequence_skip_button.pack(side=LEFT, padx=(8, 0))
        self.sequence_next_button = self._make_button(actions, "Готово — следующая ссылка →", self._advance_sequence, compact=True)
        self.sequence_next_button.pack(side=RIGHT)
        self.sequence_next_button.configure(state="disabled")

        self.sequence_finish_button = self._make_button(actions, "Завершить", self._finish_sequence, secondary=True, compact=True)
        self.sequence_finish_button.pack(side=RIGHT, padx=(0, 8))

        # Defer opening slightly so that the dialog is fully drawn first.
        dialog.after(150, self._open_sequence_current)

    def _launch_saved_url(self, raw_url: str) -> tuple[bool, str, str, str]:
        """Open one explicitly saved URL in Mozilla Firefox."""
        host = ""
        port = ""
        try:
            normalized = normalize_url(raw_url)
            host, endpoint_port = endpoint_from_url(normalized)
            port = str(endpoint_port)
            open_in_firefox(normalized)
            return True, host, port, "Команда открытия передана браузеру"
        except Exception as exc:
            # Never expose the full URL: it could contain a session token in its path/query.
            safe_detail = f"{type(exc).__name__}: не удалось открыть сохранённый адрес"
            return False, host, port, safe_detail

    def _open_sequence_current(self) -> None:
        state = self.sequence_state
        dialog = self.sequence_dialog
        if not state or not dialog or not dialog.winfo_exists():
            return
        index = int(state["index"])
        urls = state["urls"]
        if index >= len(urls):
            self._finish_sequence(completed=True)
            return

        raw_url = str(urls[index])
        ok, host, port, details = self._launch_saved_url(raw_url)
        state["current_host"] = host
        state["current_port"] = port
        state["current_opened"] = ok
        state["keepass_attempt"] = 0
        self.sequence_progress.set(f"Ссылка {index + 1} из {len(urls)}")
        self.sequence_host.set(host if host else "Адрес не прошёл проверку")

        if ok:
            state["opened"] = int(state["opened"]) + 1
            self._log_event(str(state["key"]), host, port, "OPEN_REQUESTED", "Одна ссылка передана браузеру; ожидание подтверждения оператора")
            self.sequence_message.set(
                "Страница открыта. Через 2 секунды KeePass будет активирован. "
                + ("Будет использована текущая запись." if int(state.get("keepass_entries_used", 0)) == 0 else "Будет выбрана следующая запись клавишей ↓.")
            )
            self.sequence_next_button.configure(state="disabled")
            self.sequence_retry_button.configure(state="disabled")
            self.sequence_autotype_button.configure(state="disabled", text="KeePass: ожидание…")
            self.sequence_skip_button.configure(state="normal")
            self.set_status(f"Открыта ссылка {index + 1} из {len(urls)}. Ожидание перед действием KeePass.", "green")
            dialog.after(2000, self._run_keepass_current)
        else:
            state["failed"] = int(state["failed"]) + 1
            self._log_event(str(state["key"]), host, port, "OPEN_ERROR", "Не удалось передать сохранённый адрес браузеру")
            self.sequence_message.set(details + ". Проверьте адрес в настройках; можно повторить попытку или пропустить его.")
            self.sequence_next_button.configure(state="disabled")
            self.sequence_retry_button.configure(state="normal")
            self.sequence_skip_button.configure(state="normal")
            self.set_status(f"Не удалось открыть ссылку {index + 1} из {len(urls)}.", "red")

        self.refresh_journal()
        self.refresh_overview()

    def _run_keepass_current(self) -> None:
        """Run KeePass Ctrl+V for this URL; later URLs move the selection down once."""
        state = self.sequence_state
        dialog = self.sequence_dialog
        if not state or not dialog or not dialog.winfo_exists() or not state.get("current_opened"):
            return
        attempt = int(state.get("keepass_attempt", 0))
        try:
            moved_to_next = (
                int(state.get("keepass_entries_used", 0)) > 0
                and not bool(state.get("keepass_retry_same_record", False))
            )
            sent, title = run_keepass_sequence_step(move_to_next=moved_to_next)
            if not sent:
                state["keepass_attempt"] = attempt + 1
                self.sequence_message.set(title)
                self.sequence_autotype_button.configure(state="normal", text="KeePass разблокирован — продолжить")
                self.set_status("Ожидается разблокировка KeePass.", "amber")
                return
            state["autotype_sent"] = True
            state["keepass_attempt"] = 0
            state["keepass_entries_used"] = int(state.get("keepass_entries_used", 0)) + 1
            state["keepass_retry_same_record"] = False
            host = str(state.get("current_host", ""))
            self._log_event(
                str(state["key"]), host, "", "KEEPASS_CTRL_V_SENT",
                "В KeePass отправлена комбинация Ctrl+V" + (" после выбора следующей записи клавишей вниз" if moved_to_next else " для текущей записи"),
            )
            self.sequence_message.set(
                "Комбинация Ctrl+V отправлена в KeePass. Проверьте результат входа; "
                "следующая страница откроется автоматически через 2 секунды."
            )
            self.sequence_autotype_button.configure(state="disabled", text="Следующая ссылка через 2 секунды…")
            self.set_status("Команда KeePass отправлена. Ожидание перед следующей ссылкой.", "green")
            self.refresh_journal()
            dialog.after(2000, self._advance_sequence)
        except Exception as exc:
            self.sequence_message.set(f"Не удалось выполнить действие KeePass: {exc}")
            self.sequence_autotype_button.configure(state="normal", text="Повторить действие KeePass")
            self.sequence_next_button.configure(state="normal", text="Перейти к следующей ссылке →")
            self.set_status("Действие KeePass не выполнено; требуется проверка.", "amber")

    def _authorize_current(self) -> None:
        """Retry the current KeePass action without advancing the URL sequence."""
        state = self.sequence_state
        if not state or not state.get("current_opened"):
            return
        state["keepass_attempt"] = 0
        self.sequence_autotype_button.configure(state="disabled", text="KeePass: выполнение…")
        self._run_keepass_current()

    def _retry_sequence_current(self) -> None:
        state = self.sequence_state
        if not state:
            return
        # Retry the same saved URL with the same KeePass record.
        state["keepass_retry_same_record"] = True
        self._open_sequence_current()

    def _advance_sequence(self) -> None:
        state = self.sequence_state
        if not state or not state.get("current_opened"):
            return
        state["index"] = int(state["index"]) + 1
        self.sequence_next_button.configure(state="disabled", text="Готово — следующая ссылка →")
        self._open_sequence_current()

    def _skip_sequence_current(self) -> None:
        state = self.sequence_state
        if not state:
            return
        index = int(state["index"])
        urls = state["urls"]
        if index >= len(urls):
            self._finish_sequence(completed=True)
            return
        # Only host/port are kept in the journal; never log the URL itself.
        host = str(state.get("current_host", ""))
        port = str(state.get("current_port", ""))
        state["skipped"] = int(state["skipped"]) + 1
        self._log_event(str(state["key"]), host, port, "SEQUENCE_SKIPPED", "Оператор пропустил ссылку")
        state["index"] = index + 1
        self._open_sequence_current()

    def _finish_sequence(self, completed: bool = False) -> None:
        state = self.sequence_state
        dialog = self.sequence_dialog
        if not state:
            if dialog and dialog.winfo_exists():
                dialog.destroy()
            self.sequence_dialog = None
            return
        total = len(state["urls"])
        opened = int(state["opened"])
        skipped = int(state["skipped"])
        failed = int(state["failed"])
        remaining = 0 if completed else max(0, total - int(state["index"]))
        key = str(state["key"])
        result = "SEQUENCE_COMPLETED" if completed else "SEQUENCE_STOPPED"
        details = f"Передано браузеру: {opened}; пропущено: {skipped}; ошибок открытия: {failed}; осталось без обработки: {remaining}; всего: {total}"
        self._log_event(key, "", "", result, details)
        self.sequence_state = None
        self.sequence_dialog = None
        if dialog and dialog.winfo_exists():
            dialog.destroy()
        self.refresh_journal()
        self.refresh_overview()
        status = "Последовательность завершена." if completed else "Последовательность остановлена оператором."
        self.set_status(f"{status} {details}", "green" if completed and failed == 0 else "amber")
        if completed:
            messagebox.showinfo(APP_NAME, f"Готово.\n\n{details}")

    def start_checks(self, keys: list[str]) -> None:
        if self.check_worker_active:
            self.set_status("Проверка уже выполняется. Дождитесь её завершения.", "amber")
            return
        endpoints: list[tuple[str, str]] = []
        for key in keys:
            for raw in self.links.get(key, []):
                endpoints.append((key, raw))
        if not endpoints:
            self.set_status("Нет сохранённых адресов для проверки.", "amber")
            return

        checked_keys = list(dict.fromkeys(key for key, _raw in endpoints))
        self.check_worker_active = True
        self.check_cancel.clear()
        self.set_status(f"Выполняется ручная TCP-проверка: {len(endpoints)} адрес(ов)...", "amber")
        if hasattr(self, "results_tree"):
            self.results_tree.delete(*self.results_tree.get_children())
        for key in checked_keys:
            self.last_checks[key] = {"ok": 0, "fail": 0, "time": ""}
            state_var = self.status_vars.get(key)
            if state_var:
                state_var.set("Проверка выполняется...")
            if key in self.system_cards:
                self.system_cards[key]["state"].set("Проверка выполняется...")

        cancel_event = self.check_cancel

        def worker() -> None:
            attempted = 0
            for key, raw in endpoints:
                if cancel_event.is_set():
                    break
                attempted += 1
                try:
                    normalized = normalize_url(raw)
                    host, port = endpoint_from_url(normalized)
                    result = check_tcp_endpoint(host, port, CHECK_TIMEOUT_SECONDS)
                    record = {
                        "key": key,
                        "host": host,
                        "port": port,
                        "success": bool(result["success"]),
                        "milliseconds": int(result["milliseconds"]),
                        "details": str(result["details"]),
                    }
                except Exception:
                    # Do not echo malformed URLs: they may contain accidental secrets.
                    record = {"key": key, "host": "", "port": "", "success": False,
                              "milliseconds": 0, "details": "Некорректный или неподдерживаемый адрес"}
                self.event_queue.put(record)
            self.event_queue.put({"done": True, "keys": checked_keys, "total": attempted, "cancelled": cancel_event.is_set()})

        threading.Thread(target=worker, name="monitoring-tcp-check", daemon=True).start()

    def check_all_categories(self) -> None:
        self.start_checks(list(CATEGORY_ORDER))

    def _poll_event_queue(self) -> None:
        try:
            while True:
                item = self.event_queue.get_nowait()
                if item.get("done"):
                    self.check_worker_active = False
                    keys = item.get("keys", [])
                    total = int(item.get("total", 0))
                    if item.get("cancelled"):
                        self.set_status("Проверка остановлена при закрытии приложения.", "amber")
                        continue
                    summary_bits = []
                    for key in keys:
                        state = self.last_checks.get(key)
                        if state:
                            summary_bits.append(f"{CATEGORY_INFO[key]['short']}: {state['ok']} OK / {state['fail']} ошибок")
                    self.set_status(f"Проверка завершена ({total} адресов). " + " · ".join(summary_bits), "green" if all(self.last_checks.get(k, {}).get("fail", 0) == 0 for k in keys) else "amber")
                    self.refresh_journal()
                    self.refresh_overview()
                    continue

                key = str(item["key"])
                success = bool(item["success"])
                host = str(item["host"])
                port = str(item["port"])
                elapsed = int(item["milliseconds"])
                details = str(item["details"])
                category = CATEGORY_INFO[key]["short"]
                state_text = "TCP доступен" if success else "Нет соединения"
                if hasattr(self, "results_tree"):
                    self.results_tree.insert("", END, values=(category, host or "—", port or "—", state_text, f"{elapsed} ms", details), tags=("ok" if success else "bad",))
                current = self.last_checks.setdefault(key, {"ok": 0, "fail": 0, "time": ""})
                current["ok" if success else "fail"] += 1
                current["time"] = datetime.now().astimezone().strftime("%H:%M:%S")
                if key in self.status_vars:
                    self.status_vars[key].set(f"{current['ok']} доступно · {current['fail']} ошибок · {current['time']}")
                if key in self.system_cards:
                    self.system_cards[key]["state"].set(f"{current['ok']} доступно · {current['fail']} ошибок · {current['time']}")
                self._log_event(key, host, port, "TCP_OK" if success else "TCP_FAILED", details)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(120, self._poll_event_queue)

    # ------------------------------ checklist ---------------------------

    def on_checklist_change(self, name: str, done: bool) -> None:
        self.checklist_state[name] = bool(done)
        try:
            self.store.save_checklist(self.checklist_state)
            self.set_status("Чек-лист сохранён.", "green")
        except OSError as exc:
            self.set_status(f"Не удалось сохранить чек-лист: {exc}", "red")
        self._update_checklist_progress()
        self.refresh_overview()

    def _update_checklist_progress(self) -> None:
        count = sum(1 for item in CHECKLIST_ITEMS if self.checklist_state.get(item, False))
        if hasattr(self, "checklist_progress"):
            self.checklist_progress.set(f"Выполнено: {count} из {len(CHECKLIST_ITEMS)}")
        if hasattr(self, "progressbar"):
            self.progressbar.configure(value=count)

    def reset_checklist(self) -> None:
        if not messagebox.askyesno(APP_NAME, "Снять все отметки чек-листа на сегодня?"):
            return
        self.checklist_state = {item: False for item in CHECKLIST_ITEMS}
        for item, variable in self.check_vars.items():
            variable.set(False)
        try:
            self.store.save_checklist(self.checklist_state)
            self.set_status("Чек-лист сброшен на сегодня.", "amber")
        except OSError as exc:
            self.set_status(f"Не удалось сохранить изменения: {exc}", "red")
        self._update_checklist_progress()
        self.refresh_overview()

    # ------------------------------ handover ----------------------------

    def _schedule_notes_save(self, _event=None) -> None:
        if self.note_save_job:
            try:
                self.after_cancel(self.note_save_job)
            except Exception:
                pass
        self.note_save_job = self.after(650, self.save_notes)

    def save_notes(self) -> None:
        if not hasattr(self, "notes_text"):
            return
        if self.note_save_job:
            try:
                self.after_cancel(self.note_save_job)
            except Exception:
                pass
            self.note_save_job = None
        notes = self.notes_text.get("1.0", "end-1c")
        try:
            self.store.save_notes(notes)
            self.set_status("Заметки передачи смены сохранены локально.", "green")
        except OSError as exc:
            self.set_status(f"Не удалось сохранить заметки: {exc}", "red")

    def export_handover(self) -> None:
        self.save_notes()
        filename = f"Handover_{datetime.now().strftime('%Y%m%d_%H%M')}.txt"
        target = filedialog.asksaveasfilename(title="Сохранить отчёт о передаче смены", defaultextension=".txt",
                                              initialfile=filename, filetypes=(("Текстовый файл", "*.txt"),))
        if not target:
            return
        done = sum(1 for item in CHECKLIST_ITEMS if self.checklist_state.get(item, False))
        check_lines = [f"{'[x]' if self.checklist_state.get(item, False) else '[ ]'} {item}" for item in CHECKLIST_ITEMS]
        check_summaries = []
        for key in CATEGORY_ORDER:
            summary = self.last_checks.get(key)
            if summary:
                check_summaries.append(f"{CATEGORY_INFO[key]['title']}: {summary['ok']} доступно, {summary['fail']} ошибок; {summary['time']}")
            else:
                check_summaries.append(f"{CATEGORY_INFO[key]['title']}: проверка не выполнялась в этой сессии")
        notes = self.notes_text.get("1.0", "end-1c")
        report = (
            "MONITORING LAUNCHER — ОТЧЁТ О ПЕРЕДАЧЕ СМЕНЫ\n"
            f"Дата формирования: {datetime.now().astimezone().strftime('%d.%m.%Y %H:%M:%S %Z')}\n\n"
            "СОСТОЯНИЕ ПРОВЕРОК\n" + "\n".join(check_summaries) + "\n\n"
            f"ЧЕК-ЛИСТ\nВыполнено: {done} из {len(CHECKLIST_ITEMS)}\n" + "\n".join(check_lines) + "\n\n"
            "ЗАМЕЧАНИЯ И НЕЗАКРЫТЫЕ ВОПРОСЫ\n" + notes + "\n\n"
            "Примечание: TCP-проверка показывает только возможность установить TCP-соединение с указанным хостом и портом. Она не подтверждает исправность самого приложения.\n"
        )
        try:
            Path(target).write_text(report, encoding="utf-8-sig")
            self._log_event("HANDOVER", "", "", "REPORT_EXPORTED", "Локальный отчёт о передаче смены сохранён")
            self.refresh_journal()
            self.set_status("Отчёт о передаче смены сформирован.", "green")
            messagebox.showinfo(APP_NAME, "Отчёт успешно сохранён.")
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Не удалось сохранить отчёт:\n{exc}")

    # ------------------------------ settings ----------------------------

    def open_settings(self) -> None:
        dialog = Toplevel(self)
        dialog.title("Настройки рабочих ссылок")
        dialog.geometry("820x650")
        dialog.minsize(760, 600)
        dialog.configure(bg=COLORS["background"])
        dialog.transient(self)
        dialog.grab_set()

        outer = Frame(dialog, bg=COLORS["background"], padx=20, pady=18)
        outer.pack(fill=BOTH, expand=True)
        Label(outer, text="НАСТРОЙКА РАБОЧИХ ССЫЛОК", bg=COLORS["background"], fg=COLORS["text"], font=("Segoe UI Semibold", 16)).pack(anchor="w")
        Label(outer, text="Каждый адрес — с новой строки. HTTP и HTTPS. Не вставляйте ссылки с логинами, паролями или временными токенами.",
              bg=COLORS["background"], fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=740, justify="left").pack(anchor="w", pady=(5, 13))

        style = ttk.Style(dialog)
        style.configure("Settings.TNotebook", background=COLORS["background"], borderwidth=0)
        style.configure("Settings.TNotebook.Tab", background=COLORS["panel"], foreground=COLORS["muted"], padding=(16, 9), font=("Segoe UI Semibold", 9))
        style.map("Settings.TNotebook.Tab", background=[("selected", COLORS["accent"])], foreground=[("selected", COLORS["white"])])
        notebook = ttk.Notebook(outer, style="Settings.TNotebook")
        notebook.pack(fill=BOTH, expand=True)
        editors: dict[str, Text] = {}

        for key in CATEGORY_ORDER:
            tab = Frame(notebook, bg=COLORS["panel"], padx=15, pady=15)
            notebook.add(tab, text=CATEGORY_INFO[key]["short"])
            Label(tab, text=CATEGORY_INFO[key]["title"], bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI Semibold", 11)).pack(anchor="w")
            Label(tab, text="Пример: https://monitor.company.local", bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", pady=(4, 9))
            text_frame = Frame(tab, bg=COLORS["input"], highlightbackground=COLORS["border"], highlightthickness=1)
            text_frame.pack(fill=BOTH, expand=True)
            editor = Text(text_frame, wrap="none", bg=COLORS["input"], fg=COLORS["text"], insertbackground=COLORS["text"],
                          selectbackground="#34466a", relief="flat", bd=0, padx=12, pady=10, font=("Consolas", 10), undo=True)
            scrollbar = ttk.Scrollbar(text_frame, orient=VERTICAL, command=editor.yview)
            editor.configure(yscrollcommand=scrollbar.set)
            editor.pack(side=LEFT, fill=BOTH, expand=True)
            scrollbar.pack(side=RIGHT, fill=Y)
            editor.insert("1.0", "\n".join(self.links.get(key, [])))
            editors[key] = editor

        footer = Frame(outer, bg=COLORS["background"])
        footer.pack(fill=X, pady=(13, 0))
        Label(footer, text="Настройки сохраняются в %APPDATA%\\MonitoringLauncher\\links.json", bg=COLORS["background"], fg=COLORS["subtle"], font=("Segoe UI", 8)).pack(side=LEFT)

        def save() -> None:
            new_links: dict[str, list[str]] = {key: [] for key in CATEGORY_ORDER}
            errors: list[str] = []
            for key in CATEGORY_ORDER:
                lines = editors[key].get("1.0", "end-1c").splitlines()
                for line_number, line in enumerate(lines, 1):
                    candidate = line.strip()
                    if not candidate or candidate.startswith("#"):
                        continue
                    try:
                        normalized = normalize_url(candidate)
                    except ValueError as exc:
                        errors.append(f"{CATEGORY_INFO[key]['short']}, строка {line_number}: {exc}")
                        continue
                    if normalized not in new_links[key]:
                        new_links[key].append(normalized)
            if errors:
                messagebox.showwarning(APP_NAME, "Исправьте адреса перед сохранением:\n\n" + "\n".join(errors[:12]), parent=dialog)
                return
            try:
                self.store.save_links(new_links)
            except OSError as exc:
                messagebox.showerror(APP_NAME, f"Не удалось сохранить настройки:\n{exc}", parent=dialog)
                return
            self.links = new_links
            self._log_event("SETTINGS", "", "", "LINKS_SAVED", "Настройки рабочих ссылок обновлены")
            self.refresh_everything()
            self.set_status("Рабочие ссылки сохранены.", "green")
            dialog.destroy()

        self._make_button(footer, "Отмена", dialog.destroy, secondary=True, compact=True).pack(side=RIGHT, padx=(8, 0))
        self._make_button(footer, "Сохранить настройки", save, compact=True).pack(side=RIGHT)
        self._make_button(
            footer,
            "Как работает KeePass Auto-Type",
            lambda: messagebox.showinfo(
                APP_NAME,
                "Калибровка координат не нужна.\n\n"
                "Перед запуском последовательности убедитесь, что поле логина открываемой страницы "
                "получает фокус автоматически. После открытия каждой страницы лаунчер ждёт 2 секунды, "
                "активирует KeePass и отправляет Ctrl+V. Для второй и последующих страниц перед этим "
                "нажимается стрелка вниз один раз, чтобы выбрать следующую запись.\n\n"
                "Если KeePass ещё не запущен, лаунчер откроет его. Разблокируйте базу и нажмите "
                "«KeePass разблокирован — продолжить». Не запускайте последовательность, если "
                "порядок записей в KeePass не совпадает с порядком ссылок."
            ),
            secondary=True,
            compact=True,
        ).pack(side=LEFT)
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

    # ------------------------------ journal/export ----------------------

    def refresh_journal(self) -> None:
        if not hasattr(self, "journal_tree"):
            return
        self.journal_tree.delete(*self.journal_tree.get_children())
        for event in self.store.read_events(MAX_JOURNAL_ROWS):
            tag = "ok" if event["result"] in ("TCP_OK", "OPEN_REQUESTED", "REPORT_EXPORTED", "LINKS_SAVED") else ("bad" if "ERROR" in event["result"] or "FAILED" in event["result"] else "")
            self.journal_tree.insert("", END, values=(event["time"], event["category"], event["host"], event["port"], event["result"], event["details"]), tags=(tag,) if tag else ())
        self.refresh_overview()

    def export_journal_csv(self) -> None:
        filename = f"Monitoring_Journal_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        target = filedialog.asksaveasfilename(title="Экспорт журнала", defaultextension=".csv", initialfile=filename,
                                              filetypes=(("CSV", "*.csv"),))
        if not target:
            return
        events = self.store.read_events(limit=5000)
        try:
            with Path(target).open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=("time", "category", "host", "port", "result", "details"), delimiter=";")
                writer.writeheader()
                writer.writerows(events)
            self.set_status(f"Экспортировано событий: {len(events)}.", "green")
            messagebox.showinfo(APP_NAME, f"Журнал сохранён:\n{target}")
        except OSError as exc:
            messagebox.showerror(APP_NAME, f"Не удалось экспортировать журнал:\n{exc}")

    # ------------------------------ refresh/close -----------------------

    def refresh_overview(self) -> None:
        if hasattr(self, "metric_vars"):
            self.metric_vars["links"].set(str(sum(len(self.links.get(key, [])) for key in CATEGORY_ORDER)))
            self.metric_vars["checks"].set(str(sum(int(value.get("ok", 0)) + int(value.get("fail", 0)) for value in self.last_checks.values())))
            self.metric_vars["events"].set(str(len(self.store.read_events(limit=5000))))
        for key in CATEGORY_ORDER:
            count = len(self.links.get(key, []))
            if key in self.count_vars:
                self.count_vars[key].set(f"{count} ссылок" if count != 1 else "1 ссылка")
            if key in self.system_cards:
                self.system_cards[key]["count"].set(f"Сохранено адресов: {count}")
        if hasattr(self, "overview_tree"):
            self.overview_tree.delete(*self.overview_tree.get_children())
            for event in self.store.read_events(limit=5):
                self.overview_tree.insert("", END, values=(event["time"], event["category"], event["host"], event["result"], event["details"]))

    def refresh_everything(self) -> None:
        self.refresh_overview()
        self.refresh_journal()
        self._update_checklist_progress()

    def _on_close(self) -> None:
        self.check_cancel.set()
        try:
            self.save_notes()
        except Exception:
            pass
        self.destroy()


def run() -> int:
    if sys.version_info < (3, 10):
        print("Для Monitoring Launcher требуется Python 3.10 или новее.", file=sys.stderr)
        return 2
    try:
        app = MonitoringLauncher()
        app.mainloop()
        return 0
    except Exception as exc:
        try:
            messagebox.showerror(APP_NAME, f"Не удалось запустить приложение:\n{exc}")
        except Exception:
            print(f"Не удалось запустить приложение: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
