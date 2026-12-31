"""Глаз Бога 1.3.26. Windows, Python 3.14 x64 + Tcl/Tk.
Самодостаточная утилита дежурного. Для автономной проверки запустите с --self-test.
"""

from __future__ import annotations

import base64
import ctypes
import json
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from contextlib import closing
from pathlib import Path
from tkinter import (
    BOTH, END, LEFT, RIGHT, VERTICAL, X, Y, Button, Canvas, Frame, Label,
    PhotoImage, StringVar, Text, Tk, Toplevel, messagebox, ttk,
)
from urllib.parse import urlsplit, urlunsplit


import calendar
import csv
import ctypes as C
import fnmatch
import io
import multiprocessing as mp
import posixpath
import random
import struct
import tkinter as tk
import uuid
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from html.parser import HTMLParser
from tkinter import filedialog
from urllib.parse import unquote
from bisect import bisect_right


APP_NAME = "Глаз Бога"
APP_VERSION = "1.3.26"


CHECK_TIMEOUT_SECONDS = 2.0
CATEGORY_ORDER = ("Charts", "NSD", "SVBO")
CATEGORY_INFO = {
    "Charts": {"title": "Графики и мониторинг", "short": "Графики", "accent": "#eeeeee"},
    "NSD": {"title": "НСД", "short": "НСД", "accent": "#eeeeee"},
    "SVBO": {"title": "Транзакции", "short": "Транзакции", "accent": "#eeeeee"},
}
COLORS = {
    "background": "#070707", "panel": "#0e0e0e", "card": "#121212",
    "card_alt": "#252525", "input": "#080808", "border": "#343434",
    "text": "#f6f6f6", "muted": "#b5b5b5", "subtle": "#969696",
    "accent": "#ff4150", "green": "#f2f2f2", "amber": "#ff9a9f",
    "red": "#ff5360", "white": "#ffffff",
}
BG, PANEL, CARD = COLORS["background"], COLORS["panel"], COLORS["card"]
INK, MUTED, SIGNAL = COLORS["text"], COLORS["muted"], COLORS["accent"]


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
        if parsed.netloc.endswith(":") or "\\" in parsed.netloc:
            raise ValueError("Проверьте имя сервера и порт.")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Порт должен быть числом от 1 до 65535.") from exc
        host = parsed.hostname
        if not host or any(ch.isspace() for ch in host):
            raise ValueError("Некорректное имя сервера.")
        if any(ch in host for ch in '%<>"^|') or '\\' in candidate:
            raise ValueError("Недопустимый символ в адресе.")
        if ":" not in host:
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
    """Use a private temporary file for each writer, even in two instances."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.name + ".", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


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


def _windows_user32():
    if os.name != "nt":
        raise RuntimeError("Автоматизация мыши и горячих клавиш KeePass доступна только в Windows.")
    return ctypes.WinDLL("user32", use_last_error=True)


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



class LocalStore:
    """Local persistence with compatibility for PowerShell v2/v3 data."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or get_data_directory()
        self.links_path = self.directory / "links.json"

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
                    raise ValueError(f"Раздел {key} должен содержать список ссылок.")
                unique: list[str] = []
                for item in value:
                    if not isinstance(item, str):
                        raise ValueError(f"В разделе {key} есть запись неверного типа.")
                    if not item.strip():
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


def mono(size, bold=False):
    return ("Consolas" if os.name == "nt" else "DejaVu Sans Mono", -size, "bold" if bold else "normal")


def font(size, bold=False):
    if size <= 15:
        return mono(size, bold)
    return ("Segoe UI" if os.name == "nt" else "Inter", -size, "bold" if bold else "normal")


def mix(a, b, t):
    return "#" + "".join(f"{round(int(a[i:i+2], 16)*(1-t) + int(b[i:i+2], 16)*t):02x}"
                          for i in (1, 3, 5))


def rounded(canvas, x, y, w, h, radius, fill, edge="", **options):
    r = min(3, radius, w / 2, h / 2)
    return canvas.create_polygon(x+r, y, x+w-r, y, x+w, y, x+w, y+r, x+w, y+h-r, x+w, y+h,
                                 x+w-r, y+h, x+r, y+h, x, y+h, x, y+h-r, x, y+r, x, y,
                                 smooth=True, splinesteps=20, fill=fill, outline=edge, **options)


def icon(c, key, x, y, color, scale=1):
    def line(*coords):
        pts = [p * scale + (x if i % 2 == 0 else y) for i, p in enumerate(coords)]
        c.create_line(*pts, fill=color, width=2*scale, capstyle="round", joinstyle="round")

    if key == "Charts":
        line(-10, 1, -6, 1, -3, -8, 2, 8, 5, -2, 7, 1, 10, 1)
    elif key == "NSD":
        line(-8, -6, 0, -9, 8, -6, 8, 0, 6, 5, 0, 10, -6, 5, -8, 0, -8, -6)
        line(-3, 0, -1, 2, 3, -2)
    elif key == "SVBO":
        line(-9, -4, 8, -4, 4, -8)
        line(9, 4, -8, 4, -4, 8)
    elif key == "links":
        for row, offset in ((-5, 4), (5, -4)):
            line(-9, row, 9, row)
            c.create_oval(x+offset-3, y+row-3, x+offset+3, y+row+3,
                          fill=c["bg"], outline=color, width=2)
    elif key == "open":
        line(-6, 6, 6, -6)
        line(-4, -6, 6, -6, 6, 4)
    elif key == "next":
        line(-8, 0, 8, 0, 2, -6)
        line(8, 0, 2, 6)


# Один комплект растров для ярлыка, логотипа и значков всех окон.
APP_ID='GlazBoga.Desktop.Monitor'
ICON_SIZES=(16,20,24,28,32,36,40,48,64,96,128,256)


def icon_frames(raw):
    reserved,kind,num=struct.unpack_from('<HHH',raw)
    if reserved or kind!=1 or num!=len(ICON_SIZES):
        raise ValueError('Некорректный заголовок ICO.')
    result={}
    for i,edge in enumerate(ICON_SIZES):
        a,b,_,_,planes,bits,n,pos=struct.unpack_from('<4BHHII',raw,6+16*i)
        png=raw[pos:pos+n]
        if ((a or 256)!=edge or a!=b or (planes,bits)!=(1,32) or len(png)!=n or
            not png.startswith(b'\x89PNG\r\n\x1a\n') or struct.unpack_from('>II',png,16)!=(edge,edge)):
            raise ValueError('Не удалось прочитать размер значка.')
        result[edge]=png
    return result


def install_eye(root):
    frames=icon_frames(EYE_ICO)
    images={n:PhotoImage(master=root,data=blob,format='png') for n,blob in frames.items()}
    root.eye_icons=images
    root.iconphoto(True,*[images[n] for n in (32,16,20,24,28,36,40,48,64,96,128,256)])
    return images[36]


def link_icon(script,profile):
    # Отдельный .py также работает без значка в папке программы.
    packaged=script.with_name('Glaz_Boga.ico')
    try:
        if packaged.stat().st_size==len(EYE_ICO) and packaged.read_bytes()==EYE_ICO:
            return packaged
    except OSError:
        pass
    profile.mkdir(parents=True,exist_ok=True)
    target=profile/('Glaz_Boga_'+APP_VERSION+'.ico')
    if not target.is_file() or target.read_bytes()!=EYE_ICO:
        with tempfile.NamedTemporaryFile(dir=profile,suffix='.ico',delete=False) as tmp:
            tmp.write(EYE_ICO)
        try:
            os.replace(tmp.name,target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return target


def shortcut_params(script,exe,icon_file):
    quiet=exe.with_name('pythonw.exe')
    if quiet.is_file():
        exe=quiet
    return str(exe),'-I -X utf8 "' + str(script) + '"',str(script.parent),str(icon_file)


def shell_status(hr):
    if hr<0:
        raise OSError('Windows не удалось создать ярлык. Код 0x%08X.'%(hr & 0xffffffff))


def shell_method(ptr,index,signature=(),*args):
    vtable=C.cast(ptr,C.POINTER(C.POINTER(P))).contents
    fn=C.WINFUNCTYPE(I,P,*signature)(vtable[index])
    return fn(ptr,*args)


def desktop_path(shell,ole):
    # FOLDERID_Desktop учитывает перенаправление рабочего стола и OneDrive.
    desktop=guid('B4BFCC3A-DB2C-424C-B029-7FE99A87C641')
    ptr=P()
    try:
        shell_status(native(shell,'SHGetKnownFolderPath',I,P,U,P,P)(
                        C.byref(desktop),0,None,C.byref(ptr)))
        if not ptr.value:
            raise OSError('Windows не вернула папку рабочего стола.')
        return Path(C.wstring_at(ptr.value))
    finally:
        if ptr.value:
            native(ole,'CoTaskMemFree',None,P)(ptr)


def save_shell_link(ole,destination,params):
    """IShellLinkW и IPersistFile. Значок ярлыка загружается из локального ICO."""
    exe,args,folder,icon_path=params
    W=C.c_wchar_p
    cls=guid('00021401-0000-0000-C000-000000000046')
    iid=guid('000214F9-0000-0000-C000-000000000046')
    link,store,persist=P(),P(),P()
    try:
        shell_status(native(ole,'CoCreateInstance',I,P,P,U,P,P)(
            C.byref(cls),None,1,C.byref(iid),C.byref(link)))
        # SetPath, SetArguments, SetWorkingDirectory, SetDescription, SetIconLocation
        for index,value in ((20,exe),(11,args),(9,folder),(7,APP_NAME)):
            shell_status(shell_method(link,index,(W,),value))
        shell_status(shell_method(link,17,(W,I),icon_path,0))
        # Та же группа панели задач, что и у главного окна приложения.
        store_id=guid('886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99')
        if shell_method(link,0,(P,P),C.byref(store_id),C.byref(store))>=0:
            class Key(C.Structure):
                _fields_=[('fmtid',GUID),('pid',U)]
            key=Key(guid('9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3'),5)
            name=C.create_unicode_buffer(APP_ID)
            value=Variant(vt=31,value=C.addressof(name))  # VT_LPWSTR
            shell_status(shell_method(store,6,(P,P),C.byref(key),C.byref(value)))
            shell_status(shell_method(store,7))
        iid_file=guid('0000010B-0000-0000-C000-000000000046')
        shell_status(shell_method(link,0,(P,P),C.byref(iid_file),C.byref(persist)))
        shell_status(shell_method(persist,6,(W,I),str(destination),1))
    finally:
        for obj in (persist,store,link):
            if obj.value:
                shell_method(obj,2)


def put_shortcut(desktop,writer,confirm):
    path=desktop/(APP_NAME+'.lnk')
    exists=os.path.lexists(path)
    if exists and not confirm(path):
        return None
    temporary=desktop/('GlazBoga-'+uuid.uuid4().hex+'.lnk')
    try:
        writer(temporary)
        if not temporary.is_file() or temporary.stat().st_size<76:
            raise OSError('Windows не сохранила файл ярлыка.')
        if exists:
            os.replace(temporary,path)
        else:
            temporary.rename(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def create_shortcut(parent):
    if os.name!='nt':
        messagebox.showinfo(APP_NAME,'Ярлык рабочего стола доступен в Windows.',parent=parent)
        return 1
    try:
        script=Path(__file__).resolve()
        exe=Path(sys.executable).absolute()
        if not script.is_file() or not exe.is_file():
            raise OSError('Распакуйте архив в постоянную папку и повторите попытку.')
        profile=Path(os.environ.get('LOCALAPPDATA') or Path.home())/'GlazBoga'
        params=shortcut_params(script,exe,link_icon(script,profile))
        ole=C.WinDLL('ole32')
        shell=C.WinDLL('shell32')
        hr=native(ole,'CoInitializeEx',I,P,U)(None,2)
        if hr!=-2147417850:  # Поток уже мог быть инициализирован как MTA.
            shell_status(hr)
        try:
            path=put_shortcut(desktop_path(shell,ole),
                lambda p:save_shell_link(ole,p,params),
                lambda p:messagebox.askyesno(APP_NAME,
                   f'Ярлык «{APP_NAME}» уже есть на рабочем столе.\nЗаменить его ярлыком для этой версии?\n\n{script}',
                   parent=parent))
        finally:
            if hr>=0:
                native(ole,'CoUninitialize',None)()
        if path:
            messagebox.showinfo(APP_NAME,
                f'Ярлык «{APP_NAME}» создан на рабочем столе.\n\n{path}\n\nОставьте папку программы на месте.',parent=parent)
        return 0
    except (OSError,ValueError,AttributeError,RuntimeError) as exc:
        messagebox.showerror(APP_NAME,'Не удалось создать ярлык.\n'+str(exc)+
            '\n\nПрограмму можно запустить через Start_Glaz_Boga.cmd.',parent=parent)
        return 1


class Surface(Canvas):
    """A rounded container with room for native widgets inside its corners."""
    def __init__(self, parent, color=CARD, **kw):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0,
                         width=1, height=1, **kw)
        self.color = color
        self.body = Frame(self, bg=color)
        self.body.place(x=12, y=12, relwidth=1, relheight=1, width=-24, height=-24)
        self.bind("<Configure>", self._paint)

    def _paint(self, e):
        self.delete("all")
        rounded(self, 1, 1, e.width-2, e.height-2, 18, self.color, COLORS["border"])


class Action(Frame):
    """Rounded border around a real Tk button so Tab and Space still work."""
    def __init__(self, parent, text, command, secondary=False, compact=False,
                 accent=None, glyph=None):
        base = parent["bg"]
        super().__init__(parent, bg=base)
        self.normal = "#1c1c1c" if accent else (COLORS["card_alt"] if secondary else "#d82030")
        self.ink = accent or "#ffffff"
        self.hover = "#3b1d20" if accent else ("#373737" if secondary else "#f52d3d")
        self.edge = "#414141" if secondary else ""
        self.job = None
        self.tone = self.normal
        self.surface = Canvas(self, bg=base, bd=0, highlightthickness=0)
        self.surface.place(relwidth=1, relheight=1)
        center = self.center = Frame(self, bg=self.normal, cursor="hand2")
        center.pack(expand=True, padx=13, pady=4 if compact else 7)
        self.glyph = None
        if glyph:
            self.glyph = Canvas(center, width=22, height=22, bd=0,
                                highlightthickness=0, bg=self.normal, cursor="hand2")
            self.glyph.pack(side=LEFT if glyph == "links" else RIGHT,
                            padx=(0, 7) if glyph=="links" else (8, 0))
            icon(self.glyph, glyph, 11, 11, SIGNAL if accent else self.ink, .9)
        self.pressed = False
        self.button = Button(center, text=text, command=command, font=mono(12 if compact else 13, True),
                             bg=self.normal, fg=self.ink, activebackground=self.hover,
                             activeforeground=self.ink, disabledforeground=MUTED, relief="flat",
                             default="disabled", takefocus=True, bd=0, padx=0, pady=3,
                             highlightthickness=0, cursor="hand2")
        self.button.pack(side=LEFT)
        self.button.bind("<Return>", lambda e: self.invoke())
        self.button.bind("<FocusIn>", self._draw)
        self.bind("<Destroy>", self._cleanup)
        self.button.bind("<FocusOut>", self._draw)
        self.bind("<Configure>", self._draw)
        for widget in (self, self.surface, center, self.glyph, self.button):
            if widget is None:
                continue
            widget.bind("<Enter>", lambda e: self._fade(self.hover))
            widget.bind("<Leave>", self._leave)
            if widget is not self.button:
                widget.bind("<ButtonPress-1>", self._press)
                widget.bind("<ButtonRelease-1>", self._release)

    def _cleanup(self, event):
        if self.job:
            self.after_cancel(self.job)
            self.job = None

    def invoke(self):
        return self.button.invoke()

    def _press(self, event):
        self.pressed = self.button["state"] != "disabled"

    def _release(self, event):
        pressed, self.pressed = self.pressed, False
        if pressed and self._inside(event):
            self.invoke()

    def _inside(self, e):
        return (0 <= e.x_root-self.winfo_rootx() < self.winfo_width()
                and 0 <= e.y_root-self.winfo_rooty() < self.winfo_height())

    def _leave(self, event):
        if not self._inside(event):
            self._fade(self.normal)

    def _draw(self, _event=None):
        self.surface.delete("all")
        focused = self.focus_get() == self.button
        rounded(self.surface, 1, 1, self.winfo_width()-2, self.winfo_height()-2, 10,
                self.tone, INK if focused else self.edge, width=2 if focused else 1)
        self.button.configure(bg=self.tone, activebackground=self.tone)
        self.center.configure(bg=self.tone)
        if self.glyph:
            self.glyph.configure(bg=self.tone)

    def _fade(self, target):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.button["state"] == "disabled":
            target = COLORS["card_alt"]
        if target == self.tone:
            return
        start = self.tone
        started = time.monotonic()

        def frame():
            t = min(1, (time.monotonic()-started) / .13)
            self.tone = mix(start, target, 1 - (1-t)**3)
            self._draw()
            self.job = self.after(16, frame) if t < 1 else None

        frame()

    def configure(self, **kw):
        self.button.configure(**kw)
        if "state" in kw:
            self._fade(self.normal)
            self.button.configure(cursor="arrow" if kw["state"] == "disabled" else "hand2")




PLANNED = {'SV FE + SV FM + ACS Belkart (2 работы)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении '
                                           'плановых технологических работ:\n'
                                           '\n'
                                           '1. {DATE} в период времени с 03:00 до 06:30 будут проводиться работы на '
                                           'программно-технических комплексах (далее – ПТК) SV FE и SV FM.\n'
                                           '\n'
                                           'Во время проведения работ планируются краткосрочные перерывы в обслуживании '
                                           'держателей карт банков, пользующихся услугами Центра, в сети организаций торговли '
                                           '(сервиса), пунктов выдачи наличных, устройств самообслуживания, банкоматов, '
                                           'обслуживаемых банками, подключенными к ПТК Центра. Также в указанный период возможны '
                                           'перебои в работе сервисов банков при взаимодействии с ПТК Центра.\n'
                                           '\n'
                                           '2. {DATE} в период времени с 04:00 до 06:30 будут проводиться работы на '
                                           'программно-техническом комплексе (далее – ПТК) ACS Belkart. В указанный период '
                                           'планируются перерывы в предоставлении сервисов дополнительной авторизации по '
                                           'платежным карточкам ПС Белкарт.\n'
                                           '\n'
                                           'Приносим извинения за возможные неудобства в работе и просим довести данную '
                                           'информацию до сведения заинтересованных лиц.',
 'SV FE + SV FM': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о том, что {DATE} в период времени с 03:00 '
                  'до 06:30 будут проводиться плановые технологические работы на программно-технических комплексах (далее – ПТК) '
                  'SV FE и SV FM.\n'
                  '\n'
                  'Во время проведения работ планируются краткосрочные перерывы в обслуживании держателей карт банков, '
                  'пользующихся услугами Центра, в сети организаций торговли (сервиса), пунктов выдачи наличных, устройств '
                  'самообслуживания, банкоматов, обслуживаемых банками, подключенными к программно-техническому комплексу '
                  'Центра. Также в указанный период возможны перебои в работе сервисов банков при взаимодействии с ПТК Центра.\n'
                  '\n'
                  'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
                  'заинтересованных лиц.',
 'SV FE': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении плановых технологических работ.\n'
          '\n'
          '{DATE} в период времени с 03:00 до 06:30 будут проводиться работы на программно-техническом комплексе (далее – ПТК) '
          'SV FE.\n'
          '\n'
          'Во время проведения работ планируются краткосрочные перерывы в обслуживании держателей карт банков, пользующихся '
          'услугами Центра, в сети организаций торговли (сервиса), пунктов выдачи наличных, устройств самообслуживания, '
          'банкоматов, обслуживаемых банками, подключенными к программно-техническому комплексу Центра.\n'
          '\n'
          'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения заинтересованных '
          'лиц.',
 'Kubernetes (множество сервисов)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении плановых '
                                    'технологических работ {DATE} в период времени с 00:00 до 06:30 на программно-техническом '
                                    'комплексе, предназначенном для автоматизации развертывания, масштабирования и управления '
                                    'контейнеризированными приложениями (Kubernetes).\n'
                                    '\n'
                                    'При проведении работ в указанный период времени возможны краткосрочные перерывы в '
                                    'предоставлении следующих сервисов:\n'
                                    '\n'
                                    '- обработка авторизационных запросов от терминального оборудования Банка, '
                                    'взаимодействующего с Центром по протоколу «POS-concentrator 2.0»;\n'
                                    '- проведение авторизаций по токенизированным картам платёжной системы БЕЛКАРТ, а также их '
                                    'токенизация и просмотр истории платежей;\n'
                                    '- предоставление премиальных услуг в РУП «Национальный аэропорт Минск», а также услуг '
                                    'премиальной программы Белкарт на территории РФ;\n'
                                    '- формирование и передача sms- и push-уведомлений;\n'
                                    '- обслуживание клиентов Банка в рамках сервиса «Система мгновенных платежей» (СМП);\n'
                                    '- предоставление доступа к сервису «Личный кабинет банка»;\n'
                                    '- предоставление сервисов, работающих по протоколу NIS 2.0.\n'
                                    '\n'
                                    'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                                    'сведения заинтересованных лиц.',
 'Сетевое оборудование (PCI DSS)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует, что {DATE} в период '
                                   'времени с 00:00 до 06:30 будут проводиться работы по обновлению программного обеспечения на '
                                   'сетевом оборудовании Центра. Работы вызваны необходимостью соблюдения требований стандартов '
                                   'безопасности PCI DSS. Во время выполнения работ планируются краткосрочные перерывы в '
                                   'предоставлении сервисов со стороны Центра.\n'
                                   '\n'
                                   'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                                   'сведения заинтересованных лиц.',
 'Белкарт (короткий текст)': 'ОАО «Банковский процессинговый центр» сообщает о плановых технологических работах на '
                             'программно-техническом комплексе Белкарт, которые пройдут {DATE} с 03:00 до 06:00.\n'
                             '\n'
                             'Мы делаем всё возможное, чтобы работы прошли незаметно, однако в этот период не исключены '
                             'кратковременные перерывы в обслуживании карточек платежной системы Белкарт.\n'
                             '\n'
                             'Приносим извинения за возможные неудобства и благодарим за ваше понимание.',
 'Сеть передачи данных': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует, что {DATE} с 02:00 до 06:30 будет '
                         'проводить плановые технологические работы на оборудовании сети передачи данных Центра.\n'
                         '\n'
                         'Во время выполнения работ возможны кратковременные прерывания в обслуживании держателей карт банков, '
                         'пользующихся услугами Центра, а также в сети организаций торговли (сервиса), пунктов выдачи наличных, '
                         'устройств самообслуживания, банкоматов, обслуживаемых банками, подключенными к программно-техническим '
                         'комплексам (далее – ПТК) Центра.\n'
                         '\n'
                         'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
                         'заинтересованных лиц.',
 'Белкарт Pay (токенизация)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении плановых '
                              'технологических работ {DATE} в период времени с 02:00 до 04:00 на аппаратно-программном комплексе '
                              'Центра.\n'
                              '\n'
                              'В указанный период времени возможны краткосрочные перерывы в проведении операций по '
                              'токенизированным картам платёжной системы БЕЛКАРТ, а также их токенизация и просмотр истории '
                              'платежей в мобильном приложении Белкарт Pay.\n'
                              '\n'
                              'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                              'сведения заинтересованных лиц.'}

URGENT = {'SV FE + SV FM + SV ACS МПС': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных '
                               'технологических работ {DATE}.\n'
                               '\n'
                               'В указанную дату в период с 03:00 до 06:30 будут проводиться работы на программно-технических '
                               'комплексах (далее – ПТК) SV FE, SV FM и SV ACS МПС (сервер дополнительной аутентификации для '
                               'карт МПС).\n'
                               '\n'
                               'Во время проведения работ планируются краткосрочные перерывы в обслуживании держателей карт '
                               'банков, пользующихся услугами Центра, в сети организаций торговли (сервиса), пунктов выдачи '
                               'наличных, устройств самообслуживания, банкоматов, обслуживаемых банками, подключенными к ПТК '
                               'Центра. Также в указанный период возможны перебои в работе сервиса по дополнительной '
                               'аутентификации держателей пластиковых карт МПС при совершении операций в сети интернет и других '
                               'сервисов банков при взаимодействии с ПТК Центра.\n'
                               '\n'
                               'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                               'сведения заинтересованных лиц.',
 'Mobiteen': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных технологических работ.\n'
             '\n'
             '{DATE} в период времени с 07:00 до 08:00 будут проводиться работы на программно-техническом комплексе (далее – '
             'ПТК) Mobiteen. Во время проведения работ планируются краткосрочные перерывы в предоставлении сервисов Мобильного '
             'приложения для управления детскими банковскими платежными карточками Белкарт.\n'
             '\n'
             'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
             'заинтересованных лиц.',
 'SVBO ASB (короткие)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных технологических '
                        'работ {DATE}. В указанную дату в период с 23:00 до 23:30 будут проводиться работы на '
                        'программно-техническом комплексе (далее – ПТК) SVBO ASB. При проведении работ возможны кратковременные '
                        'прерывания в предоставлении сервисов ПТК SVBO ASB, выраженные в отказе в подключении через GUI и '
                        'предоставлении сервисов посредством APIGate.\n'
                        '\n'
                        'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
                        'заинтересованных лиц.',
 'SV-ACS + SV-3DS (eCommerce)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных '
                                'технологических работ.\n'
                                '{DATE} в период с 03:00 до 03:30 будут проводиться работы на программно-технических комплексах '
                                'SV-ACS и SV-3DS. В указанный период планируются перерывы в обработке авторизационных запросов с '
                                'использованием технологий eCommerce.\n'
                                '\n'
                                'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                                'сведения заинтересованных лиц.',
 'SVBO ASB + SV APIGate': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных '
                          'технологических работ {DATE} в период с 23:00 до 23:59 на ПТК SVBO ASB и SV APIGate. При проведении '
                          'работ планируются перерывы в предоставлении сервисов ПТК SVBO ASB, выраженные в отказе в подключении '
                          'через GUI и предоставлении сервисов посредством APIGate.\n'
                          '\n'
                          'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
                          'заинтересованных лиц.',
 'SV-VTS (токенизация VISA)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует о проведении срочных '
                              'технологических работ {DATE} в период с 03:00 до 03:30 на программно-техническом комплексе (далее '
                              '– ПТК) SV-VTS. В указанный период планируются перерывы в предоставлении сервисов токенизации и '
                              'оплаты по токенизированным карточкам международной платёжной системы VISA.\n'
                              '\n'
                              'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до '
                              'сведения заинтересованных лиц.',
 'SVBO ASB (обновления)': 'ОАО «Банковский процессинговый центр» (далее – Центр) информирует, что {DATE} в период времени с '
                          '23:00 до 23:59 будут проводиться срочные технологические работы по установке обновлений на модуль '
                          'SVBO ASB.\n'
                          'В указанный промежуток времени будет наблюдаться неработоспособность модуля SVBO ASB и невозможность '
                          'предоставления сервисов со стороны модуля посредством APIGate.\n'
                          '\n'
                          'Приносим извинения за возможные неудобства в работе и просим довести данную информацию до сведения '
                          'заинтересованных лиц.'}

ADMIN = ['1) Зайцева И.В. (+375 29 664-47-76)',
 '2) Жилевич О.Н. (+375 29 501-33-82)',
 '3) Пищако М.Р. (+375 29 203-14-82)',
 '4) Калеев В.А. (+375 29 608-34-91) - нач. отдела']

DRIVE = '\\\\lia.npc.by\\tech\\WFS\\Files\\Drive_L'

WATCH_CORE_HASH = 'd46a50ba46f652bb9fe544063895318a6a5d02b1bc338a2197dc8b57e3876f52'
# BEGIN ATM WATCH 5.1
"""ATM Watch 5.1 / Engineer_RedEye • Windows x64, Python 3.14, стандартная библиотека."""
import ctypes as C
import csv, multiprocessing as mp, re, sys, time, uuid, os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

P,I,U,S=C.c_void_p,C.c_int32,C.c_uint32,C.c_uint16
GUID=C.c_ubyte*16

def guid(value):
    return GUID.from_buffer_copy(uuid.UUID(value).bytes_le)

class TypeHead(C.Structure):
    _fields_=[('iid',GUID),('locale',U),('reserved',U),('ctor',I),('dtor',I),
              ('schema',P),('size',U),('kind',I),('n',S)]

class FuncHead(C.Structure):
    _fields_=[('member',I),('codes',P),('params',P),('kind',I),('invoke',I),
              ('convention',I),('n',S),('optional',S),('offset',S)]

class Variant(C.Structure):
    _fields_=[('vt',S),('pad',S*3),('value',C.c_longlong),('extra',C.c_longlong)]

def check(hr):
    if hr<0:
        raise RuntimeError('Windows UI Automation • 0x%08X'%(hr & 0xffffffff))

class Com:
    def __init__(self,p):
        self.p=p.value if isinstance(p,P) else p
        if not self.p:raise RuntimeError('Windows не вернула запрошенный элемент.')
        self.v=C.cast(self.p,C.POINTER(C.POINTER(P))).contents
    def __del__(self):
        if getattr(self,'p',None):
            self.call(2,U,())
            self.p=None
    def call(self,index,ret,sig,*args):
        return C.WINFUNCTYPE(ret,P,*sig)(self.v[index])(self.p,*args)
    def out(self,index,sig=(),args=(),typ=P):
        res=typ()
        check(self.call(index,I,sig+(P,),*args,C.byref(res)))
        return res

def bstr(ptr):
    if not ptr.value:return ''
    try:return C.wstring_at(ptr)
    finally:oleaut.SysFreeString(ptr)

def load_interfaces():
    # Resolve the installed Windows SDK interface layout from its type library.
    needed={'IUIAutomation','IUIAutomationElement','IUIAutomationElementArray',
            'IUIAutomationInvokePattern','IUIAutomationTogglePattern','IUIAutomationGridPattern',
            'IUIAutomationSelectionItemPattern','IUIAutomationSelectionPattern'}
    dll=str(Path(os.environ['SystemRoot'])/'System32'/'UIAutomationCore.dll')
    p=P()
    oleaut.LoadTypeLibEx.argtypes=(C.c_wchar_p,I,P)
    check(oleaut.LoadTypeLibEx(dll,2,C.byref(p)))
    lib=Com(p)
    found={}
    for j in range(lib.call(3,U,())):
        title=P()
        check(lib.call(9,I,(I,P,P,P,P),j,C.byref(title),None,None,None))
        name=bstr(title)
        if name not in needed:continue
        info=Com(lib.out(4,(U,),(j,)))
        attr=info.out(3)
        try:
            head=TypeHead.from_address(attr.value)
            iid=GUID.from_buffer_copy(head.iid)
            count=head.n
        finally:info.call(19,None,(P,),attr)
        funcs={}
        if count>512:raise RuntimeError('Неожиданный формат системной библиотеки.')
        for k in range(count):
            ptr=info.out(5,(U,),(k,))
            try:
                desc=FuncHead.from_address(ptr.value)
                length=U()
                title=P()
                check(info.call(7,I,(I,P,U,P),desc.member,C.byref(title),1,C.byref(length)))
                method=bstr(title)
                if desc.invoke in (1,2):
                    funcs[method.removeprefix('get_')]=(desc.offset//C.sizeof(P),desc.n)
            finally:info.call(20,None,(P,),ptr)
        found[name]=(iid,funcs)
    if needed-found.keys():raise RuntimeError('Недоступен интерфейс '+sorted(needed-found.keys())[0])
    return found

class Node(Com):
    def __init__(self,ptr,kind='Element'):
        super().__init__(ptr)
        self.kind=kind
        self.methods=interfaces['IUIAutomation'+kind][1]
    def get(self,name,*args,typ=P):
        entry=self.methods.get(name)
        if not entry:raise RuntimeError('В Windows отсутствует метод '+self.kind+'.'+name)
        idx,n=entry
        if idx<3 or n!=len(args)+int(typ is not None):
            raise RuntimeError('Не совпала сигнатура '+self.kind+'.'+name)
        sig=tuple(type(a) for a in args)
        if typ is None:
            check(self.call(idx,I,sig,*args))
            return
        return self.out(idx,sig,args,typ)
    def num(self,name):
        return self.get(name,typ=I).value
    def text(self):
        return ' '.join(bstr(self.get('CurrentName')).split())
    def pattern(self,name):
        ids={'Invoke':10000,'Selection':10001,'Grid':10006,'SelectionItem':10010,'Toggle':10015}
        kind=name+'Pattern'
        iid=interfaces['IUIAutomation'+kind][0]
        p=self.get('GetCurrentPatternAs',I(ids[name]),P(C.addressof(iid)))
        if not p.value:raise RuntimeError('Firefox не предоставляет '+name+'.')
        return Node(p,kind)
    def find(self,control):
        variant=Variant(vt=3,value=control)
        cond=Com(api.get('CreatePropertyCondition',I(30003),variant))
        arr=Node(self.get('FindAll',I(4),P(cond.p)),'ElementArray')
        return [Node(arr.get('GetElement',I(i))) for i in range(arr.num('Length'))]
    def content(self):
        txt=self.text()
        if txt:return txt
        for kind in (50020,50005):
            items=self.find(kind)
            if items:return ' '.join(x.text() for x in items).strip()
        return ''

def start_api():
    global api,interfaces,oleaut
    oleaut=C.WinDLL('oleaut32')
    oleaut.SysFreeString.argtypes=[P]
    oleaut.SysFreeString.restype=None
    interfaces=load_interfaces()
    client=guid('ff48dba4-60ef-4201-aa87-54103eef594e')
    iid=interfaces['IUIAutomation'][0]
    ptr=P()
    ole.CoCreateInstance.argtypes=(P,P,U,P,P)
    check(ole.CoCreateInstance(C.byref(client),None,1,C.byref(iid),C.byref(ptr)))
    api=Node(ptr,'')
    if api.methods.get('CreatePropertyCondition')!=(23,3):
        raise RuntimeError('Системная библиотека UI Automation отличается от ожидаемой.')

def windows():
    user=C.WinDLL('user32')
    kernel=C.WinDLL('kernel32')
    user.IsWindowVisible.argtypes=(P,)
    user.GetClassNameW.argtypes=(P,C.c_wchar_p,I)
    user.GetWindowThreadProcessId.argtypes=(P,P)
    kernel.OpenProcess.restype=P
    kernel.QueryFullProcessImageNameW.argtypes=(P,U,C.c_wchar_p,P)
    kernel.CloseHandle.argtypes=(P,)
    handles=[]
    @C.WINFUNCTYPE(I,P,P)
    def visit(hwnd,_):
        buf=C.create_unicode_buffer(1024)
        if user.IsWindowVisible(hwnd) and user.GetClassNameW(hwnd,buf,len(buf)) and buf.value=='MozillaWindowClass':
            pid=U()
            user.GetWindowThreadProcessId(hwnd,C.byref(pid))
            h=kernel.OpenProcess(0x1000,0,pid)
            if h:
                try:
                    size=U(len(buf))
                    if kernel.QueryFullProcessImageNameW(h,0,buf,C.byref(size)) and Path(buf.value).name.lower()=='firefox.exe':
                        handles.append(hwnd)
                finally:kernel.CloseHandle(h)
        return 1
    user.EnumWindows(visit,None)
    return handles

def unique(nodes,label):
    if len(nodes)!=1:
        raise RuntimeError(f'Элемент «{label}» — найдено {len(nodes)}. Нужен один.')
    return nodes[0]

def named(nodes,label):
    return unique([n for n in nodes if n.text().casefold()==label.casefold()],label)

def locate():
    handles=windows()
    if not handles:raise RuntimeError('Не видно окна Firefox. Откройте его в этом же сеансе Windows.')
    docs=[]
    for hwnd in handles:
        win=Node(api.get('ElementFromHandle',P(hwnd)))
        for d in win.find(50030):
            opts={e.text().upper() for e in d.find(50007)}
            if 'BR100 GRG' in opts:
                docs.append((len(opts.intersection(GROUPS)),hwnd,d))
    if not docs:raise RuntimeError('Firefox найден. Не видно списка с BR100 GRG. Откройте вкладку мониторинга и раскройте фильтры.')
    count,hwnd,d=unique(docs,'документ Firefox с группами')
    if count!=len(GROUPS):raise RuntimeError(f'Windows видит только {count}/{len(GROUPS)} групп. Поиск не запускался.')
    return hwnd,d

def label(e):
    s=re.sub(r'[\u00ad\u200b-\u200f\ufeff]','',e.text()).casefold()
    return ' '.join(s.replace('ё','е').split()).strip(' :*….')

OPEN={'открыт','открытые','открыто','open','открыт, open','открыт (open)'}
OTHER={'закрыт','закрытые','не работает','неизвестный','картридер','модуль шифрования',
       'печать журнала','печать чеков','кассеты диспенсера'}

def box_state(box):
    return box.pattern('Toggle').num('CurrentToggleState')

def options_panel(d):
    filters={}
    for e in d.find(50002):
        key=label(e)
        if key in OPEN:key='открыт'
        if key in OTHER or key in ('открыт','диспенсер'):
            filters.setdefault(key,[]).append(e)
    return filters

def check_status(boxes,required=False):
    for name in OTHER:
        for e in boxes.get(name,[]):
            if box_state(e)!=0:raise RuntimeError('Уберите лишний фильтр «'+name+'».')
    opened=boxes.get('открыт',[])
    if not opened:
        if required:raise RuntimeError('Статус «Открыт» не виден. Раскройте дополнительные фильтры.')
        return False
    if box_state(unique(opened,'Открыт'))!=1:
        raise RuntimeError('Статус «Открыт» не выбран. Отметьте его в SmartVista.')
    return True

def group_selected(d,g):
    item=named(d.find(50007),g).pattern('SelectionItem')
    if not item.num('CurrentIsSelected'):raise RuntimeError('SmartVista не подтвердила выбор '+g+'.')
    container=Node(item.get('CurrentSelectionContainer'))
    selection=Node(container.pattern('Selection').get('GetCurrentSelection'),'ElementArray')
    if selection.num('Length')!=1:raise RuntimeError('В списке выбрано несколько групп.')

def fresh_doc(hwnd):
    win=Node(api.get('ElementFromHandle',P(hwnd)))
    docs=[d for d in win.find(50030) if set(GROUPS)<={e.text().upper() for e in d.find(50007)}]
    return unique(docs,'мониторинг в исходном окне Firefox')

class Page:
    def __init__(self,hwnd,d):
        self.hwnd=hwnd
        self.d=d
        self.auto_expand=False
        self.checked=False
        self.row_check=False
    def retry(self,where,read,attempts=8):
        reason='Страница обновляется.'
        for attempt in range(attempts):
            try:
                if attempt in (2,5):self.d=fresh_doc(self.hwnd)
                return read(self.d)
            except RuntimeError as exc:
                reason=str(exc)
                if attempt+1<attempts:time.sleep(.45)
        raise RuntimeError(where+' — '+reason)
    def panel(self,where,initial=False):
        expanded=False
        hidden=0
        def get(d):
            nonlocal expanded,hidden
            boxes=options_panel(d)
            if not boxes.get('диспенсер') and not boxes.get('открыт'):
                hidden+=1
                if hidden>=2 and not expanded and (not initial or self.auto_expand):
                    controls=[e for e in d.find(50000)+d.find(50005)
                        if re.sub(r'^[+›»▷▶▼\s]+|[+›»▷▶▼\s]+$','',label(e)) in ('дополнительные фильтры','показать дополнительные фильтры','доп. фильтры')]
                    if len(controls)==1 and controls[0].num('CurrentIsEnabled'):
                        expanded=True
                        controls[0].pattern('Invoke').get('Invoke',typ=None)
                raise RuntimeError('Панель фильтров скрыта. Нужна кнопка «Дополнительные фильтры».')
            visible=check_status(boxes,required=initial or not self.checked)
            if visible:
                self.checked=True
                self.status_box=boxes['открыт'][0]
            disp=unique(boxes.get('диспенсер',[]),'Диспенсер')
            return disp,visible
        return self.retry(where,get)
    def prepare(self,g,disp):
        if not disp:
            item=self.retry('Список групп',lambda d:named(d.find(50007),g).pattern('SelectionItem'))
            item.get('Select',typ=None)
            time.sleep(.45)
        self.retry('После выбора группы',lambda d:group_selected(d,g))
        box,_=self.panel('После выбора группы')
        state=box_state(box)
        if state not in (0,1):raise RuntimeError('Неопределённое состояние фильтра «Диспенсер».')
        if state!=int(disp):
            box.pattern('Toggle').get('Toggle',typ=None)
            time.sleep(.4)
        def ready(d):
            group_selected(d,g)
            boxes=options_panel(d)
            visible=check_status(boxes)
            target=unique(boxes.get('диспенсер',[]),'Диспенсер')
            if box_state(target)!=int(disp):raise RuntimeError('Не применился фильтр «Диспенсер».')
            btn=named(d.find(50000),'Поиск')
            if not btn.num('CurrentIsEnabled'):raise RuntimeError('Кнопка «Поиск» недоступна.')
            if not visible and getattr(self,'status_box',None) is not None:
                try:
                    if label(self.status_box) in OPEN and box_state(self.status_box)==1:
                        visible=True
                except RuntimeError:pass
            self.row_check=not visible
            return btn
        return self.retry('Перед поиском',ready)
    def read_result(self,g,disp):
        d=self.d
        group_selected(d,g)
        boxes=options_panel(d)
        visible=check_status(boxes)
        if boxes.get('диспенсер') and box_state(unique(boxes['диспенсер'],'Диспенсер'))!=int(disp):
            raise RuntimeError('После поиска изменился фильтр «Диспенсер».')
        # The panel may be collapsed after submission. Do not toggle status or
        # require its label to appear again when the query was already verified.
        return snapshot(d,not disp,self.row_check and not visible)

def is_open(s):
    return re.sub(r'\s+',' ',s.casefold().strip(' []()')).strip() in OPEN


def money(raw):
    s=' '.join(str(raw).replace('\u200b','').split())
    s=re.sub(r'\[\s*Средняя скорость[^\]]*\]', ' ',s,flags=re.I)
    s=re.sub(r'^\s*Средняя скорость[^\]]*?за последние\s+\d+\s+дн(?:ей|я)\s*[:;]?\s*','',s,flags=re.I)
    s=re.sub(r'\s*Средняя скорость.*?за последние\s+\d+\s+дн(?:ей|я)\s*$','',s,flags=re.I)
    s=re.sub(r'(?i)\bBYN\b','',s).strip(" []():ℹⓘ")
    s=re.sub(r"(?<=\d)\s*['’‘ʼ′`´]\s*(?=\d)","'",s)
    if re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:[ '][0-9]{3})+)[.,][0-9]{2}",s):
        s=s.replace("'","").replace(' ','').replace(',','.')
        if s=='0.00' or re.search('[1-9]',s):return s
    return ''

def read_byn(cell):
    if not cell:return ''
    raw=cell.content()
    normal=money(raw)
    if normal:return normal
    if not hasattr(cell,'find'):return raw
    parts=[n.text() for n in cell.find(50020)]
    parts=[p for p in parts if p.strip()]
    joined=' '.join(parts)
    normal=money(joined)
    if normal and (not raw or not re.search(r'\d',str(raw)) or re.fullmatch(r'\[Средняя скорость[^\]]*\]',raw,re.I)):
        return normal
    if not raw and not parts:
        return ''
    return 'неясно'


def table_data(grid,amounts,require_status=False):
    nr=grid.num('CurrentRowCount')
    nc=grid.num('CurrentColumnCount')
    if not (1<=nc<=180 and 1<=nr<=5000):return
    def cell(r,c):
        ptr=grid.get('GetItem',I(r),I(c))
        return Node(ptr) if ptr.value else None
    tid=byn=total=anchor=None
    for r in range(min(nr,5)):
        for j in range(nc):
            item=cell(r,j)
            if item is None:continue
            s=item.content().upper()
            match=re.search(r'ВЫБРАНО\s*:?\s*(\d+)\s*(?:ATM|АТМ)',s)
            if match:
                total=int(match[1])
                anchor=item
            key=re.sub(r'[\s()▲▼↕]','',s)
            if key in ('TIDPID','TID'):tid=j
            if key=='BYNТЕКУЩЕЕ':byn=j
        if tid is not None and (not amounts or byn is not None):break
    else:return
    if amounts and byn<=tid:raise RuntimeError('Не совпадает порядок столбцов.')
    rows={}
    for line in range(r+1,nr):
        entry=cell(line,tid)
        if not entry:continue
        m=re.fullmatch(r'(ATM[0-9]+)(?:\s*\(\s*[0-9]+\s*\))?',entry.content().upper())
        if not m:continue
        if require_status:
            statuses=[]
            for k in range(tid):
                status=cell(line,k)
                if status:statuses.append(status.content())
            if not any(is_open(t) for t in statuses):
                raise RuntimeError('Статус не виден ни в фильтрах, ни в строке таблицы. Строки не добавлены.')
        num=m[1]
        if num in rows:raise RuntimeError('Повтор TID в таблице.')
        if not rows:anchor=entry
        value=cell(line,byn) if amounts else None
        rows[num]=read_byn(value)
    return rows,total,anchor

class NoResultShape(RuntimeError):
    """No unambiguous count or result rows on this page."""

def no_grid(d,amounts,require_status):
    counts=[]
    notices=[]
    links={}
    for el in d.find(50005):
        m=re.fullmatch(r'(ATM[0-9]+)(?:\s*\(\s*[0-9]+\s*\))?',el.text().upper())
        if m:
            if m[1] in links:raise NoResultShape('Номер встречается несколько раз.')
            links[m[1]]=el
    for el in d.find(50020)+d.find(50034):
        name=label(el)
        m=re.fullmatch(r'(?:выбрано|найдено)\s*:?\s*(\d+)\s*(?:atm|атм|банкоматов)',name)
        if m:counts.append((int(m[1]),el))
        if name in ('банкоматы не найдены','банкоматы отсутствуют','нет банкоматов',
                    'по заданным критериям банкоматы не найдены','не найдено ни одного банкомата',
                    'по вашему запросу ничего не найдено','нет данных для отображения',
                    'нет записей для отображения','no records found','no data available in table'):
            notices.append(el)
    if len({c for c,_ in counts})>1:raise NoResultShape('Противоречивые счётчики выдачи.')
    n=counts[0][0] if counts else None
    if not links and (n==0 or (n is None and notices)):
        return {},(counts[0][1] if counts else notices[0])
    if not amounts and not require_status and links and n==len(links) and not notices:
        return dict.fromkeys(links,''),next(iter(links.values()))
    if not amounts:
        raise NoResultShape('Нет подтверждённого списка TID или явного признака пустой выдачи.')
    if not links and n is None:raise NoResultShape('Нет таблицы и подтверждения пустой выдачи.')
    raise RuntimeError('Не удалось прочитать столбцы TID (PID) и BYN (текущее).')


def snapshot(d,amounts,require_status=False):
    candidates=[]
    tables=d.find(50036)+d.find(50028)
    for el in tables:
        try:grid=el.pattern('Grid')
        except RuntimeError:continue
        data=table_data(grid,amounts,require_status)
        if data is not None:candidates.append(data)
    if not candidates:return no_grid(d,amounts,require_status)
    rows,total,anchor=unique(candidates,'таблица банкоматов')
    if total is None:
        counters=[]
        for el in d.find(50020):
            m=re.search(r'ВЫБРАНО\s*:?\s*(\d+)\s*(?:ATM|АТМ)',el.text().upper())
            if m:counters.append((int(m[1]),el))
        if not counters and not rows:return no_grid(d,amounts,require_status)
        if not counters and not amounts:raise NoResultShape('Не виден счётчик выборки диспенсера.')
        total,counter=unique(counters,'счётчик Выбрано … ATM')
        if anchor is None:anchor=counter
    if total!=len(rows):raise RuntimeError(f'В SmartVista {total} ATM, прочитано {len(rows)}. Неполная таблица.')
    return rows,anchor

def changed(old,new):
    if old[0].keys()!=new[0].keys():return True
    try:return not api.get('CompareElements',P(old[1].p),P(new[1].p),typ=I).value
    except RuntimeError as exc:
        if '80040201' in str(exc):return True
        raise

def search(page,g,disp,old):
    button=page.prepare(g,disp)
    old_doc=page.d
    if label(button)!='поиск':raise RuntimeError('Подпись кнопки поиска изменилась.')
    button.pattern('Invoke').get('Invoke',typ=None)
    time.sleep(1.3)
    deadline=time.monotonic()+24
    reason='Не удалось подтвердить обновление таблицы.'
    errors=0
    empty_reads=0
    while time.monotonic()<deadline:
        try:
            page.d=fresh_doc(page.hwnd)
            a=page.read_result(g,disp)
            if changed(old,a) or changed(({},old_doc),({},page.d)):

                time.sleep(.85 if a[0] else 1.5)
                page.d=fresh_doc(page.hwnd)
                b=page.read_result(g,disp)
                if a[0]==b[0]:return b
            reason='Строки совпали с предыдущей выдачей. Обновление таблицы не подтверждено.'
        except NoResultShape as exc:
            empty_reads+=1
            reason=str(exc)
            if empty_reads>=5:raise
        except RuntimeError as exc:
            errors+=1
            reason=str(exc)
            if errors in (2,5,9):
                try:page.d=fresh_doc(page.hwnd)
                except RuntimeError:pass
        time.sleep(.6)
    raise RuntimeError('После нажатия «Поиск» — '+reason)

GROUPS = [f'BR{n} {model}' for n in (100,200,300,400,500,700)
          for model in ('GRG','NCR','WIN')]
GROUPS += ["BR795 DIEBOLD", "BR795 GRG", "BR795 NCR", "BR795 WIN", "BR795 WIN RCY"]
HEAD = ('Группа','Банкомат','Причина')

def analyse(g, opened, down, seen):
    if g not in GROUPS or not isinstance(opened,dict) or not isinstance(down,list):
        raise ValueError('Неожиданный формат ответа Windows.')
    if seen.intersection(opened):
        raise ValueError('Один TID попал в разные группы. Проверьте применение фильтров.')
    if not set(down).issubset(opened):
        raise ValueError('Результаты двух поисков расходятся. Состав открытых ATM изменился.')
    rows,unknown=[],0
    for tid,raw in sorted(opened.items()):
        if not re.fullmatch(r'ATM[0-9]+',tid):
            raise ValueError('Не распознан номер терминала.')
        amount=money(raw)
        reasons=[]
        if tid in down:
            reasons.append('Dispenser Down')
        if re.fullmatch(r'0[.,]00',amount):
            reasons.append('BYN 0.00 (нет денег)')
        elif not amount:
            unknown+=1
        if reasons:
            rows.append((g,tid,' + '.join(reasons)))
    return rows,unknown

def scan(mode,emit):
    emit('status','Ищу вкладку мониторинга…')
    hwnd,doc=locate()
    page=Page(hwnd,doc)
    emit('status','Проверяю выбранный статус «Открыт» и фильтр «Диспенсер»…')
    page.auto_expand=mode=='scan'
    page.panel('Перед началом проверки',initial=True)
    named(page.d.find(50000),'Поиск').pattern('Invoke')
    options=page.d.find(50007)
    for g in GROUPS:named(options,g).pattern('SelectionItem')
    if mode=='check':
        emit('ready','Видны 23 группы и фильтры. Чтение выдачи проверяется во время поиска.')
        return
    try:
        previous=snapshot(page.d,False)
    except RuntimeError:
        previous=({},page.d)
    seen=set()
    for g in GROUPS:
        emit('status',g+'   /   BYN (текущее)')
        issue=''
        try:
            current=search(page,g,False,previous)
        except NoResultShape:
            previous=({},page.d)
            emit('group',dict(g=g,opened={},down=[],issue='Нет выдачи BYN'))
            continue
        if seen.intersection(current[0]):
            emit('status',g+'   /   Повтор TID — перепроверяю выдачу')
            time.sleep(1.2)
            try:
                page.d=fresh_doc(page.hwnd)
                check1=page.read_result(g,False)
                time.sleep(.8)
                check2=page.read_result(g,False)
                if check1[0]!=check2[0]:raise RuntimeError('Нестабильная таблица')
                current=check2
            except RuntimeError:
                emit('group',dict(g=g,opened={},down=[],issue='Повтор TID, сверить группу'))
                previous=current
                continue
        opened=current[0]
        down=[]
        previous=current
        if opened:
            emit('status',g+'   /   Диспенсер — только TID')
            try:
                previous=search(page,g,True,current)
                down=list(previous[0])
            except NoResultShape:
                issue='Диспенсер не проверен'
                previous=({},page.d)
        if not set(down).issubset(opened):
            issue='Диспенсер не подтверждён'
            down=[]
        analyse(g,opened,down,set())
        seen.update(opened)
        emit('group',dict(g=g,opened=opened,down=down,issue=issue))
    emit('done','Готово. В списке только Dispenser Down и нулевой остаток BYN. Верните нужные фильтры в Firefox.')

def worker(mode,channel):
    global ole,api
    stage='Загрузка интерфейса доступности Windows'
    def emit(kind,data):
        nonlocal stage
        if kind=='status':stage=data
        channel.send((kind,data))
    try:
        emit('status',stage)
        if C.sizeof(P)!=8:raise RuntimeError('Требуется 64-разрядный Python.')
        ole=C.WinDLL('ole32')
        check(ole.CoInitializeEx(None,0))
        try:
            start_api()
            scan(mode,emit)
        finally:
            api=None
            ole.CoUninitialize()
    except Exception as exc:
        emit('error',stage+'\n'+str(exc))
    finally:
        channel.close()

def reconcile(history):
    owners={}
    for g,opened,down,issue in history:
        for tid in opened:owners.setdefault(tid,[]).append(g)
    repeats={tid:groups for tid,groups in owners.items() if len(groups)>1}
    for g,opened,down,issue in history:
        valid={k:v for k,v in opened.items() if k not in repeats}
        hits,count=analyse(g,valid,[t for t in down if t in valid],set())
        conflicts=sorted(repeats.keys() & opened.keys())
        if conflicts:issue=(issue+'  ' if issue else '')+'Повтор TID × '+str(len(conflicts))
        yield g,hits,count,issue,[(g,t,'Также в '+', '.join(x for x in repeats[t] if x!=g)) for t in conflicts]


# END ATM WATCH 5.1

# Пассивное наблюдение. Здесь нет ввода, команд и вызовов кнопок SmartVista.
def notice_text(s):
    s=' '.join(re.sub(r'[\u200b-\u200f\ufeff]','',s).casefold().split())
    return s.replace('атм','atm').replace('аtm','atm').strip(' .!')

def receipt_id(line):
    """None — другая строка, '' — уведомление без номера, ATM... — указан TID."""
    text=notice_text(line)
    hit=re.fullmatch(r'команда(?:\s+[«"“]?закрыть[»"”]?)?\s+(?:успешно\s+)?отправлена\s+на\s+'
                     r'(?:atm|банкомат)(?:\s*[:№#-]?\s*(?:atm\s*)?([0-9]+))?',text)
    if hit is None:return None
    return 'ATM'+hit[1] if hit[1] else ''

def display_tid(lines,links):
    counts=set()
    for text in lines:
        counts.update(int(x) for x in re.findall(r'\b(?:выбрано|найдено)\s*:?\s*([0-9]+)\s*(?:atm|банкомат(?:ов|а)?)\b',notice_text(text)))
    ids=[]
    for text in links:
        m=re.fullmatch(r'atm([0-9]+)(?:\s*\(\s*[0-9]+\s*\))?',notice_text(text))
        if m:ids.append('ATM'+m[1])
    return ids[0] if len(ids)==1 and counts=={1} else ''

class ReceiptTracker:
    """Сравниваем сообщения до и после отправки, не переносим старое на новый TID."""
    def __init__(self):
        self.last=None
        self.single=''
    def feed(self,lines,links):
        notices={x for text in lines if (x:=receipt_id(text)) is not None}
        current=display_tid(lines,links)
        old,prev=self.last,self.single
        self.last,self.single=notices,current
        if old is None or not notices or not notices.difference(old):return None
        if len(notices)!=1:return ('unclear','')
        tid=next(iter(notices))
        if tid:
            if current and current!=tid:return ('mismatch',tid)
            return ('explicit',tid)
        if current and current==prev:return ('single',current)
        return ('unclear','')

def receive_notifications(emit):
    emit('status','Подключаюсь к открытой вкладке мониторинга Firefox…')
    hwnd,doc=locate()
    edge=ReceiptTracker()
    last_tick=0
    failures=0
    while True:
        try:
            if doc.num('CurrentIsOffscreen'):raise RuntimeError('Вкладка мониторинга скрыта.')
            # Всплывающий текст и строка состояния могут иметь разные роли в Firefox.
            lines=[e.text() for typ in (50020,50017,50034) for e in doc.find(typ)
                   if not e.num('CurrentIsOffscreen')]
            # У таблицы может быть прокрутка, учитываем и другие TID за пределами окна.
            links=[node.text() for node in doc.find(50005)]
            event=edge.feed(lines,links)
        except RuntimeError:
            failures+=1
            if failures>=4:raise RuntimeError('Не удалось прочитать страницу. Проверьте последнюю отправку вручную.')
            edge=ReceiptTracker()
            time.sleep(.35)
            doc=fresh_doc(hwnd)
            continue
        if failures or not last_tick:
            emit('listening',None)
        failures=0
        if event:emit('notice',event)
        now=time.monotonic()
        if now-last_tick>=4:
            emit('pulse',None)
            last_tick=now
        time.sleep(.45)

def pending_receipt(rows,previous,staged,skipped):
    return next((tid for _,tid,_ in rows if tid not in previous and tid not in staged and tid not in skipped),None)

def diagnostic_worker(mode,channel):
    global ole,api
    stage='Загрузка интерфейса доступности Windows'
    def emit(kind,data):
        nonlocal stage
        if kind=='status':stage=data
        channel.send((kind,data))
    try:
        emit('status',stage)
        if C.sizeof(P)!=8:raise RuntimeError('Требуется 64-разрядный Python.')
        ole=C.WinDLL('ole32')
        check(ole.CoInitializeEx(None,0))
        try:
            start_api()
            if mode=='uia':
                desktop=Node(api.get('GetRootElement'))
                if desktop.num('CurrentControlType')<=0:
                    raise RuntimeError('Рабочий стол не ответил.')
                condition=Com(api.get('CreatePropertyCondition',I(30003),Variant(vt=3,value=50030)))
                del desktop,condition
                emit('ready','UI Automation отвечает. Видимых окон Firefox · '+str(len(windows())))
            elif mode==('observe_receipts',):
                receive_notifications(emit)
            elif isinstance(mode,tuple) and mode[0]=='nsd':
                emit('done',nsd_run(mode[1],mode[2],emit))
            elif isinstance(mode,tuple):
                verify_firefox(*mode)
                emit('ready','Проверка Firefox завершена.')
            else:
                raise ValueError('Неизвестная проверка UI Automation.')
        finally:
            api=None
            ole.CoUninitialize()
    except Exception as exc:
        emit('error',stage+'\n'+str(exc))
    finally:
        channel.close()

# Чтение справочников без запуска Excel или макросов.
LIMIT = 128 * 1024 * 1024


def unpack(fmt, buf, pos=0):
    return struct.unpack_from('<'+fmt, buf, pos)[0]


def workbook_stream(raw):
    """Извлекает только поток Workbook из обычного или малого хранилища CFB."""
    if raw[:8] != bytes.fromhex('d0cf11e0a1b11ae1'):
        raise ValueError('Ожидался файл XLS 97–2003. Сохраните книгу как XLSX.')
    size = 1 << unpack('H',raw,30)
    if size not in (512,4096) or unpack('H',raw,32) != 6:
        raise ValueError('Неизвестный формат секторов XLS.')
    count = len(raw)//size-1

    def sector(i):
        if not 0 <= i < count:
            raise ValueError('Неверный сектор XLS.')
        return raw[(i+1)*size:(i+2)*size]

    def words(data):
        return struct.unpack('<%dI' % (len(data)//4),data)

    ids = list(words(raw[76:512]))
    nxt = unpack('I',raw,68)
    visited = set()
    for _ in range(unpack('I',raw,72)):
        if nxt in visited or len(ids)>count+109:
            raise ValueError('Повреждён индекс XLS.')
        visited.add(nxt)
        block = words(sector(nxt))
        ids.extend(block[:-1])
        nxt = block[-1]
    nf = unpack('I',raw,44)
    if nf > len(ids) or nf > count//(size//4)+2:
        raise ValueError('Неверный размер FAT.')
    fat = words(b''.join(sector(i) for i in ids[:nf]))

    def chain(i, index=fat, get=sector):
        seen = set()
        parts = bytearray()
        while i != 0xfffffffe:
            if i in seen or i>=len(index) or len(parts)>LIMIT:
                raise ValueError('Неверная цепочка секторов.')
            seen.add(i)
            parts.extend(get(i))
            i = index[i]
        return bytes(parts)

    directory = chain(unpack('I',raw,48))
    book = root = None
    for p in range(0,len(directory),128):
        obj = directory[p:p+128]
        name = obj[:max(0,min(64,unpack('H',obj,64))-2)].decode('utf-16le',errors='replace')
        ref = unpack('I',obj,116), unpack('I',obj,120)
        if obj[66]==5:
            root = ref
        if obj[66]==2 and name.casefold() in ('workbook','book'):
            book = ref
    if not book or not root:
        raise ValueError('Нет открытого потока Workbook. Проверьте формат и пароль книги.')
    first, length = book
    if length>=unpack('I',raw,56):
        return chain(first)[:length]
    stream = chain(root[0])[:root[1]]
    small = words(chain(unpack('I',raw,60)))
    return chain(first,small,lambda i:stream[64*i:64*i+64])[:length]


def biff_strings(blocks, count):
    """Таблица SST с продолжениями CONTINUE, включая смену кодировки."""
    chunks = iter(blocks)
    buf = io.BytesIO(next(chunks))
    def more():
        nonlocal buf
        buf = io.BytesIO(next(chunks))
    def take(n):
        part = buf.read(n)
        while len(part)<n:
            more()
            part += buf.read(n-len(part))
        return part
    for _ in range(count):
        n, flags = struct.unpack('<HB',take(3))
        rich = unpack('H',take(2)) if flags&8 else 0
        ext = unpack('I',take(4)) if flags&4 else 0
        text = []
        while n:
            step = 1+(flags&1)
            data = buf.read(n*step)
            text.append(data.decode('utf-16le' if step==2 else 'latin1'))
            n -= len(data)//step
            if n:
                more()
                flags = take(1)[0]
        if ext>LIMIT:
            raise ValueError('Повреждена строка XLS.')
        take(4*rich+ext)
        yield ''.join(text)


def read_xls(raw):
    data = workbook_stream(raw)
    def records(pos):
        while pos+4<=len(data):
            tag,n = struct.unpack_from('<HH',data,pos)
            pos+=4
            if pos+n>len(data):
                raise ValueError('Оборванная запись XLS.')
            if tag==10:
                break
            yield tag,data[pos:pos+n]
            pos+=n

    def rk(v):
        val = (v>>2) if v&2 else struct.unpack('<d',struct.pack('<Ii',0,v & ~3))[0]
        return val/100 if v&1 else val

    tabs,strings = [],[]
    glob = list(records(0))
    if not glob or glob[0][0]!=0x809 or unpack('H',glob[0][1])!=0x600:
        raise ValueError('Поддерживается XLS 97–2003 (BIFF8). Пересохраните как XLSX.')
    for i,(tag,b) in enumerate(glob):
        if tag==47:
            raise ValueError('Книга защищена паролем.')
        if tag==0x85 and b[5]==0:
            s = b[8:8+b[6]*(1+(b[7]&1))]
            tabs.append((s.decode('utf-16le' if b[7]&1 else 'latin1'),unpack('I',b)))
        if tag==0xfc:
            blocks = [b[8:]]
            for k,extra in glob[i+1:]:
                if k!=0x3c:
                    break
                blocks.append(extra)
            strings = list(biff_strings(blocks,unpack('I',b,4)))
    for title,pos in tabs:
        rows = defaultdict(lambda:['','',''])
        pending = None
        for tag,b in records(pos):
            if tag==0x207 and pending:
                r,c = pending
                rows[r][c] = next(biff_strings([b],1))
                pending = None
                continue
            if tag not in (0x203,0x27e,0xbd,0xfd,0x204,6):
                continue
            r,c = struct.unpack_from('<HH',b)
            if c>=3:
                continue
            if tag==0xbd:
                for j in range(c,min(3,unpack('H',b,len(b)-2)+1)):
                    rows[r][j] = rk(unpack('i',b,6+(j-c)*6))
            elif tag==0xfd:
                rows[r][c] = strings[unpack('I',b,6)]
            elif tag==0x204:
                rows[r][c] = next(biff_strings([b[6:]],1))
            elif tag==0x27e:
                rows[r][c] = rk(unpack('i',b,6))
            elif tag==6 and b[12:14]==b'\xff\xff':
                if b[6]==0:
                    pending=r,c
            else:
                rows[r][c] = unpack('d',b,6)
        for r in sorted(rows):
            yield title,r+1,rows[r]


def read_xlsx(path,width=3):
    def rich(node):
        return ''.join(t.text or '' for t in node.iter() if t.tag.split('}')[-1]=='t')
    with zipfile.ZipFile(path) as book:
        if sum(f.file_size for f in book.infolist()) > 4*LIMIT:
            raise ValueError('Слишком большая книга. Оставьте только нужные листы.')
        sheets = ET.fromstring(book.read('xl/workbook.xml'))
        rels = ET.fromstring(book.read('xl/_rels/workbook.xml.rels'))
        links = {e.get('Id'):e.get('Target') for e in rels if e.get('Type','').endswith('/worksheet')}
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            with book.open('xl/sharedStrings.xml') as f:
                for _,item in ET.iterparse(f):
                    if item.tag.endswith('}si'):
                        strings.append(rich(item))
                        item.clear()
        for sheet in sheets.findall('.//{*}sheet'):
            name = sheet.get('name','Лист')
            rid = next((v for k,v in sheet.attrib.items() if k.endswith('}id')),None)
            if rid not in links:
                continue
            member = posixpath.normpath(posixpath.join('xl',unquote(links[rid]))).lstrip('/')
            with book.open(member) as f:
                rownum = 0
                for _,row in ET.iterparse(f):
                    if not row.tag.endswith('}row'):
                        continue
                    rownum = int(row.get('r',rownum+1))
                    values = ['']*width
                    for j,cell in enumerate(row.findall('{*}c')):
                        ref = re.match('[A-Z]+',cell.get('r',''))
                        col = ref[0] if ref else chr(65+j)
                        ordinal=0
                        for letter in col:ordinal=26*ordinal+ord(letter)-64
                        if not 1<=ordinal<=width:
                            continue
                        kind = cell.get('t')
                        value = cell.findtext('{*}v','')
                        if kind=='s':
                            value = strings[int(value)]
                        elif kind=='inlineStr':
                            value = rich(cell)
                        elif kind=='e':
                            value = ''
                        elif not value and cell.find('{*}f') is not None:
                            raise ValueError(f'{name}, строка {rownum}. У формулы нет результата. Сохраните книгу со значениями.')
                        values[ordinal-1] = value
                    yield name,rownum,values
                    row.clear()


def decode_text(raw):
    if raw.startswith((b'\xff\xfe',b'\xfe\xff')):
        return raw.decode('utf-16')
    try:
        return raw.decode('utf-8-sig')
    except UnicodeError:
        return raw.decode('cp1251',errors='replace')


def workbook_rows(path):
    path = Path(path)
    if path.stat().st_size>LIMIT:
        raise ValueError('Файл превышает 128 МБ.')
    if path.suffix.lower() in ('.csv','.tsv','.txt'):
        text = decode_text(path.read_bytes())
        sep = max(';\t,',key=text[:4096].count)
        for n,row in enumerate(csv.reader(io.StringIO(text),delimiter=sep),1):
            yield path.stem,n,(row+['','',''])[:3]
    elif path.suffix.lower()=='.xls':
        yield from read_xls(path.read_bytes())
    else:
        yield from read_xlsx(path)


def digits(raw):
    value = str(raw).strip()
    if re.fullmatch(r'[0-9]+(?:[.,][0-9]+)?[Ee][+-]?[0-9]{1,3}',value):
        d = Decimal(value.replace(',','.'))
        if d != d.to_integral_value() or d.adjusted()>25:
            return ''
        return str(int(d))
    value = re.sub(r'[.,]0+$','',value)
    return re.sub('[^0-9]','',value)


def load_base(path, token=False):
    items = [] if not token else {}
    stats = defaultdict(int)
    conflicts = skipped = missing = 0
    prev,bank = None,''
    for name,n,row in workbook_rows(path):
        stats[name]+=0
        if prev!=(name,n-1):
            bank=''
        prev = (name,n)
        a,b,c = (str(x).strip() for x in row)
        if not (a or b or c):
            bank=''
            continue
        if token:
            card,key = digits(a)[:8],digits(b)[:8]
            if min(len(card),len(key))<6:
                skipped+=1
                continue
            old = items.setdefault(key,[])
            if card not in old:
                conflicts += bool(old)
                old.append(card)
        else:
            lo,hi = digits(b)[:8],digits(c)[:8]
            if min(len(lo),len(hi))<4 or lo.ljust(8,'0')>hi.ljust(8,'9'):
                skipped+=1
                continue
            bank = a or bank
            missing += not bank
            items.append((int(lo.ljust(8,'0')),int(hi.ljust(8,'9')),bank or '(не указан)',name.strip()))
        stats[name]+=1
    if not items:
        raise ValueError('Подходящих строк нет. Проверьте книгу и порядок столбцов.')
    note = [f'{name} · {count}' for name,count in stats.items()]
    note.append(f'Строк {sum(stats.values())}, записей {len(items)}, пропущено с заголовками {skipped}.')
    if missing:
        note.append(f'Без банка {missing}.')
    if conflicts:
        note.append(f'Разные Card_BIN у одного токена · {conflicts}. Проверьте источник.')
    return items,'\n'.join(note)


class BinIndex:
    def __init__(self,ranges=(),tokens=None):
        self.ranges = sorted(ranges,key=lambda v:v[0])
        self.keys = [v[0] for v in self.ranges]
        self.high = []
        for v in self.ranges:
            self.high.append(max(self.high[-1] if self.high else 0,v[1]))
        self.tokens = tokens or {}
        self.reverse = defaultdict(list)
        for key,cards in self.tokens.items():
            for card in cards:
                self.reverse[card].append(key)

    def matches(self,s):
        lo,hi = int(s.ljust(8,'0')),int(s.ljust(8,'9'))
        j = bisect_right(self.keys,hi)
        found = []
        while j and self.high[j-1]>=lo:
            j-=1
            if self.ranges[j][1]>=lo:
                found.append(self.ranges[j])
        return sorted(reversed(found),key=lambda v:v[1]-v[0])

    def search(self,line):
        s = re.sub(r'[\s-]','',line)
        if not re.fullmatch('[0-9]{4,16}',s):
            return ('—','—','—','—','Нужно 4–16 цифр'),[]
        prefix = s[:8]
        key = next((prefix[:n] for n in (8,7,6) if n<=len(prefix) and prefix[:n] in self.tokens),None)
        cards = self.tokens[key] if key else [prefix]
        found = [m for card in cards for m in self.matches(card)]
        system = 'Неизвестно'
        bank = 'Нет совпадений' if self.ranges else 'Нет базы'
        if len(cards)>1:
            bank = 'Конфликт TOKN'
        elif found:
            bank,system = found[0][2:]
        else:
            for pattern,title in [('4','Visa'),('5[1-5]','Mastercard'),('220','МИР'),('9','Белкарт'),('62','UnionPay')]:
                if re.match(pattern,cards[0]):
                    system = title+' ?'
                    break
        tok = 'Да' if key else ('Нет' if self.tokens else '—')
        reverse = [t for n in (6,7,8) if n<=len(prefix) for t in self.reverse.get(prefix[:n],())]
        info = ('Card_BIN  '+', '.join(cards) if key else 'TOKN  '+', '.join(reverse) if reverse
                else 'Токенов нет' if self.tokens else 'TOKN не загружен')
        return (prefix+('…' if len(s)>8 else ''),bank,system,tok,info),found


# Проверки ОМиР. Дата создания берётся из Windows, mtime служит заменой на Unix.
RULES = {
    'IPM':('CSS/MC/Output/IPM','MCI.AR.R111.P.E00086034.*','07:10'),
    '1118':('CSS/MC/Output/IPM/1118','*','07:10'),
    'Audit':('CSS/MC/Reports/Logs_MFE','audit-*.html','08:50'),
    'BASE2':('CSS/VISA/Output/BASE2','CTF*.VI0','10:10')
}
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()


def russian(d):
    return f'{d.day} {MONTHS[d.month-1]} {d.year} года'


class AuditTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.pending = False
        self.depth = self.ignore = self.tables = 0
        self.parts = None
        self.errors = []

    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):
            self.ignore += 1
        if self.ignore:
            return
        if tag=='table' and (self.pending or self.depth):
            if not self.depth:
                self.tables+=1
                self.pending=False
            self.depth+=1
        if not self.depth:
            return
        if tag=='tr':
            self.finish_row()
            self.parts = []
            self.header = False
        if tag=='th':
            self.header = True

    def handle_data(self,data):
        if self.ignore:
            return
        if self.parts is not None:
            self.parts.append(data)
        elif not self.depth and re.search(r'\bUnsuccessful\b',data,re.I):
            self.pending = True

    def finish_row(self):
        if self.parts is not None:
            val = ' '.join(' '.join(self.parts).split())
            if not self.header and re.search(r'\w',val):
                self.errors.append(val)
            self.parts = None

    def handle_endtag(self,tag):
        if tag in ('script','style'):
            self.ignore=max(0,self.ignore-1)
        if tag=='tr' or tag=='table' and self.depth==1:
            self.finish_row()
        if tag=='table' and self.depth:
            self.depth-=1


def audit_rows(html):
    parser=AuditTable()
    parser.feed(html)
    parser.close()
    if parser.depth or parser.pending or not parser.tables:
        raise ValueError('Таблица Unsuccessful не подтверждена. Проверьте вручную.')
    return parser.errors


CHECK_TITLES={'IPM':'MC (IPM)','1118':r'MC (IPM\1118)','Audit':'MC (Audit)','BASE2':'VISA (BASE2)'}


def audit_target(path):
    path=Path(path)
    if not path.is_absolute() or not fnmatch.fnmatchcase(path.name.casefold(),'audit-*.html'):
        raise ValueError('Выберите HTML-отчёт из листа аудита.')
    if not path.is_file():
        raise FileNotFoundError('Файл недоступен. Проверьте подключение и повторите проверку.')
    return path.as_uri()


def open_audit_html(paths):
    """Только файлы из результата последней проверки. Никаких команд через shell."""
    issues=[]
    edge=None
    if os.name=='nt':
        for var in ('ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA'):
            root=os.environ.get(var)
            if root:
                candidate=Path(root)/'Microsoft/Edge/Application/msedge.exe'
                if candidate.is_file():
                    edge=candidate
                    break
    for p in paths:
        try:
            url=audit_target(p)
            if edge:
                subprocess.Popen([str(edge),url])
            elif not webbrowser.open(url,new=2):
                raise OSError('Не удалось запустить браузер. Откройте отчёт из папки Audit.')
        except (ValueError,OSError,webbrowser.Error) as exc:
            issues.append(f'{p.name} · {exc}')
    return len(paths)-len(issues),issues


def sample_audits(root,d):
    """Три изолированных HTML-примера без ссылок и сценариев."""
    folder=root/RULES['Audit'][0]
    folder.mkdir(parents=True,exist_ok=True)
    layout="""<!DOCTYPE html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Глаз Бога · Учебный отчёт</title>
<style>
body {background:#0b0b0c;color:#f1f1f1;max-width:900px;margin:9vh auto;padding:24px;
font:16px/1.6 "Segoe UI",sans-serif}main{border:1px solid #393939;background:#131314;padding:28px}
small{font:bold 14px Consolas,monospace;color:#ff5862}p{color:#c1c1c1}
h1,h2{font-family:Consolas,monospace}table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:12px;border:1px solid #424242}th{background:#242427}
td:first-child{color:#ff737c} section{margin-top:24px;border-left:3px solid #ff414b;padding-left:16px}
</style><main><small>ГЛАЗ БОГА　/　УЧЕБНЫЙ ПРИМЕР</small>"""
    examples=[
       ('01','Есть ошибки','<tr><td>DEMO-01</td><td>Пропущена строка учебного файла</td></tr>'
                            '<tr><td>DEMO-02</td><td>Демонстрационная запись</td></tr>','В таблице две записи. В приложении должно отображаться число 2.'),
       ('02','Без ошибок','','Проверьте, что под заголовками нет записей. В приложении отображается число 0.'),
       ('03','Сверить вручную',None,'Таблица не сформирована. В приложении отображается прочерк. Такой результат требует проверки.')]
    for num,name,rows,hint in examples:
        file=folder/f'audit-{d.isoformat()}-demo-{num}.html'
        doc=layout+f'<h1>MC (Audit)　/　{d:%d.%m.%Y}</h1><p>{file.name} · Все данные вымышлены.</p>'
        if rows is not None:
            doc+='<h2>Unsuccessful</h2><table><tr><th>Код</th><th>Описание</th></tr>'+rows+'</table>'
        doc+=f'<section><strong>{name}</strong><p>{hint}</p></section></main></html>'
        file.write_text(doc,encoding='utf-8')


def inspect_files(folder,target,keys,stop,reports=None,summaries=None):
    if reports is None:
        reports=[]
    if summaries is None:
        summaries={}
    root=Path(folder)
    log=[]
    problems=[]
    def add(level,msg):
        log.append((level,msg))
    for key in keys:
        if stop.is_set():
            break
        sub,mask,scheduled_time=RULES[key]
        path=root/sub
        add('head',f'\n{CHECK_TITLES[key]}   /   по графику в {scheduled_time}     {path}')
        summaries[key]=('Ошибка доступа',SIGNAL)
        begin=len(log)
        found=[]
        total=bad=0
        try:
            with os.scandir(path) as entries:
                for ent in entries:
                    if stop.is_set():
                        break
                    if not fnmatch.fnmatchcase(ent.name.casefold(),mask.casefold()):
                        continue
                    try:
                        if not ent.is_file():
                            continue
                        total+=1
                        st=ent.stat()
                        created=datetime.fromtimestamp(getattr(st,'st_birthtime',st.st_ctime if os.name=='nt' else st.st_mtime))
                        if created.date()==target or key=='Audit' and (
                                target.isoformat() in ent.name or datetime.fromtimestamp(st.st_mtime).date()==target):
                            found.append((Path(ent.path),created))
                    except OSError as exc:
                        bad+=1
                        add('bad',f'{ent.name} · {exc}')
        except FileNotFoundError:
            summaries[key]=('Нет папки',DIM if key=='1118' else SIGNAL)
            add('info' if key=='1118' else 'bad','Каталог отсутствует.')
            continue
        except OSError as exc:
            add('bad',str(exc))
            continue
        if stop.is_set():
            break
        add('info',f'По маске {mask} · {total}     За {target:%d.%m.%Y} · {len(found)}     Ошибок чтения · {bad}')
        if not found and not bad:
            if key=='Audit':
                add('bad','Отчёт за выбранную дату отсутствует.')
            else:
                add('ok','За выбранную дату файлов нет.')
        for file,stamp in sorted(found):
            if stop.is_set():
                break
            if key!='Audit':
                add('bad',f'{file.name}   /   создан {stamp:%d.%m.%Y %H:%M:%S}')
                problems.append(file)
                continue
            try:
                if file.stat().st_size>64*1024*1024:
                    raise ValueError('Файл больше 64 МБ. Проверьте вручную.')
                errors = audit_rows(decode_text(file.read_bytes()))
                if not errors:
                    reports.append((file,stamp,0,'Таблица Unsuccessful пуста. Двойной щелчок откроет HTML-отчёт.'))
                    add('ok',file.name+'   /   Unsuccessful пуст')
                    continue
                reports.append((file,stamp,len(errors),'Первая запись   /   '+errors[0][:180]))
                add('bad',f'{file.name}   /   строк в Unsuccessful · {len(errors)}')
                for e in errors[:20]:
                    add('info','    '+e[:200])
            except (OSError,ValueError) as exc:
                reports.append((file,stamp,None,str(exc)))
                add('bad',f'{file.name} · {exc}')
            problems.append(file)
        issues=sum(level=='bad' for level,_ in log[begin:])
        if issues:
            summaries[key]=(f'Замечаний · {issues}',SIGNAL)
        elif key=='Audit':
            summaries[key]=(f'Отчётов · {len(found)}',INK)
        else:
            summaries[key]=('Файлов нет',INK)
    return log,problems


def read_settings(path):
    data = json.loads(decode_text(path.read_bytes()))
    if not isinstance(data,dict):
        raise ValueError('Ожидался объект настроек.')
    for key in ('folder','dom','tok'):
        if not isinstance(data.get(key,''),str):
            raise ValueError('Ошибка в пути.')
    clean_tabs(data.get('anti',{}))
    return data


def clean_tabs(obj):
    tabs = {i: (False,'','') for i in range(1,5)}
    if not isinstance(obj,dict):
        raise ValueError('Ошибка настроек AntiLogout.')
    for t in obj.get('Tabs',[]):
        n = int(t['Tab'])
        if n not in tabs or not isinstance(t.get('Enabled'),bool):
            raise ValueError('Некорректная вкладка.')
        x,y = str(t['X']),str(t['Y'])
        if (x,y)==('0','0'):
            x=y=''
        tabs[n] = (t['Enabled'],x,y)
    return tabs, max(1,min(4,int(obj.get('SelectedTab',1)))),max(1,min(120,int(obj.get('CycleIntervalMinutes',3))))


def migrate(local):
    data,warnings = {},[]
    here=Path(__file__).resolve().parent
    for key,filename in [('dom','last_domestic_file.txt'),('tok','last_token_file.txt')]:
        file = here/filename
        try:
            if file.is_file():
                data[key]=decode_text(file.read_bytes()).strip()
        except OSError:
            warnings.append(filename)
    for folder in (local/'AntiLogout',here):
        file=folder/'antilogout-config.json'
        try:
            if file.is_file():
                item = json.loads(decode_text(file.read_bytes()))
                clean_tabs(item)
                data['anti']=item
                break
        except Exception:
            warnings.append(file.name)
    return data,('Не удалось перенести '+', '.join(warnings)) if warnings else ''


# Windows. Указатели HWND и ULONG_PTR имеют разрядность процесса.
BROWSERS = {'firefox.exe','chrome.exe','msedge.exe','opera.exe','brave.exe','vivaldi.exe','yandex.exe'}


class Point(C.Structure):
    _fields_ = [('x',I),('y',I)]


class Rect(C.Structure):
    _fields_ = [('left',I),('top',I),('right',I),('bottom',I)]


class KeyInput(C.Structure):
    _fields_ = [('key',S),('scan',S),('flags',U),('time',U),('info',C.c_size_t)]


class MouseInput(C.Structure):
    _fields_ = [('x',I),('y',I),('data',U),('flags',U),('time',U),('info',C.c_size_t)]


class DeviceInput(C.Union):
    _fields_ = [('key',KeyInput),('mouse',MouseInput)]


class Input(C.Structure):
    _fields_ = [('type',U),('data',DeviceInput)]


def native(lib,name,out,*args):
    f=getattr(lib,name)
    f.argtypes=args
    f.restype=out
    return f


class Desktop:
    def __init__(self):
        if os.name!='nt':
            raise RuntimeError('Для управления окнами нужна Windows.')
        u=C.WinDLL('user32',use_last_error=True)
        k=C.WinDLL('kernel32',use_last_error=True)
        self.fore=native(u,'GetForegroundWindow',P)
        self.visible=native(u,'IsWindowVisible',I,P)
        self.enabled=native(u,'IsWindowEnabled',I,P)
        self.mini=native(u,'IsIconic',I,P)
        self.restore=native(u,'ShowWindowAsync',I,P,I)
        self.activate=native(u,'SetForegroundWindow',I,P)
        self.title=native(u,'GetWindowTextW',I,P,C.c_wchar_p,I)
        self.getpid=native(u,'GetWindowThreadProcessId',U,P,P)
        self.openproc=native(k,'OpenProcess',P,U,I,U)
        self.query=native(k,'QueryFullProcessImageNameW',I,P,U,C.c_wchar_p,P)
        self.close=native(k,'CloseHandle',I,P)
        self.enum=native(u,'EnumWindows',I,P,P)
        self.rect=native(u,'GetWindowRect',I,P,P)
        self.monitor=native(u,'MonitorFromPoint',P,Point,U)
        self.at=native(u,'WindowFromPoint',P,Point)
        self.root=native(u,'GetAncestor',P,P,U)
        self.cursor=native(u,'GetCursorPos',I,P)
        self.move=native(u,'SetCursorPos',I,I,I)
        self.send=native(u,'SendInput',U,U,P,I)
        self.pressed=native(u,'GetAsyncKeyState',C.c_int16,I)

    def owner(self,h):
        pid=U()
        self.getpid(h,C.byref(pid))
        proc=self.openproc(0x1000,0,pid)
        if proc:
            try:
                buf=C.create_unicode_buffer(32768)
                length=U(len(buf))
                if self.query(proc,0,buf,C.byref(length)):
                    return pid.value,Path(buf.value).name.casefold()
            finally:
                self.close(proc)
        return None

    def choices(self,names=BROWSERS):
        result={}
        @C.WINFUNCTYPE(I,P,P)
        def visit(hwnd,_):
            if self.visible(hwnd) and self.enabled(hwnd):
                owner=self.owner(hwnd)
                if owner and owner[1] in names:
                    title=C.create_unicode_buffer(512)
                    if self.title(hwnd,title,512):
                        result[(hwnd,owner)] = f'{owner[1][:-4]}   /   {title.value[:85]}   [{hwnd}]'
            return 1
        if not self.enum(visit,None):
            raise RuntimeError('Не удалось получить список окон.')
        return result

    def ensure(self,win,front=True):
        h,owner=win
        if self.owner(h)!=owner or not self.visible(h) or not self.enabled(h):
            raise RuntimeError('Окно закрыто или недоступно. Обновите список.')
        if front and (self.fore()!=h or self.mini(h)):
            raise RuntimeError('Фокус у другого окна. Действие отменено.')

    def focus(self,win):
        self.ensure(win,False)
        if self.mini(win[0]):
            self.restore(win[0],9)
        self.activate(win[0])

    def bounds(self,win):
        r=Rect()
        if not self.rect(win[0],C.byref(r)):
            raise RuntimeError('Не удалось определить границы окна.')
        return r.left,r.top,r.right,r.bottom

    def position(self):
        p=Point()
        if not self.cursor(C.byref(p)):
            raise RuntimeError('Не удалось прочитать курсор.')
        return p.x,p.y

    def valid(self,x,y):
        return (x,y)!=(0,0) and all(-2**31<=v<2**31 for v in (x,y)) and self.monitor(Point(x,y),0)

    def guard(self,win,xy):
        self.ensure(win)
        if not self.valid(*xy) or self.root(self.at(Point(*xy)),2)!=win[0]:
            raise RuntimeError('Точка находится вне выбранного окна или перекрыта.')

    def emit(self,win,items):
        if any(self.pressed(k)&0x8000 for k in (1,2,16,17,18,27,91,92)):
            raise RuntimeError('Нажата клавиша или кнопка мыши. Действие отменено.')
        batch=(Input*len(items))(*items)
        self.ensure(win)
        n=self.send(len(items),batch,C.sizeof(Input))
        if n!=len(items):
            if n:
                # На случай неполного SendInput отпустить только отправленные кнопки.
                for event in reversed(items[:n]):
                    if event.type==1 and not event.data.key.flags:
                        event.data.key.flags=2
                    elif event.type==0 and event.data.mouse.flags==2:
                        event.data.mouse.flags=4
                    else:
                        continue
                    self.send(1,C.byref(event),C.sizeof(Input))
            raise RuntimeError('Windows не подтвердила ввод. Проверьте права окон.')

    def keys(self,win,*keys):
        self.emit(win,[Input(1,DeviceInput(key=KeyInput(key=k,flags=f)))
                       for f,order in ((0,keys),(2,reversed(keys))) for k in order])

    def click(self,win,xy):
        self.guard(win,xy)
        if self.position()!=xy:
            raise RuntimeError('Курсор сместился. Клик отменён.')
        self.emit(win,[Input(0,DeviceInput(mouse=MouseInput(flags=f))) for f in (2,4)])


def verify_firefox(hwnd,scheme,host,port):
    """Только адрес документа и тип фокуса. Значения полей ввода не запрашиваются."""
    desk=Desktop()
    if hwnd not in windows() or desk.fore()!=hwnd:
        raise RuntimeError('Перейдите на нужную страницу Firefox и поставьте курсор в поле логина.')
    root=Node(api.get('ElementFromHandle',P(hwnd)))
    docs=[d for d in root.find(50030) if not d.num('CurrentIsOffscreen')]
    doc=unique(docs,'видимая страница Firefox')
    def current_value(node):
        value=node.get('GetCurrentPropertyValue',I(30045),typ=Variant)
        try:
            if value.vt==8 and value.value:
                return C.wstring_at(value.value)
            return ''
        finally:
            oleaut.VariantClear(C.byref(value))

    def same(a,b):
        return bool(api.get('CompareElements',P(a.p),P(b.p),typ=I).value)

    edits=doc.find(50004)
    url=current_value(doc)
    if not url.startswith(('https://','http://')):
        # В некоторых версиях Firefox адрес доступен только в панели навигации.
        # Значения элементов самой страницы здесь никогда не читаются.
        address=[]
        for bar in root.find(50021):
            if bar.num('CurrentIsOffscreen'):
                continue
            for field in bar.find(50004):
                ident=bstr(field.get('CurrentAutomationId'))
                if ident in ('urlbar-input','urlbar') and not field.num('CurrentIsPassword') and not any(
                        same(field,e) for e in edits):
                    address.append(field)
        if len(address)==1:
            url=current_value(address[0])
    if not url.startswith(('https://','http://')):
        raise RuntimeError('Firefox не предоставил полный адрес. Используйте ручной вход.')
    if urlsplit(url).scheme.lower()!=scheme or endpoint_from_url(url)!=(host,port):
        raise RuntimeError('Адрес в Firefox отличается от ожидаемого. Проверьте страницу.')
    focused=Node(api.get('GetFocusedElement'))
    if focused.num('CurrentControlType')!=50004 or focused.num('CurrentIsPassword'):
        raise RuntimeError('Нужен фокус в обычном поле логина. Проверьте форму.')
    if not any(same(focused,e) for e in edits):
        raise RuntimeError('Фокус за пределами страницы. Команда не отправлена.')


class Automation:
    """Изоляция COM от Tk. Закрывает обе стороны канала при любом исходе."""
    def __init__(self,app):
        self.app=app
        self.proc=None
        self.job=None

    def start(self,mode,callback,timeout=90):
        if self.proc:
            raise RuntimeError('Проверка уже запущена.')
        if os.name!='nt' or C.sizeof(P)!=8:
            raise RuntimeError('Требуется Windows и 64-разрядный Python.')
        self.pipe,send=mp.Pipe(duplex=False)
        proc=mp.Process(target=diagnostic_worker,args=(mode,send),daemon=True)
        try:
            proc.start()
        except Exception:
            self.pipe.close()
            raise
        finally:
            send.close()
        self.proc=proc
        self.callback=callback
        self.timeout=timeout
        self.last=time.monotonic()
        self.job=self.app.after(65,self.poll)

    def stop(self):
        if self.job:
            self.app.after_cancel(self.job)
            self.job=None
        if self.proc:
            proc,self.proc=self.proc,None
            self.pipe.close()
            proc.join(.08)
            if proc.is_alive():
                proc.terminate()
                proc.join(.5)
            if not proc.is_alive():
                proc.close()

    def poll(self):
        self.job=None
        if not self.proc:
            return
        try:
            while self.pipe.poll():
                kind,data=self.pipe.recv()
                self.last=time.monotonic()
                if kind in ('ready','done','error'):
                    self.stop()
                    self.callback(kind,data)
                    return
                self.callback(kind,data)
                if not self.proc:return
            if time.monotonic()-self.last>self.timeout:
                raise TimeoutError('Нет ответа от Windows. Операция прервана.')
        except (EOFError,OSError,ValueError,TypeError,KeyError) as exc:
            self.stop()
            self.callback('error',str(exc) or 'Процесс UI Automation прервался.')
            return
        self.job=self.app.after(140,self.poll)


class WatchProcess(Automation):
    """ATM Watch 5.1. Прямой запуск исходного worker. Родитель только принимает события."""
    def start(self,mode,callback):
        if mode not in ('check','scan'):raise ValueError('Неверный режим ATM Watch.')
        if self.proc:raise RuntimeError('Проверка уже идёт.')
        self.pipe,sender=mp.Pipe(duplex=False)
        proc=mp.Process(target=worker,args=(mode,sender),daemon=True)
        try:
            proc.start()
        except Exception:
            self.pipe.close()
            raise
        finally:
            sender.close()
        self.proc=proc
        self.callback=callback
        self.final=None
        self.eof=False
        self.job=self.app.after(100,self.poll)

    def stop(self):
        # Stop the sender before closing the receiving end on cancellation.
        if self.proc and self.proc.is_alive():
            self.proc.terminate()
            self.proc.join(.5)
        super().stop()

    def poll(self):
        self.job=None
        if not self.proc:return
        # Check liveness before draining the pipe to include the final send.
        alive=self.proc.is_alive()
        try:
            while not self.eof and self.pipe.poll():
                try:kind,data=self.pipe.recv()
                except EOFError:
                    self.eof=True
                    break
                if kind in ('ready','done','error'):
                    self.final=(kind,data)
                    break
                self.callback(kind,data)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.stop()
            self.callback('error',str(exc) or 'Нарушена связь с ATM Watch.')
            return
        if alive:
            self.job=self.app.after(140,self.poll)
            return
        code=self.proc.exitcode
        self.stop()
        if self.final is None or (code and self.final[0]!='error'):
            self.callback('error',f'ATM Watch завершился без подтверждения. Код {code}.')
        else:self.callback(*self.final)


# Компоненты общего рабочего окна
EDGE = '#303030'
DIM = '#989898'


def pane(p,**kw):
    return Frame(p,bg=p['bg'],**kw)


def box(p,**kw):
    return Frame(p,bg=CARD,highlightthickness=1,highlightbackground=EDGE,**kw)


def row(p,space=0,side='top'):
    bar=pane(p)
    bar.pack(side=side,fill=X,pady=space)
    return bar


def txt(p,s='',size=13,color=INK,bold=False,**kw):
    return Label(p,text=s,bg=p['bg'],fg=color,bd=0,padx=0,pady=0,
                 font=mono(size,bold),justify=LEFT,anchor='w',**kw)


def act(p,s,fn,primary=False,side=LEFT,**kw):
    b=Action(p,s,fn,compact=True,secondary=not primary,**kw)
    b.pack(side=side,padx=(0,8) if side==LEFT else (8,0))
    return b


def entry(p,var,width=14):
    return tk.Entry(p,textvariable=var,width=width,font=mono(14),relief='flat',
                    bg='#080808',fg=INK,disabledbackground=CARD,disabledforeground=MUTED,
                    insertbackground=SIGNAL,bd=5,highlightthickness=1,highlightbackground='#393939',
                    highlightcolor=SIGNAL,selectbackground='#74242c')


def tick(p,var,s):
    return tk.Checkbutton(p,text=s,variable=var,bg=p['bg'],fg=INK,bd=0,activeforeground=SIGNAL,
                          activebackground=p['bg'],selectcolor='#171717',cursor='hand2',
                          disabledforeground=MUTED,highlightthickness=0,font=mono(13))


def edit(p,lines=3,expand=True,size=14):
    panel=box(p)
    panel.pack(fill=BOTH if expand else X,expand=expand)
    w=Text(panel,bg='#101010',fg=INK,height=lines,width=1,bd=0,highlightthickness=0,wrap='word',
           font=mono(size),selectbackground='#78252e',insertbackground=SIGNAL,undo=True,
           padx=12,pady=9,spacing3=4)
    bar=ttk.Scrollbar(panel,command=w.yview)
    w.configure(yscrollcommand=bar.set)
    bar.pack(side=RIGHT,fill=Y)
    w.pack(fill=BOTH,expand=True)
    for tag,color in [('bad','#ff6873'),('head',INK),('ok','#e6e6e6'),('info',MUTED)]:
        w.tag_configure(tag,foreground=color)
    return w


def replace_text(w,s,locked=True):
    w.configure(state='normal')
    w.delete('1.0',END)
    w.insert('1.0',s)
    w.edit_reset()
    if locked:
        w.configure(state='disabled')


def table(p,cols):
    frame=box(p)
    frame.pack(fill=BOTH,expand=True)
    t=ttk.Treeview(frame,show='headings',selectmode='browse',height=2)
    headings(t,cols)
    for axis,side,fill in [('y',RIGHT,Y),('x','bottom',X)]:
        scroll=ttk.Scrollbar(frame,orient='vertical' if axis=='y' else 'horizontal',
                             command=getattr(t,axis+'view'))
        t.configure(**{axis+'scrollcommand':scroll.set})
        scroll.pack(side=side,fill=fill)
    t.pack(fill=BOTH,expand=True)
    t.tag_configure('bad',foreground='#ff7783')
    t.tag_configure('alt',background='#181818')
    return t


def headings(t,cols):
    t.delete(*t.get_children())
    names=[f'c{i}' for i in range(len(cols))]
    t.configure(columns=names)
    for name,(title,width) in zip(names,cols):
        t.heading(name,text=title,anchor='w')
        t.column(name,width=width,minwidth=width,anchor='w')


def titles(p,name,sub=None):
    line=row(p,(0,13))
    txt(line,'> ',24,SIGNAL,True).pack(side=LEFT)
    txt(line,name,24,INK,True).pack(side=LEFT)
    if sub:
        txt(line,sub,12,MUTED).pack(side=LEFT,padx=15)
    return line


def choose_date(app,var,changed):
    win=Toplevel(app,bg=BG)
    win.title('Дата')
    win.transient(app)
    app._size_dialog(win,358,334)
    win.resizable(False,False)
    try:
        initial=datetime.strptime(var.get(),'%d.%m.%Y').date()
    except ValueError:
        initial=date.today()

    def select(d):
        var.set(d.strftime('%d.%m.%Y'))
        win.destroy()
        changed()

    def show(d):
        for x in win.winfo_children():
            x.destroy()
        start=d.replace(day=1)
        top=row(win,10)
        act(top,'<',lambda:show(start-timedelta(days=1)))
        act(top,'>',lambda:show(start+timedelta(days=32)),side=RIGHT)
        txt(top,f'{d:%m  /  %Y}',16,INK,True).pack(expand=True)
        body=pane(win)
        body.pack()
        for i,col in enumerate('Пн Вт Ср Чт Пт Сб Вс'.split()):
            txt(body,col,13,DIM).grid(row=0,column=i,pady=5)
        for i,w in enumerate(calendar.Calendar().monthdayscalendar(d.year,d.month),1):
            for j,n in enumerate(w):
                if n:
                    day=d.replace(day=n)
                    Button(body,text=str(n),width=4,font=mono(14),fg=INK,bd=0,
                           bg='#c31d2b' if day==initial else CARD,activebackground=SIGNAL,activeforeground=INK,
                           relief='flat',cursor='hand2',highlightthickness=0,command=lambda x=day:select(x)).grid(
                               row=i,column=j,padx=2,pady=2,ipady=3)
        Button(win,text='Сегодня',command=lambda:select(date.today()),font=mono(13),
               bg=CARD,fg=INK,bd=0,relief='flat',cursor='hand2').pack(pady=8)
    show(initial)
    win.bind('<Escape>',lambda e:win.destroy())
    win.grab_set()


# Зрачок и диафрагма движутся под двумя отдельными веками.
class LivingEye(Canvas):
    """Терминальная текстура в памяти. Веки закрывают радужку и белок одной маской."""
    base='#090909'
    # Растровые символы сетки 3×5, цифры и знаки терминала.
    glyphs=('75557','26227','71747','71717','55711','74717','74757','71222','75757',
            '75717','27275','56765','22222','02020','00200','02520','52525','52500',
            '05750','47474','25755','64446','65656','74747','74744','55557','65756',
            '15552','65446','27222','00500','72527','57755','54711','02022','10541')

    def __init__(self,parent):
        super().__init__(parent,bg=self.base,bd=0,highlightthickness=0,width=1,height=1,cursor='crosshair')
        self.job=None
        self.center=None
        self.enabled=True
        self.blink=time.monotonic()+3.7
        self.clicked=-20
        self.offset=(0.,0.)
        self.prev_open=1.
        self.pulse=0.
        self.canvas_size=None
        self.bind('<Map>',self.resize)
        self.bind('<Configure>',self.resize)
        self.bind('<Unmap>',self.stop)
        self.bind('<Destroy>',self.stop)
        self.bind('<Button-1>',self.ignite)

    def wink(self):
        self.blink=time.monotonic()

    def ignite(self,e=None):
        if not self.enabled or not self.center:
            return
        now=time.monotonic()
        self.clicked=now
        if self.blink<now+1.15:
            self.blink=now+1.18
        if self.job and self.canvas_size==(self.winfo_width(),self.winfo_height()):
            self.stop()
            self.job=self.after(1,self.frame)

    def stop(self,e=None):
        if self.job:
            self.after_cancel(self.job)
            self.job=None

    def resize(self,e=None):
        self.stop()
        if self.winfo_ismapped():
            self.job=self.after(22,self.paint)

    @staticmethod
    def aperture(elapsed):
        if not 0<=elapsed<.234:
            return 1.
        t=max(0,1-elapsed/.076) if elapsed<.095 else (elapsed-.095)/.139
        return t*t*(3-2*t)

    @staticmethod
    def flash(t):
        if not 0<=t<.96:
            return 0.
        if t<.095:
            return math.sin(t/.095*math.pi/2)
        return (1-(t-.095)/.865)**2.4

    def paint(self):
        self.job=None
        w,h=self.winfo_width(),self.winfo_height()
        if not self.winfo_ismapped() or w<490 or h<90:
            return
        if self.canvas_size!=(w,h):
            self.canvas_size=w,h
            self.delete('all')
            left=177 if getattr(self,'small_eye',False) else max(358,round(w*.38))
            cx,cy=round((w+left-16)/2),h//2
            self.center=(cx,cy)
            self.a=int(min((w-left-43)*.463,h*1.17,374))
            self.b=int(min(h*.342,self.a*.366))
            self.r=round(self.b*1.074)
            self.W,self.H=2*min(cx-left,self.a+36),2*min(cy-2,round(self.b*1.60))
            self.create_texture()
            self.photo=PhotoImage(master=self,width=self.W,height=self.H)
            self.create_image(cx,cy,image=self.photo)
            for x,dx in ((left,1),(w-17,-1)):
                for y,dy in ((16,1),(h-17,-1)):
                    self.create_line(x+dx*18,y,x,y,x,y+dy*13,fill='#982734',width=2)
                for k in range(-2,3):
                    self.create_line(x,cy+10*k,x+dx*(10 if not k else 4),cy+10*k,fill=SIGNAL if not k else '#444444')
            self.offset=(0.,0.)
        self.last=time.monotonic()
        self.prev_frame=None
        self.frame()

    @staticmethod
    def colors(t):
        rgb=[(9,9,9)]
        for i in range(1,101):
            q=i/100
            rgb.append((min(255,round(10+q*196+t*(36+90*q))),
                        round(3+q*28+t*31*q),round(5+q*35+t*32*q)))
        for i in range(101,141):
            n=int((i-101)/39*225)+30
            rgb.append((n,n,n))
        for i in range(141,256):
            v=int((i-141)*2.12)
            rgb.append((min(255,12+v+round(t*(42-v*.139))),
                        round(10+v-t*(6+.22*v)),round(11+v-t*(4+.21*v))))
        return tuple(bytes(c) for c in zip(*rgb))

    def create_texture(self):
        w,h,a,b,r=self.W,self.H,self.a,self.b,self.r
        rng=random.Random(154)
        self.palettes=[self.colors(k/32) for k in range(33)]
        glyphs=[[(int(ch)>>sh)&1 for ch in s for sh in (2,1,0)] for s in self.glyphs]
        def fill(cols,rows,iris=False):
            lines=[bytearray(cols) for _ in range(rows)]
            for j in range(0,rows,6):
                for i in range(0,cols,4):
                    pattern=rng.choice(glyphs)
                    x=i+1-cols/2
                    y=j+2-rows/2
                    noise=rng.random()
                    if iris:
                        dist=math.hypot(x,y)/r
                        ang=math.atan2(y,x)+.018*math.sin(12*dist)
                        streak=.28*math.sin(ang*43)+.19*math.cos(ang*87)+.28*math.cos(ang*22)
                        bright=(.69+.38*noise+streak)*max(.08,min(1,(1-dist)*5.8,(dist-.21)*5))
                        value=min(100,max(2,int(89*bright)))
                        ground=max(2,value//4)
                    else:
                        edge=1-(abs(x)/a)**1.85
                        gap=edge-abs(y/b)
                        value=141+round(111*min(1,max(.04,(gap+.06)*3.3))*(.75+.25*noise))
                        ground=141+round((value-141)*.135)
                    for dy in range(min(6,rows-j)):
                        line=lines[j+dy]
                        for dx in range(min(4,cols-i)):
                            on=dx<3 and dy<5 and pattern[3*dy+dx]
                            line[i+dx]=value if on else ground
            return lines
        self.white=fill(w,h)
        self.ring=fill(2*r+1,2*r+1,True)
        self.iris_width=[int(math.sqrt(r*r-y*y)) for y in range(-r,r+1)]
        self.glints={}
        for posx,posy,rx,ry in ((-.225,-.267,.183,.118),(-.024,-.326,.051,.041),(.278,.245,.031,.023)):
            for y in range(-r,r+1):
                d=(y/r-posy)/ry
                if abs(d)>1:
                    continue
                span=math.sqrt(1-d*d)*rx*r
                x0=round(r*posx-span)
                x1=round(r*posx+span)
                line=bytes((140 if rng.random()>.18 else 126) if x%4!=3 and y%6!=5 else 108 for x in range(x0,x1+1))
                self.glints.setdefault(y,[]).append((x0,line))
        self.ambient=[bytearray(w) for _ in range(h)]
        for k in range(86):
            x,y=rng.randrange(3,w-3),rng.randrange(3,h-3)
            if (x-w/2)**2/a**2+(y-h/2)**2/b**2>1.17:
                self.ambient[y][x]=rng.choice((102,103,105,107,110,15,20))
        for x in range(-a,a+1):
            t=x/a
            for sign in (-1,1):
                ridge=(1-abs(t)**1.87)*b
                v=round(h/2+sign*(ridge+4)+.04*b*t)
                if x%4:
                    self.ambient[v][x+w//2]=rng.randrange(5,24)
                if sign<0:
                    y=v-round(2+.169*ridge)
                    for k in range(4):
                        if rng.random()>.53:
                            self.ambient[y+k][x+w//2]=rng.choice((102,104,105,109,7,9,15))
        self.specks=[[(x,val) for x,val in enumerate(line) if val] for line in self.ambient]
        self.glow_radius=int(r*2.15)
        m=self.glow_radius
        curve=[round(175*math.exp(-3.8*(i/m)**2)) for i in range(-m,m+1)]
        self.glow=[bytes(round(v*t/175) for t in curve) for v in curve]
        self.halo=[bytes(min(255,9+round(i*((k/32)**.8))) for i in range(256)) for k in range(33)]
        self.falloff=bytes(round(32*min(1,x/(.24*h))) for x in range(min(255,h)))
        self.header=f'P6\n{w} {h}\n255\n'.encode('ascii')

    def render(self,ox,oy,pupil,opening,strength):
        w,h,a,b,r=self.W,self.H,self.a,self.b,self.r
        cx,cy=w//2+ox,h//2+oy
        m=self.glow_radius
        pic=bytearray(w*h*3)
        reds,greens,blues=self.palettes[strength]
        if getattr(self,'tone_mode',0)==1:
            greens=bytes(max(g,round(.59*r)) for r,g in zip(reds,greens))
        halo=self.halo[strength]
        mid=.24*(1-opening)
        p2=pupil*pupil
        for j in range(h):
            y=j-h//2
            dy=j-cy
            row=self.ambient[j][:]
            lo=hi=w//2
            if opening>.001:
                v=y/b
                frac=(v-mid)/(opening*(1.015 if v<mid else .94))
                if abs(frac)<1:
                    span=round(a*(1-abs(frac))**.54)
                    lo,hi=w//2-span,w//2+span
                    row[lo:hi]=self.white[j][lo:hi]
                    if abs(dy)<=r:
                        extent=self.iris_width[r+dy]
                        l,u=max(lo,cx-extent),min(hi,cx+extent+1)
                        if u>l:
                            row[l:u]=self.ring[r+dy][r+l-cx:r+u-cx]
                        if abs(dy)<pupil:
                            wide=int(math.sqrt(p2-dy*dy))
                            l,u=max(lo,cx-wide),min(hi,cx+wide+1)
                            if u>l:
                                row[l:u]=bytes([0])*(u-l)
                        for x0,dots in self.glints.get(dy,()):
                            x=cx+x0
                            l,u=max(x,lo),min(x+len(dots),hi)
                            if u>l:
                                row[l:u]=dots[l-x:u-x]
            elif y==round(b*mid):
                row[w//2-a:w//2+a]=bytes([15])*(2*a)
            red=row.translate(reds)
            if strength and abs(dy)<=m:
                l,u=max(0,cx-m),min(w,cx+m+1)
                edge=min(j,h-1-j,254)
                f=self.falloff[edge]
                if f<32:
                    mask=self.halo[round(strength*f/32)]
                else:
                    mask=halo
                for p,q in ((l,min(u,lo)),(max(hi,l),u)):
                    if q>p:
                        red[p:q]=self.glow[m+dy][m+p-cx:m+q-cx].translate(mask)
                for x,val in self.specks[j]:
                    if not lo<=x<hi:
                        red[x]=min(255,red[x]+max(0,reds[val]-9))
            start=j*w*3
            end=start+w*3
            pic[start:end:3]=red
            pic[start+1:end:3]=row.translate(greens)
            pic[start+2:end:3]=row.translate(blues)
        tone=getattr(self,'tone_mode',0)
        if tone==2:pic[0::3],pic[1::3]=pic[1::3],pic[0::3]
        self.photo.tk.call(str(self.photo),'put',self.header+pic,'-format','PPM','-to',0,0)

    def frame(self):
        self.job=None
        if not self.winfo_ismapped():
            return
        now=time.monotonic()
        dt=min(.08,now-self.last)
        self.last=now
        cx,cy=self.center
        px,py=self.winfo_pointerxy()
        dx,dy=px-self.winfo_rootx()-cx,py-self.winfo_rooty()-cy
        k=math.hypot(dx/(self.a*.56),dy/(self.b*.51),1.25)
        x,y=self.offset
        follow=1-math.exp(-dt*15.8)
        u=(dx/k-x+math.sin(1.7*now)*1.21)*follow
        v=(dy/k-y+math.sin(2.4*now)*.66)*follow
        x,y=self.offset=(x+u,y+v) if self.enabled else (0.,0.)
        elapsed=now-self.blink
        opening=self.aperture(elapsed) if self.enabled else 1.
        self.prev_open=opening
        if elapsed>=.234:
            self.blink=now+(random.uniform(.13,.21) if random.random()<.08 else random.uniform(3.2,6.6))
        pulse=self.pulse=self.flash(now-self.clicked) if self.enabled else 0
        if self.enabled and getattr(self,'alarm',False):
            pulse=self.pulse=max(pulse,.36+.34*math.sin(now*3.3))
        pupil=self.r*(.338+.018*math.sin(now*1.85)+.008*math.sin(now*3.1)-.087*pulse)
        state=round(x),round(y),round(pupil),round(opening,3),round(pulse*32)
        tone=0 if getattr(self,'alarm',False) or now-self.clicked<.45 else (2 if self.enabled and now<getattr(self,'recovery',0) else int(getattr(self,'amber',False)))
        if tone!=getattr(self,'tone_mode',0):
            self.tone_mode=tone
            self.prev_frame=None
        if state!=self.prev_frame:
            self.render(*state)
            self.prev_frame=state
        if self.enabled:
            moving=math.hypot(u,v)>.19 or -.02<=elapsed<.25 or pulse>.02
            root=self.winfo_toplevel()
            host=root if hasattr(root,'atm') else root.master
            busy=bool(getattr(getattr(host,'atm',None),'task',None) and host.atm.task.proc)
            delay=(34 if moving else 90) if busy else (20 if moving else 60)
            self.job=self.after(delay,self.frame)


class Segment(Frame):
    """Переключатель представлений внутри страницы."""
    def __init__(self,parent,name,fn):
        super().__init__(parent,bg='#191919')
        self.pack(side=LEFT,padx=(0,3))
        self.btn=Button(self,text=name,command=fn,bd=0,highlightthickness=0,padx=12,pady=6,
                        font=mono(13,True),relief='flat',cursor='hand2',takefocus=True,
                        activebackground='#3a1c20',activeforeground=INK)
        self.btn.pack(fill=X)
        self.btn.bind('<Return>',lambda e:self.btn.invoke())
        self.mark=Frame(self,height=2)
        self.mark.pack(fill=X)
        self.set_active(False)

    def set_active(self,yes):
        self.btn.configure(bg='#35161a' if yes else '#191919',fg=INK if yes else MUTED)
        self.mark.configure(bg=SIGNAL if yes else '#303030')



def nsd_fields(item):
    tid=item['tid']
    group=item['grp']
    if group not in GROUPS or not re.fullmatch(r'ATM[0-9]+',tid):
        raise ValueError('Проверьте TID и группу')
    names={'Dispenser Down':'Неисправность диспенсера','BYN 0.00 (нет денег)':'Нет денег'}
    parts=item['reason'].split(' + ')
    if any(p not in names for p in parts):
        raise ValueError('Проверьте причину')
    return tid[3:],group[2:5],' + '.join(names[p] for p in parts)


# Регистрация в NSD. Код запускается в собственном процессе UI Automation.
# SmartVista в этом процессе не открывается.
NSD_HOST='sd.lia.npc.by'
NSD_ACTIONS={
    'Dispenser Down':'Перевод ATM в OOS ДИ (неисправность диспенсера)',
    'BYN 0.00 (нет денег)':'Перевод ATM в OOS ДИ (нет денег)',
}
NSD_STATES={'sending':'Сверить результат','returned':'Сохранить нажато · без №'}

def nsd_job(item):
    atm,branch,_=nsd_fields(item)
    causes=item['reason'].split(' + ')
    action=next(label for key,label in NSD_ACTIONS.items() if key in causes)
    return atm,branch,action

def nsd_norm(s):
    # В полях формы встречаются кириллические и латинские варианты ATM.
    s=' '.join(str(s).casefold().replace('ё','е').split()).strip(' :*')
    return s.replace('атм','atm').replace('оос','oos').replace('№ ','№')

def nsd_url(value):
    try:
        u=urlsplit(value)
        return (u.scheme=='https' and u.hostname==NSD_HOST and u.port in (None,443)
                and u.username is None and u.password is None and u.path.rstrip('/')=='/sd/operator')
    except ValueError:return False

def nsd_value(node):
    v=node.get('GetCurrentPropertyValue',I(30045),typ=Variant)
    try:return C.wstring_at(v.value) if v.vt==8 and v.value else ''
    finally:oleaut.VariantClear(C.byref(v))

def nsd_batch(book,ids,page,emit):
    if book.training or not ids or len(ids)!=len(set(ids)):
        raise ValueError('Для регистрации нужна рабочая очередь с уникальными записями.')
    jobs=[]
    for key in ids:
        r=book.pending(key)
        jobs.append((key,r['tid'],nsd_job(r)))
    for i,(key,tid,fields) in enumerate(jobs,1):
        prefix=f'{i} / {len(jobs)}   {tid}   ·   '
        def status(msg):emit('status',prefix+msg)
        status('Главная NSD · Добавить запрос')
        page.home()
        status('Добавить запрос')
        page.open_form()
        status('Проверка полей и действия')
        page.fill(*fields)
        page.verify(*fields)
        # До самого первого вызова «Сохранить» записываем запрет повтора на диск.
        # Даже авария процесса между Invoke и ответом сервера оставляет защиту.
        book.reserve(key,tid,fields)
        status('Сохранение · не переключайте вкладку')
        page.save(*fields)
        book.returned(key)
        emit('progress',prefix+'Сохранить нажато · следующий ATM')
    return f'Очередь обработана · нажатий «Сохранить»: {len(jobs)}. Номера заявок не проверялись.'

def nsd_pattern(elem,title,number):
    # Получаем именно указатель на требуемый интерфейс, а не IUnknown.
    if not hasattr(nsd_pattern,'iids'):
        dll=str(Path(os.environ['SystemRoot'])/'System32'/'UIAutomationCore.dll')
        ptr=P()
        check(oleaut.LoadTypeLibEx(dll,2,C.byref(ptr)))
        lib=Com(ptr)
        cache={}
        for j in range(lib.call(3,U,())):
            name=P()
            check(lib.call(9,I,(I,P,P,P,P),j,C.byref(name),None,None,None))
            typename=bstr(name)
            if typename not in ('IUIAutomationValuePattern','IUIAutomationExpandCollapsePattern'):continue
            info=Com(lib.out(4,(U,),(j,)))
            attr=info.out(3)
            try:cache[typename]=GUID.from_buffer_copy(TypeHead.from_address(attr.value).iid)
            finally:info.call(19,None,(P,),attr)
        nsd_pattern.iids=cache
    iid=nsd_pattern.iids.get('IUIAutomation'+title+'Pattern')
    if iid is None:raise RuntimeError('Windows не предоставляет интерфейс '+title)
    return elem.get('GetCurrentPatternAs',I(number),P(C.addressof(iid)))


class NSDPage:
    """Используются только подписанные элементы открытой формы Firefox."""
    def __init__(self):
        self.user=C.WinDLL('user32')
        self.user.GetForegroundWindow.restype=P
        self.hwnd=None

    def document(self):
        hwnd=self.user.GetForegroundWindow()
        if not hwnd or (self.hwnd and hwnd!=self.hwnd) or hwnd not in windows():
            raise RuntimeError('Откройте в Firefox главную страницу NSD и оставьте её активной.')
        win=Node(api.get('ElementFromHandle',P(hwnd)))
        doc=unique([d for d in win.find(50030) if not d.num('CurrentIsOffscreen')],'видимая страница Firefox')
        url=nsd_value(doc)
        if not url.startswith(('http://','https://')):
            bars=[b for b in win.find(50021) if not b.num('CurrentIsOffscreen')]
            addresses=[n for b in bars for n in b.find(50004) if
                       bstr(n.get('CurrentAutomationId')) in ('urlbar-input','urlbar') and
                       not n.num('CurrentIsPassword') and not n.num('CurrentHasKeyboardFocus')]
            url=nsd_value(unique(addresses,'строка адреса Firefox'))
        if not nsd_url(url):raise RuntimeError('Не подтверждён адрес HTTPS страницы оператора NSD.')
        self.hwnd=hwnd
        return doc

    def await_focus(self):
        end=time.monotonic()+25
        while True:
            try:
                self.document()
                return
            except RuntimeError:
                if time.monotonic()>=end:raise
                time.sleep(.4)

    def wait(self,fn,msg,seconds=18):
        end=time.monotonic()+seconds
        while True:
            try:
                result=fn()
                if result:return result
            except RuntimeError as exc:
                if self.user.GetForegroundWindow()!=self.hwnd:raise
                if time.monotonic()>=end:raise RuntimeError(msg+' '+str(exc)) from exc
            if time.monotonic()>=end:raise RuntimeError(msg)
            time.sleep(.35)

    @staticmethod
    def match(doc,types,name):
        return [n for kind in types for n in doc.find(kind) if nsd_norm(n.text())==nsd_norm(name)]
    def button(self,doc,title):
        return unique([n for n in self.match(doc,(50000,50005),title) if n.num('CurrentIsEnabled')],title)

    def invoke(self,element):
        self.document()
        if not element.num('CurrentIsEnabled'):raise RuntimeError('Элемент стал недоступен.')
        element.pattern('Invoke').get('Invoke',typ=None)

    def landing(self):
        """Recognize the operator's list, without accepting an open form as a successful return."""
        doc=self.document()
        if self.match(doc,(50000,50005),'Сохранить') or self.match(doc,(50004,),'№ ATM') or 'форма добавления' in nsd_norm(doc.text()):
            raise RuntimeError('Видна форма изменения. Дождитесь возврата на главную NSD.')
        for el in doc.find(50020):
            if not el.num('CurrentIsOffscreen'):
                text=nsd_norm(el.text())
                if 'форма добавления' in text:
                    raise RuntimeError('Форма добавления ещё не закрылась.')
                if re.match(r'^(ошибка сохранения|не удалось (?:сохранить|создать)|запрос не создан|ошибка при создании)',text):
                    raise RuntimeError('NSD сообщает об ошибке. Сверьте результат в журнале.')
        return doc

    def action_nodes(self,doc,name,types):
        matches=[n for n in self.match(doc,types,name) if not n.num('CurrentIsOffscreen')]
        if matches:return matches
        # A custom web control may be exposed as a named Invoke element.
        extras=[]
        for node in self.match(doc,(50025,50020,50026),name):
            if node.num('CurrentIsOffscreen'):continue
            try:node.pattern('Invoke')
            except RuntimeError:continue
            extras.append(node)
        return extras

    def route(self):
        doc=self.landing()
        adds=self.action_nodes(doc,'Добавить запрос',(50000,50005,50011,50031))
        target=unique(adds,'Добавить запрос на главной NSD')
        if not target.num('CurrentIsEnabled'):
            raise RuntimeError('Кнопка «Добавить запрос» недоступна.')
        return 'add',target

    def home(self):
        _,node=self.wait(self.route,'Не найдена верхняя кнопка «Добавить запрос» на главной NSD.',9)
        return node

    def form(self):
        doc=self.document()
        labels=[nsd_norm(e.text()) for e in doc.find(50020)]
        labels.append(nsd_norm(doc.text()))
        if not (any('действия с atm' in x for x in labels) and any('форма добавления' in x for x in labels)):
            raise RuntimeError('Не подтверждено название формы «Действия с ATM / Форма добавления».')
        return doc

    def open_form(self):
        kind,button=self.route()
        if kind!='add':raise RuntimeError('Раздел изменился. Проверьте главную NSD.')
        self.invoke(button)
        self.wait(self.form,'Не открылась форма NSD.')

    def field(self,doc,title,types):
        hits=[]
        for kind in types:
            for e in doc.find(kind):
                if not e.num('CurrentIsEnabled') or e.num('CurrentIsPassword'):continue
                name=e.text()
                if nsd_norm(name)!=nsd_norm(title):
                    try:
                        labelptr=e.get('CurrentLabeledBy')
                        if labelptr.value:name=Node(labelptr).text()
                    except RuntimeError:pass
                if nsd_norm(name)==nsd_norm(title):hits.append(e)
        if not hits:
            # Для формы со статическими подписями разрешается только одноимённая
            # соседняя подпись в порядке доступности. Координаты не используются.
            condition=Com(api.get('CreateTrueCondition'))
            arr=Node(doc.get('FindAll',I(4),P(condition.p)),'ElementArray')
            last=''
            if arr.num('Length')>900:raise RuntimeError('Слишком много элементов для поиска '+title)
            for i in range(arr.num('Length')):
                e=Node(arr.get('GetElement',I(i)))
                kind=e.num('CurrentControlType')
                if kind==50020 and e.text().strip(' *:'):
                    last=nsd_norm(e.text())
                elif kind in (50000,50003,50004,50005,50002,50013):
                    if (kind in types and last==nsd_norm(title) and e.num('CurrentIsEnabled')
                            and not e.num('CurrentIsPassword') and not e.text().strip()):
                        hits.append(e)
                    last=''
        return unique(hits,title)

    def inspect(self):
        try:
            kind,_=self.route()
            return 'Видно «Добавить запрос». Программа сама нажмёт кнопку при регистрации.'
        except RuntimeError:pass
        doc=self.form()
        for label,types in [('№ ATM',(50004,)),('№ филиала',(50004,)),('Действие',(50003,50004))]:
            ctrl=self.field(doc,label,types)
            if types==(50004,) and not nsd_pattern(ctrl,'Value',10002).value:
                raise RuntimeError('Firefox не предоставляет ввод в поле '+label)
        unique(self.match(doc,(50000,50005),'Сохранить'),'Сохранить')
        return 'Найдены оба поля, действие и «Сохранить». Значения не менялись. Вернитесь на главную NSD.'

    def write(self,title,digits):
        if not re.fullmatch('[0-9]+',digits):raise ValueError('Требуются цифры.')
        control=self.field(self.form(),title,(50004,))
        if nsd_value(control).strip():raise RuntimeError('Уже заполнено поле '+title+'. Пустая форма обязательна.')
        # IUIAutomationValuePattern::SetValue, LPCWSTR
        pattern=Com(nsd_pattern(control,'Value',10002))
        self.document()
        check(pattern.call(3,I,(C.c_wchar_p,),digits))
        if nsd_value(control).strip()!=digits:raise RuntimeError('NSD не подтвердил поле '+title+'.')

    def fill(self,atm,branch,action):
        self.write('№ ATM',atm)
        self.write('№ филиала',branch)
        combo=self.field(self.form(),'Действие',(50003,50004))
        self.document()
        expand=nsd_pattern(combo,'ExpandCollapse',10005)
        if expand.value:
            check(Com(expand).call(3,I,()))
        else:self.invoke(combo)
        def option():
            options=self.match(self.form(),(50007,50011,50000,50005),action)
            return unique(options,action)
        target=self.wait(option,'Нет однозначного варианта действия.',8)
        self.document()
        if target.num('CurrentControlType')==50007:
            target.pattern('SelectionItem').get('Select',typ=None)
        else:self.invoke(target)
        self.wait(lambda:self.verify(atm,branch,action),'Не удалось сверить заполненную форму.',6)

    def verify(self,atm,branch,action):
        doc=self.form()
        for title,val in [('№ ATM',atm),('№ филиала',branch)]:
            if nsd_value(self.field(doc,title,(50004,))).strip()!=val:
                raise RuntimeError('Изменилось поле '+title+'.')
        control=self.field(doc,'Действие',(50003,50004))
        selected=nsd_value(control)
        if not selected:
            opts=[n.text() for n in control.find(50007) if n.pattern('SelectionItem').num('CurrentIsSelected')]
            selected=unique(opts,'выбранное действие')
        if nsd_norm(selected)!=nsd_norm(action):raise RuntimeError('Не совпадает действие NSD.')
        return self.button(doc,'Сохранить')

    def save(self,*fields):
        self.invoke(self.verify(*fields))


def nsd_run(folder,ids,emit):
    emit('status','Переключитесь на страницу NSD в Firefox в течение 25 секунд.')
    page=NSDPage()
    page.await_focus()
    if ids is None:return page.inspect()
    with closing(IncidentBook(Path(folder))) as book:
        return nsd_batch(book,ids,page,emit)


class IncidentBook:
    """Локальный журнал подтверждений оператора. Нет команд SmartVista и сетевых запросов."""
    def __init__(self,folder=None):
        import sqlite3
        self.training=folder is None
        if folder is not None:
            folder.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(':memory:' if self.training else str(folder/'atm_incidents.db'),timeout=2)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS tickets (
              id INTEGER PRIMARY KEY, tid TEXT NOT NULL, grp TEXT NOT NULL, reason TEXT NOT NULL,
              recorded TEXT NOT NULL, ref TEXT COLLATE NOCASE UNIQUE, archived TEXT);
            CREATE TABLE IF NOT EXISTS atm_receipts(
                id INTEGER PRIMARY KEY, tid TEXT NOT NULL, grp TEXT NOT NULL, reason TEXT NOT NULL,
                source TEXT NOT NULL, observed TEXT NOT NULL, outcome TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS pending_tid ON atm_receipts(tid) WHERE outcome IS NULL;
            CREATE TABLE IF NOT EXISTS nsd_attempt(
              ticket INTEGER PRIMARY KEY REFERENCES tickets(id),
              state TEXT NOT NULL CHECK(state IN ('sending','returned')), stamp TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active ON tickets(tid) WHERE archived IS NULL;
        """)

    def items(self,archive=False):
        where='IS NOT NULL' if archive else 'IS NULL'
        return self.db.execute('SELECT * FROM tickets WHERE archived '+where+' ORDER BY id DESC').fetchall()

    def add(self,rows):
        stamp=datetime.now().astimezone().isoformat(timespec='seconds')
        added=0
        with self.db:
            for grp,tid,reason in rows:
                if not re.fullmatch(r'ATM[0-9]+',tid) or not reason:
                    raise ValueError('Некорректная карточка. Изменения отменены.')
                added+=self.db.execute("""INSERT INTO tickets(tid,grp,reason,recorded) VALUES(?,?,?,?)
                        ON CONFLICT(tid) WHERE archived IS NULL DO NOTHING""",(tid,grp,reason,stamp)).rowcount
        return added

    def staged(self):
        return {r['tid']:r for r in self.db.execute("""
            SELECT * FROM atm_receipts WHERE outcome IS NULL ORDER BY id""")}

    def stage(self,row,source):
        group,tid,reason=row
        nsd_fields(dict(tid=tid,grp=group,reason=reason))
        if source not in ('explicit','single','manual'):raise ValueError('Не подтверждён источник отметки.')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.db.execute('SELECT 1 FROM tickets WHERE tid=? AND archived IS NULL',(tid,)).fetchone():
                return False
            return bool(self.db.execute("""INSERT INTO atm_receipts(tid,grp,reason,source,observed)
                        VALUES(?,?,?,?,?) ON CONFLICT(tid) WHERE outcome IS NULL DO NOTHING""",
                        (tid,group,reason,source,datetime.now().astimezone().isoformat(timespec='seconds'))).rowcount)

    def settle(self,records,discard=False):
        if not records:raise ValueError('Выберите отметки.')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            for entry in records:
                row=self.db.execute('SELECT * FROM atm_receipts WHERE id=? AND outcome IS NULL',(entry['id'],)).fetchone()
                if not row or tuple(row)!=tuple(entry):raise ValueError('Журнал изменился. Обновите очередь.')
                if not discard:
                    added=self.db.execute("""INSERT INTO tickets(tid,grp,reason,recorded) VALUES(?,?,?,?)
                            ON CONFLICT(tid) WHERE archived IS NULL DO NOTHING""",
                            (row['tid'],row['grp'],row['reason'],row['observed'])).rowcount
                    if not added:raise ValueError('Есть активная заявка по '+row['tid']+'. Сверьте журнал.')
                self.db.execute('UPDATE atm_receipts SET outcome=? WHERE id=?',
                            ('discarded' if discard else 'confirmed',row['id']))


    def pending(self,key):
        row=self.db.execute("""SELECT * FROM tickets WHERE id=? AND archived IS NULL
                            AND ref IS NULL AND NOT EXISTS(SELECT 1 FROM nsd_attempt WHERE ticket=tickets.id)""",(key,)).fetchone()
        if row is None:raise ValueError('Запись уже обработана или требует сверки в NSD.')
        return row

    def reserve(self,key,tid,fields):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            r=self.pending(key)
            if r['tid']!=tid or nsd_job(r)!=fields:raise ValueError('Поля заявки изменились.')
            self.db.execute("INSERT INTO nsd_attempt(ticket,state,stamp) VALUES(?, 'sending',?)",
                            (key,datetime.now().astimezone().isoformat(timespec='seconds')))

    def returned(self,key):
        with self.db:
            if not self.db.execute("UPDATE nsd_attempt SET state='returned' WHERE ticket=? AND state='sending'",(key,)).rowcount:
                raise ValueError('Результат изменился. Сверьте запись в NSD.')

    def attempts(self):
        return dict(self.db.execute('SELECT ticket,state FROM nsd_attempt'))

    def reset_attempt(self,key):
        with self.db:
            self.db.execute("""DELETE FROM nsd_attempt WHERE ticket=? AND ticket IN
                (SELECT id FROM tickets WHERE ref IS NULL AND archived IS NULL)""",(key,))


    def register(self,num,ref):
        import sqlite3
        ref=ref.strip()
        if not ref or len(ref)>100 or not ref.isprintable():
            raise ValueError('Введите номер из Naumen длиной до 100 символов.')
        try:
            with self.db:
                if not self.db.execute('UPDATE tickets SET ref=? WHERE id=? AND ref IS NULL AND archived IS NULL',(ref,num)).rowcount:
                    raise ValueError('Запись уже изменена. Обновите список.')
        except sqlite3.IntegrityError:
            raise ValueError('Такой номер уже указан в журнале.') from None

    def archive(self,num):
        with self.db:
            if not self.db.execute('UPDATE tickets SET archived=? WHERE id=? AND archived IS NULL AND ref IS NOT NULL',
                (datetime.now().astimezone().isoformat(timespec='seconds'),num)).rowcount:
                raise ValueError('Сначала укажите номер зарегистрированного инцидента.')

    def close(self):
        self.db.close()


def confirmed_rows(records,text):
    ids=list(dict.fromkeys(x.strip().upper() for x in text.splitlines() if x.strip()))
    if not ids:
        raise ValueError('Вставьте подтверждённые TID по одному в строке.')
    lookup={}
    for record in records:
        tid=record[1]
        lookup[tid]=record if tid not in lookup else None
    invalid=[tid for tid in ids if not lookup.get(tid)]
    if invalid:
        raise ValueError('Нет однозначного совпадения в отчёте. Ничего не добавлено.\n'+'\n'.join(invalid[:10]))
    return [lookup[tid] for tid in ids]


def ticket_text(item,training=False):
    title=('УЧЕБНЫЙ ПРИМЕР   /   ' if training else '')+item['tid']+' — '+item['reason']
    body=(f"Банкомат {item['tid']}\nГруппа {item['grp']}\nПризнаки по отчёту SmartVista — {item['reason']}\n"
          f"{'Учебная отправка' if training else 'Отправка команды подтверждена оператором'}. "
          f"Время записи {item['recorded'].replace('T',' ')}.")
    return title,body


def worklist(history, choices=None):
    """One TID per line. An unreliable group must never supply a branch silently."""
    choices=choices or {}
    groups=defaultdict(list)
    for group,opened,down,issue in history:
        reasons={tid:why for _,tid,why in analyse(group,opened,down,set())[0]}
        for tid,raw in opened.items():
            groups[tid].append((group,tid,reasons.get(tid,''),money(raw),issue))
    accepted={}
    review={}
    details=[]
    all_sources={}
    for tid,rows in groups.items():
        duplicate=len(rows)>1
        candidate=any(r[2] for r in rows)
        unknown=any(not r[3] for r in rows)
        if not duplicate and not candidate and not unknown:continue
        if duplicate or unknown:
            for group,_,reason,amount,issue in rows:
                details.append(((group,tid,amount or 'Неясно',reason or '—',
                                 'Повтор TID' if duplicate else 'Неясный BYN'),True))
        if duplicate and not candidate and not unknown:continue
        all_sources[tid]=rows
        if duplicate:
            options=[r[:3] for r in rows if r[2] and not r[4]]
            if choices.get(tid) in options:
                accepted[tid]=choices[tid]
            else:
                review[tid]=(f'Групп · {len(rows)}','Повтор TID · сверить группу')
        elif candidate:
            # Positive evidence of a dispenser fault is independent of the balance.
            accepted[tid]=rows[0][:3]
        else:
            review[tid]=(rows[0][0],'Неясный BYN · нет подтверждённой причины')
    return accepted,review,details,all_sources

def complete_pass(history,kind,demo):
    return (kind=='done' and not demo and [r[0] for r in history]==GROUPS)

def claim_nsd(book,rows):
    """Only after the operator confirms the exact visible selection. One commit per list."""
    if book.training or not rows or len({r[1] for r in rows})!=len(rows):
        raise ValueError('Нужен рабочий список без повторов TID.')
    ids=[]
    with book.db:
        book.db.execute('BEGIN IMMEDIATE')
        pending=book.staged()
        active={r['tid']:r for r in book.items()}
        attempts=book.attempts()
        for group,tid,reason in rows:
            nsd_fields(dict(tid=tid,grp=group,reason=reason))
            row=active.get(tid)
            note=pending.get(tid)
            for entry in (row,note):
                if entry and (entry['grp'],entry['reason'])!=(group,reason):
                    raise ValueError(tid+' · группа или причина в журнале отличаются. Сверьте предыдущую запись.')
            if row:
                if row['ref'] or row['id'] in attempts:raise ValueError(tid+' · уже есть запись. Сверьте журнал NSD.')
                key=row['id']
            else:
                stamp=note['observed'] if note else datetime.now().astimezone().isoformat(timespec='seconds')
                key=book.db.execute('INSERT INTO tickets(tid,grp,reason,recorded) VALUES(?,?,?,?)',
                        (tid,group,reason,stamp)).lastrowid
            if note:book.db.execute("UPDATE atm_receipts SET outcome='confirmed' WHERE id=?",(note['id'],))
            ids.append(key)
    return ids


class ATMDesk:
    """The report doubles as the operator and NSD selection list."""
    def setup_desk(self,p):
        self.extra=Automation(self.app)
        self.running=''
        self.marked=set()
        self.decisions={}
        self.snapshot={}
        self.staged={}
        self.previous={}
        self.pending={}
        self.needs={}
        self.raw_sources={}
        self.eligible={}
        self.copy_next=tk.BooleanVar(value=True)
        self.tids={}
        self.menu=tk.Menu(p,tearoff=False,bg=CARD,fg=INK,activebackground='#802132',activeforeground=INK)
        for title,fn in [('Журнал NSD',self.incidents),('Журнал проверки',self.log),('Сохранить CSV',self.export),
                         ('Проверить доступ к SmartVista',lambda:self.start('check')),('Проверить страницу NSD',self.diagnose),
                         ('Снять отметку об отправке',self.drop_observation),('Учебный пример',self.example)]:
            self.menu.add_command(label=title,command=fn)
        self.menu.add_checkbutton(label='Копировать следующий TID при учёте',variable=self.copy_next)
        self.reload_ledger()

    def popup(self):
        if self.running or self.task.proc:return
        self.menu.tk_popup(self.more.winfo_rootx(),self.more.winfo_rooty()+self.more.winfo_height())

    def reload_ledger(self):
        self.ledger_error=''
        self.staged={};self.previous={};self.pending={}
        if self.demo:return
        try:
            with closing(IncidentBook(self.app.profile)) as book:
                self.staged=book.staged()
                self.previous={r['tid']:r for r in book.items()}
                self.pending=book.attempts()
        except (sqlite3.Error,OSError) as exc:self.ledger_error='Журнал недоступен · '+str(exc)

    def desk_entries(self):
        result=[]
        self.eligible={}
        self.tids={}
        dataset=dict(self.snapshot)
        allow=self.report_ready and not self.demo and not self.ledger_error
        if not self.history and not self.task.proc and not self.demo and not self.ledger_error:
            allow=True
            for r in list(self.staged.values())+list(self.previous.values()):
                if 'ref' in r.keys() and r['ref']:continue
                dataset[r['tid']]=(r['grp'],r['tid'],r['reason'])
        for tid,raw in dataset.items():
            grp,_,reason=raw
            old=self.previous.get(tid)
            stage=self.staged.get(tid)
            ok=allow
            state='Готов к выбору'
            if self.demo:state='Пример';ok=False
            elif not allow:state='Идёт проверка' if self.task.proc else 'Нет итогов'
            elif old and old['ref']:state='NSD · '+old['ref'];ok=False
            elif old and old['id'] in self.pending:
                state=NSD_STATES[self.pending[old['id']]];ok=False
            elif any(r is not None and (r['grp'],r['reason'])!=(grp,reason) for r in (stage,old)):
                state='Сверить журнал';ok=False
            elif old:state='Черновик NSD'
            elif stage:state='Отправлено · '+stage['observed'][11:16]
            elif tid in self.decisions:state='Группа сверена'
            if ok:self.eligible[tid]=raw
            if tid==getattr(self,'watch_tid',None) and self.running=='watch':state='Текущий ATM'
            mark='✓' if ok and tid in self.marked else '□' if ok else '—'
            self.tids[tid]=tid
            result.append((tid,(mark,tid,grp,reason,state),False))
        for tid,(group,reason) in self.needs.items():
            self.tids[tid]=tid
            result.append((tid,('—',tid,group,reason,'Сверить вручную'),True))
        return result

    def redraw(self):
        tree=self.tree
        old=tree.selection()
        tree.delete(*tree.get_children())
        q=self.query.get().casefold().strip()
        entries=self.desk_entries()
        self.marked.intersection_update(self.eligible)
        if self.mode:
            entries=[('r'+str(i),v,bad) for i,(v,bad) in enumerate(self.records[self.mode])]
        for i,(iid,vals,bad) in enumerate(entries):
            if q and q not in ' '.join(map(str,vals)).casefold():continue
            tree.insert('',END,iid=iid,values=vals,tags=('bad' if bad else 'alt' if i%2 else '',))
        if old and tree.exists(old[0]):tree.selection_set(old[0])
        self.actions()

    def visible(self):
        if self.mode:return []
        return [tid for tid in self.tree.get_children() if tid in self.eligible]

    def selected_ids(self):
        return [tid for tid in self.visible() if tid in self.marked]

    def actions(self):
        visible=self.visible()
        picked=self.selected_ids()
        busy=bool(self.running or self.task.proc)
        stop=self.running in ('send','diagnose')
        self.register_btn.configure(text='Остановить' if stop else 'Зарегистрировать в NSD'+(f' · {len(picked)}' if picked else ''),
              state='normal' if stop or (not busy and picked) else 'disabled')
        self.watch_btn.configure(text='Остановить учёт' if self.running=='watch' else 'Учёт отправки',
              state='normal' if self.running=='watch' or (not busy and self.report_ready and self.unseen()) else 'disabled')
        self.selectbtn.configure(text='Снять все' if picked and len(picked)==len(visible) else 'Выбрать все',
              state='normal' if visible and not busy else 'disabled')
        self.more.configure(state='disabled' if busy else 'normal')
        self.scanbtn.configure(state='disabled' if self.running else 'normal')
        hint=f'Доступно {len(visible)}   ·   Выбрано {len(picked)}' if not self.mode else f'Строк · {len(self.tree.get_children())}'
        self.counter.configure(text=('ПРИМЕР   /   ' if self.demo else '')+hint)
        self.help_line.configure(text=self.ledger_error or (
            'Не найдено совпадений. Очистите поле «Найти».' if self.query.get().strip() and not self.tree.get_children() else
            'Нет подтверждённых сбоев. Откройте «Ход проверки» и сверьте замечания.' if self.report_ready and self.warn and not self.snapshot and not self.needs and not self.mode else
            'Отметьте ATM галочкой для NSD. Двойной щелчок по повтору — сверка группы.' if not self.mode and self.needs else
            'Отметьте уже обработанные ATM галочкой. Двойной щелчок по строке копирует TID.' if not self.mode and visible else
            'Двойной щелчок по TID показывает сведения для сверки.' if self.mode==2 else
            'Нажмите «Проверить 23 группы», чтобы получить список.' if not self.history and not self.previous and not self.staged else
            'Для отправки вернитесь на вкладку «Банкоматы».' if self.mode else
            'Доступных для отправки записей нет. Проверьте статусы в таблице и журнал NSD.'))

    def toggle_all(self):
        visible=self.visible()
        if self.running or not visible:return
        if all(i in self.marked for i in visible):self.marked.difference_update(visible)
        else:self.marked.update(visible)
        self.refresh()

    def pick_row(self,event):
        if self.mode!=0 or self.running or self.task.proc:return
        tid=self.tree.identify_row(event.y)
        if not tid:return
        if tid in self.needs and self.tree.identify_column(event.x)=='#5':
            self.resolve(tid)
            return 'break'
        if self.tree.identify_column(event.x)=='#1':
            self.toggle_id(tid)
            return 'break'

    def toggle_id(self,tid):
        if not self.mode and not self.running and not self.task.proc and tid in self.eligible:
            self.marked.symmetric_difference_update([tid])
            self.tree.set(tid,'c0','✓' if tid in self.marked else '□')
            self.tree.selection_set(tid)
            self.actions()
        return 'break'

    def double(self,event):
        key=self.tree.identify_row(event.y)
        if not key or self.mode==1:return 'break'
        if self.mode==0 and self.tree.identify_column(event.x)=='#1':return 'break'
        tid=self.tree.item(key,'values')[1]
        if self.mode==2 or tid in self.needs or tid in self.decisions:self.resolve(tid)
        else:self.app.copy(tid)
        return 'break'

    def resolve(self,tid):
        if self.running or self.task.proc:return
        rows=self.raw_sources.get(tid,[])
        if not rows:return
        w=Toplevel(self.app,bg=BG,padx=16,pady=14)
        self.app._size_dialog(w,830,400)
        w.title('Сверка · '+tid);w.transient(self.app)
        titles(w,tid,'Сведения из отчёта')
        txt(w,'Сверьте группу и причину в SmartVista. Неясный остаток не означает 0 BYN.',13,INK,True,wraplength=760).pack(fill=X,pady=(0,8))
        footer=row(w,(10,0),'bottom')
        t=table(w,[('Группа',142),('BYN',98),('Причина в отчёте',298),('Филиал',90)])
        for i,(group,_,reason,balance,issue) in enumerate(rows):
            t.insert('',END,iid=str(i),values=(group,balance or 'Неясно',reason or 'Не подтверждена',group[2:5]))
        def choose():
            if not t.selection():return
            item=rows[int(t.selection()[0])]
            if not item[2] or item[4]:
                return messagebox.showwarning('Сверка','Для этой строки нет подтверждённой причины. Повторите проверку.',parent=w)
            self.decisions[tid]=item[:3]
            self.marked.discard(tid)
            w.destroy()
            self.select(0)
            self.update()
            if self.tree.exists(tid):self.tree.see(tid)
        if self.report_ready and len(rows)>1 and any(r[2] and not r[4] for r in rows):
            act(footer,'Подтверждаю выбранную группу',choose,True)
        act(footer,'Закрыть окно',w.destroy,side=RIGHT)
        w.grab_set()

    def send(self):
        if self.running in ('send','diagnose'):return self.stop_extra()
        if self.running or self.task.proc or self.demo or self.app.exclusive():return
        ids=self.selected_ids()
        if not ids:return
        picked=[self.eligible[tid] for tid in ids]
        w=Toplevel(self.app,bg=BG,padx=16,pady=14)
        self.app._size_dialog(w,920,480)
        w.title('Регистрация NSD');w.transient(self.app)
        titles(w,'Регистрация NSD',f'Заявок · {len(ids)}')
        txt(w,'Подтвердите отправку команды по каждому ATM и отсутствие дублей в NSD. После подтверждения переключитесь на главную NSD в Firefox в течение 25 секунд.',13,INK,True,wraplength=820).pack(fill=X,pady=(0,8))
        footer=row(w,(12,0),'bottom')
        t=table(w,[('№ ATM',106),('Филиал',88),('Действие',490),('TID',107)])
        for grp,tid,cause in picked:
            fields=nsd_job(dict(grp=grp,tid=tid,reason=cause))
            t.insert('',END,values=(*fields,tid))
        def go():
            try:
                with closing(IncidentBook(self.app.profile)) as book:keys=claim_nsd(book,picked)
            except (ValueError,OSError,sqlite3.Error) as exc:
                messagebox.showwarning('NSD',str(exc),parent=w)
                w.destroy();self.reload_ledger();self.refresh()
                return
            w.destroy()
            self.launch('send',('nsd',str(self.app.profile),keys))
        act(footer,'Подтверждаю · создать заявки',go,True)
        act(footer,'Назад',w.destroy,side=RIGHT)
        w.bind('<Escape>',lambda e:w.destroy())
        w.grab_set()

    def diagnose(self):
        if self.demo or self.app.exclusive():return
        self.launch('diagnose',('nsd',str(self.app.profile),None))

    def launch(self,mode,args):
        if self.running or self.task.proc or self.demo or self.app.exclusive():return
        try:self.extra.start(args,self.extra_event,timeout=50)
        except Exception as exc:
            self.note.configure(text=str(exc),fg=SIGNAL)
            self.reload_ledger();self.refresh()
            return
        self.running=mode
        self.app.live('Учёт ATM' if mode=='watch' else 'NSD',self.stop_extra)
        self.actions()
        self.note.configure(text='Подключение к мониторингу…' if mode=='watch' else 'Переключитесь на главную NSD в Firefox.',fg=INK)

    def stop_extra(self):
        was=self.running
        self.extra.stop()
        self.extra_event('error','Остановлено. Сверьте результат последней заявки в NSD.' if was=='send' else 'Остановлено. Отметки сохранены.')

    def unseen(self):
        if not self.report_ready:return []
        return [tid for tid in self.visible() if tid not in self.staged and tid not in self.previous]

    def watch(self):
        if self.running=='watch':return self.stop_extra()
        self.launch('watch',('observe_receipts',))

    def advance(self):
        left=self.unseen()
        if not left:
            self.extra.stop()
            self.extra_event('done','Все видимые отправки учтены. Проверьте выбранные ATM перед регистрацией.')
            return
        self.watch_tid=left[0]
        self.refresh()
        self.tree.selection_set(self.watch_tid)
        self.tree.see(self.watch_tid)
        msg='Текущий ATM · '+self.watch_tid+'   /   Команду отправляет оператор'
        if self.copy_next.get():
            try:self.app.copy(self.watch_tid)
            except tk.TclError:msg+=' · Буфер занят'
        self.note.configure(text=msg,fg=INK)

    def extra_event(self,kind,data):
        if kind=='pulse':return
        if kind in ('error','done','ready'):
            self.running=''
            self.watch_tid=None
            self.app.live()
            self.reload_ledger()
            self.refresh()
        elif kind=='progress':
            self.reload_ledger();self.refresh()
        elif kind=='listening':
            self.advance()
            return
        elif kind=='notice':
            origin,tid=data
            if tid in self.staged and origin!='mismatch':return
            if self.running!='watch' or origin not in ('explicit','single') or tid!=getattr(self,'watch_tid',None) or tid not in self.eligible:
                self.extra.stop()
                self.extra_event('error','Номер не совпал. Сверьте результат, затем поставьте галочку вручную. Не отправляйте команду повторно.')
                return
            try:
                with closing(IncidentBook(self.app.profile)) as book:
                    if not book.stage(self.eligible[tid],origin):raise ValueError('Уже есть запись. Проверьте журнал NSD.')
            except (ValueError,sqlite3.Error,OSError) as exc:
                self.extra.stop()
                return self.extra_event('error',str(exc))
            self.marked.add(tid)
            self.reload_ledger()
            self.refresh()
            self.advance()
            return
        self.trace(str(data))
        self.note.configure(text=str(data),fg=SIGNAL if kind=='error' else INK)

    def drop_observation(self):
        if self.running or self.demo or self.mode or not self.tree.selection():return
        tid=self.tree.selection()[0]
        if tid not in self.staged:
            self.note.configure(text='Выберите строку со статусом «Отправлено».')
            return
        if messagebox.askyesno('Снять отметку',f'Убрать локальную отметку {tid}? Состояние SmartVista не изменится.',default='no'):
            with closing(IncidentBook(self.app.profile)) as book:book.settle([self.staged[tid]],True)
            self.marked.discard(tid)
            self.reload_ledger();self.refresh()


class NSDWindow:
    def __init__(self,parent):
        self.parent=parent
        self.app=parent.app
        self.book=parent.book
        self.task=Automation(self.app)
        self.win=w=Toplevel(parent.win,bg=BG,padx=16,pady=14)
        w.title('ATM Watch   /   Регистрация в NSD')
        w.transient(parent.win)
        self.app._size_dialog(w,1060,600)
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.bind('<Escape>',lambda e:self.close())
        titles(w,'Регистрация в NSD','Действия с ATM')
        txt(w,'Откройте главную оператора NSD в Firefox. Выделите проверенные строки и нажмите «Зарегистрировать».',13,INK,True).pack(fill=X)
        txt(w,'Ctrl и Shift для выбора. При двух причинах приоритет у диспенсера. Сверьте банк и остальные значения по умолчанию.',12,MUTED,wraplength=900).pack(fill=X,pady=(5,10))
        bar=row(w,(10,0),'bottom')
        self.run=act(bar,'Зарегистрировать',self.send,True)
        self.all=act(bar,'Все новые',self.select_all)
        self.diagnose=act(bar,'Проверить форму',self.inspect)
        self.reset=act(bar,'Разрешить повтор',self.release)
        self.stop=act(bar,'Назад',self.close,side=RIGHT)
        self.note=txt(w,'',13,MUTED,wraplength=890)
        self.note.pack(side='bottom',fill=X,pady=(8,0))
        self.count=txt(w,'',12,INK)
        self.count.pack(side='bottom',fill=X,pady=(8,0))
        self.tree=table(w,[('TID',110),('№ ATM',85),('Филиал',80),('Действие NSD',422),('Результат',185)])
        self.tree.configure(selectmode='extended')
        self.tree.bind('<<TreeviewSelect>>',self.controls)
        self.refresh()
        self.note.configure(text='После «Сохранить» автоматически обрабатывается следующий ATM. Номера заявок не проверяются.')
        w.grab_set()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.attempts=self.book.attempts()
        self.pending={}
        for r in reversed(self.book.items()):
            if r['ref']:continue
            key=r['id']
            try:
                atm,branch,action=nsd_job(r)
                state=NSD_STATES.get(self.attempts.get(key),'Готово')
                if key not in self.attempts:self.pending[key]=r
            except ValueError:
                atm=branch=action='—'
                state='Проверьте поля'
            self.tree.insert('',END,iid=str(key),values=(r['tid'],atm,branch,action,state),
                             tags=('bad' if key not in self.pending else '',))
        self.controls()

    def ids(self):
        return [int(x) for x in self.tree.selection() if int(x) in self.pending]

    def select_all(self):
        self.tree.selection_set([str(i) for i in self.pending])

    def controls(self,event=None):
        busy=self.task.proc is not None
        sel=self.tree.selection()
        ids=self.ids()
        self.count.configure(text=f'Доступно · {len(self.pending)}     Выбрано к отправке · {len(ids)}     Без номера · {len(self.tree.get_children())}')
        for b,ok in ((self.run,ids),(self.all,self.pending),(self.diagnose,True),(self.reset,len(sel)==1 and int(sel[0]) in self.attempts)):
            b.configure(state='normal' if ok and not busy else 'disabled')
        self.stop.configure(text='Остановить' if busy else 'Назад')

    def release(self):
        sel=self.tree.selection()
        if self.task.proc or len(sel)!=1:return
        key=int(sel[0])
        if key not in self.attempts:return
        tid=self.tree.item(sel[0],'values')[0]
        if messagebox.askyesno('Повторная отправка',f'Проверили в NSD, что для {tid} заявка точно не создана?\n'
                               'Если она есть, нажмите «Нет» и укажите её номер в журнале.',parent=self.win,default='no'):
            self.book.reset_attempt(key)
            self.refresh()

    def send(self):
        ids=self.ids()
        if not ids or self.task.proc or self.app.exclusive() or self.parent.demo:return
        if not messagebox.askyesno('Создать заявки NSD',
                f'Будет нажато «Сохранить» для каждой выбранной записи. Всего {len(ids)}.\n'
                'Другие открытые заявки в NSD автоматически не проверяются. Вы сверили отсутствие дублей?\n\n'
                'После подтверждения переключитесь в Firefox на главную NSD в течение 25 секунд. Оставайтесь на вкладке до окончания.',
                parent=self.win,default='no'):return
        self.launch(ids)

    def inspect(self):
        if not self.task.proc and not self.app.exclusive():self.launch(None)

    def launch(self,ids):
        self.diagnostic=ids is None
        try:
            self.task.start(('nsd',str(self.app.profile),ids),self.receive,timeout=42)
        except Exception as exc:
            self.note.configure(text=str(exc),fg=SIGNAL)
            return
        self.app.live('NSD',self.cancel)
        self.controls()
        self.note.configure(text='Переключитесь на страницу NSD в Firefox.',fg=INK)

    def receive(self,kind,data):
        if kind in ('done','error','ready'):
            self.app.live()
            self.refresh()
            self.parent.refresh()
            if not self.diagnostic:self.app.record('ATM','NSD · '+('Очередь остановлена' if kind=='error' else 'Обработка завершена'))
        elif kind=='progress':
            self.refresh()
        self.note.configure(text=str(data),fg=SIGNAL if kind=='error' else INK)

    def cancel(self):
        self.task.stop()
        self.receive('error','Проверка остановлена.' if self.diagnostic else 'Остановлено. Сверьте последнюю попытку в NSD перед повтором.')

    def close(self):
        if self.task.proc:return self.cancel()
        self.win.destroy()
        self.parent.refresh()
        self.parent.win.grab_set()


class IncidentWindow:
    def __init__(self,atm):
        self.atm=atm
        self.app=atm.app
        self.demo=atm.demo
        self.records=[row for row,_ in atm.records[0]]
        self.book=IncidentBook(None if self.demo else self.app.profile)
        self.win=w=Toplevel(self.app,bg=BG,padx=16,pady=14)
        w.title('ATM Watch   /   Инциденты')
        w.transient(self.app)
        self.app._size_dialog(w,1020,630)
        w.bind('<Destroy>',lambda e:self.book.close() if e.widget==w else None)
        w.bind('<Escape>',lambda e:w.destroy())
        bar=titles(w,'Инциденты','Учебный стенд' if self.demo else 'Локальный журнал')
        act(bar,'Закрыть окно',w.destroy,side=RIGHT)
        info=('УЧЕБНЫЙ РЕЖИМ    /    Вымышленные TID и номера. Данные исчезнут при закрытии окна.' if self.demo
              else 'Здесь хранится история NSD. Для новых заявок используйте галочки в списке «Банкоматы».')
        txt(w,info,13,SIGNAL,True).pack(fill=X,pady=(0,12))
        bar=row(w,(0,10))
        self.archive_mode=False
        self.tabs=[Segment(bar,'Очередь',lambda:self.show(False)),Segment(bar,'Архив',lambda:self.show(True))]
        act(bar,'Обновить',self.refresh)
        if self.demo:
            self.fault=tk.BooleanVar(value=False)
            self.do=act(bar,'Запустить пример',lambda:self.simulate(0),True,RIGHT)
            self.faultbox=tick(bar,self.fault,'Сбой связи')
            self.faultbox.pack(side=RIGHT)
        else:

            act(bar,'Сохранённые заявки',lambda:NSDWindow(self),False,RIGHT)
        self.summary=txt(w,'',12,MUTED)
        self.summary.pack(fill=X,pady=(0,8))
        footer=row(w,(10,0),'bottom')
        self.copy_title=act(footer,'Копировать тему',lambda:self.copy(0))
        self.copy_body=act(footer,'Копировать текст',lambda:self.copy(1))
        self.arch=act(footer,'В архив',self.archive,side=RIGHT)
        self.reg=act(footer,'Указать № Naumen',self.register,True,RIGHT)
        bottom=pane(w)
        bottom.pack(side='bottom',fill=X,pady=(9,0))
        ns=row(bottom,(0,6))
        txt(ns,'NSD',13,SIGNAL,True).pack(side=LEFT,padx=(0,10))
        self.nbuttons=[act(ns,label,lambda i=i:self.copy_field(i)) for i,label in enumerate(('ATM','Филиал'))]
        self.cause=txt(ns,'',12,MUTED)
        self.cause.pack(side=LEFT)
        self.details=edit(bottom,5,False,13)
        self.note=txt(bottom,'',12,MUTED)
        self.note.pack(fill=X,pady=(8,0))
        self.tree=table(w,[('TID',120),('Группа',140),('Причина',295),('№ Naumen / статус',185),('Записано',140)])
        self.tree.bind('<<TreeviewSelect>>',self.display)
        self.mapping={}
        self.busy=False
        self.show(False)
        self.message('Запустите имитацию закрытия и регистрации.' if self.demo else
            'Новые ATM отображаются в основном списке ATM Watch. Здесь сохранены черновики и история NSD.')
        w.grab_set()

    def message(self,s):
        self.note.configure(text=s)

    def show(self,archive):
        self.archive_mode=archive
        for i,b in enumerate(self.tabs):
            b.set_active(i==archive)
        self.refresh()

    def refresh(self):
        t=self.tree
        selected=t.selection()
        t.delete(*t.get_children())
        self.mapping={str(x['id']):x for x in self.book.items(self.archive_mode)}
        attempts=self.book.attempts()
        for i,(k,r) in enumerate(self.mapping.items()):
            t.insert('',END,iid=k,values=(r['tid'],r['grp'],r['reason'],r['ref'] or NSD_STATES.get(attempts.get(r['id']),'Черновик'),
                       r['recorded'][:16].replace('T',' ')),tags=('alt' if i%2 else '',))
        count=sum(not x['ref'] for x in self.mapping.values())
        self.summary.configure(text=f'Всего · {len(self.mapping)}     Без номера · {count}     С номером · {len(self.mapping)-count}')
        if self.mapping:
            t.selection_set(selected[0] if selected and selected[0] in self.mapping else next(iter(self.mapping)))
        self.display()

    def current(self):
        sel=self.tree.selection()
        return self.mapping.get(sel[0]) if sel else None

    def display(self,e=None):
        r=self.current()
        if r:
            title,body=ticket_text(r,self.demo)
            replace_text(self.details,title+'\n'+body)
        else:
            replace_text(self.details,'Выберите запись для просмотра темы и текста инцидента.')
        try:
            fields=nsd_fields(r) if r else None
            self.cause.configure(text=nsd_job(r)[2] if fields else 'Выберите заявку')
        except ValueError as exc:
            fields=None
            self.cause.configure(text=str(exc))
        for i,b in enumerate(self.nbuttons):
            b.configure(text=('ATM  ','Филиал  ')[i]+(fields[i] if fields else '—'),
                        state='normal' if fields and not self.busy else 'disabled')
        for btn,enable in ((self.copy_title,r),(self.copy_body,r),
                           (self.reg,r and not r['ref'] and not self.archive_mode),
                           (self.arch,r and r['ref'] and not self.archive_mode and not self.demo)):
            btn.configure(state='normal' if enable and not self.busy else 'disabled')

    def copy_field(self,i):
        r=self.current()
        if r and not self.busy:
            self.app.copy(nsd_fields(r)[i])
            self.message(('Номер банкомата','Код филиала')[i]+' скопирован. Проверьте поле в NSD.')

    def copy(self,index):
        r=self.current()
        if r:
            self.app.copy(ticket_text(r,self.demo)[index])
            self.message('Скопировано. Проверьте данные перед вставкой.')

    def register(self):
        from tkinter import simpledialog
        r=self.current()
        if r:
            ref=simpledialog.askstring('Номер инцидента',f"{r['tid']}   /   Введите уже выданный номер Naumen",parent=self.win)
            if ref:
                self.book.register(r['id'],ref)
                self.refresh()
                for key,item in self.mapping.items():
                    if not item['ref']:
                        self.tree.selection_set(key)
                        self.tree.see(key)
                        break
                self.message('Номер записан в локальном журнале.')

    def archive(self):
        r=self.current()
        if r and messagebox.askyesno('В архив',f"{r['tid']} снова в работе и случай завершён? После переноса можно добавить новый случай по этому TID.",parent=self.win):
            self.book.archive(r['id'])
            self.refresh()

    def simulate(self,index):
        # Сценарий ограничен фиксированными вымышленными данными и базой в памяти.
        if not self.demo or not self.book.training:
            return
        if index==0:
            self.busy=True
            self.do.configure(state='disabled')
            self.faultbox.configure(state='disabled')
            self.show(False)
            self.message('1 / 2    Имитация закрытия четырёх учебных ATM…')
            self.win.after(650,lambda:self.simulate(1))
        elif index==1:
            allowed={'ATM00001','ATM00002','ATM00003','ATM00007'}
            if self.fault.get():
                allowed.remove('ATM00007')
            self.book.add([r for r in self.records if r[1] in allowed])
            self.show(False)
            self.message('2 / 2    Имитация регистрации по подтверждённым учебным TID…')
            self.win.after(650,lambda:self.simulate(2))
        else:
            for r in self.book.items():
                if r['ref'] or self.fault.get() and r['tid']=='ATM00002':
                    continue
                nsd_fields(r)
                self.book.register(r['id'],'DEMO-'+str(r['id']).zfill(4))
            self.busy=False
            self.do.configure(state='normal')
            self.faultbox.configure(state='normal')
            self.show(False)
            self.message('ATM00007 без подтверждения. ATM00002 без номера. Снимите «Сбой связи» и повторите.'
                         if self.fault.get() and len(self.book.items())<4 else 'Имитация завершена. Существующие номера сохранены.')


class ATMView(ATMDesk):
    cols = ([('NSD',54),('Банкомат',121),('Группа',148),('Причина',267),('Статус',177)],
            [('Группа',160),('Открыто',90),('Проблемы',110),('BYN прочитано',140),('Диспенсер / замечания',270)],
            [('Группа',146),('Банкомат',130),('BYN',95),('Причина',218),('Замечание',150)])

    def __init__(self,app,p):
        self.app=app
        self.events=[]
        self.logview=None
        self.request=None
        self.dirty=False
        self.last_stage=''
        self.task=WatchProcess(app)
        self.history=[]
        self.report_ready=False
        self.demo=False
        self.mode=0
        self.records=[[],[],[]]
        self.setup_desk(p)
        bar=titles(p,'ATM Watch')
        self.more=act(bar,'Ещё ▾',self.popup,side=RIGHT)
        self.scanbtn=act(bar,'Проверить 23 группы',lambda:self.start('scan'),True,RIGHT)
        self.stats=[]
        metrics=row(p,(2,14))
        for i,s in enumerate(('ОТКРЫТО ATM','НАЙДЕНО','DISPENSER DOWN','BYN 0.00')):
            metrics.columnconfigure(i,weight=1,uniform='m')
            cell=box(metrics,padx=15,pady=11)
            cell.grid(row=0,column=i,sticky='nsew',padx=(8 if i else 0,0))
            txt(cell,s,12,MUTED,True).pack(anchor='w')
            val=txt(cell,'0',24,INK,True)
            val.pack(anchor='w',pady=(5,0))
            self.stats.append(val)
        self.progress=ttk.Progressbar(p,maximum=len(GROUPS))
        self.progress.pack(fill=X)
        line=row(p,7)
        self.note=txt(line,'Firefox · раскройте фильтры и отметьте «Открыт».',13,MUTED)
        self.position=txt(line,'Группы  0 / 23',13,INK,True)
        self.position.pack(side=RIGHT,padx=(8,14))
        self.note.pack(side=LEFT,fill=X,expand=True)
        self.note.configure(width=1,wraplength=515)
        self.note.bind('<Configure>',lambda e:self.note.configure(wraplength=max(200,e.width-10)))
        bar=row(p,(0,9))
        self.tabs=[]
        for i,name in enumerate(('Банкоматы','Ход проверки','Сверка')):
            self.tabs.append(Segment(bar,name,lambda j=i:self.select(j)))
        self.query=StringVar()
        entry(bar,self.query,22).pack(side=RIGHT)
        txt(bar,'Найти   ',13,MUTED).pack(side=RIGHT)
        self.query.trace_add('write',lambda *_:self.refresh())
        foot=row(p,(9,0),'bottom')
        self.register_btn=act(foot,'Зарегистрировать в NSD',self.send,True,RIGHT)
        self.selectbtn=act(foot,'Выбрать все',self.toggle_all)
        self.watch_btn=act(foot,'Учёт отправки',self.watch)
        self.leave_btn=act(foot,'Выйти из примера',self.leave_demo)
        self.leave_btn.pack_forget()
        self.counter=txt(foot,'',12,MUTED)
        self.counter.pack(side=LEFT,padx=5)
        self.help_line=txt(p,'',12,MUTED,wraplength=800)
        self.help_line.pack(side='bottom',fill=X,pady=(7,0))
        self.tree=table(p,self.cols[0])
        self.tree.bind('<Button-1>',self.pick_row)
        self.tree.bind('<space>',lambda e:self.toggle_id(self.tree.selection()[0]) if self.tree.selection() else None)
        self.tree.bind('<Map>',lambda e:self.update() if self.dirty else None,add='+')
        self.tree.bind('<Double-1>',self.double)
        self.tree.bind('<Control-c>',lambda e:self.copy())
        self.select(0)
        self.update()

    def select(self,i):
        self.mode=i
        for j,b in enumerate(self.tabs):
            b.set_active(j==i)
        headings(self.tree,self.cols[i])
        self.refresh()

    def refresh(self):
        self.redraw()

    def update(self):
        self.dirty=False
        self.records=[[],[],[]]
        unclear=warn=0
        for (g,hits,_,problem,conflicts),(_,raw,ds,original) in zip(reconcile(self.history),self.history):
            count=sum(not money(v) for v in raw.values())
            unclear+=count
            self.records[0].extend((hit,False) for hit in hits)
            self.records[2].extend((hit,True) for hit in conflicts)
            if count:
                problem=(problem+'  ' if problem else '')+f'Неясных BYN · {count}'
            absent=bool(original) and not raw
            warn+=bool(problem)
            self.records[1].append(((g,'—' if absent else len(raw),'—' if problem and not hits else len(hits),
                                      '—' if absent else f'{len(raw)-count}/{len(raw)}',problem or len(ds)),bool(problem)))
        self.snapshot,self.needs,self.records[2],self.raw_sources=worklist(self.history,self.decisions)
        self.records[0]=[(r,False) for r in self.snapshot.values()]
        self.warn=warn
        dup=len({r[0][1] for r in self.records[2] if r[0][-1]=='Повтор TID'})
        hits=len(self.records[0])
        shown=(f'≥ {hits}' if hits else '—') if warn else hits
        total=len({tid for _,opened,_,_ in self.history for tid in opened})
        reasons=[row[2] for row,_ in self.records[0]]
        def metric(n):return (f'≥ {n}' if n else '—') if warn else n
        values=(total,shown,metric(sum('Dispenser Down' in r for r in reasons)),metric(sum('BYN 0.00' in r for r in reasons)))
        for i,v in enumerate(values):
            self.stats[i].configure(text=v,fg=SIGNAL if v and i else INK)
        caution=(f'Нет BYN · {unclear}   ' if unclear else '')+(f'Повторы · {dup}   ' if dup else '')
        self.position.configure(text=caution+f'Группы  {len(self.history)} / 23',fg=SIGNAL if warn else INK)
        self.progress['value']=len(self.history)
        self.refresh()

    def reset(self):
        if self.history and not self.demo and not messagebox.askyesno(APP_NAME,'Заменить текущий отчёт?'):
            return False
        self.report_ready=False
        self.marked.clear();self.decisions.clear()
        self.leave_btn.pack_forget()
        self.history.clear()
        self.query.set('')
        self.select(0)
        return True

    def incidents(self,nsd=False):
        if self.task.proc or self.app.exclusive():
            self.app.set_status('Сначала завершите проверку или управление браузером.','amber')
            return
        self.incident_window=IncidentWindow(self)
        window=self.incident_window.win
        def closed(e):
            if e.widget==window and not self.app.closing:
                self.reload_ledger()
                self.refresh()
        window.bind('<Destroy>',closed,add='+')

    def leave_demo(self):
        if self.demo and not self.task.proc:
            self.reset()
            self.demo=False
            self.reload_ledger()
            self.update()
            self.note.configure(text='Учебный пример завершён. Журнал NSD доступен в меню «Ещё».',fg=MUTED)

    def example(self):
        if not self.reset():
            return
        self.demo=True
        self.reload_ledger()
        self.leave_btn.pack(side=LEFT,padx=(0,8))
        self.history.extend([
            (GROUPS[0],{'ATM00001':'1 200,00','ATM00002':'0.00'},['ATM00001'],''),
            (GROUPS[1],{'ATM00003':'0,00','ATM00004':'830.20'},['ATM00003'],''),
            (GROUPS[2],{'ATM00005':'','ATM00006':'95.00'},[],''),
            (GROUPS[3],{'ATM00006':'90.00','ATM00007':'0.00'},[],'')])
        self.update()
        self.note.configure(text='Учебный пример · рабочие заявки отключены. Имитация доступна через «Ещё → Журнал NSD».',fg=SIGNAL)

    def trace(self,line):
        self.events.append(time.strftime('%H:%M:%S')+'   '+str(line).replace('\n',' / ')[:360])
        self.events=self.events[-350:]
        if self.logview and self.logview.winfo_exists():
            w=self.logview
            follow=w.yview()[1]>=.99
            w.configure(state='normal')
            if len(self.events)==1:w.delete('1.0',END)
            else:w.insert(END,'\n')
            w.insert(END,self.events[-1])
            if int(w.index('end-1c').split('.')[0])>350:w.delete('1.0','2.0')
            w.configure(state='disabled')
            if follow:w.see(END)

    def log(self):
        if self.logview and self.logview.winfo_exists():
            self.logview.winfo_toplevel().lift()
            return
        w=Toplevel(self.app,bg=BG,padx=16,pady=14)
        self.app._size_dialog(w,810,440)
        w.title('ATM Watch   /   Журнал проверки')
        bar=titles(w,'Журнал ATM')
        act(bar,'Копировать',lambda:self.app.copy('\n'.join(self.events)),side=RIGHT)
        w.bind('<Escape>',lambda e:w.destroy())
        self.logview=edit(w)
        self.logview.configure(undo=False)
        replace_text(self.logview,'\n'.join(self.events) or 'Проверка ещё не запускалась.')
        self.logview.see(END)

    def controls(self):
        running=bool(self.task.proc)
        self.actions()
        self.scanbtn.configure(text='Остановить' if running else 'Проверить 23 группы')

    def start(self,mode):
        if self.task.proc:return self.stop()
        if self.app.exclusive():return
        if self.app.sequence_dialog is not None:
            return self.app.set_status('Сначала завершите вход через KeePass.','amber')
        if os.name!='nt':
            return messagebox.showinfo(APP_NAME,'Для SmartVista нужна Windows. Сейчас доступен учебный пример.')
        if mode=='scan' and self.history and not self.demo and not messagebox.askyesno(
                APP_NAME,'Заменить текущий отчёт? Сохраните нужные результаты перед новым проходом.'):
            return
        try:
            self.task.start(mode,self.receive)
        except Exception as exc:
            self.trace('Ошибка запуска · '+str(exc))
            self.note.configure(text='Не удалось запустить ATM Watch. '+str(exc),fg=SIGNAL)
            return
        self.request=mode
        self.start_time=self.group_time=time.monotonic()
        if mode=='scan':
            self.events.clear()
            self.marked.clear();self.decisions.clear()
            self.demo=False
            self.reload_ledger()
            self.report_ready=False
            self.history.clear()
            self.leave_btn.pack_forget()
            self.query.set('')
            self.select(0)
            self.update()
        self.last_stage='ATM Watch 5.1   /   '+('Проверка 23 групп' if mode=='scan' else 'Проверка доступа')
        self.trace(self.last_stage)
        self.note.configure(text=self.last_stage,fg=INK)
        self.controls()
        self.app.live('ATM Watch',self.stop)

    def stop(self):
        if not self.task.proc:return
        self.task.stop()
        self.receive('cancel','Проверка остановлена.')

    def receive(self,kind,data):
        scanning=self.request=='scan'
        now=time.monotonic()
        if kind=='group':
            pos=len(self.history)
            if not scanning or pos>=len(GROUPS) or data['g']!=GROUPS[pos]:
                raise ValueError('Нарушен порядок групп ATM Watch.')
            g,opened,down,issue=(data[k] for k in ('g','opened','down','issue'))
            analyse(g,opened,down,set())
            self.history.append((g,opened,down,issue))
            missing=sum(not money(v) for v in opened.values())
            self.trace(f'{g} · за {now-self.group_time:.1f} с · открыто {len(opened)}, диспенсер {len(down)}, без суммы {missing}'+(' · '+issue if issue else ''))
            self.group_time=now
            if self.app.current_page=='ATM' and self.tree.winfo_ismapped():self.update()
            else:self.dirty=True
            return
        if kind=='status':
            self.last_stage=data
            if scanning and data==GROUPS[0]+'   /   BYN (текущее)':self.group_time=now
        else:
            self.app.live()
            self.update()
            self.controls()
            if kind=='error' and not data.startswith(self.last_stage):
                data=self.last_stage+'   /   '+data
            if scanning:
                n=len(self.history)
                self.report_ready=complete_pass(self.history,kind,self.demo)
                self.reload_ledger()
                self.refresh()
                elapsed=int(now-self.start_time)
                duration=f'{elapsed//60:02}:{elapsed%60:02}'
                if self.report_ready:
                    data=f'23/23 за {duration} · найдено {len(self.snapshot)} · групп с замечаниями {self.warn} · на сверке {len(self.needs)}'
                    summary=data
                elif kind=='done':
                    data=f'Неполный отчёт · {n}/23 за {duration} · групп с замечаниями {self.warn}. См. «Ход проверки».'
                    summary='Неполный отчёт'
                else:
                    data+=f' Обработано {n}/23 за {duration}.'
                    summary='Проверка прервана'
                self.app.record('ATM','ATM · '+summary)
        self.trace(data)
        bad=kind in ('error','cancel') or kind=='done' and (not self.report_ready or self.warn)
        self.note.configure(text=data.replace('\n','  /  '),fg=SIGNAL if bad else INK)
        self.app.set_status('ATM Watch   /   '+data.splitlines()[-1],'amber' if bad else 'muted')

    def copy(self):
        if self.mode!=1 and self.tree.selection():
            self.app.copy(self.tree.item(self.tree.selection()[0],'values')[1])

    def export(self):
        if self.demo or not self.history:
            return self.app.set_status('CSV доступен для рабочего отчёта.','amber')
        if (self.query.get().strip() or self.task.proc or len(self.history)<23 or self.warn) and not messagebox.askyesno(
                APP_NAME,'Отчёт неполный или отфильтрован. Сохранить только видимые строки?'):
            return
        name=filedialog.asksaveasfilename(defaultextension='.csv',initialfile=f'ATM_{len(self.history)}_of_23_{self.mode}.csv')
        if name:
            with open(name,'w',encoding='utf-8-sig',newline='') as f:
                out=csv.writer(f,delimiter=';')
                out.writerow([s for s,_ in self.cols[self.mode]])
                out.writerows(self.tree.item(i,'values') for i in self.tree.get_children())
            self.app.set_status('Отчёт CSV сохранён.')


class WorkViews:
    """Самостоятельные вкладки. Для писем и проверки файлов используется общая дата."""
    cols=[('Префикс',106),('Банк',192),('Система',128),('Токен',78),('Связь с TOKN',270)]
    rcols=[('Лист',156),('Банк',245),('Начало',120),('Конец',120)]

    def __init__(self,app,pages):
        self.app=app
        self.date=StringVar(value=date.today().strftime('%d.%m.%Y'))
        for key,sub in [('files','Проверка папок и Audit'),('letters','15 шаблонов')]:
            bar=titles(pages[key],SECTIONS[key],sub)
            act(bar,'Календарь',lambda:choose_date(app,self.date,self.changed),side=RIGHT)
            datebox=entry(bar,self.date,11)
            datebox.pack(side=RIGHT,padx=4)
            datebox.bind('<Return>',lambda e:self.changed())
            datebox.bind('<FocusOut>',lambda e:self.changed(quiet=True))
            txt(bar,'Дата  ',12,MUTED).pack(side=RIGHT)
        titles(pages['card'],SECTIONS['card'],'По префиксу карты или токена')
        self.files(pages['files'])
        self.bins(pages['card'])
        self.letters(pages['letters'])
        if app.settings.get('autoload',True):
            for key in ('dom','tok'):
                if app.settings.get(key):
                    self.load(key,app.settings[key])


    def getdate(self):
        try:
            return datetime.strptime(self.date.get(),'%d.%m.%Y').date()
        except ValueError:
            raise ValueError('Укажите дату в формате ДД.ММ.ГГГГ.') from None

    def changed(self,quiet=False):
        try:
            d=self.getdate()
        except ValueError as exc:
            self.app.set_status(str(exc),'amber')
            if not quiet:
                messagebox.showwarning(APP_NAME,str(exc))
            return
        if self.template_date!=d:
            if self.editor.get('1.0','end-1c')!=self.original:
                self.stamp.configure(text='Дата изменена. Нажмите «Восстановить», чтобы применить её.',fg=SIGNAL)
            else:
                self.populate()

    def files(self,p):
        self.stop=None
        self.demo_folder=None
        self.folder=StringVar(value=self.app.settings.get('folder',DRIVE))
        self.reports=[]
        self.file_mode=0
        self.scan_day=None
        self.opening=False
        bar=row(p,(1,13))
        txt(bar,'Корень Drive_L  ',13,MUTED).pack(side=LEFT)
        act(bar,'Обзор',self.browse,side=RIGHT)
        entry(bar,self.folder).pack(fill=X,expand=True,side=LEFT)
        self.flags={}
        self.check_names={}
        self.check_status={}
        self.check_boxes={}
        grid=row(p,(0,13))
        for i,(key,(_,_,scheduled_time)) in enumerate(RULES.items()):
            grid.columnconfigure(i,weight=1,uniform='checks')
            cell=box(grid,padx=10,pady=9)
            cell.grid(row=0,column=i,sticky='nsew',padx=(4 if i else 0,4 if i<3 else 0))
            b=row(cell)
            var=self.flags[key]=tk.BooleanVar(value=True)
            name=self.check_names[key]=CHECK_TITLES[key]
            cb=self.check_boxes[key]=tick(b,var,name)
            cb.configure(fg=INK,font=mono(13,True),command=self.check_enabled)
            cb.pack(side=LEFT)
            stamp=row(cell,(5,7))
            txt(stamp,'В '+scheduled_time,12,MUTED).pack(side=LEFT,padx=(3,0))
            link=Button(stamp,text='Папка  ↗',font=mono(12,True),relief='flat',bd=0,padx=3,pady=1,
                        bg=CARD,fg='#dddddd',activebackground='#342126',activeforeground=INK,
                        highlightthickness=0,cursor='hand2',command=lambda k=key:self.openfolder(k))
            link.pack(side=RIGHT)
            link.bind('<Return>',lambda e,b=link:b.invoke())
            link.bind('<Enter>',lambda e,b=link:b.configure(fg=SIGNAL))
            link.bind('<Leave>',lambda e,b=link:b.configure(fg='#dddddd'))
            Frame(cell,bg='#303030',height=1).pack(fill=X,pady=(0,8))
            status=self.check_status[key]=txt(cell,'Ожидает проверки',12,DIM)
            status.pack(anchor='w',padx=3)
        bar=row(p,(0,19))
        self.run=act(bar,'Начать проверку',self.check_files,True)
        act(bar,'Учебный пример',self.example_files)
        self.autoopen=tk.BooleanVar()
        self.auto_check=tick(bar,self.autoopen,'Открывать ошибки в браузере')
        self.auto_check.pack(side=LEFT,padx=5)
        act(bar,'Контакты ОЛ',lambda:messagebox.showinfo('Контакты ОЛ','\n\n'.join(ADMIN)),side=RIGHT)
        act(bar,'Очистить',self.clear_files,side=RIGHT)
        tabs=row(p,(0,8))
        self.file_tabs=[Segment(tabs,'Журнал',lambda:self.show_files(0)),
                        Segment(tabs,'Лист аудита  0',lambda:self.show_files(1))]
        self.file_summary=txt(tabs,'',12,MUTED)
        self.file_summary.pack(side=RIGHT)
        self.file_views=[pane(p),pane(p)]
        foot=row(self.file_views[0],(9,0),'bottom')
        act(foot,'Копировать журнал',lambda:self.app.copy(self.log.get('1.0','end-1c')),side=RIGHT)
        self.log=edit(self.file_views[0],size=13)
        audit=self.file_views[1]
        foot=row(audit,(9,0),'bottom')
        self.open_button=act(foot,'Открыть в браузере',self.open_selected,True,RIGHT)
        self.only_issues=tk.BooleanVar()
        filt=tick(foot,self.only_issues,'Только с замечаниями')
        filt.configure(command=self.show_reports)
        filt.pack(side=LEFT)
        self.audit_note=txt(audit,'',12,MUTED)
        self.audit_note.pack(side='bottom',fill=X,pady=(7,0))
        self.audit_tree=table(audit,[('Файл отчёта',295),('Результат',158),('Unsuccessful',118),('Создан',151)])
        self.audit_tree.tag_configure('alert',foreground='#ff828b')
        self.audit_tree.tag_configure('unknown',foreground='#ffd3a8')
        self.audit_tree.bind('<<TreeviewSelect>>',self.audit_selection)
        self.audit_tree.bind('<Double-1>',self.audit_click)
        self.audit_tree.bind('<Return>',lambda e:self.open_selected())
        self.audit_empty=Label(self.audit_tree,bg=CARD,fg=MUTED,font=mono(13))
        self.clear_files()
        self.show_files(0)

    def check_enabled(self):
        self.auto_check.configure(state='normal' if self.flags['Audit'].get() else 'disabled')
        if not self.scan_day and not self.stop:
            for k,flag in self.flags.items():
                self.check_status[k].configure(text='Ожидает проверки' if flag.get() else 'Пропуск',fg=DIM)

    def clear_files(self):
        if self.stop:
            return self.app.set_status('Сначала завершите проверку.','amber')
        self.file_summary.configure(text='',fg=MUTED)
        self.scan_day=None
        self.reports=[]
        self.only_issues.set(False)
        self.show_reports()
        self.check_enabled()
        replace_text(self.log,'Выберите дату и нужные папки, затем нажмите «Начать проверку».\n\n'
          'MC и VISA     /  Файлы, оставшиеся за выбранную дату, попадут в журнал.\n'
          'Лист аудита   /  Выберите отчёт и откройте его в браузере двойным щелчком.')

    def show_files(self,n):
        self.file_mode=n
        for i,b in enumerate(self.file_tabs):
            b.set_active(i==n)
            self.file_views[i].pack_forget()
        self.file_views[n].pack(fill=BOTH,expand=True)

    def show_reports(self):
        t=self.audit_tree
        last=t.selection()
        t.delete(*t.get_children())
        self.file_tabs[1].btn.configure(text=f'Лист аудита  {len(self.reports)}')
        for i,(file,stamp,count,note) in enumerate(self.reports):
            if self.only_issues.get() and count==0:
                continue
            status,tag=(('Сверить вручную','unknown') if count is None else
                        ('Есть ошибки','alert') if count else ('Без ошибок','ok'))
            t.insert('',END,iid=f'a{i}',values=(file.name,status,'—' if count is None else str(count),
                     stamp.strftime('%d.%m.%Y %H:%M')),tags=(tag,))
        self.audit_empty.place_forget()
        children=t.get_children()
        if children:
            item=last[0] if last and last[0] in children else children[0]
            t.selection_set(item)
            t.focus(item)
            t.see(item)
        else:
            msg=('Отчётов с замечаниями нет.' if self.reports else 'Чтение отчётов…' if self.stop
                 else 'Нет отчётов. Подробности в журнале.' if self.scan_day
                 else 'Выберите MC (Audit) и запустите проверку.')
            self.audit_empty.configure(text=msg)
            self.audit_empty.place(relx=.5,rely=.5,y=10,anchor='center')
        self.audit_selection()

    def audit_selection(self,e=None):
        items=self.audit_tree.selection()
        self.open_button.configure(state='normal' if items and not self.opening else 'disabled')
        if not items:
            self.audit_note.configure(text='HTML-отчёты за выбранную дату',fg=DIM)
            return
        file,stamp,n,note=self.reports[int(items[0][1:])]
        self.audit_note.configure(text=note,fg=MUTED if n==0 else '#ffabb2')

    def audit_click(self,e):
        iid=self.audit_tree.identify_row(e.y)
        if iid and self.audit_tree.identify_region(e.x,e.y)=='cell':
            self.audit_tree.selection_set(iid)
            self.open_selected()
            return 'break'

    def open_selected(self):
        items=self.audit_tree.selection()
        if items:
            self.open_reports([self.reports[int(items[0][1:])][0]])

    def open_reports(self,paths):
        if self.opening or not paths:
            return
        if len(paths)>5 and not messagebox.askyesno(APP_NAME,f'Открыть в браузере отчётов · {len(paths)}?'):
            return
        self.opening=True
        self.audit_selection()
        self.app.set_status('Передаю отчёт браузеру…')
        def done(data,error):
            self.opening=False
            self.audit_selection()
            if error:
                self.app.set_status(error,'amber')
                return
            n,issues=data
            self.app.set_status(f'Передано в браузер · {n}     Не открыто · {len(issues)}','amber' if issues else 'green')
            if issues:
                messagebox.showwarning('Лист аудита','\n'.join(issues[:6]))
        self.app.background(lambda:open_audit_html(paths),done)

    def browse(self):
        path=filedialog.askdirectory(title='Корневая папка с каталогом CSS')
        if path:
            self.folder.set(path)
            self.app.save(folder=path)

    def rootpath(self):
        path=Path(self.folder.get().strip().strip('"'))
        if not path.is_absolute():
            raise ValueError('Укажите полный путь к каталогу Drive_L.')
        return path

    def openfolder(self,key):
        path=self.rootpath()/RULES[key][0]
        if os.name!='nt':
            return self.app.set_status('Открытие каталога доступно в Windows.','amber')
        tc=Path(r'C:\Program Files\TotalCMD\TOTALCMD.EXE')
        subprocess.Popen([str(tc) if tc.is_file() else 'explorer.exe',str(path)])

    def example_files(self):
        if self.stop:
            return self.app.set_status('Завершите текущую проверку перед запуском примера.','amber')
        d=self.getdate()
        if self.demo_folder is None:
            self.demo_folder=tempfile.TemporaryDirectory(prefix='GlazBoga_Example_',ignore_cleanup_errors=True)
        root=Path(self.demo_folder.name)/d.isoformat()
        sample_audits(root,d)
        self.check_files(example=root)

    def close_demo(self):
        if self.demo_folder is not None:
            self.demo_folder.cleanup()
            self.demo_folder=None

    def check_files(self,example=None):
        if self.stop:
            self.stop.set()
            self.stop=None
            self.run.configure(text='Начать проверку')
            self.clear_files()
            self.show_files(0)
            replace_text(self.log,'Проверка отменена. Данные отменённой проверки не используются.')
            return
        d=self.getdate()
        path=example if example else self.rootpath()
        keys=['Audit'] if example else [key for key,v in self.flags.items() if v.get()]
        if not keys:
            return self.app.set_status('Выберите хотя бы одну проверку.','amber')
        if not example:
            self.app.save(folder=str(path))
        stop=self.stop=threading.Event()
        auto=not example and self.autoopen.get() and 'Audit' in keys
        self.reports=[]
        self.scan_day=d
        self.only_issues.set(False)
        self.show_reports()
        self.run.configure(text='Отменить')
        prefix='УЧЕБНЫЙ ПРИМЕР    /    ' if example else ''
        self.file_summary.configure(text=prefix+f'{d:%d.%m.%Y}   /   Проверка…',fg=SIGNAL if example else MUTED)
        for k,w in self.check_status.items():
            w.configure(text='Проверка…' if k in keys else 'Пропуск',fg=INK if k in keys else DIM)
        replace_text(self.log,f'Чтение каталогов за {d:%d.%m.%Y}…')
        reports=[]
        summaries={}
        def done(data,error):
            if self.stop is not stop:
                return
            self.stop=None
            self.run.configure(text='Начать проверку')
            if error:
                for k in keys:
                    self.check_status[k].configure(text='Ошибка проверки',fg=SIGNAL)
                self.file_summary.configure(text=prefix+f'{d:%d.%m.%Y}   /   Ошибка')
                self.show_reports()
                self.show_files(0)
                return replace_text(self.log,error)
            log,problems=data
            w=self.log
            replace_text(w,prefix+f'Проверка за {d:%d.%m.%Y}\n',False)
            for level,line in log:
                w.insert(END,('!  ' if level=='bad' else '   ')+line+'\n',level)
            count=sum(level=='bad' for level,_ in log)
            if not example:
                self.app.record('SVBO',f'SVBO {d:%d.%m} ({", ".join(keys)}) · '+('Нет папки' if any(t=='Нет папки' for t,c in summaries.values()) else f'Замечаний {count}'))
            summary=f'Замечаний · {count}     Проблемных файлов · {len(problems)}'
            w.insert(END,'\n'+summary,'bad' if count else 'head')
            w.configure(state='disabled')
            self.app.set_status(prefix+summary,'amber' if count else 'green')
            self.file_summary.configure(text=prefix+f'{d:%d.%m.%Y}    /    Замечаний · {count}')
            for k,(title,color) in summaries.items():
                self.check_status[k].configure(text=title,fg=color)
            self.reports=sorted(reports,key=lambda t:(t[2]==0,t[2] is None,t[0].name.casefold()))
            self.show_reports()
            if 'Audit' not in keys or not reports:
                self.show_files(0)
            elif keys==['Audit']:
                self.show_files(1)
            if auto:
                self.open_reports([r[0] for r in self.reports if r[2]])
        self.app.background(lambda:inspect_files(path,d,keys,stop,reports,summaries),done)


    def bins(self,p):
        self.index=BinIndex()
        self.items={'dom':[],'tok':{}}
        self.loads={}
        self.loadbtn={}
        self.labels={}
        self.matchlist=[]
        self.display='results'
        self.render_job=None
        bar=row(p,(0,10))
        for key,name in [('dom','Domestics'),('tok','TOKN')]:
            self.loadbtn[key]=act(bar,'Загрузить '+name,lambda k=key:self.load(k))
            self.labels[key]=txt(bar,'Нет базы',12,MUTED)
            self.labels[key].pack(side=LEFT,padx=(0,14))
        self.auto=tk.BooleanVar(value=self.app.settings.get('autoload',True))
        tick(bar,self.auto,'Автозагрузка').pack(side=RIGHT)
        self.auto.trace_add('write',lambda *_:self.app.save(autoload=self.auto.get()))
        txt(p,'Card_BIN или Token_BIN   /   4–16 цифр, по одному в строке. Для поиска достаточно первых восьми.',12,MUTED).pack(anchor='w',pady=(0,6))
        self.input=edit(p,2,False)
        self.input.bind('<Control-Return>',lambda e:self.search())
        bar=row(p,10)
        act(bar,'Проверить',self.search,True)
        act(bar,'Совпадения',self.matches)
        act(bar,'Все Domestics',lambda:self.ranges(self.items['dom']))
        act(bar,'Все TOKN',self.tokens)
        act(bar,'Очистить',self.clear,side=RIGHT)
        foot=pane(p)
        foot.pack(side='bottom',fill=X,pady=(8,0))
        self.binlog=edit(foot,3,False,12)
        replace_text(self.binlog,'Загрузите справочники. Знак «?» означает предположение по началу BIN.')
        self.table=table(p,self.cols)
        self.table.bind('<Double-1>',lambda e:self.matches())
        self.table.bind('<Control-c>',lambda e:self.copyrow())

    def copyrow(self):
        if self.table.selection():
            self.app.copy('\t'.join(self.table.item(self.table.selection()[0],'values')))

    def load(self,key,path=None):
        if key in self.loads:
            return
        if not path:
            path=filedialog.askopenfilename(title='Domestics' if key=='dom' else 'TOKN',
                    filetypes=[('Справочники','*.xlsx *.xlsm *.xls *.csv *.tsv'),('Все файлы','*')])
        if not path:
            return
        self.loads[key]=path
        self.loadbtn[key].configure(state='disabled')
        self.labels[key].configure(text='Чтение…')
        def done(data,error):
            self.loads.pop(key,None)
            self.loadbtn[key].configure(state='normal')
            if error:
                details=error+'\nПредыдущие данные сохранены.'
            else:
                self.items[key],details=data
                self.index=BinIndex(self.items['dom'],self.items['tok'])
                self.app.save(**{key:str(path)})
                self.showrows(self.cols,[],'results')
                self.matchlist=[]
            self.labels[key].configure(text=f"{len(self.items[key])} зап." + (' !' if error else ''),fg=SIGNAL if error else INK)
            replace_text(self.binlog,Path(path).name+'   /   '+details+'\n'+self.binlog.get('1.0','end-1c')[:4000])
        self.app.background(lambda:load_base(path,key=='tok'),done)

    def showrows(self,cols,values,mode):
        if self.render_job:
            self.app.after_cancel(self.render_job)
            self.render_job=None
        self.display=mode
        t=self.table
        headings(t,cols)
        rows=enumerate(values)
        def portion():
            self.render_job=None
            for _ in range(250):
                pair=next(rows,None)
                if pair is None:
                    if t.get_children():
                        t.selection_set(t.get_children()[0])
                    return
                i,v=pair
                t.insert('',END,iid=f'r{i}',values=v,tags=('alt' if i%2 else '',))
            self.render_job=self.app.after(8,portion)
        portion()

    def clear(self):
        replace_text(self.input,'',False)
        replace_text(self.binlog,'')
        self.matchlist=[]
        self.showrows(self.cols,[],'results')

    def search(self):
        lines=[s.strip() for s in self.input.get('1.0','end-1c').splitlines() if s.strip()]
        if not lines:
            return self.app.set_status('Введите хотя бы один BIN.','amber')
        if self.loads:
            return self.app.set_status('Дождитесь загрузки справочников.','amber')
        results=[]
        self.matchlist=[]
        notes=[]
        for i,s in enumerate(lines,1):
            values,found=self.index.search(s)
            results.append(values)
            self.matchlist.append(found)
            if len(found)>1:
                notes.append(f'Строка {i} · совпадений {len(found)} · {values[1]}')
            elif not found:
                notes.append(f'Строка {i} · {values[4] if values[0]=="—" else "нет диапазона в Domestics"}')
        self.showrows(self.cols,results,'results')
        replace_text(self.binlog,f'Обработано · {len(lines)}. Для подробностей выберите строку и нажмите «Совпадения».\n'+'\n'.join(notes))

    def matches(self):
        if self.display!='results' or not self.table.selection():
            return self.app.set_status('Нажмите «Проверить» и выберите строку результата.','amber')
        matches=self.matchlist[int(self.table.selection()[0][1:])]
        if not matches:
            return self.app.set_status('Для этой строки нет совпадений в Domestics.','amber')
        self.ranges(matches)

    def ranges(self,items):
        self.showrows(self.rcols,((system,bank,f'{lo:08}',f'{hi:08}') for lo,hi,bank,system in items),'ranges')
        replace_text(self.binlog,f'Диапазонов · {len(items)}. Для возврата к поиску нажмите «Проверить».')

    def tokens(self):
        self.showrows([('Card_BIN',240),('Token_BIN',240)],((card,t) for t,cards in self.items['tok'].items() for card in cards),'tokens')
        replace_text(self.binlog,f"Токенов · {len(self.items['tok'])}. Для возврата к поиску нажмите «Проверить».")

    def letters(self,p):
        self.template_date=None
        self.template=next(iter(PLANNED))
        self.original=''
        side=pane(p,width=329)
        side.pack(side=LEFT,fill=Y,padx=(0,14))
        side.pack_propagate(False)
        content=pane(p)
        content.pack(fill=BOTH,expand=True)
        self.topics=ttk.Treeview(side,show='tree',selectmode='browse')
        scroll=ttk.Scrollbar(side,command=self.topics.yview)
        scroll.pack(side=RIGHT,fill=Y)
        h=ttk.Scrollbar(side,orient='horizontal',command=self.topics.xview)
        h.pack(side='bottom',fill=X)
        self.topics.configure(yscrollcommand=scroll.set,xscrollcommand=h.set)
        self.topics.column('#0',width=355,stretch=False)
        self.topics.pack(fill=BOTH,expand=True)
        self.topics.tag_configure('section',foreground=SIGNAL)
        for group,topics in [('ПЛАНОВЫЕ',PLANNED),('СРОЧНЫЕ',URGENT)]:
            parent=self.topics.insert('',END,text=group,open=True,tags=('section',))
            for s in topics:
                node=self.topics.insert(parent,END,text=s)
                if s==self.template:
                    self.topics.selection_set(node)
        self.topics.bind('<<TreeviewSelect>>',self.select_template)
        self.stamp=txt(content,'',12,MUTED)
        self.stamp.pack(fill=X,pady=(0,9))
        buttons=row(content,(12,0),'bottom')
        act(buttons,'Копировать',self.copy_letter,True)
        act(buttons,'Восстановить',self.populate)
        self.editor=edit(content,size=15)
        self.populate()

    def copy_letter(self):
        self.changed()
        if self.getdate()!=self.template_date:
            if not messagebox.askyesno(APP_NAME,'В письме осталась предыдущая дата. Скопировать текст как есть?'):
                return
        self.app.copy(self.editor.get('1.0','end-1c'))

    def select_template(self,e=None):
        sel=self.topics.selection()
        if not sel or not self.topics.parent(sel[0]):
            return
        new=self.topics.item(sel[0],'text')
        if new==self.template:
            return
        self.getdate()
        self.template=new
        self.populate()

    def populate(self):
        self.template_date=self.getdate()
        self.original=(PLANNED|URGENT)[self.template].replace('{DATE}',russian(self.template_date))
        self.stamp.configure(text=f'{self.template_date:%d.%m.%Y}   /   При смене темы правки сбросятся',fg=MUTED)
        replace_text(self.editor,self.original,False)


class AntiView:
    def __init__(self,app,p):
        self.app=app
        self.job=None
        self.active=False
        self.win=None
        self.choices={}
        self.controls=[]
        self.cards={}
        self.desk=Desktop() if os.name=='nt' else None
        tabs,selected,minutes=clean_tabs(app.settings.get('anti',{}))
        self.selected=StringVar(value=str(selected))
        self.minutes=StringVar(value=str(minutes))
        bar=titles(p,'AntiLogout','4 вкладки   /   Ctrl + 1…4')
        self.controls.append(act(bar,'Сохранить',self.save,side=RIGHT))
        self.controls.append(act(bar,'Проверить точки',self.validate,side=RIGHT))
        bar=row(p,(0,10))
        txt(bar,'Окно браузера   ',13,MUTED).pack(side=LEFT)
        self.controls.append(act(bar,'Обновить',self.refresh,side=RIGHT))
        self.browser=ttk.Combobox(bar,state='readonly',font=mono(13),width=1)
        self.browser.pack(fill=X,expand=True,ipady=4)
        self.controls.append(self.browser)
        grid=row(p)
        for i,(enabled,x,y) in tabs.items():
            n,m=divmod(i-1,2)
            grid.columnconfigure(m,weight=1,uniform='tabs')
            cell=box(grid,padx=12,pady=10)
            cell.grid(row=n,column=m,sticky='nsew',padx=(6 if m else 0,0 if m else 6),pady=(0,10))
            flag=tk.BooleanVar(value=enabled)
            xv,yv=StringVar(value=x),StringVar(value=y)
            self.cards[i]=(flag,xv,yv)
            top=row(cell,(0,7))
            txt(top,f'0{i}   /   Ctrl + {i}',15,INK,True).pack(side=LEFT)
            cb=tick(top,flag,'Использовать')
            cb.pack(side=RIGHT)
            self.controls.append(cb)
            bar=row(cell)
            for name,var in [('X',xv),('Y',yv)]:
                txt(bar,name,13,MUTED).pack(side=LEFT,padx=(0,6))
                field=entry(bar,var,7)
                field.pack(side=LEFT,padx=(0,14))
                self.controls.append(field)
            self.controls.append(act(bar,'Захват · 3 с',lambda idx=i:self.capture(idx),side=RIGHT))
        bar=row(p,(1,8))
        txt(bar,'Вкладка  ',13,MUTED).pack(side=LEFT)
        sel=ttk.Combobox(bar,width=3,values=('1','2','3','4'),textvariable=self.selected,state='readonly',font=mono(14))
        sel.pack(side=LEFT,padx=(0,10),ipady=4)
        self.controls.extend((sel,act(bar,'Клик один раз',lambda:self.begin(True))))
        txt(bar,'Пауза, мин  ',13,MUTED).pack(side=LEFT,padx=(12,0))
        pause=entry(bar,self.minutes,4)
        pause.pack(side=LEFT)
        self.controls.append(pause)
        self.stopbtn=act(bar,'Стоп',self.stop,side=RIGHT)
        self.stopbtn.configure(state='disabled')
        self.controls.append(act(bar,'Старт автоцикла',lambda:self.begin(False),True,RIGHT))
        self.notice=txt(p,'',13,MUTED)
        self.notice.pack(fill=X,pady=(0,8))
        self.log=edit(p,2,True,12)
        self.say('Проверьте порядок вкладок, масштаб и координаты. Пауза между проходами от 1 до 120 минут.')
        self.refresh()

    def say(self,line,bad=False):
        self.notice.configure(text=line[:112],fg=SIGNAL if bad else INK)
        self.log.configure(state='normal')
        self.log.insert(END,datetime.now().strftime('%H:%M:%S   ')+line+'\n','bad' if bad else 'info')
        if int(self.log.index(END).split('.')[0])>500:
            self.log.delete('1.0','50.0')
        self.log.see(END)
        self.log.configure(state='disabled')
        self.app.set_status(line,'amber' if bad else 'muted')

    def refresh(self):
        if not self.desk:
            self.browser.set('Управление браузером доступно в Windows')
            return
        prev=self.choices.get(self.browser.get())
        self.choices={s:k for k,s in self.desk.choices().items()}
        self.browser['values']=list(self.choices)
        current=next((s for s,k in self.choices.items() if k==prev),None)
        self.browser.set(current or (next(iter(self.choices)) if len(self.choices)==1 else
                         'Выберите окно' if self.choices else 'Откройте браузер и нажмите «Обновить»'))

    def target(self):
        self.win=self.choices.get(self.browser.get())
        if not self.desk or not self.win:
            raise ValueError('Выберите окно браузера. Нажмите «Обновить», если список пуст.')
        self.desk.ensure(self.win,False)

    def save(self):
        minutes=int(self.minutes.get()) if self.minutes.get().isdecimal() else 0
        if not 1<=minutes<=120:
            raise ValueError('Пауза должна быть от 1 до 120 минут.')
        tabs=[]
        for i,(flag,x,y) in self.cards.items():
            pair=(x.get().strip(),y.get().strip())
            if any(v and not re.fullmatch(r'-?[0-9]{1,8}',v) for v in pair):
                raise ValueError(f'Вкладка {i}. Нужны целые координаты.')
            tabs.append(dict(Tab=i,Enabled=flag.get(),X=pair[0],Y=pair[1]))
        if self.app.save(anti=dict(Tabs=tabs,CycleIntervalMinutes=minutes,SelectedTab=int(self.selected.get()))):
            self.say('Настройки сохранены. Автозапуск кликов отключён.')

    def points(self,manual=False):
        result=[]
        for i,(flag,x,y) in self.cards.items():
            if (i!=int(self.selected.get()) if manual else not flag.get()):
                continue
            try:
                pair=int(x.get()),int(y.get())
            except ValueError:
                raise ValueError(f'Укажите X и Y для вкладки {i}.') from None
            if not self.desk or not self.desk.valid(*pair):
                raise ValueError(f'Вкладка {i}. Точка вне мониторов или не задана.')
            result.append((i,pair))
        if not result:
            raise ValueError('Отметьте хотя бы одну вкладку.')
        return result

    def validate(self):
        self.target()
        points=self.points()
        if self.desk.mini(self.win[0]):
            raise ValueError('Разверните выбранное окно для проверки границ.')
        a,b,c,d=self.desk.bounds(self.win)
        for i,(x,y) in points:
            if not (a<=x<c and b<=y<d):
                raise ValueError(f'Точка {i} вне границ выбранного окна.')
        self.say(f'Точек в границах окна · {len(points)}. Содержимое страниц не проверялось.')

    def lock(self,state):
        self.active=state
        for w in self.controls:
            w.configure(state='disabled' if state else 'readonly' if isinstance(w,ttk.Combobox) else 'normal')
        self.stopbtn.configure(state='normal' if state else 'disabled')
        if state:
            self.app.live('AntiLogout',self.stop)
        else:
            self.app.live()

    def stop(self,reason='Остановлено.',bad=False):
        if self.job:
            self.app.after_cancel(self.job)
            self.job=None
        if self.active:
            self.lock(False)
        self.say(reason,bad)

    def schedule(self,ms,fn):
        def step():
            self.job=None
            if not self.active:
                return
            try:
                if self.desk.pressed(27)&0x8000:
                    return self.stop('Остановлено по Esc.')
                fn()
            except Exception as exc:
                self.stop(str(exc),True)
        self.job=self.app.after(ms,step)

    def capture(self,i):
        if self.app.exclusive():
            return
        self.target()
        self.lock(True)
        def countdown(n):
            if n:
                self.say(f'Вкладка {i}. Перейдите в браузер и наведите курсор. Осталось {n} с.')
                self.schedule(1000,lambda:countdown(n-1))
            else:
                point=self.desk.position()
                self.desk.guard(self.win,point)
                for var,v in zip(self.cards[i][1:],point):
                    var.set(str(v))
                self.cards[i][0].set(True)
                self.stop(f'Вкладка {i}. Получены координаты {point}.')
        countdown(3)

    def begin(self,manual):
        if self.app.exclusive():
            return
        self.target()
        self.plan=self.points(manual)
        self.manual=manual
        text='\n'.join(f'Ctrl+{i}   {xy}' for i,xy in self.plan)
        minutes=self.minutes.get()
        if not manual and (not minutes.isdecimal() or not 1<=int(minutes)<=120):
            raise ValueError('Задайте паузу от 1 до 120 минут.')
        mode='Один клик' if manual else f'Повторять с паузой {minutes} мин'
        if not messagebox.askokcancel('AntiLogout',f'{mode}\n{self.browser.get()}\n\n{text}\n\n'
             'Проверьте порядок вкладок и точки. Курсор переместится. Содержимое страниц не проверяется. '
             'Применяйте только на разрешённых страницах без действий с данными. Для остановки удерживайте Esc.'):
            return
        if not manual:
            self.save()
        self.bounds=None
        self.pos=0
        self.cycle=1
        self.lock(True)
        self.schedule(100,self.focus)

    def focus(self):
        self.desk.focus(self.win)
        self.schedule(350,self.switch)

    def switch(self):
        i,self.xy=self.plan[self.pos]
        self.desk.ensure(self.win)
        bounds=self.desk.bounds(self.win)
        if self.bounds and self.bounds!=bounds:
            raise RuntimeError('Окно перемещено. Проверьте точки заново.')
        self.bounds=bounds
        self.desk.keys(self.win,17,48+i)
        self.schedule(550,self.move)

    def move(self):
        self.desk.guard(self.win,self.xy)
        if self.desk.bounds(self.win)!=self.bounds or not self.desk.move(*self.xy):
            raise RuntimeError('Положение окна или курсора изменилось.')
        self.schedule(110,self.click)

    def click(self):
        if self.desk.bounds(self.win)!=self.bounds:
            raise RuntimeError('Окно перемещено. Клик отменён.')
        self.desk.click(self.win,self.xy)
        self.say(f'Проход {self.cycle}   /   Вкладка {self.plan[self.pos][0]}   /   Клик {self.xy}')
        self.pos+=1
        if self.manual:
            return self.stop('Ручное действие выполнено.')
        if self.pos<len(self.plan):
            self.schedule(300,self.switch)
        else:
            self.pos=0
            self.cycle+=1
            self.deadline=time.monotonic()+60*int(self.minutes.get())
            self.wait()

    def wait(self):
        seconds=math.ceil(self.deadline-time.monotonic())
        if seconds<=0:
            return self.focus()
        self.notice.configure(text=f'Следующий проход через {seconds//60:02}:{seconds%60:02}. Для отмены удерживайте Esc.')
        self.schedule(400,self.wait)


def begin_sequence(app, urls):
    """Supervised Firefox/KeePass sequence used by the Monitoring tab."""
    if getattr(app, "sequence_dialog", None) is not None:
        try:
            if app.sequence_dialog.winfo_exists():
                app.sequence_dialog.lift()
                return
        except Exception:
            pass

    win = app.sequence_dialog = Toplevel(app, bg=BG)
    win.title('Транзакции   /   SVBO')
    win.transient(app)
    try:
        app._size_dialog(win, 800, 465)
    except Exception:
        win.geometry('800x465')
    win.minsize(720, 440)
    body = pane(win, padx=22, pady=20)
    body.pack(fill=BOTH, expand=True)
    titles(body, 'Транзакции', 'Firefox   /   KeePass 2')
    progress = txt(body, '', 16, INK, True)
    progress.pack(fill=X, pady=6)
    note = txt(body, '', 13, MUTED, wraplength=665, height=4)
    note.pack(fill=X)
    panel = box(body, padx=12, pady=10)
    panel.pack(fill=X, pady=8)
    txt(panel, 'Автоматический режим: после открытия сайта ожидание 1 секунду, затем KeePass активируется и получает Ctrl+V. Для следующих сайтов выбирается следующая запись стрелкой вниз. Проверьте, что поле логина в Firefox готово к вводу, а база KeePass разблокирована.', 12, MUTED, wraplength=646).pack(anchor='w')

    index = 0
    opened = 0
    entries_used = 0
    job = None
    stopped = False

    def cancel_job():
        nonlocal job
        if job is not None:
            try:
                win.after_cancel(job)
            except Exception:
                pass
            job = None

    def later(ms, callback):
        nonlocal job
        cancel_job()
        def run():
            nonlocal job
            job = None
            if not stopped and win.winfo_exists():
                callback()
        job = win.after(ms, run)

    def finish():
        nonlocal stopped
        stopped = True
        cancel_job()
        app.sequence_dialog = None
        try:
            win.destroy()
        except Exception:
            pass
        app.set_status(f'SVBO   /   Передано Firefox · {opened}     Всего · {len(urls)}')

    def fail(message):
        note.configure(text=str(message), fg=SIGNAL)
        retry.configure(state='normal')
        skip.configure(state='normal')
        pause.configure(state='normal')

    def send_keepass():
        nonlocal entries_used
        try:
            moved = entries_used > 0
            sent, message = run_keepass_sequence_step(move_to_next=moved)
            if not sent:
                note.configure(text=message, fg=MUTED)
                continue_button.configure(state='normal')
                retry.configure(state='disabled')
                return
            entries_used += 1
            note.configure(text='Ctrl+V отправлена в KeePass. Проверьте результат входа. Следующий сайт откроется через 1 секунду.', fg=INK)
            continue_button.configure(state='disabled')
            retry.configure(state='disabled')
            later(1000, next_site)
        except Exception as exc:
            fail(f'Не удалось выполнить действие KeePass: {exc}. Можно повторить действие или пропустить сайт.')

    def open_current():
        nonlocal opened
        if index >= len(urls):
            finish()
            return
        raw = urls[index]
        try:
            normalized = normalize_url(raw)
            host, port = endpoint_from_url(normalized)
            open_in_firefox(normalized)
            opened += 1
            progress.configure(text=f'{index + 1:02} / {len(urls):02}    {host}   {port}')
            note.configure(text='Сайт передан Firefox. Через 1 секунду будет вызван KeePass. Убедитесь, что поле логина находится в фокусе.', fg=INK)
            continue_button.configure(state='disabled')
            retry.configure(state='disabled')
            skip.configure(state='normal')
            later(1000, send_keepass)
        except Exception as exc:
            progress.configure(text=f'{index + 1:02} / {len(urls):02}    Ошибка открытия')
            fail(f'Не удалось открыть сайт: {exc}')

    def next_site():
        nonlocal index
        index += 1
        if index >= len(urls):
            finish()
        else:
            open_current()

    def skip_site():
        nonlocal index
        cancel_job()
        index += 1
        if index >= len(urls):
            finish()
        else:
            open_current()

    def retry_action():
        cancel_job()
        send_keepass()

    def continue_action():
        continue_button.configure(state='disabled')
        send_keepass()

    actions = row(body, (8, 0), 'bottom')
    retry = act(actions, 'Повторить KeePass', retry_action)
    skip = act(actions, 'Пропустить сайт', skip_site)
    act(actions, 'Завершить', finish, side=RIGHT)
    continue_button = act(actions, 'KeePass разблокирован — продолжить', continue_action, True, RIGHT)
    continue_button.configure(state='disabled')
    pause = act(actions, 'Пауза', lambda: (cancel_job(), fail('Автоматизация приостановлена. Нажмите «Повторить KeePass» для продолжения.')))
    win.protocol('WM_DELETE_WINDOW', finish)
    win.bind('<Escape>', lambda _e: finish())
    app.set_status('Мониторинг SVBO: запуск последовательности с KeePass.', 'green')
    later(150, open_current)


SECTIONS = {
    'Обзор':'Обзор',
    'Системы':'Мониторинг',
    'ATM':'ATM Watch',
    'files':'SVBO CHECKED',
    'card':'Определить карту',
    'letters':'Письма',
    'Anti':'AntiLogout',
    'guide':'Инструкция по Глазу Бога',
    'response':'Реагирование',
    'obsidian':'База знаний'
}
QUICK = {
    'Системы':'Ссылки и проверка TCP',
    'ATM':'5.1   /   23 группы SmartVista',
    'files':'Папки MC, VISA и лист аудита',
    'card':'Банк, платёжная система и токен',
    'letters':'15 шаблонов уведомлений',
    'Anti':'4 вкладки браузера и таймер'
}

class LinkProblem(ValueError):
    def __init__(self,number,error):
        self.number=number
        super().__init__(str(error))


def parse_links(text):
    unique={}
    for number,line in enumerate(text.split('\n'),1):
        value=line.strip()
        if not value or value.startswith('#'):
            continue
        try:
            unique[normalize_url(value)]=None
        except ValueError as exc:
            raise LinkProblem(number,exc) from exc
    return list(unique)


# Заголовок раздела, краткое название темы, текст инструкции.
CHAPTERS = (
('Обзор','Первый запуск',"""В «Глазе Бога» семь рабочих разделов. Вход нужен только для админ-панели. Для первого знакомства достаточно открыть учебный пример. Доступ к рабочим серверам для этого не нужен.

# Как запустить программу
1. Щёлкните правой кнопкой мыши по архиву и выберите «Извлечь все». Откройте распакованную папку.
2. Дважды щёлкните по Start_Glaz_Boga.cmd. Он ищет 64-разрядный Python 3.14 с Tcl/Tk и запускает программу. Держите файлы из архива вместе.
3. Откроется «Обзор». Проведите мышью перед глазом. Глаз следит за указателем и моргает сам. Щёлкните по глазу. Зрачок сузится, а вокруг радужки появится красное свечение. В F1 можно отключить анимацию.
4. Нажмите F1 и выберите «Самопроверка». Внизу должны появиться результаты тестов. Метка OK рядом с названием теста означает, что он пройден. Подробности об ошибках есть в теме «Диагностика».

# Ярлык с глазом на рабочем столе
1. Сначала распакуйте программу в папку, где она будет храниться. Запустите Create_Shortcut.cmd или нажмите F1 в программе и выберите «Создать ярлык».
2. На рабочем столе появится ярлык «Глаз Бога». Если ярлык с таким именем уже существует, программа предложит его заменить. Можно отказаться и оставить прежний.
3. Открывайте программу двойным щелчком по глазу. После перемещения программы или установки новой версии создайте ярлык повторно. Если на панели задач остался старый значок, открепите прежний ярлык и закрепите новый.

# Что попробовать без рабочей сети
1. Откройте «ATM Watch» и нажмите «Учебный пример». Появятся вымышленные банкоматы. Откройте «Сверка», чтобы увидеть повтор одного номера в двух группах.
2. Откройте «Письма», выберите тему и дату, затем нажмите «Копировать». Вставьте текст в Блокнот клавишами Ctrl + V.
3. Вернитесь в «ATM Watch». Учебные строки сохраняются при смене вкладки.
4. Нажмите Alt + 9, затем «Учебная тревога» и «Запустить 801». Нажмите «Принял», а после проверки карточки — «Восстановление».

! При старте программа не нажимает кнопки, не запускает поиск в SmartVista и не входит на сайты. Если включена автозагрузка баз, программа попытается прочитать последние справочники."""),
('Обзор','Навигация и остановка',"""Разделы находятся в меню слева. Красная полоса отмечает текущий раздел. Нажмите кнопку с тремя линиями или Ctrl + M, чтобы свернуть или раскрыть меню. В узком окне остаются значки, при наведении появятся подсказки. В раскрытом меню нажмите название для перехода. На «Обзоре» шесть больших плиток ведут в те же рабочие разделы.

# Куда нажать
• Мониторинг — сохранить адреса, проверить соединение и открыть страницы.
• ATM Watch — составить список банкоматов для проверки.
• SVBO CHECKED — проверить рабочие папки и отчёты Audit.
• Определить карту — узнать банк и платёжную систему по префиксу карты или токена.
• Письма — подготовить текст уведомления о работах.
• AntiLogout — настроить разрешённые действия мыши в браузере.
• Реагирование — проверить звук, запустить учебную тревогу, принять событие и открыть журнал.

# Как быстро найти подсказку
Нажмите F2 в рабочей вкладке. Откроется соответствующая тема. Для просмотра всех тем нажмите «Инструкция» внизу меню слева. В самой инструкции F2 переводит курсор в поиск. Введите слово, например «остаток» или «календарь». Слева останутся подходящие темы. Нажмите «Сбросить» для возврата ко всему списку. Кнопка «Открыть раздел» возвращает к работе.

# Управление с клавиатуры
Alt + 1 открывает обзор. Alt + 2…7 открывают рабочие вкладки в порядке плиток. Alt + 8 открывает инструкцию. Alt + 9 открывает центр реагирования. Ctrl + Tab переключает на следующую вкладку. F1 открывает диагностику.

# Как остановить действие
Нажмите красную кнопку «СТОП» внизу окна. При открытом окне программы также работает Esc. Для TCP используйте «Стоп TCP», для проверки папок — «Отменить». Смена вкладки сама по себе не останавливает запущенную операцию."""),
('Системы','Мониторинг и ссылки',"""Здесь можно изменить адреса, проверить доступность серверов и открыть рабочие страницы в Firefox.

# Как добавить адрес
1. В «Обзоре» нажмите плитку «Мониторинг». Появятся три поля. «Графики и мониторинг» предназначено для панелей наблюдения, «НСД» — для соответствующих систем, «Транзакции» — для последовательного входа в SVBO.
2. Поставьте курсор в нужное поле. Нажмите Ctrl + V, чтобы вставить адрес. Для следующей ссылки нажмите Enter и вставьте её с новой строки.
3. Используйте адреса HTTP или HTTPS. Если протокол пропустить, программа подставит HTTPS. Пример формата — https://server.example/monitor. Это учебный адрес.
4. Нажмите «Сохранить ссылки». Сохраняются все три поля. Одинаковые адреса внутри списка останутся в одном экземпляре. Пустые строки и строки с # в начале пропускаются.
5. Если программа выделила строку, исправьте адрес и снова сохраните. Проверьте пробелы, порт и протокол.

# Как изменить или удалить адрес
Исправьте строку или удалите её целиком, затем сохраните. Звёздочка означает, что есть несохранённые изменения. «Отменить правки» вернёт последние сохранённые значения сразу во всех трёх списках.

При смене вкладки правки сохраняются в окне. Перед запуском изменённого списка программа предложит сохранить все три списка. При выходе нажмите «Да» для сохранения, «Нет» для выхода без сохранения или «Отмена», чтобы продолжить редактирование.

# Как открыть страницы
В первых двух столбцах нажмите «Открыть все». Firefox получит все адреса выбранной группы. Для третьего столбца нажмите «По очереди». Порядок входа описан в теме «Транзакции и KeePass».

! Не вставляйте логины, пароли и временные токены в ссылки. Списки хранятся в файле links.json текущего пользователя Windows."""),
('Системы','Проверка TCP',"""TCP показывает, удалось ли установить соединение с сервером на указанном порту. Для проверки самой страницы откройте её в браузере и убедитесь, что вход выполнен.

# Как проверить соединение
1. Сохраните рабочие ссылки. Для проверки одного столбца нажмите «Проверить» под ним. Кнопка «Проверить все» над таблицей проходит по всем трём спискам.
2. Смотрите нижнюю таблицу. В ней есть раздел, имя сервера, порт, результат, время соединения в миллисекундах и примечание.
3. «TCP доступен» означает, что сервер принял соединение. «Нет соединения» означает, что попытка завершилась ошибкой. Откройте примечание, при необходимости расширив столбец мышью.
4. Для прерывания нажмите «Стоп TCP». Текущая попытка может завершиться чуть позже. Уже полученные строки останутся в таблице.

# Если сервер недоступен
Проверьте адрес и порт. Сверьте, подключён ли компьютер к рабочей сети. Для обычного HTTP без указанного порта используется 80, для HTTPS — 443. Если в браузере страница доступна, а проверка TCP завершается ошибкой, передайте ответственному специалисту имя сервера, порт и время проверки."""),
('Системы','Транзакции и KeePass',"""Откройте «Мониторинг». Адреса для входа находятся в правом столбце «Транзакции». Переходите по ним вручную или используйте KeePass 2.

# Самый простой способ
1. Нажмите «По очереди». Первая страница откроется в Firefox.
2. Проверьте адрес, войдите привычным способом и убедитесь, что вход выполнен.
3. Вернитесь к окну «Транзакции». Нажмите «Далее». Кнопка «Повторить адрес» открывает текущую ссылку ещё раз, «Пропустить» переходит к следующей, «Завершить» останавливает работу.

# Как вызвать KeePass для одной страницы
1. В KeePass откройте нужную базу, разблокируйте её и выделите запись для этой страницы. Проверьте, что Auto-Type настроен на ввод и логина, и пароля. Оставьте одно нужное окно KeePass.
2. В окне «Транзакции» нажмите «Вызвать KeePass через 5 с». Сразу перейдите в Firefox и щёлкните в поле логина. Не ставьте курсор в адресную строку или поле пароля.
3. Не трогайте клавиатуру и мышь во время передачи команды. Проверьте результат в Firefox. Сообщение об отправке команды не гарантирует успешный вход.

# Последовательный режим
Перед вызовом установите флажок последовательности. Проверьте, что порядок ссылок и порядок записей KeePass совпадают. На первой странице используется выделенная запись. Для следующих программа выбирает запись на одну строку ниже. Через 6 секунд после команды она перейдёт к следующей ссылке. Контролируйте каждый переход.

! При другой форме входа, изменении адреса, недоступном фокусе или ошибке переключения окон нажмите «Пауза». Проверьте страницу и нужную запись. При необходимости войдите вручную. Программа проверяет сервер, протокол, порт и фокус обычного поля. Назначение поля и соответствие записи странице проверяет сотрудник. Программа не считывает значения полей формы."""),
('ATM','ATM Watch',"""Раздел помогает составить список банкоматов для сверки. Он меняет фильтры в SmartVista и читает результаты поиска. Команд закрытия банкоматов в программе нет.

# Подготовка
1. Откройте Firefox и войдите в SmartVista. Перейдите к мониторингу банкоматов. Оставьте одну подходящую страницу с доступным списком групп.
2. Раскройте дополнительные фильтры. Отметьте статус «Открыт». Уберите лишние статусы и фильтры. Запомните текущие настройки, чтобы вернуть их после сеанса.
3. В «ATM Watch» нажмите «Ещё → Проверить доступ к SmartVista». Программа проверит, видит ли она 23 группы, фильтры и кнопку поиска. Этот шаг сам поиск не запускает.

# ATM Watch 5.1 в отдельном процессе
1. Остановите автообновление в SmartVista, снимите отметки с банкоматов. Оставьте вкладку мониторинга выбранной в отдельном окне Firefox. Не сворачивайте это окно и не меняйте фильтры во время прохода.
2. Нажмите «Проверить 23 группы». Можно работать в другом окне или свернуть «Глаз Бога». Не запускайте одновременно отдельную копию ATM Watch.
3. Проверка работает по алгоритму отдельной версии 5.1. Настройки скоростного режима не требуются. В каждой группе читается текущий остаток BYN, а при наличии открытых ATM отдельно проверяется диспенсер. Вкладка «Ход проверки» показывает по каждой группе число прочитанных сумм и замечания.
4. Вверху показаны количество открытых ATM, число найденных проблемных ATM, Dispenser Down и BYN 0.00. Если у ATM обе причины, он попадает в оба счётчика причин, а в «Найдено» учитывается один раз. Прочерк или знак ≥ предупреждают о неполных данных.
5. Кнопка «Ещё → Журнал проверки» показывает время этапов, завершённые группы и количество нераспознанных сумм. Если все суммы отсутствуют, проверьте выборку вручную. Это не подтверждает отсутствие проблем.
6. «Остановить» или «СТОП» прерывает проверку. Результаты завершённых групп остаются в окне до следующего запуска или выхода. При необходимости сохраните CSV. Как в отдельной 5.1, при следующем запуске проход начинается с первой группы. После работы верните фильтры и автообновление в SmartVista.

# Одна таблица вместо нескольких очередей
1. Нажмите «Проверить 23 группы». После 23/23 оставайтесь во вкладке «Банкоматы». Даже с замечаниями будут доступны строки с подтверждённой причиной и однозначной группой. Прерванную проверку нужно завершить заново.
2. Команду в SmartVista отправляет оператор. Отметьте галочкой в столбце NSD только обработанные ATM. Для нескольких строк есть «Выбрать все» в рамках текущего поиска. Галочки за пределами фильтра в отправку не входят.
3. Откройте в Firefox главную страницу оператора NSD с разделом «Инциденты». Проверьте используемый банк и отсутствие ранее созданных заявок. В ATM Watch нажмите «Зарегистрировать в NSD». В окне сверки проверьте список и подтвердите. В течение 25 секунд перейдите в Firefox. Утилита нажимает верхнюю кнопку «Добавить запрос» на главной странице, слева от «Редактировать», без перехода во вкладку «Действия с ATM», заполняет номер ATM и филиал, открывает поле «Действие», выбирает причину и нажимает «Сохранить» для каждого выбранного ATM. Дождитесь завершения. Не переключайте вкладки.
Пример. Для ATM00123 из группы BR795 WIN RCY в заявку попадут 00123 и 795. При двух причинах приоритет у неисправности диспенсера. Нулевая сумма без подтверждённого сбоя диспенсера означает «Нет денег». Остальные поля NSD сохраняют значения по умолчанию.

# Если встречается повтор TID или неясный BYN
Двойной щелчок по повтору показывает исходные группы и результаты. Выбирайте группу только после сверки с SmartVista. Один TID может попасть в регистрацию один раз. Без подтверждённой группы или признаков неисправности заявка недоступна. Неясный BYN сам по себе не означает ноль. Подтверждённый Dispenser Down учитывается независимо от суммы. Подробности — во вкладках «Сверка» и «Ход проверки».
Кнопка «Учёт отправки» необязательна. При включении программа читает новые сообщения об отправке в Firefox, ставит галочку и копирует следующий TID. Если уведомление не прочитано, остановите учёт, проверьте результат вручную и отметьте строку. Не повторяйте команду из-за отсутствия галочки.
# После сохранения
После нажатия «Сохранить» программа сразу переходит к следующему ATM, ожидая только доступности кнопки «Добавить запрос» для новой формы. Номер заявки и успешность регистрации не проверяются. «Ещё → Журнал NSD» открывает историю, архив и сохранённые черновики. При необходимости можно внести номер вручную после завершения очереди. При прерывании сохранения повтор блокируется. Если точно проверили, что заявки нет, в журнале откройте «Сохранённые заявки», выберите строку и нажмите «Разрешить повтор». Журнал хранится локально в atm_incidents.db и не видит действия других компьютеров.
