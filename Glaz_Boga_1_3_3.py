"""Глаз Бога 1.3.3. Windows, Python 3.14 x64 + Tcl/Tk.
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
APP_VERSION = "1.3.3"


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

# ATM Closer • UI Automation и сверка результатов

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
        if _atm_progress is not None:_atm_progress()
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

class ScanContextError(RuntimeError):
    """The configured page or filters need the operator. Do not skip ahead."""

def group_map(doc):
    result={}
    for e in doc.find(50007):
        name=e.text().upper()
        if name in GROUPS:
            if name in result:raise RuntimeError('Неоднозначный список групп: '+name)
            result[name]=e
    return result

def group_selected(d,g,items=None):
    item=(items if items is not None else group_map(d)).get(g)
    if item is None:raise RuntimeError('Группа пока не видна: '+g)
    selected=item.pattern('SelectionItem')
    if not selected.num('CurrentIsSelected'):raise RuntimeError('Не подтверждена группа '+g+'.')
    container=Node(selected.get('CurrentSelectionContainer'))
    selection=Node(container.pattern('Selection').get('GetCurrentSelection'),'ElementArray')
    if selection.num('Length')!=1:raise RuntimeError('В списке выбрано несколько групп.')

def same_node(a,b):
    try:return bool(api.get('CompareElements',P(a.p),P(b.p),typ=I).value)
    except RuntimeError as exc:
        if '80040201' in str(exc):return False
        raise

def visible_doc(hwnd,prior):
    # Never enumerate other windows during a run. Firefox can replace the entire
    # accessibility tree on submission, even when the window handle stays valid.
    docs=Node(api.get('ElementFromHandle',P(hwnd))).find(50030)
    choices=[]
    for doc in docs:
        items=group_map(doc)
        if len(items)==len(GROUPS):
            choices.append((doc,items))
    if choices:return unique(choices,'страница SmartVista в исходном окне')
    # A collapsed panel may also hide its list. Expand only in the original
    # document. Never invoke a similarly named link in an unidentified tab.
    if len(docs)==1 and same_node(prior,docs[0]):
        return docs[0],{}
    raise RuntimeError('Не видны все 23 группы в исходном окне Firefox.')

def panel_button(d):
    controls=[e for e in d.find(50000)+d.find(50005)
        if re.sub(r'^[+›»▷▶▼\s−-]+|[+›»▷▶▼\s−-]+$','',label(e))
        in ('дополнительные фильтры','показать дополнительные фильтры','доп. фильтры')]
    if len(controls)==1 and controls[0].num('CurrentIsEnabled'):return controls[0]

class Page:
    def __init__(self,hwnd,d):
        self.hwnd=hwnd
        self.d=d
        self.auto_expand=False
        self.last_expand=-10.
        self.row_check=False

    def reload(self):
        self.d,items=visible_doc(self.hwnd,self.d)
        return items

    def retry(self,where,read,attempts=9):
        reason='Страница обновляется.'
        for attempt in range(attempts):
            try:
                if attempt in (2,5,8):self.reload()
                return read(self.d)
            except ScanContextError:raise
            except (RuntimeError,OSError) as exc:
                reason=str(exc)
                if attempt+1<attempts:time.sleep(.25 if attempt<2 else .55)
        raise RuntimeError(where+' — '+reason)

    def expand(self,d):
        if self.auto_expand and time.monotonic()-self.last_expand>=3:
            button=panel_button(d)
            if button is not None:
                self.last_expand=time.monotonic()
                button.pattern('Invoke').get('Invoke',typ=None)
                return True
        return False

    def panel(self,where,initial=False):
        expanded=False
        hidden=0
        def get(d):
            nonlocal expanded,hidden
            boxes=options_panel(d)
            if not boxes.get('диспенсер') or not boxes.get('открыт'):
                hidden+=1
                if hidden>=2 and not expanded and not boxes.get('диспенсер'):
                    expanded=self.expand(d)
                if hidden<3 or not boxes.get('диспенсер') or initial:
                    raise RuntimeError('Панель неполная. Раскройте дополнительные фильтры.')
            visible=check_status(boxes,required=initial)
            return unique(boxes.get('диспенсер',[]),'Диспенсер'),visible
        return self.retry(where,get)

    def prepare(self,g,disp):
        # Reacquire controls for BOTH queries, including after group reset.
        # Never repeat a Toggle based on a previous tree.
        for attempt in range(2):
            try:
                items=self.reload()
                if len(items)!=len(GROUPS):
                    self.panel('Панель групп')
                    items=self.reload()
                if len(items)!=len(GROUPS):raise RuntimeError('Список групп ещё не загрузился.')
                item=items[g].pattern('SelectionItem')
                if not disp or not item.num('CurrentIsSelected'):
                    item.get('Select',typ=None)
                    time.sleep(.35)
                self.panel('После выбора группы')
                def current_box(d):
                    group_selected(d,g)
                    boxes=options_panel(d)
                    check_status(boxes)
                    return unique(boxes.get('диспенсер',[]),'Диспенсер')
                box=self.retry('Выбор группы',current_box,5)
                state=box_state(box)
                if state not in (0,1):raise RuntimeError('Неясное состояние фильтра «Диспенсер».')
                if state!=int(disp):
                    box.pattern('Toggle').get('Toggle',typ=None)
                    time.sleep(.35)
                def ready(d):
                    group_selected(d,g)
                    boxes=options_panel(d)
                    self.row_check=not check_status(boxes)
                    target=unique(boxes.get('диспенсер',[]),'Диспенсер')
                    if box_state(target)!=int(disp):raise RuntimeError('Фильтр «Диспенсер» не применился.')
                    btn=named(d.find(50000),'Поиск')
                    if not btn.num('CurrentIsEnabled'):raise RuntimeError('Кнопка «Поиск» недоступна.')
                    return btn
                return self.retry('Перед поиском',ready,5)
            except ScanContextError:raise
            except (RuntimeError,OSError):
                if attempt:raise
                time.sleep(.6)

    def read_result(self,g,disp):
        items=self.reload()
        d=self.d
        if not items:
            if not options_panel(d).get('диспенсер'):self.expand(d)
            raise RuntimeError('Список групп пока скрыт.')
        group_selected(d,g,items)
        boxes=options_panel(d)
        visible=check_status(boxes)
        if boxes.get('диспенсер') and box_state(unique(boxes['диспенсер'],'Диспенсер'))!=int(disp):
            raise RuntimeError('После поиска изменился фильтр «Диспенсер».')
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
        return s if re.search('[1-9]',s) else '0.00'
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
            if key in ('BYNТЕКУЩЕЕ','BYNТЕКУЩИЙ'):byn=j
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
        for el in d.find(50020)+d.find(50034):
            m=re.search(r'(?:ВЫБРАНО|НАЙДЕНО)\s*:?\s*(\d+)\s*(?:ATM|АТМ)',el.text().upper())
            if m:counters.append((int(m[1]),el))
        if not counters and not rows:return no_grid(d,amounts,require_status)
        if not counters and not amounts:raise NoResultShape('Не виден счётчик выборки диспенсера.')
        if not counters or len({n for n,_ in counters})!=1:
            raise RuntimeError('Нет единого счётчика выдачи ATM.')
        total,counter=counters[0]
        if anchor is None:anchor=counter
    if total!=len(rows):raise RuntimeError(f'В SmartVista {total} ATM, прочитано {len(rows)}. Неполная таблица.')
    return rows,anchor

def changed(old,new):
    return old[0].keys()!=new[0].keys() or not same_node(old[1],new[1])

def previous_result(page):
    try:return snapshot(page.d,False)
    except RuntimeError:
        visible=[n for n in page.d.find(50005) if re.fullmatch(r'ATM[0-9]+(?:[ (].*)?',n.text().upper())]
        if visible:return ({n.text().upper().split('(')[0].strip():'' for n in visible},visible[0])
        return None

def search(page,g,disp,old):
    button=page.prepare(g,disp)
    if old is None:old=previous_result(page)
    old_doc=page.d
    if label(button)!='поиск':raise RuntimeError('Подпись кнопки поиска изменилась.')
    button.pattern('Invoke').get('Invoke',typ=None)
    time.sleep(.85)
    deadline=time.monotonic()+24
    reason='Не удалось подтвердить обновление таблицы.'
    candidate=None
    # Two successive, stable observations, both after a verifiable update.
    # A missing table is never a successful empty query.
    while True:
        try:
            found=page.read_result(g,disp)
            if old is None or changed(old,found) or not same_node(old_doc,page.d):
                if candidate is not None and found[0]==candidate[0]:
                    return found
                candidate=found
                reason='Данные меняются, ожидание повторного чтения.'
            else:
                candidate=None
                reason='Пока видна предыдущая выдача. Обновление не подтверждено.'
        except ScanContextError:raise
        except (RuntimeError,OSError) as exc:
            candidate=None
            reason=str(exc)
        if time.monotonic()>=deadline and candidate is None:break
        if candidate is not None:
            time.sleep(.75 if candidate[0] else 1.5)
            if time.monotonic()>=deadline:
                final=page.read_result(g,disp)
                if final[0]==candidate[0] and (old is None or changed(old,final) or not same_node(old_doc,page.d)):
                    return final
                break
        else:time.sleep(.65)
    raise RuntimeError('После поиска — '+reason)


GROUPS = [f'BR{n} {model}' for n in (100,200,300,400,500,700)
          for model in ('GRG','NCR','WIN')]
GROUPS += ["BR795 DIEBOLD", "BR795 GRG", "BR795 NCR", "BR795 WIN", "BR795 WIN RCY"]
HEAD = ('Группа','Банкомат','Причина')

def analyse(g, opened, down, seen):
    if g not in GROUPS or not isinstance(opened,dict) or not isinstance(down,list):
        raise ValueError('Неожиданный формат ответа Windows.')
    if seen.intersection(opened):
        raise ValueError('Один TID попал в разные группы. Проверьте применение фильтров.')
    if len(set(down))!=len(down):raise ValueError('Повтор TID в выборке диспенсера.')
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

def scan_pending(history):
    """Original order, including both sides of a duplicate, no successful groups."""
    results={g for g,_,n,issue,_ in reconcile(history) if not issue and not n}
    return [g for g in GROUPS if g not in results]

def merge_atm_result(history,data):
    g=data['g']
    if not isinstance(data['issue'],str):raise ValueError('Нет статуса обработки.')
    analyse(g,data['opened'],data['down'],set())
    by_group={row[0]:row for row in history}
    by_group[g]=(g,data['opened'],data['down'],data['issue'])
    return [by_group[key] for key in GROUPS if key in by_group]

def recover_page(page):
    # No search until the page, filters and source window are confirmed again.
    def stable(d):
        if len(page.reload())!=len(GROUPS):
            page.expand(page.d)
            raise RuntimeError('Не виден полный список групп.')
        return True
    try:
        page.retry('Исходное окно',stable)
        page.panel('Фильтры после обновления')
    except (RuntimeError,OSError) as exc:
        raise ScanContextError('Проверьте вкладку и статус «Открыт». '+str(exc)) from exc

def collect_groups(page,groups,emit):
    previous=None
    seen=set()
    failures=0
    for g in groups:
        partial={}
        problem=''
        for attempt in range(2):
            stage='BYN'
            opened={}
            down=[]
            try:
                if attempt:
                    emit('status',g+'   /   Повтор 2 из 2')
                    time.sleep(.85)
                    recover_page(page)
                    previous=None
                emit('status',g+'   /   BYN (текущее)')
                result=search(page,g,False,previous)
                previous=result
                if seen.intersection(result[0]):
                    emit('status',g+'   /   Перепроверяю повтор TID')
                    time.sleep(1.2)
                    a=page.read_result(g,False)
                    time.sleep(.8)
                    b=page.read_result(g,False)
                    if a[0]!=b[0]:raise RuntimeError('Таблица ещё меняется.')
                    previous=result=b
                    if seen.intersection(b[0]) and not attempt:
                        raise RuntimeError('Снова получены TID из прошлой группы.')
                opened=result[0]
                partial=opened
                if opened:
                    stage='Диспенсер'
                    emit('status',g+'   /   Диспенсер — только TID')
                    previous=search(page,g,True,result)
                    down=list(previous[0])
                analyse(g,opened,down,set())
                problem=''
                break
            except ScanContextError:raise
            except (OSError,RuntimeError,ValueError) as exc:
                previous=None
                problem=stage+' — '+str(exc)
                emit('trace',g+'   /   '+str(attempt+1)+'   /   '+problem)
                if attempt:
                    # Keep only verified BYN data from this attempt. Never reuse a
                    # failed dispenser query or transfer its rows to the next group.
                    partial=opened
                    down=[]
        failures=failures+1 if problem else 0
        seen.update(partial)
        emit('group',dict(g=g,opened=partial,down=down,issue=problem))
        if failures>=3:
            raise ScanContextError('Три группы подряд не подтверждены. Проверьте страницу и фильтры, затем нажмите «Продолжить».')
        if problem and g!=groups[-1]:recover_page(page)
    emit('done','Проверка завершена. Верните нужные фильтры Firefox.')

# Progress from slow but responsive UIA reads is distinct from a blocked provider.
_atm_progress=None

def scan(mode,emit):
    global _atm_progress
    groups=list(GROUPS) if isinstance(mode,str) else list(mode['groups'])
    if not groups or groups!=[g for g in GROUPS if g in groups]:
        raise ValueError('Неожиданный список групп.')
    tick=time.monotonic()
    def beat():
        nonlocal tick
        now=time.monotonic()
        if now-tick>=5:
            tick=now
            emit('pulse','')
    _atm_progress=beat
    try:
        emit('status','Ищу отдельное окно мониторинга…')
        hwnd,doc=locate()
        page=Page(hwnd,doc)
        emit('status','Проверяю статус «Открыт», группы и фильтры…')
        page.auto_expand=mode!='check'
        page.panel('Перед началом проверки',initial=True)
        named(page.d.find(50000),'Поиск').pattern('Invoke')
        items=group_map(page.d)
        if len(items)!=len(GROUPS):raise RuntimeError('Не видны все 23 группы.')
        for g in GROUPS:items[g].pattern('SelectionItem')
        if mode=='check':
            emit('ready','Видны 23 группы и фильтры. Чтение выдачи проверяется во время поиска.')
            return
        emit('begin',groups)
        collect_groups(page,groups,emit)
    finally:
        _atm_progress=None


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
            if mode=='uia':
                desktop=Node(api.get('GetRootElement'))
                if desktop.num('CurrentControlType')<=0:
                    raise RuntimeError('Рабочий стол не ответил.')
                condition=Com(api.get('CreatePropertyCondition',I(30003),Variant(vt=3,value=50030)))
                del desktop,condition
                emit('ready','UI Automation отвечает. Видимых окон Firefox · '+str(len(windows())))
            elif isinstance(mode,tuple):
                verify_firefox(*mode)
                emit('ready','Проверка Firefox завершена.')
            else:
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
        proc=mp.Process(target=worker,args=(mode,send),daemon=True)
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
            if time.monotonic()-self.last>self.timeout:
                raise TimeoutError('Нет ответа от Windows. Операция прервана.')
        except (EOFError,OSError,ValueError,TypeError,KeyError) as exc:
            self.stop()
            self.callback('error',str(exc) or 'Процесс UI Automation прервался.')
            return
        self.job=self.app.after(140,self.poll)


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
          f"Закрытие {'смоделировано' if training else 'подтверждено оператором'}. "
          f"Время записи {item['recorded'].replace('T',' ')}.")
    return title,body


class IncidentWindow:
    def __init__(self,atm):
        self.atm=atm
        self.app=atm.app
        self.demo=atm.demo
        self.records=[row for row,_ in atm.records[0]]
        self.book=IncidentBook(None if self.demo else self.app.profile)
        self.win=w=Toplevel(self.app,bg=BG,padx=16,pady=14)
        w.title('ATM Closer   /   Инциденты')
        w.transient(self.app)
        self.app._size_dialog(w,1020,630)
        w.bind('<Destroy>',lambda e:self.book.close() if e.widget==w else None)
        w.bind('<Escape>',lambda e:w.destroy())
        bar=titles(w,'Инциденты','Учебный стенд' if self.demo else 'Локальный журнал')
        act(bar,'Закрыть окно',w.destroy,side=RIGHT)
        info=('УЧЕБНЫЙ РЕЖИМ    /    Вымышленные TID и номера. Данные исчезнут при закрытии окна.' if self.demo
              else 'Только черновики. Программа не закрывает ATM и не отправляет данные в Naumen.')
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
            self.do=act(bar,'Подтверждённые TID',self.confirm,True,RIGHT)
            if not self.records or not atm.report_ready:
                self.do.configure(state='disabled')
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
        self.tree=table(w,[('TID',120),('Группа',140),('Причина',295),('№ Naumen',135),('Записано',140)])
        self.tree.bind('<<TreeviewSelect>>',self.display)
        self.mapping={}
        self.busy=False
        self.show(False)
        self.message('Запустите имитацию закрытия и регистрации.' if self.demo else
            'Вставьте только TID, закрытие которых вы проверили в SmartVista.' if atm.report_ready and self.records
            else 'Для добавления нужен завершённый отчёт по 23 группам без замечаний.')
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
        for i,(k,r) in enumerate(self.mapping.items()):
            t.insert('',END,iid=k,values=(r['tid'],r['grp'],r['reason'],r['ref'] or 'Черновик',
                       r['recorded'][:16].replace('T',' ')),tags=('alt' if i%2 else '',))
        count=sum(not x['ref'] for x in self.mapping.values())
        self.summary.configure(text=f'Всего · {len(self.mapping)}     Черновики · {count}     С номером · {len(self.mapping)-count}')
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
            self.cause.configure(text=fields[2] if fields else 'Выберите заявку')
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
                self.message('Номер записан локально. Отправка не выполнялась.')

    def archive(self):
        r=self.current()
        if r and messagebox.askyesno('В архив',f"{r['tid']} снова в работе и случай завершён? После переноса можно добавить новый случай по этому TID.",parent=self.win):
            self.book.archive(r['id'])
            self.refresh()

    def confirm(self):
        dlg=Toplevel(self.win,bg=BG,padx=16,pady=14)
        dlg.title('Подтверждение в SmartVista')
        dlg.transient(self.win)
        self.app._size_dialog(dlg,660,396)
        txt(dlg,'TID уже закрытых банкоматов',19,INK,True).pack(anchor='w')
        txt(dlg,'По одному TID в строке. Используется полный отчёт, включая скрытые фильтром строки.',12,MUTED).pack(anchor='w',pady=10)
        text=edit(dlg,7)
        verified=tk.BooleanVar()
        tick(dlg,verified,'Я проверил статус «Закрыт» каждого TID в SmartVista').pack(anchor='w',pady=10)
        def cancel():
            dlg.destroy()
            self.win.grab_set()
        def submit():
            try:
                if not verified.get():
                    raise ValueError('Сверьте статусы в SmartVista и поставьте отметку.')
                rows=confirmed_rows(self.records,text.get('1.0',END))
                n=self.book.add(rows)
            except ValueError as exc:
                return messagebox.showwarning('Проверка TID',str(exc),parent=dlg)
            cancel()
            self.show(False)
            self.message(f'Добавлено · {n}    Уже в очереди · {len(rows)-n}. Проверьте существующие номера в Naumen.')
        bar=row(dlg)
        act(bar,'Подготовить черновики',submit,True)
        act(bar,'Отмена',cancel)
        dlg.protocol('WM_DELETE_WINDOW',cancel)
        dlg.grab_set()
        text.focus_set()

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


class ATMView:
    cols = ([(s,v) for s,v in zip(HEAD,(160,180,370))],
            [('Группа',160),('Открыто',90),('Проблемы',110),('BYN прочитано',140),('Диспенсер / замечания',270)],
            [('Группа',160),('Банкомат',180),('Также обнаружен',370)])

    def __init__(self,app,p):
        self.app=app
        self.events=[]
        self.logview=None
        self.has_run=False
        self.started=False
        self.dirty=False
        self.last_stage=''
        self.task=Automation(app)
        self.history=[]
        self.report_ready=False
        self.demo=False
        self.mode=0
        self.records=[[],[],[]]
        bar=titles(p,'ATM Closer','SmartVista')
        self.demo_btn=act(bar,'Учебный пример',self.example,side=RIGHT)
        self.access=act(bar,'Проверить доступ',lambda:self.start('check'),side=RIGHT)
        self.scanbtn=act(bar,'Проверить 23 группы',lambda:self.start('scan'),True,RIGHT)
        self.stats=[]
        metrics=row(p,(2,14))
        for i,s in enumerate(('ГРУППЫ','ПРОБЛЕМНЫЕ ATM','БЕЗ СУММЫ BYN','ПОВТОРЫ TID')):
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
        self.note=txt(line,'В Firefox откройте мониторинг, раскройте фильтры и отметьте «Открыт».',13,MUTED)
        act(line,'Журнал',self.log,side=RIGHT)
        self.resume_btn=act(line,'Продолжить',lambda:self.start('resume'),side=RIGHT)
        self.resume_btn.configure(state='disabled')
        self.note.pack(side=LEFT,fill=X,expand=True)
        self.note.configure(width=1,wraplength=515)
        self.note.bind('<Configure>',lambda e:self.note.configure(wraplength=max(200,e.width-10)))
        bar=row(p,(0,9))
        self.tabs=[]
        for i,name in enumerate(('Проблемы','Ход проверки','Повторы TID')):
            self.tabs.append(Segment(bar,name,lambda j=i:self.select(j)))
        self.query=StringVar()
        entry(bar,self.query,22).pack(side=RIGHT)
        txt(bar,'Найти   ',13,MUTED).pack(side=RIGHT)
        self.query.trace_add('write',lambda *_:self.refresh())
        foot=row(p,(11,0),'bottom')
        act(foot,'Копировать TID',self.copy)
        act(foot,'Инциденты',self.incidents,True)
        self.leave_btn=act(foot,'Выйти из примера',self.leave_demo)
        self.leave_btn.pack_forget()
        act(foot,'Сохранить CSV',self.export,side=RIGHT)
        self.counter=txt(foot,'',12,MUTED)
        self.counter.pack(side=LEFT,padx=10)
        self.tree=table(p,self.cols[0])
        self.tree.bind('<Map>',lambda e:self.update() if self.dirty else None,add='+')
        self.tree.bind('<Double-1>',lambda e:self.copy())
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
        tree=self.tree
        tree.delete(*tree.get_children())
        q=self.query.get().strip().casefold()
        for i,(values,bad) in enumerate(self.records[self.mode]):
            if q in ' '.join(map(str,values)).casefold():
                tree.insert('',END,values=values,tags=('bad' if bad else 'alt' if i%2 else '',))
        self.counter.configure(text=('ПРИМЕР   /   ' if self.demo else '')+f'Строк · {len(tree.get_children())}')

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
            self.records[1].append(((g,'—' if absent else len(raw),'—' if absent else len(hits),
                                      '—' if absent else f'{len(raw)-count}/{len(raw)}',problem or len(ds)),bool(problem)))
        self.warn=warn
        dup=len({hit[1] for hit,_ in self.records[2]})
        for i,v in enumerate((f'{len(self.history)} / 23',len(self.records[0]),unclear,dup)):
            self.stats[i].configure(text=v,fg=SIGNAL if v and i else INK)
        self.progress['value']=len(self.history)
        self.refresh()

    def reset(self):
        if self.history and not self.demo and not messagebox.askyesno(APP_NAME,'Заменить текущий отчёт?'):
            return False
        self.report_ready=False
        self.has_run=False
        self.resume_btn.configure(state='disabled',text='Продолжить')
        self.leave_btn.pack_forget()
        self.history.clear()
        self.query.set('')
        self.select(0)
        return True

    def incidents(self):
        if self.task.proc or self.app.exclusive():
            self.app.set_status('Сначала завершите проверку или управление браузером.','amber')
            return
        self.incident_window=IncidentWindow(self)

    def leave_demo(self):
        if self.demo and not self.task.proc:
            self.reset()
            self.demo=False
            self.update()
            self.note.configure(text='Учебный пример завершён. Откройте «Инциденты» для просмотра рабочей очереди.',fg=MUTED)

    def example(self):
        if not self.reset():
            return
        self.demo=True
        self.leave_btn.pack(side=LEFT,padx=(0,8))
        self.history.extend([
            (GROUPS[0],{'ATM00001':'1 200,00','ATM00002':'0.00'},['ATM00001'],''),
            (GROUPS[1],{'ATM00003':'0,00','ATM00004':'830.20'},['ATM00003'],''),
            (GROUPS[2],{'ATM00005':'','ATM00006':'95.00'},[],''),
            (GROUPS[3],{'ATM00006':'90.00','ATM00007':'0.00'},[],'')])
        self.update()
        self.note.configure(text='УЧЕБНЫЙ ПРИМЕР   /   Данные вымышлены. Повторный TID исключён из списка проблем.',fg=SIGNAL)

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
        w.title('ATM Closer   /   Журнал проверки')
        bar=titles(w,'Журнал ATM')
        act(bar,'Копировать',lambda:self.app.copy('\n'.join(self.events)),side=RIGHT)
        w.bind('<Escape>',lambda e:w.destroy())
        self.logview=edit(w)
        self.logview.configure(undo=False)
        replace_text(self.logview,'\n'.join(self.events) or 'Проверка ещё не запускалась.')
        self.logview.see(END)

    def pending(self):
        return [] if self.demo or not self.has_run else scan_pending(self.history)

    def controls(self):
        running=bool(self.task.proc)
        self.access.configure(state='disabled' if running else 'normal')
        self.demo_btn.configure(state='disabled' if running else 'normal')
        self.scanbtn.configure(text='Остановить' if running else 'Проверить 23 группы')
        todo=self.pending() if not running else []
        self.resume_btn.configure(state='normal' if todo else 'disabled',
            text='Продолжить'+(f' · {len(todo)}' if todo else ''))

    def start(self,mode):
        if self.task.proc:
            return self.stop()
        if self.app.exclusive():return
        if self.app.sequence_dialog is not None:
            return self.app.set_status('Сначала завершите вход через KeePass.','amber')
        if os.name!='nt':
            return messagebox.showinfo(APP_NAME,'Для SmartVista нужна Windows. Сейчас доступен учебный пример.')
        if mode=='scan' and self.history and not self.demo and not messagebox.askyesno(
                APP_NAME,'Заменить отчёт и проверить все 23 группы? Чтобы сохранить результаты, выберите «Нет», затем «Продолжить».'):
            return
        self.planned=self.pending() if mode=='resume' else list(GROUPS)
        if not self.planned:return
        self.request=mode
        self.started=False
        self.expected=[]
        self.last_stage='Запуск проверки'
        if mode=='scan':self.events.clear()
        self.trace({'scan':'Новая проверка','check':'Проверка доступа','resume':'Продолжение'}[mode])
        try:
            spec='check' if mode=='check' else {'groups':self.planned}
            self.task.start(spec,self.receive)
        except Exception as exc:
            self.receive('error',str(exc))
            return
        self.controls()
        self.app.live('ATM Closer',self.stop)

    def stop(self):
        self.task.stop()
        self.receive('cancel','Проверка остановлена. Отчёт сохранён в этом окне.')

    def receive(self,kind,data):
        if kind=='pulse':return
        if kind=='trace':
            self.trace(data)
            return
        if kind=='begin':
            if self.started or data!=self.planned:raise ValueError('Неверный план проверки.')
            if self.request=='scan':
                self.history.clear()
                self.demo=False
                self.query.set('')
                self.leave_btn.pack_forget()
                self.select(0)
            self.started=self.has_run=True
            self.report_ready=False
            self.expected=list(data)
            self.update()
            return
        if kind=='group':
            if not self.expected or data['g']!=self.expected[0]:
                raise ValueError('Нарушен порядок групп.')
            self.history=merge_atm_result(self.history,data)
            self.expected.pop(0)
            self.trace(data['g']+'   /   '+(data['issue'] or
                f"Открыто {len(data['opened'])}, диспенсер {len(data['down'])}, без суммы {sum(not money(x) for x in data['opened'].values())}"))
            if self.app.current_page=='ATM' and self.tree.winfo_ismapped():self.update()
            else:self.dirty=True
            return
        if kind=='status':
            self.last_stage=data
            if self.started and self.request=='resume':
                data=f'Повтор · осталось {len(self.expected)} из {len(self.planned)}   /   '+data
            elif self.started:
                data=f'{len(self.history)}/23   ·   '+data
        else:
            self.app.live()
            self.update()
            self.controls()
            if kind=='error':
                if not data.startswith(self.last_stage):
                    data=self.last_stage+'   /   '+data
            if kind=='done':
                self.report_ready=bool(self.started and not self.expected and not self.demo and not self.warn and len(self.history)==len(GROUPS))
                if self.report_ready:
                    data=f'Готово · 23/23. Проблемных ATM · {len(self.records[0])}. Верните нужные фильтры Firefox.'
                else:
                    data=f'Неполный отчёт · требуют проверки {len(self.pending())}. См. «Ход проверки» и «Журнал».'
                self.app.record('ATM','ATM · '+(f'Найдено {len(self.records[0])}' if self.report_ready else 'Неполный отчёт'))
            if self.pending() and kind in ('error','cancel','done'):
                data+=' Верните вкладку и нажмите «Продолжить».'
        self.trace(data)
        bad=kind in ('error','cancel') or kind=='done' and not self.report_ready
        self.note.configure(text=data.replace('\n','  /  '),fg=SIGNAL if bad else INK)
        self.app.set_status('ATM Closer   /   '+data.splitlines()[-1],'amber' if bad else 'muted')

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
    'ATM':'ATM Closer',
    'files':'SVBO CHECKED',
    'card':'Определить карту',
    'letters':'Письма',
    'Anti':'AntiLogout',
    'guide':'Инструкция по Глазу Бога',
    'response':'Реагирование'
}
QUICK = {
    'Системы':'Ссылки и проверка TCP',
    'ATM':'23 группы в SmartVista',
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
1. Откройте «ATM Closer» и нажмите «Учебный пример». Появятся вымышленные банкоматы. Откройте «Повторы TID», чтобы увидеть повтор одного номера в двух группах.
2. Откройте «Письма», выберите тему и дату, затем нажмите «Копировать». Вставьте текст в Блокнот клавишами Ctrl + V.
3. Вернитесь в «ATM Closer». Учебные строки сохраняются при смене вкладки.
4. Нажмите Alt + 9, затем «Учебная тревога» и «Запустить 801». Нажмите «Принял», а после проверки карточки — «Восстановление».

! При старте программа не нажимает кнопки, не запускает поиск в SmartVista и не входит на сайты. Если включена автозагрузка баз, программа попытается прочитать последние справочники."""),
('Обзор','Навигация и остановка',"""Разделы находятся в меню слева. Красная полоса отмечает текущий раздел. Нажмите кнопку с тремя линиями или Ctrl + M, чтобы свернуть или раскрыть меню. В узком окне остаются значки, при наведении появятся подсказки. В раскрытом меню нажмите название для перехода. На «Обзоре» шесть больших плиток ведут в те же рабочие разделы.

# Куда нажать
• Мониторинг — сохранить адреса, проверить соединение и открыть страницы.
• ATM Closer — составить список банкоматов для проверки.
• SVBO CHECKED — проверить рабочие папки и отчёты Audit.
• Определить карту — узнать банк и платёжную систему по префиксу карты или токена.
• Письма — подготовить текст уведомления о работах.
• AntiLogout — настроить разрешённые действия мыши в браузере.
• Реагирование — проверить звук, запустить учебную тревогу, принять напоминание и открыть журнал.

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
('ATM','ATM Closer',"""Раздел помогает составить список банкоматов для сверки. Он меняет фильтры в SmartVista и читает результаты поиска. Команд закрытия банкоматов в программе нет.

# Подготовка
1. Откройте Firefox и войдите в SmartVista. Перейдите к мониторингу банкоматов. Оставьте одну подходящую страницу с доступным списком групп.
2. Раскройте дополнительные фильтры. Отметьте статус «Открыт». Уберите лишние статусы и фильтры. Запомните текущие настройки, чтобы вернуть их после сеанса.
3. В «ATM Closer» нажмите «Проверить доступ». Программа проверит, видит ли она 23 группы, фильтры и кнопку поиска. Этот шаг сам поиск не запускает.

# Рабочая проверка в фоне
1. Выделите отдельное окно Firefox. Мониторинг должен остаться выбранной вкладкой в этом окне. Держите окно развёрнутым или обычного размера, его можно перекрыть другим окном. Не меняйте в нём фильтры. На первом запуске раскройте панель и выберите «Открыт».
2. Нажмите «Проверить 23 группы». Можно свернуть «Глаз Бога», использовать другие приложения, другое окно Firefox, контакты, журнал и письма. Проверка работает в отдельном процессе Windows без программного ввода клавиш, передвижения мыши и активации окна. Не запускайте параллельно другие операции управления этим браузером. При блокировке компьютера, сворачивании Firefox или смене вкладки доступ к элементам может исчезнуть.
3. Для каждой группы считываются открытые ATM с BYN. При наличии строк отдельно проверяется диспенсер. Сбой чтения вызывает повтор группы. Если выдача опять не подтверждена, группа получает замечание. При потере страницы, фильтров или после трёх ошибок групп подряд проход останавливается.
4. «Ход проверки» показывает замечания. Число 23/23 означает, что все группы обработаны, но часть может требовать сверки. «Журнал» хранит этапы текущего запуска без содержимого таблиц. В случае сбоя запишите группу, этап и причину. Перед передачей проверьте отсутствие служебных данных.
5. После остановки верните окно Firefox, раскройте фильтры, проверьте «Открыт» и нажмите «Продолжить». Перепроверяются группы с замечаниями, конфликтами и нечитаемыми суммами, а также ещё не пройденные группы. Итог за группу заменяется. Неполный отчёт не используется для новых черновиков. Прогресс хранится в памяти до закрытия приложения. Если данные успели измениться, запустите новую полную проверку.
6. При необходимости нажмите «Остановить» или общую кнопку «СТОП». После завершения верните нужные фильтры в Firefox. Кнопка «Проверить 23 группы» начинает новый проход.

# Как читать и сохранить отчёт
TID — идентификатор банкомата. Dispenser Down означает проблему с выдачей наличных. BYN 0.00 означает нулевой остаток. Нечитаемая сумма не приравнивается к нулю. Один TID в разных группах попадает в «Повторы TID» и исключается из основного списка.

Введите TID или название группы в «Найти». Двойной щелчок по строке проблемы копирует TID. «Сохранить CSV» выгружает только видимые строки открытого раздела. Очистите поиск перед полной выгрузкой. В учебном примере сохранение отчёта отключено.

# Инциденты для Naumen
Приложение подготавливает локальные черновики после ручной сверки. Оно не закрывает реальные ATM, не подключается к Naumen и не проверяет там наличие заявок. Признак неисправности сам по себе не означает, что банкомат нужно закрывать.

1. После успешного завершения всех 23 групп без замечаний проверьте каждое решение по регламенту отдела. Убедитесь в SmartVista, что статус каждого нужного банкомата уже изменился на «Закрыт».
2. Нажмите «Инциденты» → «Подтверждённые TID». Вставьте уже сверенные TID по одному на строку, поставьте отметку и нажмите «Подготовить черновики». Если TID отсутствует в списке проблем или неоднозначен, весь ввод будет отклонён.
3. При двух причинах на один банкомат создаётся одна карточка. При повторном вводе TID с активной карточкой остаётся прежняя запись. Проверьте её актуальность. Перед регистрацией проверьте в Naumen отсутствие уже созданного инцидента, включая заявки коллег.
4. Выберите черновик. Скопируйте тему и текст отдельно. Создайте инцидент в Naumen по принятой форме, затем в «Глазе Бога» нажмите «Указать № Naumen» и внесите выданный номер. Если результат отправки неизвестен, сначала найдите заявку в Naumen.
5. После восстановления ATM и завершения случая перенесите запись в архив. Это разрешит новый случай для того же TID. Архивация не закрывает заявку в Naumen.

! Локальная очередь хранится в atm_incidents.db рядом с settings.json в профиле текущего пользователя. Данные содержат TID, группы, причины, время записи и внесённые номера. Доступ ограничивается правами Windows на папку профиля. Автоматической синхронизации между ПК нет.

# Как проверить сценарий дома
Нажмите «Учебный пример», затем «Инциденты». Отметьте «Сбой связи» и нажмите «Запустить пример». Для ATM00007 в примере нет подтверждения. Для ATM00002 не приходит ответ о регистрации. Снимите флажок и повторите. В таблице появятся четыре учебных номера, по одному на каждый TID. Учебная очередь удаляется при закрытии окна. Чтобы вернуться к рабочей очереди, выйдите из учебного примера.

ПОЛЯ NAUMEN SERVICE DESK
После завершения проверки внесите подтверждённые TID. Выберите черновик. В строке NSD нажмите на номер ATM или филиал, чтобы скопировать только цифры. Начальные нули сохраняются. В Naumen выберите «Добавить запрос», вставьте номер и филиал, сверьте причину с вариантами формы. Если причин две, укажите обе в описании. При одиночном выборе уточните приоритет по регламенту. После сохранения укажите выданный номер Naumen в журнале. Выбор перейдёт к следующему черновику. Если неясно, создался ли запрос, сначала проверьте его в NSD. Удалённая регистрация доступна только вручную."""),
('files','SVBO CHECKED',"""Здесь можно проверить папки MC и VISA за выбранную дату и открыть исходный HTML-отчёт. Для входа в SVBO через Firefox используйте «Мониторинг» → «Транзакции».

# Как проверить все папки
1. Сверьте дату справа вверху. Можно ввести её в формате ДД.ММ.ГГГГ или выбрать мышью в календаре. Эту же дату использует раздел «Письма».
2. В поле «Корень Drive_L» должна быть папка, внутри которой находится CSS. При необходимости нажмите «Обзор» и выберите корневую папку. Нажмите «Папка» на карточке для перехода в конкретный каталог через Total Commander или Проводник.
3. Оставьте флажки на нужных карточках. Для проверки только отчётов выберите одну MC (Audit).
4. В указанное на карточке время нажмите «Начать проверку». Проверка запускается вручную сразу после нажатия. Автоматического запуска по времени нет.
5. Сверьте дату над результатами и статусы на карточках. Откройте «Журнал». Там указаны маски, пути и найденные файлы. Нажмите «Копировать журнал», чтобы перенести текст в другое окно.

# Что проверяется
MC (IPM) и MC (IPM\\1118) проверяйте в 07:10. В первой папке проверяются файлы по маске MCI.AR.R111.P.E00086034.*, в 1118 проверяются все файлы. Если папка 1118 отсутствует, в журнале появится информационная запись.

MC (Audit) проверяйте ровно в 08:50. Программа ищет audit-*.html в CSS\\MC\\Reports\\Logs_MFE. Достаточно совпадения даты в имени ГГГГ-ММ-ДД, даты создания или изменения.

VISA (BASE2) проверяйте в 10:10. В папке CSS\\VISA\\Output\\BASE2 проверяются файлы CTF*.VI0. Для IPM, 1118 и BASE2 файлы с выбранной датой создания попадут в замечания.

! После смены даты или пути запустите проверку повторно. Дата над журналом относится к завершённой проверке. Кнопка «Очистить» убирает результаты с экрана. Исходные файлы остаются на месте."""),
('files','Лист аудита',"""Лист аудита содержит все HTML-отчёты за проверенную дату, включая отчёты без замечаний. Число рядом с названием показывает их количество.

# Как потренироваться без рабочей сети
Нажмите «Учебный пример» в SVBO CHECKED. Откроется лист с тремя вымышленными отчётами. Выберите первый и нажмите «Открыть в браузере». В таблице две строки. В другом отчёте список пуст, в третьем нет самой таблицы. В примере не используются рабочие папки и автоматическое открытие. Временные файлы удаляются при штатном выходе.

Над таблицей учебных данных всегда есть красная подпись «УЧЕБНЫЙ ПРИМЕР». Нажмите «Начать проверку», чтобы заменить их рабочими результатами.

# Как открыть отчёт после проверки
1. В SVBO CHECKED выберите MC (Audit) и нажмите «Начать проверку». Если отмечена только эта карточка, программа сама покажет список найденных отчётов.
2. Если выбран «Журнал», нажмите «Лист аудита». Сначала показаны отчёты с ошибками и файлы, требующие ручной проверки.
3. Выберите строку. Под таблицей появится первая запись об ошибке или пояснение. Столбец «Создан» показывает дату создания файла. Она может отличаться от даты в его имени.
4. Нажмите «Открыть в браузере», клавишу Enter в таблице или дважды щёлкните строку. Откроется исходный HTML-файл в Microsoft Edge при обнаружении браузера в стандартной папке или в браузере по умолчанию.
5. В браузере нажмите Ctrl + F, введите Unsuccessful и просмотрите строки соответствующей таблицы. Вернитесь в программу клавишами Alt + Tab, чтобы проверить другой файл.

# Как понять результат
«Без ошибок» означает, что в таблице Unsuccessful не обнаружено записей. «Есть ошибки» означает, что в ней найдены строки. Их количество видно в столбце Unsuccessful.

«Сверить вручную» означает, что файл не удалось полностью прочитать или таблица не распознана. Прочерк в столбце количества означает, что число записей неизвестно. Для просмотра обеих групп замечаний включите «Только с замечаниями».

# Автоматическое открытие
Перед запуском можно отметить «Открывать ошибки в браузере». Автоматически откроются отчёты с записями в Unsuccessful. Если их больше пяти, программа запросит подтверждение. Остальные файлы можно открыть вручную из таблицы.

# Если список пуст
Выключите фильтр, проверьте дату рядом с результатами, отметку MC (Audit) и сообщения в журнале. Если файл переместили, используйте «Папка» на карточке MC (Audit) и запустите новую проверку. Для связи с ответственными откройте «Контакты ОЛ».

! Список остаётся доступным при переходах по вкладкам до новой проверки, очистки или выхода из приложения. Для открытия нужен доступ к исходной папке."""),

('card','Определить карту',"""BIN — первые цифры карты. По этому префиксу справочник помогает определить банк и платёжную систему. Токен может иметь свой префикс, связанный с префиксом карты.

# Первая загрузка
1. Нажмите «Загрузить Domestics» и выберите файл с диапазонами. Дождитесь числа записей. Это основной справочник банков.
2. Для поиска по токенам нажмите «Загрузить TOKN» и выберите второй файл. Если его нет, поиск по обычному BIN всё равно работает.
3. Оставьте «Автозагрузка» включённой, если при следующем запуске нужно открыть те же базы. Снятие флажка отключает чтение при старте.

# Как выполнить поиск
1. Вставьте префикс в поле над кнопками. Для нескольких префиксов используйте отдельные строки. Обычно достаточно 4–8 цифр. Можно проверить ввод на вымышленном префиксе 40001234.
2. Нажмите «Проверить» или Ctrl + Enter. В каждой строке результата посмотрите банк, систему, признак токена и связь с TOKN.
3. Дважды щёлкните по интересующей строке либо выделите её и нажмите «Совпадения». Если диапазоны пересекаются, первым показан наиболее узкий. Для возврата нажмите «Проверить».
4. «Все Domestics» и «Все TOKN» показывают загруженные записи. Ctrl + C копирует выбранную строку. «Очистить» убирает ввод и результаты без удаления справочников.

# Как понимать сообщения
Знак вопроса у системы означает предположение по префиксу. «Нет базы» означает, что Domestics не загружен. «Нет совпадений» означает, что диапазон не найден. При конфликте TOKN проверьте источник и все связанные записи.

! Используйте только необходимый префикс. Полный номер, срок действия, PIN и код с оборота для поиска не нужны."""),
('card','Форматы справочников',"""При выборе справочника сверьте содержимое столбцов с примерами ниже. Обработка выполняется локально.

# Domestics
Столбец A — название банка. Столбец B — начало диапазона. Столбец C — конец. Имя листа используется как название платёжной системы.

Пример строки для учебного файла
Учебный банк | 40001200 | 40001299

Если диапазоны занимают несколько строк, пустое имя банка продолжается из предыдущей строки. Полностью пустая строка прекращает такое продолжение.

# TOKN
Столбец A — Card_BIN, префикс исходной карты. Столбец B — Token_BIN, префикс токена. Для обоих требуется минимум шесть цифр.

Пример двух ячеек
40001234 | 90000001

В примерах вертикальная черта разделяет ячейки. В Excel вводите значения по разным столбцам. Для CSV используйте точку с запятой, запятую или табуляцию.

# Если файл не загрузился
Поддерживаются XLSX, XLSM, обычный XLS 97–2003, CSV и TSV. Предельный размер исходного файла — 128 МБ. Для префиксов с нулями в начале используйте текстовые ячейки. Формулы не пересчитываются, макросы не запускаются. Если книга защищена или не содержит готовых значений, запросите разрешённую копию со значениями в формате XLSX. При ошибке новой загрузки предыдущая база остаётся в памяти."""),
('letters','Письма и дата',"""В списке слева восемь плановых и семь срочных шаблонов. Справа расположен редактируемый текст выбранного письма.

# Как подготовить уведомление
1. Нажмите «Календарь» и выберите дату работ. Стрелки переключают месяцы. «Сегодня» возвращает текущую дату. Эту же дату использует SVBO CHECKED.
2. Слева раскройте группу «ПЛАНОВЫЕ» или «СРОЧНЫЕ» и выберите название работ. Если тема не помещается, прокрутите список вправо.
3. Сверьте дату в самом тексте, время начала и окончания работ, перечень сервисов и адресатов. При необходимости измените текст справа.
4. Нажмите «Копировать». Откройте почтовую программу, создайте черновик, поставьте курсор в область текста и нажмите Ctrl + V. Отправку выполняет сотрудник.

# Как исправить дату или вернуть исходный текст
Если вы уже внесли правки, изменение даты не перезапишет их. Сначала сохраните нужный текст в черновике. Нажмите «Восстановить», чтобы вернуть исходный шаблон с новой датой.

! При смене темы или закрытии программы правки письма теряются. Скопируйте нужный вариант заранее."""),
('Anti','AntiLogout',"""Раздел управляет мышью и клавиатурой Windows. Используйте его только на разрешённых страницах с безопасными точками. Программа не определяет, какая команда находится под указателем.

# Подготовка
1. Разместите рабочие страницы в первых четырёх вкладках одного окна браузера. Ctrl + 1 соответствует первой вкладке, Ctrl + 2 — второй и так далее. Закреплённые вкладки тоже учитываются.
2. В программе откройте AntiLogout. Нажмите «Обновить» и выберите нужное окно. Если окон несколько, сверьте заголовок.
3. Отметьте «Использовать» на нужных карточках. Для каждой сначала выберите в браузере соответствующую вкладку. Вернитесь в программу и нажмите «Захват · 3 с». За три секунды перейдите в браузер и наведите мышь на точку. Нажимать мышью не нужно.
4. Вернитесь в программу. В полях X и Y появятся координаты. Повторите для всех нужных вкладок и нажмите «Сохранить».

# Как проверить точку
Нажмите «Проверить точки», чтобы сверить координаты с границами окна и экрана. Для ручной проверки выберите номер в списке «Вкладка», нажмите «Клик один раз» и внимательно прочитайте подтверждение. Ручная команда использует выбранный номер, а флажки определяют состав автоцикла.

# Запуск и остановка
Укажите паузу от 1 до 120 минут. Нажмите «Старт автоцикла» и подтвердите действие. Первый проход начнётся сразу, отсчёт паузы — после прохода. Остановить можно кнопкой «Стоп», общей красной кнопкой внизу или удерживая Esc. При перезапуске программы автоматические клики не возобновляются.

! При смене масштаба, расположения окна, порядка вкладок или содержимого страницы остановите цикл и заново проверьте точки. Никогда не выбирайте кнопки подтверждения операций. Если появилась форма входа, остановитесь и войдите штатным способом."""),
('Обзор','Диагностика',"""Нажмите F1 или «Диагностика» внизу окна. Вверху указаны версия Python, разрядность, версия Tk, найденные приложения и пути к настройкам.

# Самопроверка
Нажмите «Самопроверка». Она работает на временных данных, не нажимает кнопки браузера и не требует рабочей сети. Дождитесь итоговой строки. Если есть FAIL, сохраните название неудачного теста. Проверки также запускаются двойным щелчком по Test_Glaz_Boga.cmd.

# Проверка UI Automation
В Windows откройте Firefox и нажмите «Проверить UI Automation». Проверка покажет, отвечает ли системный интерфейс доступности и сколько окон Firefox видно. Для проверки самой страницы отдельно используйте «ATM Closer» → «Проверить доступ».

# Если приложение не открывается
Убедитесь, что архив распакован и файлы лежат в одной папке. Проверьте наличие 64-разрядного Python 3.14 с Tcl/Tk. Если Python установлен в нестандартной папке, укажите путь к разрешённому python.exe в переменной GLAZ_PYTHON или обратитесь в ИТ.

# Что передать при ошибке
Запишите название вкладки, последнюю нажатую кнопку, время и точный текст сообщения. В диагностике можно скопировать результат. Перед передачей проверьте, нет ли в тексте служебных путей или данных. Не передавайте пароли и номера карт.

Флажок «Анимация глаза» включает или выключает движение глаза на обзоре."""),
('response','Центр реагирования',"""Откройте «Реагирование» слева или нажмите Alt + 9. Рабочие сайты не опрашиваются. События создают только учебные сценарии и местное расписание SVBO.
# Как проверить дома
1. Нажмите «Проверить звук». Проверьте, что системные звуки Windows включены и слышны.
2. Откройте «Учебная тревога». Столбики — десять вымышленных непересекающихся интервалов по 30 секунд. По умолчанию они дают 112 ответов. Значения можно заменить вручную.
3. «Ровно порог» показывает границу. Для тревоги нужна сумма СТРОГО выше порога. «Резкий рост» подставляет другие числа. Нажмите «Запустить 801». Отдельные кнопки запускают примеры сбоя задачи, отсутствия вложения или данных.
4. Проверьте всплывающее окно. «Принял» прекращает повтор сигнала по выбранной записи. «Скрыть» оставляет повтор включённым. Другие неподтверждённые события продолжают звучать. Когда вы управляете браузером, окно может появиться позже, чтобы не мешать вводу.
5. У учебного события отметьте, кого условно оповестили. Кнопка копирования готовит текст с пометкой об учении. Программа не звонит и не отправляет сообщения.
6. Нажмите «Восстановление». Запись появится в «Журнале». Повторять сценарий можно после завершения предыдущего. В журнале показаны 300 последних завершённых записей.
! Учебные сценарии не проверяют реальные метрики, браузер, вложения и транзакции. Период обновления графика не определяет смысл Last.

# Напоминания SVBO
Владелец может включить их в админ-панели. Время берётся с компьютера. В 07:10 появятся две отдельные записи, в 08:50 — MC (Audit), в 10:10 — VISA (BASE2). Выберите запись и откройте SVBO CHECKED. После ручной проверки вернитесь и нажмите «Завершить».
! При закрытой программе, выключенном ПК или во сне своевременной тревоги не будет. После пробуждения открытая программа может показать пропущенные сегодня события. При новом запуске прошедшие минуты не догоняются. Незавершённые записи сохраняются. Это вспомогательные напоминания, не гарантия оповещения."""),
('response','Админ-панель',"""Кнопка внизу открывает отдельный вход. Для обычной работы пароль не нужен. Панель управляет настройками центра реагирования только в текущем локальном профиле.
# Первый вход
Введите выданные владельцу логин и начальный пароль с учётом регистра. Придумайте новый пароль из 12–128 символов и повторите его. Войдите снова. Новый пароль храните в личном менеджере паролей. Сброс через интерфейс не предусмотрен.
# Управление
Установите порог учебного примера и период повторения звука в секундах. Отключение звука оставляет визуальные оповещения. Кнопка проверки звука работает всегда. Расписание SVBO по умолчанию отключено. Нажмите «Применить». Изменение порога не меняет уже созданные записи.
«Создать копию» сохраняет применённые правила в один резервный слот этой же базы. Следующая копия заменит предыдущую. «Восстановить» сразу применяет сохранённые правила. Копия не содержит пароля и не защитит от потери самого файла.
Журнал входов и изменений показывает до 100 последних действий. После пяти ошибок вход приостанавливается на минуту. Через 3 минуты бездействия панель закроется. Перед передачей места нажмите «Выйти».
# Границы доступа
Вход защищает настройки через интерфейс. Это локальный Python-скрипт. Пользователь с правом изменения кода или базы может обойти ограничение. Данные хранятся в response_130.db в папке профиля «Глаза Бога». Изменение пароля не распространяется на другие профили, компьютеры и исходный архив. Не передавайте пароль коллегам."""),
('Обзор','Панель и смена',"""Кнопка «Дежурство» открывает отдельное окно. Перетащите его на второй монитор, при необходимости включите «Поверх окон». Закрытие окна не останавливает основную программу.
# Как читать панель
В «Системах» показаны последнее время и результат локальных запусков TCP, отчёта ATM и проверки папок SVBO. Это снимки за период. Доступность приложения по TCP ещё не означает, что оно работает штатно. Нет данных по Grafana и NSD — эти источники пока не подключены.
В плане SVBO — статус напоминаний на сегодня. «Отмечено» означает, что дежурный завершил запись вручную. По умолчанию напоминания выключены. Состояние файла смотрите в SVBO CHECKED. В ленте четыре последних события, включая помеченные примеры. Уведомление без подтверждения вызывает пульсацию, после приёма сигнал становится оранжевым. Восстановление в примере даёт короткую зелёную вспышку.
# Начало и передача смены
По умолчанию счётчики учитывают сегодняшние записи. Откройте «Журнал смены» и нажмите «Начать смену». С этого момента период сохраняется через полночь и перезапуск. Одна проверка — один итоговый запуск TCP, проверки папок или сканирования ATM. Напоминания и завершения считаются по времени события. Учебные записи исключены.
Введите заметку и нажмите Enter. «Сохранить TXT» выгружает выбранный период. После нажатия «Завершить смену» включите «Последняя завершённая смена» для передачи отчёта. Выгрузите его до окончания следующей смены. Обычный режим после завершения снова показывает сегодня. Не записывайте пароли и реквизиты карт.
# Настройка
Админ-панель → Быстрый запуск. Выберите от 1 до 6 разделов и сохраните плитки. «Исходные» возвращает первоначальный набор после сохранения. Скрытие плиток не ограничивает доступ к разделам."""),
('Обзор','Контакты и импорт',"""Откройте «Контакты» на главной или нажмите Ctrl + K в основном окне. Поиск по имени, номеру, банку, роли или ПТК. Двойной щелчок копирует телефон. «Добавить» создаёт карточку, «Изменить» исправляет выбранную запись.
# Импорт
Создайте таблицу с заголовками ФИО, Телефон, Банк, ПТК, Роль, Примечание. Обязательны первые два поля. Укажите одну запись на строку, номер лучше хранить как текст. Поддерживаются XLSX (первые 64 столбца), CSV, TSV и обычные таблицы Markdown из Obsidian. Откройте «Импорт», выберите один файл и внимательно сверьте предпросмотр. Программа может пропустить строки с непонятным заголовком или телефоном. Одинаковые записи не добавляются дважды. Новые номера добавляются отдельной записью. Данные из источников не обновляются автоматически.
# Копия и восстановление
Контакты остаются в contacts.db в локальной папке «Глаза Бога». После импорта доступ к Excel и Obsidian не требуется. Для переноса или восстановления сохраните «Копия JSON» в разрешённую защищённую папку и выберите её через «Импорт». Это добавление к имеющимся данным. Резервное копирование ручное.
! Справочник доступен пользователям данного профиля. Телефоны в базе и копии не зашифрованы. Не пересылайте рабочие записи, базы и резервные копии в чат."""),
('Обзор','Настройки и перенос',"""При обновлении распакуйте программу в отдельную папку. Для обычного запуска не нужны PowerShell, pip или права администратора.

# Где сохраняются данные
Ссылки хранятся в %APPDATA%\\MonitoringLauncher\\links.json. Этот же файл использует предыдущий лаунчер. После сохранения изменения будут видны в обеих версиях.

Точки AntiLogout, интервал, выбранные пути к файлам и настройка анимации хранятся в %LOCALAPPDATA%\\GlazBoga\\settings.json. Фактические пути доступны через F1. Чтобы открыть папку, вставьте путь без имени файла в адресную строку Проводника и нажмите Enter.

# Переход с отдельных программ
При первом запуске без settings.json программа ищет настройки в %LOCALAPPDATA%\\AntiLogout\\antilogout-config.json. Для переноса путей к справочникам можно заранее положить last_domestic_file.txt и last_token_file.txt рядом с программой. Можно также заново выбрать базы во вкладке «Определить карту».

# Если настройки не читаются
При ошибке файла настроек программа ограничит запись. Сохраните резервную копию повреждённого файла и обратитесь к ответственному специалисту. Если ссылки изменены другим экземпляром, закройте его и перезапустите программу после сохранения нужных правок.

! Перед выходом сохраните нужный CSV, скопируйте письмо и журнал. Внутренние контакты и сетевые пути входят в программу. Храните её и выгрузки в разрешённом месте."""),
)


def guide_hits(query):
    words=set(query.casefold().split())
    return [i for i,(_,title,body) in enumerate(CHAPTERS)
            if all(word in (title+' '+body).casefold() for word in words)]


class Guide:
    def __init__(self,app,p):
        self.app=app
        self.index=0
        self.matches=[]
        self.query=StringVar()
        bar=titles(p,'Инструкция по Глазу Бога')
        act(bar,'Сбросить',self.reset,side=RIGHT)
        self.find=entry(bar,self.query,21)
        self.find.pack(side=RIGHT,padx=3)
        txt(bar,'Найти   ',13,MUTED).pack(side=RIGHT)
        side=box(p,width=255)
        side.pack(side=LEFT,fill=Y,padx=(0,12))
        side.pack_propagate(False)
        self.count=txt(side,'',12,SIGNAL,True)
        self.count.pack(fill=X,padx=14,pady=14)
        sy=ttk.Scrollbar(side)
        sy.pack(side=RIGHT,fill=Y)
        ttk.Style(app).configure('Topics.Treeview',font=mono(13),rowheight=32)
        self.topics=ttk.Treeview(side,columns=('title',),show='',selectmode='browse',
                  style='Topics.Treeview',yscrollcommand=sy.set,cursor='hand2')
        self.topics.column('title',width=210,minwidth=150,stretch=True)
        sy.configure(command=self.topics.yview)
        self.topics.pack(fill=BOTH,expand=True,padx=(4,0))
        self.topics.bind('<<TreeviewSelect>>',self.pick)
        main=pane(p)
        main.pack(fill=BOTH,expand=True)
        actions=row(main,(10,0),'bottom')
        self.back=act(actions,'Назад',lambda:self.step(-1))
        self.next=act(actions,'Далее',lambda:self.step(1))
        self.open=act(actions,'Открыть раздел',self.go,True,RIGHT)
        self.copy=act(actions,'Копировать',self.copy_text,side=RIGHT)
        self.text=edit(main,size=14)
        w=self.text
        family='Segoe UI' if os.name=='nt' else 'DejaVu Sans'
        w.configure(padx=18,pady=12,font=(family,-15),spacing2=3,spacing3=6,background=CARD)
        w.tag_configure('chapter',font=mono(20,True),foreground=INK,spacing3=10)
        w.tag_configure('subtitle',font=(family,-16,'bold'),foreground=INK,spacing1=11,spacing3=6)
        w.tag_configure('step',foreground=SIGNAL,font=mono(14,True))
        w.tag_configure('paragraph',foreground='#dedede')
        w.tag_configure('item',lmargin2=28)
        w.tag_configure('warning',foreground='#ff9ba3',spacing1=8)
        w.tag_configure('found',background='#77313b',foreground='#ffffff')
        self.query.trace_add('write',lambda *_:self.filter())
        self.find.bind('<Return>',lambda e:self.step(1,True))
        self.find.bind('<Down>',lambda e:self.step(1))
        self.find.bind('<Up>',lambda e:self.step(-1))
        self.filter()

    def jump(self,key):
        self.app._show_page('guide')
        self.query.set('')
        self.select(next((i for i,c in enumerate(CHAPTERS) if c[0]==key),0))

    def reset(self):
        self.query.set('')
        self.find.focus_set()

    def filter(self):
        self.matches=guide_hits(self.query.get())
        self.count.configure(text=f'ТЕМЫ    /    {len(self.matches):02} ИЗ {len(CHAPTERS):02}')
        self.topics.delete(*self.topics.get_children())
        for i in self.matches:
            self.topics.insert('',END,iid=f't{i}',values=(f' {i+1:02}  {CHAPTERS[i][1]}',))
        if self.matches:
            self.select(self.index if self.index in self.matches else self.matches[0])
        else:
            replace_text(self.text,'Ничего не найдено. Попробуйте одно слово, например «календарь», или нажмите «Сбросить».')
            for btn in (self.next,self.back,self.open,self.copy):
                btn.configure(state='disabled')

    def step(self,delta,wrap=False):
        if self.index in self.matches:
            j=self.matches.index(self.index)+delta
            if wrap:
                j%=len(self.matches)
            if 0<=j<len(self.matches):
                self.select(self.matches[j])
        return 'break'

    def pick(self,e=None):
        sel=self.topics.selection()
        if sel:
            index=int(sel[0][1:])
            if self.index!=index and index in self.matches:
                self.select(index)

    def select(self,i):
        j=self.matches.index(i)
        self.index=i
        item=f't{i}'
        self.topics.selection_set(item)
        self.topics.focus(item)
        self.topics.see(item)
        self.next.configure(state='normal' if j+1<len(self.matches) else 'disabled')
        self.back.configure(state='normal' if j else 'disabled')
        self.open.configure(state='normal')
        self.copy.configure(state='normal')
        key,title,body=CHAPTERS[i]
        w=self.text
        w.configure(state='normal')
        w.delete('1.0',END)
        w.insert(END,f'{i+1:02}   /   {title}\n','chapter')
        for s in body.splitlines():
            if not s:
                continue
            if s.startswith('# '):
                w.insert(END,s[2:]+'\n','subtitle')
            elif s.startswith('! '):
                w.insert(END,'Важно. '+s[2:]+'\n','warning')
            elif re.match(r'^\d+\. ',s):
                prefix,rest=s.split(' ',1)
                w.insert(END,prefix+'  ','step')
                w.insert(END,rest+'\n',('paragraph','item'))
            else:
                w.insert(END,s+'\n','paragraph')
        content=w.get('1.0','end-1c')
        first=None
        for word in set(self.query.get().casefold().split()):
            for match in re.finditer(re.escape(word),content,re.I):
                start,finish=match.span()
                first=start if first is None else min(start,first)
                w.tag_add('found',f'1.0+{start}c',f'1.0+{finish}c')
        w.edit_reset()
        w.configure(state='disabled')
        w.yview_moveto(0)
        if first is not None:
            w.see(f'1.0+{first}c')

    def go(self):
        self.app._show_page(CHAPTERS[self.index][0])

    def copy_text(self):
        self.app.copy(self.text.get('1.0','end-1c').strip())


# RED EYE / локальные данные. Нет сетевого входа и прав ОС.
import hashlib
import hmac
import secrets
import sqlite3

INITIAL_OWNER=bytes.fromhex('0c5bf5211b412eecb1e4941a6688af09a031129f021c692e099c75e0c4650a89a32404e7b0ce4dde617ee7881eecce40c1b7bbd93b6a1ae3')
SLOTS=(('07:10','MC (IPM)'),('07:10','MC (IPM\\1118)'),('08:50','MC (Audit)'),('10:10','VISA (BASE2)'))
DEFAULT_RULES=(100,30,True,False)
HOT='#ff6570'
GOLD='#ecb569'

def owner_proof(login,password,salt):
    if not login or not password or len(login)>128 or len(password)>512 or '\0' in login+password:
        return b''
    return salt+hashlib.pbkdf2_hmac('sha256',(login+'\0'+password).encode('utf-8'),salt,600000)

def rule_values(values):
    if not isinstance(values,(list,tuple)) or len(values)!=4:
        raise ValueError('Неверная структура правил')
    limit,repeat,sound,enabled=values
    if type(limit)!=int or not 1<=limit<=999999 or type(repeat)!=int or not 10<=repeat<=600:
        raise ValueError('Порог от 1 до 999999. Повтор от 10 до 600 секунд.')
    if type(sound)!=bool or type(enabled)!=bool:
        raise ValueError('Некорректные переключатели')
    return tuple(values)

def demo_801(numbers,threshold):
    if len(numbers)!=10 or any(type(x)!=int or not 0<=x<=9999999 for x in numbers):
        raise ValueError('Нужно десять целых значений по 30 секунд.')
    return sum(numbers)>threshold

def stamp():
    return datetime.now().isoformat(' ',timespec='seconds')

class ResponseStore:
    def __init__(self,folder):
        folder.mkdir(parents=True,exist_ok=True)
        self.db=db=sqlite3.connect(folder/'response_130.db',timeout=1)
        db.row_factory=sqlite3.Row
        self.logout()
        try:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY CHECK(id=1),proof BLOB NOT NULL,
                changed INTEGER NOT NULL,fails INTEGER NOT NULL,until_ts REAL NOT NULL,
                rules TEXT NOT NULL,saved TEXT);
            CREATE TABLE IF NOT EXISTS accesslog(id INTEGER PRIMARY KEY,ts TEXT,action TEXT);
            CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY,code TEXT,ts TEXT,title TEXT,
                detail TEXT,demo INTEGER,ack TEXT,done TEXT,flags INTEGER DEFAULT 0,slot TEXT UNIQUE);
            CREATE UNIQUE INDEX IF NOT EXISTS active_case ON cases(code) WHERE done IS NULL AND demo=1;
            """)
            with db:
                db.execute('INSERT OR IGNORE INTO owner VALUES(1,?,0,0,0,?,NULL)',(INITIAL_OWNER,json.dumps(DEFAULT_RULES)))
            self.rules()
            init_board(db)
        except Exception:
            db.close()
            raise

    def logout(self):
        self.valid_to=0
        self.login=''
        self.signature=None

    def close(self):
        self.logout()
        self.db.close()

    def owner(self):
        return self.db.execute('SELECT * FROM owner WHERE id=1').fetchone()

    def rules(self):
        return rule_values(json.loads(self.owner()['rules']))

    def log(self,action):
        self.db.execute('INSERT INTO accesslog(ts,action) VALUES(?,?)',(stamp(),action))
        self.db.execute('DELETE FROM accesslog WHERE id <= (SELECT MAX(id)-500 FROM accesslog)')

    def authenticate(self,login,password):
        self.logout()
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            r=self.owner()
            remaining=math.ceil(r['until_ts']-time.time())
            if remaining>0:
                return f'Вход приостановлен на {remaining} с.'
            proof=r['proof']
            if len(proof)!=56 or not hmac.compare_digest(owner_proof(login,password,proof[:24]),proof):
                fails=r['fails']+1
                wait=60 if fails>=5 else 0
                self.db.execute('UPDATE owner SET fails=?,until_ts=?',(0 if wait else fails,time.time()+wait))
                self.log('Пауза на 60 с' if wait else 'Ошибка входа')
                return 'Пять ошибок. Повторите через 60 с.' if wait else 'Проверьте логин и пароль.'
            self.db.execute('UPDATE owner SET fails=0,until_ts=0')
            self.log('Вход' if r['changed'] else 'Проверен начальный пароль')
        self.login=login
        self.signature=proof
        self.valid_to=time.monotonic()+180
        return ''

    def authorize(self,changing=False):
        r=self.owner()
        if not self.signature or self.valid_to<=time.monotonic() or r['proof']!=self.signature:
            self.logout()
            raise ValueError('Сеанс завершён. Войдите снова.')
        if not changing and not r['changed']:
            raise ValueError('Сначала смените начальный пароль.')
        return r

    def change(self,new,again):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            r=self.authorize(True)
            if new!=again or not 12<=len(new)<=128 or not new.strip() or '\0' in new:
                raise ValueError('Введите одинаковый новый пароль длиной 12–128 символов.')
            if any(hmac.compare_digest(owner_proof(self.login,new,k[:24]),k) for k in (r['proof'],INITIAL_OWNER)):
                raise ValueError('Выберите другой пароль.')
            result=owner_proof(self.login,new,secrets.token_bytes(24))
            self.db.execute('UPDATE owner SET proof=?,changed=1',(result,))
            self.log('Установлен новый пароль')
        self.logout()

    def policy(self,op,values=None):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            r=self.authorize()
            if op=='backup':
                self.db.execute('UPDATE owner SET saved=rules')
                self.log('Сохранена копия правил')
            else:
                if op=='restore':
                    if not r['saved']:
                        raise ValueError('Сначала сохраните копию.')
                    values=json.loads(r['saved'])
                elif op!='save':
                    raise ValueError('Неизвестное действие')
                limit,repeat,sound,enabled=rule_values(values)
                self.db.execute('UPDATE owner SET rules=?',(json.dumps(values),))
                self.log(('Восстановлены' if op=='restore' else 'Изменены')+
                    f' правила · 801 > {limit} · {repeat} с · звук {int(sound)} · SVBO {int(enabled)}')

    def audit(self):
        self.authorize()
        return list(self.db.execute('SELECT ts,action FROM accesslog ORDER BY id DESC LIMIT 100'))

    def add(self,code,title,detail,slot=None):
        with self.db:
            cur=self.db.execute('INSERT INTO cases(code,ts,title,detail,demo,slot) VALUES(?,?,?,?,?,?) ON CONFLICT DO NOTHING',
                                (code,stamp(),title,detail,int(slot is None),slot))
            if cur.rowcount:
                return cur.lastrowid
        return None

    def schedule(self,start,end):
        if not self.rules()[3] or end<start:
            return []
        found=[]
        for t,title in SLOTS:
            at=datetime.combine(end.date(),datetime.strptime(t,'%H:%M').time())
            if start<at<=end:
                k=self.add('SVBO',title,f'Плановая проверка в {t}. Откройте SVBO CHECKED и проверьте результат вручную.',
                    f'{end.date()} {t} {title}')
                if k:found.append(k)
        return found

    def entries(self,history=False):
        return list(self.db.execute('SELECT * FROM cases WHERE done IS '+('NOT NULL ORDER BY id DESC LIMIT 300' if history else 'NULL ORDER BY demo,id DESC')))

    def get(self,num):
        return self.db.execute('SELECT * FROM cases WHERE id=?',(num,)).fetchone()

    def mark(self,num,finish=False):
        now=stamp()
        with self.db:
            self.db.execute('UPDATE cases SET ack=COALESCE(ack,?), done=? WHERE id=? AND done IS NULL',
                            (now,now if finish else None,num))

    def set_flags(self,num,flags):
        with self.db:
            self.db.execute('UPDATE cases SET flags=? WHERE id=? AND demo=1 AND done IS NULL',(flags,num))


class OwnerPanel:
    """Вход нужен только для управления локальными настройками реагирования."""
    def __init__(self,center):
        self.center=center
        self.app=center.app
        self.store=center.store
        self.store.logout()
        self.win=w=Toplevel(self.app,bg=BG,padx=24,pady=20)
        w.title('Глаз Бога   /   Админ-панель')
        w.transient(self.app)
        w.protocol('WM_DELETE_WINDOW',self.close)
        w.bind('<Escape>',lambda e:self.close())
        w.bind('<Destroy>',self.cleanup)
        w.bind('<KeyPress>',self.touch,add='+')
        w.bind('<ButtonPress>',self.touch,add='+')
        self.job=None
        self.started=time.monotonic()
        w.grab_set()
        self.form()
        self.watch()

    def touch(self,e):
        if self.store.valid_to>time.monotonic():
            self.store.valid_to=time.monotonic()+180

    def cleanup(self,e):
        if e.widget==self.win:
            if self.job:
                self.win.after_cancel(self.job)
            self.store.logout()

    def watch(self):
        self.job=None
        if self.store.signature and time.monotonic()>=self.store.valid_to:
            self.close()
            self.app.set_status('Панель заблокирована после 3 минут бездействия.','amber')
        else:
            self.job=self.win.after(500,self.watch)

    def close(self):
        self.win.destroy()

    def screen(self,name,sub,width,height):
        self.win.unbind('<Return>')
        for w in self.win.winfo_children():w.destroy()
        self.app._size_dialog(self.win,width,height)
        bar=titles(self.win,name)
        act(bar,'Выйти',self.close,side=RIGHT)
        txt(self.win,sub,12,MUTED).pack(fill=X,pady=(0,14))
        self.msg=txt(self.win,'',12,HOT,wraplength=width-70)
        self.msg.pack(side='bottom',fill=X,pady=(6,0))

    def field(self,label,secret=False):
        txt(self.win,label,13,INK,True).pack(anchor='w',pady=(6,4))
        e=entry(self.win,StringVar(master=self.win),32)
        if secret:e.configure(show='•',exportselection=False)
        e.pack(fill=X,pady=(0,8))
        return e

    def form(self):
        self.screen('Админ-панель','Локальный вход   /   Доступ к настройкам',470,342)
        self.user=self.field('Логин')
        self.pw=self.field('Пароль',True)
        act(row(self.win,(10,0)),'Войти',self.signin,True)
        self.win.bind('<Return>',lambda e:self.signin())
        self.user.focus_set()

    def signin(self):
        error=self.store.authenticate(self.user.get(),self.pw.get())
        self.pw.delete(0,END)
        if error:
            self.pw.focus_set()
            self.msg.configure(text=error)
        elif self.store.owner()['changed']:
            self.dashboard()
        else:
            self.password(True)

    def password(self,first=False):
        self.store.authorize(True)
        self.screen('Новый пароль','Первый вход. Замените начальный пароль.' if first else 'После смены пароля войдите заново.',530,355)
        self.new=self.field('Новый пароль   /   12–128 символов',True)
        self.again=self.field('Повторите пароль',True)
        def apply():
            try:
                self.store.change(self.new.get(),self.again.get())
            except ValueError as exc:
                self.msg.configure(text=str(exc))
                return
            self.form()
            self.msg.configure(text='Пароль изменён. Войдите с новым паролем.',fg=INK)
        line=row(self.win,(10,0))
        act(line,'Сменить пароль',apply,True)
        if not first:act(line,'Назад',self.dashboard)
        self.win.bind('<Return>',lambda e:apply())
        self.new.focus_set()

    def dashboard(self):
        self.store.authorize()
        self.screen('Админ-панель','Настройки этого профиля   /   Выход после 3 минут бездействия',705,456)
        nav=row(self.win,(0,12))
        act(nav,'Журнал входов и изменений',self.history)
        act(nav,'Сменить пароль',self.password)
        act(nav,'Быстрый запуск',self.layout)
        limit,repeat,sound,enabled=self.store.rules()
        self.inputs=[]
        for label,value in [('Учебный 801   /   Порог за 5 минут',limit),('Повтор звука   /   10–600 секунд',repeat)]:
            bar=row(self.win,(2,7))
            txt(bar,label,14,INK,True).pack(side=LEFT)
            var=StringVar(value=str(value))
            self.inputs.append(var)
            entry(bar,var,10).pack(side=RIGHT)
        self.sound=tk.BooleanVar(value=sound)
        self.enabled=tk.BooleanVar(value=enabled)
        tick(self.win,self.sound,'Включить звук и повторять до подтверждения').pack(anchor='w',pady=(6,3))
        tick(self.win,self.enabled,'Напоминать о проверках SVBO каждый день').pack(anchor='w')
        txt(self.win,'07:10   IPM и IPM 1118      08:50   Audit      10:10   VISA BASE2',12,MUTED).pack(anchor='w',pady=7)
        txt(self.win,'Копия содержит последние сохранённые правила в локальной базе.',12,MUTED).pack(anchor='w',pady=(13,5))
        line=row(self.win)
        act(line,'Применить',lambda:self.policy('save'),True)
        act(line,'Создать копию',lambda:self.policy('backup'))
        act(line,'Восстановить',lambda:self.policy('restore'))

    def policy(self,kind):
        try:
            values=None
            if kind=='save':
                args=[v.get().strip() for v in self.inputs]
                if not all(re.fullmatch('[0-9]{1,6}',v) for v in args):
                    raise ValueError('В числовых полях допустимы только цифры.')
                values=(*map(int,args),self.sound.get(),self.enabled.get())
            self.store.policy(kind,values)
        except ValueError as exc:
            self.msg.configure(text=str(exc),fg=HOT)
            return
        self.center.sync()
        self.dashboard()
        self.msg.configure(text={'save':'Правила применены.','backup':'Копия сохранена.','restore':'Правила восстановлены из копии.'}[kind],fg=INK)

    def layout(self):
        self.store.authorize()
        self.screen('Быстрый запуск','Отметьте от одной до шести плиток. Остальные разделы останутся доступны.',700,425)
        checks=pane(self.win)
        checks.pack(fill=X)
        chosen=selected_keys(self.store)
        self.choices={}
        for i,key in enumerate(PICKS):
            v=self.choices[key]=tk.BooleanVar(value=key in chosen)
            tick(checks,v,PICK_NAMES[key]).grid(row=i//2,column=i%2,padx=12,pady=7,sticky='w')
        def apply():
            try:save_keys(self.store,[k for k,v in self.choices.items() if v.get()])
            except ValueError as exc:
                self.msg.configure(text=str(exc))
                return
            self.app.update_board(True)
            self.dashboard()
        def reset():
            for k,v in self.choices.items():v.set(k in QUICK)
        line=row(self.win,(12,0))
        act(line,'Сохранить плитки',apply,True)
        act(line,'Исходные',reset)
        act(line,'Назад',self.dashboard)
    def history(self):
        logs=self.store.audit()
        self.screen('Журнал доступа','Последние 100 записей на этом компьютере',745,493)
        act(row(self.win,(0,12)),'К правилам',self.dashboard)
        t=table(self.win,[('Время',162),('Событие',480)])
        for r in logs:t.insert('',END,values=tuple(r))


class ResponseView:
    def __init__(self,app,page):
        self.app=app
        self.store=None
        self.job=None
        self.popup=None
        self.admin=None
        self.pending=()
        self.next_ring=0
        self.last=datetime.now().replace(second=0,microsecond=0)-timedelta(microseconds=1)
        self.history=False
        self.revision=None
        bar=titles(page,'Центр реагирования')
        act(bar,'Проверить звук',self.beep,side=RIGHT)
        act(bar,'Учебная тревога',self.training,True,RIGHT)
        try:
            self.store=ResponseStore(app.profile)
        except (OSError,sqlite3.Error,ValueError,TypeError):
            txt(page,'Не удалось открыть response_130.db. Проверьте файл и доступ к папке профиля.',13,HOT).pack(anchor='w')
            for child in bar.winfo_children():
                if isinstance(child,Action):child.configure(state='disabled')
            app.alert_link.configure(text='Тревоги недоступны')
            return
        ribbon=box(page)
        ribbon.pack(fill=X,pady=(0,11))
        self.metrics=[]
        for i,label in enumerate(('ТРЕБУЮТ РЕАКЦИИ','ПРИНЯТО','СИГНАЛ','ПЛАН SVBO')):
            ribbon.columnconfigure(i,weight=1,uniform='tiles')
            col=pane(ribbon)
            col.grid(row=0,column=i,padx=13,pady=9,sticky='ew')
            txt(col,label,11,MUTED,True).pack(anchor='w')
            val=txt(col,'—',17,INK,True)
            val.pack(anchor='w',pady=(3,0))
            self.metrics.append(val)
        line=row(page,(0,9))
        self.tabs=[Segment(line,'Активные',lambda:self.select(False)),Segment(line,'Журнал',lambda:self.select(True))]
        act(line,'Расписание',self.schedule_info,side=RIGHT)
        self.mode=txt(line,'Grafana и SVBO в браузере не подключены',12,GOLD)
        self.mode.pack(side=RIGHT,padx=8)
        buttons=row(page,(10,0),'bottom')
        self.accept=act(buttons,'Принял',lambda:self.mark(False),True)
        self.finish=act(buttons,'Завершить',lambda:self.mark(True))
        self.copy=act(buttons,'Копировать для Telegram',self.draft)
        act(buttons,'SVBO CHECKED',lambda:app._show_page('files'),side=RIGHT)
        self.detail=box(page)
        self.detail.pack(side='bottom',fill=X,pady=(9,0))
        self.label=txt(self.detail,'',14,INK,True)
        self.label.pack(fill=X,padx=12,pady=(9,4))
        self.desc=txt(self.detail,'',12,MUTED,wraplength=770)
        self.desc.pack(fill=X,padx=12)
        checks=row(self.detail,(5,6))
        self.checks=[]
        for name in ('Банк','Администратор','Руководство','Telegram'):
            var=tk.BooleanVar()
            w=tick(checks,var,name)
            w.configure(command=self.flag)
            w.pack(side=LEFT,padx=8)
            self.checks.append((var,w))
        self.tree=table(page,[('Время',154),('Режим',98),('Событие',263),('Состояние',136)])
        self.tree.bind('<<TreeviewSelect>>',self.show)
        self.tree.tag_configure('done',foreground=MUTED)
        self.sync()
        self.poll()

    def open_admin(self):
        if not self.store:
            self.app.set_status('Локальная база недоступна.','red')
            return
        if self.admin and self.admin.win.winfo_exists():
            self.admin.win.lift()
        elif not self.app.exclusive(local=True) and not self.app.grab_current():
            self.admin=OwnerPanel(self)

    def beep(self):
        try:
            if os.name=='nt':
                import winsound
                winsound.PlaySound('SystemExclamation',winsound.SND_ALIAS|winsound.SND_ASYNC)
            else:
                self.app.bell()
        except (RuntimeError,OSError,ImportError,tk.TclError):
            self.app.set_status('Звуковой сигнал недоступен. Проверьте звук Windows.','red')

    def poll(self):
        try:
            now=datetime.now()
            version=self.store.db.execute('PRAGMA data_version').fetchone()[0]
            if version!=self.revision:
                self.sync()
                self.revision=version
            if self.enabled and self.store.schedule(self.last,now):
                self.refresh()
            self.last=now
            if self.pending and time.monotonic()>=self.next_ring:
                if self.sound:self.beep()
                self.next_ring=time.monotonic()+self.repeat
                if (not self.app.live_stop or self.app.atm.task.proc) and not self.app.grab_current():
                    self.notify()
        except (sqlite3.Error,ValueError,TypeError,OSError,tk.TclError):
            self.app.set_status('Сбой центра реагирования. Проверьте журнал и базу.','red')
            self.app.alert_link.configure(text='Сбой оповещений')
            self.revision=None
        finally:
            if not self.app.closing:self.job=self.app.after(1000,self.poll)

    def sync(self):
        self.limit,self.repeat,self.sound,self.enabled=self.store.rules()
        self.next_ring=0
        self.refresh()

    def select(self,history,num=None):
        self.history=history
        self.refresh(num)

    def refresh(self,num=None):
        active=self.store.entries()
        pending=tuple(r['id'] for r in active if not r['ack'])
        if pending!=self.pending:
            if set(pending)-set(self.pending):self.next_ring=0
            self.pending=pending
            self.dismiss()
        self.app.hero.alarm=bool(pending)
        if hasattr(self.app,'response'):self.app.update_board(True)
        self.app.alert_link.configure(text=f'Тревоги  ·  {len(pending)}' if pending else 'Реагирование')
        for i,value in enumerate((len(pending),len(active)-len(pending),
                                 f'Каждые {self.repeat} с' if self.sound else 'Без звука',
                                 'Включён' if self.enabled else 'Выключен')):
            self.metrics[i].configure(text=value,fg=HOT if i==0 and value else INK)
        for i,tab in enumerate(self.tabs):tab.set_active(i==self.history)
        sel=self.tree.selection()
        key=str(num) if num else (sel[0] if sel else '')
        self.tree.delete(*self.tree.get_children())
        rows=self.store.entries(True) if self.history else active
        for r in rows:
            state='Завершено' if r['done'] else 'Принято' if r['ack'] else 'Ожидает'
            self.tree.insert('',END,iid=str(r['id']),values=(r['ts'], 'Учебный' if r['demo'] else 'План SVBO',
                r['title'],state),tags=('done' if r['done'] else 'alt' if r['ack'] else 'bad',))
        if rows:
            key=key if key and self.tree.exists(key) else str(rows[0]['id'])
            self.tree.selection_set(key)
            self.tree.see(key)
        self.show()

    def current(self):
        sel=self.tree.selection()
        return self.store.get(int(sel[0])) if sel else None

    def show(self,e=None):
        r=self.current()
        if r:
            self.label.configure(text=('УЧЕНИЕ   /   ' if r['demo'] else 'НАПОМИНАНИЕ   /   ')+r['title'],fg=INK if r['ack'] else HOT)
            info=r['detail']
            if r['done']: info+='   Завершено '+r['done']+'.'
            self.desc.configure(text=info)
        else:
            self.label.configure(text='Журнал пока пуст' if self.history else 'Нет активных событий',fg=INK)
            self.desc.configure(text='Здесь будут последние 300 завершённых событий.' if self.history else
                'Запустите «Учебную тревогу» для проверки сигнала и карточки. Внешние системы не опрашиваются.')
        for i,(v,w) in enumerate(self.checks):
            v.set(bool(r and r['flags']&(1<<i)))
            w.configure(state='normal' if r and r['demo'] and not r['done'] else 'disabled')
        for button,ok in ((self.accept,r and not r['ack']),(self.finish,r and not r['done']),(self.copy,r and r['demo'])):
            button.configure(state='normal' if ok else 'disabled')
        self.finish.configure(text='Восстановление' if r and r['demo'] else 'Завершить')

    def flag(self):
        r=self.current()
        if r:self.store.set_flags(r['id'],sum(1<<i for i,(v,w) in enumerate(self.checks) if v.get()))

    def mark(self,finish,num=None):
        r=self.store.get(num) if num else self.current()
        if not r:return
        self.store.mark(r['id'],finish)
        if finish and r['demo']:self.app.recovered()
        self.refresh()
        self.app.set_status('Запись перенесена в журнал.' if finish else 'Принято. Событие остаётся активным.')

    def draft(self):
        r=self.current()
        if r and r['demo']:
            text=f"[УЧЕБНЫЙ ПРИМЕР] {r['ts']} · {r['title']}. {r['detail']}"
            if r['done']:text+=f" Восстановление отмечено {r['done']}."
            self.app.copy(text)
            self.app.set_status('Учебный текст скопирован. Отправка не выполнялась.')

    def dismiss(self):
        if self.popup and self.popup.winfo_exists():self.popup.destroy()
        self.popup=None

    def notify(self):
        if self.popup and self.popup.winfo_exists():return
        num=self.pending[0]
        r=self.store.get(num)
        if not r or r['ack']:return
        w=self.popup=Toplevel(self.app,bg=PANEL,padx=20,pady=18)
        w.title('Глаз Бога   /   Событие')
        self.app._size_dialog(w,540,248)
        w.attributes('-topmost',True)
        w.protocol('WM_DELETE_WINDOW',self.dismiss)
        txt(w,('УЧЕБНАЯ ТРЕВОГА' if r['demo'] else 'ПЛАН SVBO')+'    /    Ожидают '+str(len(self.pending)),13,HOT,True).pack(fill=X)
        txt(w,r['title'],20,INK,True).pack(fill=X,pady=10)
        txt(w,r['detail'],13,MUTED,wraplength=490).pack(fill=X)
        b=row(w,0,'bottom')
        def go():
            self.dismiss()
            self.app.deiconify()
            self.app.lift()
            self.app._show_page('response')
            self.select(False,num)
        act(b,'Открыть событие',go,True)
        act(b,'Принял',lambda:self.mark(False,num))
        act(b,'Скрыть',self.dismiss,side=RIGHT)

    def schedule_info(self):
        messagebox.showinfo('План SVBO',('Включено' if self.enabled else 'Выключено')+
            ' в админ-панели. Местное время компьютера.\n\n'+
            '\n'.join(t+'     '+name for t,name in SLOTS)+
            '\n\nРаботает при открытой программе. Напоминание не проверяет файлы. Результат проверьте в SVBO CHECKED.',parent=self.app)

    def training(self):
        if self.app.exclusive() or self.app.grab_current():return
        w=self.sim=Toplevel(self.app,bg=BG,padx=21,pady=17)
        w.title('Учебная тревога')
        w.transient(self.app)
        w.grab_set()
        self.app._size_dialog(w,666,428)
        w.bind('<Escape>',lambda e:w.destroy())
        titles(w,'Учебная тревога','Без подключения к сети')
        txt(w,'Код 801   /   Десять отдельных интервалов по 30 секунд',14,INK,True).pack(anchor='w')
        self.series=series=StringVar(value='5 7 8 12 15 18 14 11 9 13')
        entry(w,series,49).pack(fill=X,pady=(9,6))
        graph=Canvas(w,height=93,bg=CARD,highlightthickness=0)
        graph.pack(fill=X)
        verdict=txt(w,'',13,INK,True)
        verdict.pack(fill=X,pady=(8,6))
        def values():
            fields=series.get().split()
            if len(fields)!=10 or not all(re.fullmatch('[0-9]{1,7}',x) for x in fields):return []
            return list(map(int,fields))
        def paint(*args):
            graph.delete('all')
            v=values()
            if not v:
                verdict.configure(text='Введите 10 целых чисел от 0 до 9999999 через пробел.',fg=GOLD)
                return
            alarm=demo_801(v,self.limit)
            color=HOT if alarm else MUTED
            step=max(1,graph.winfo_width())/10
            for i,n in enumerate(v):
                x=i*step
                top=84-57*n/max(1,max(v))
                graph.create_rectangle(x+7,top,x+step-7,85,fill=SIGNAL if alarm else '#575961',outline='')
                graph.create_text(x+step/2,top-12,text=str(n),font=mono(11),fill=INK)
            verdict.configure(text=f'За 5 мин   {sum(v)}     Порог   > {self.limit}     '+('Сработает тревога' if alarm else 'Порог не превышен'),fg=color)
        graph.bind('<Configure>',paint)
        series.trace_add('write',paint)
        def run801():
            v=values()
            if not v or not demo_801(v,self.limit):
                w.bell()
                return
            create('801','Рост кода ответа 801',f'За 5 минут получено {sum(v)} ответов с кодом 801 при пороге > {self.limit}. Банк и платёжная система не определены.')
        def create(code,title,body):
            w.destroy()
            num=self.store.add(code,title,body)
            if not num:
                num=next((r['id'] for r in self.store.entries() if r['demo'] and r['code']==code),None)
                self.app.set_status('Уже есть активный пример. Дубликат не создан.')
            self.select(False,num)
            if num in self.pending:
                if self.sound:self.beep()
                self.next_ring=time.monotonic()+self.repeat
                self.notify()
        line=row(w,(0,12))
        act(line,'Запустить 801',run801,True)
        act(line,'Резкий рост',lambda:series.set('2 1 3 1 5 2 4 3 7 2847'))
        act(line,'Ровно порог',lambda:series.set('0 0 0 0 0 0 0 0 0 '+str(self.limit)))
        txt(w,'Другие сценарии',14,INK,True).pack(anchor='w',pady=(7,8))
        line=row(w)
        act(line,'Ошибка задачи',lambda:create('FAIL','SVBO · ошибка задачи','Задача IPM завершилась с ошибкой. Проверьте её состояние в списке задач.'))
        act(line,'Нет вложения',lambda:create('FILE','SVBO · нет вложения','В подзадаче MC (Audit) отсутствует ожидаемый файл. Проверьте раздел «Файлы».'))
        act(line,'Нет данных',lambda:create('STALE','Grafana · нет данных','Свежие данные не поступают. Состояние системы неизвестно.'))
        txt(w,'Событие сохранится с пометкой «Учебный». Никаких отправок.',12,MUTED).pack(anchor='w',pady=(15,0))

    def close(self):
        if self.job:self.app.after_cancel(self.job)
        self.dismiss()
        if self.admin and self.admin.win.winfo_exists():self.admin.close()
        if self.store:self.store.close()


# Панель дежурного. Источник — локальный журнал, без запросов к сайтам.
PICKS={**QUICK,'response':'Тревоги и расписание','directory':'Локальный справочник','shift':'Заметки и передача смены'}
PICK_NAMES={**SECTIONS,'directory':'Контакты','shift':'Журнал смены'}
MINT='#62d6a4'
def validate_picks(keys):
    if not isinstance(keys,(tuple,list)) or not 1<=len(keys)<=6 or not all(isinstance(k,str) and k in PICKS for k in keys) or len(set(keys))!=len(keys):
        raise ValueError('Выберите от 1 до 6 разных разделов.')
    return list(keys)

def init_board(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS desk(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS timeline(id INTEGER PRIMARY KEY,ts TEXT NOT NULL,kind TEXT NOT NULL,body TEXT NOT NULL,demo INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS desk_time ON timeline(ts);
    CREATE TRIGGER IF NOT EXISTS desk_new AFTER INSERT ON cases BEGIN
      INSERT INTO timeline(ts,kind,body,demo) VALUES(NEW.ts,'alert',NEW.title,NEW.demo);
    END;
    CREATE TRIGGER IF NOT EXISTS desk_ack AFTER UPDATE OF ack ON cases
     WHEN OLD.ack IS NULL AND NEW.ack IS NOT NULL AND NEW.done IS NULL BEGIN
      INSERT INTO timeline(ts,kind,body,demo) VALUES(NEW.ack,'ack','Принято · '||NEW.title,NEW.demo);
    END;
    CREATE TRIGGER IF NOT EXISTS desk_done AFTER UPDATE OF done ON cases
     WHEN OLD.done IS NULL AND NEW.done IS NOT NULL BEGIN
      INSERT INTO timeline(ts,kind,body,demo) VALUES(NEW.done,'done','Завершено · '||NEW.title,NEW.demo);
    END;
    """)

def selected_keys(store):
    r=store.db.execute("SELECT value FROM desk WHERE key='tiles'").fetchone() if store else None
    if r:
        try:return validate_picks(json.loads(r[0]))
        except ValueError:pass
    return list(QUICK)

def save_keys(store,keys):
    with store.db:
        store.db.execute('BEGIN IMMEDIATE')
        store.authorize()
        store.db.execute("REPLACE INTO desk VALUES('tiles',?)",(json.dumps(validate_picks(keys)),))
        store.log('Изменён быстрый запуск')

def period(db):
    r=db.execute("SELECT id,ts,kind FROM timeline WHERE kind IN ('start','end') ORDER BY id DESC LIMIT 1").fetchone()
    if r and r['kind']=='start':
        return True,r['id']-1,r['ts']
    floor=stamp()[:10]+' 00:00:00'
    return False,db.execute('SELECT COALESCE(MAX(id),0) FROM timeline WHERE ts<?',(floor,)).fetchone()[0],floor

def shift_rows(db,previous=False):
    if previous:
        end=db.execute("SELECT MAX(id) FROM timeline WHERE kind='end'").fetchone()[0] or 0
        start=db.execute("SELECT MAX(id) FROM timeline WHERE kind='start' AND id<?",(end,)).fetchone()[0] or 0
        return list(db.execute('SELECT * FROM timeline WHERE id BETWEEN ? AND ? AND demo=0 ORDER BY id DESC',(start,end)))
    return list(db.execute('SELECT * FROM timeline WHERE id>? AND demo=0 ORDER BY id DESC',(period(db)[1],)))

def shift_text(rows):
    return 'ГЛАЗ БОГА   /   ЖУРНАЛ СМЕНЫ\nУчебные события исключены.\n\n'+'\n'.join(
        f"{r['ts']}    {r['body']}" for r in reversed(rows))+'\n'

def clip(s,n):
    s=' '.join(s.split())
    return s if len(s)<=n else s[:n-1]+'…'

def line_button(parent,label,command):
    return Button(parent,text=label,font=mono(12,True),fg=INK,bg=parent['bg'],activebackground='#3e171c',
        activeforeground=HOT,bd=0,highlightthickness=0,cursor='hand2',relief='flat',padx=2,pady=1,command=command)

class BoardPane:
    def __init__(self,p,app,compact=False):
        self.app=app
        self.compact=compact
        self.panels=[]
        for i,(heading,cmd) in enumerate([('СИСТЕМЫ',lambda:app._show_page('Системы')),
                ('ПЛАН SVBO',lambda:app._show_page('files')),('ЛЕНТА',app.shift_window)]):
            panel=box(p)
            r,c=(int(i==2),i%2) if compact else (0,i)
            p.rowconfigure(r,weight=1,uniform='rows')
            p.columnconfigure(c,weight=1,uniform='cols')
            panel.grid(row=r,column=c,columnspan=2 if compact and i==2 else 1,sticky='nsew',
                       padx=(0 if not c else 5,0 if i==2 or compact and i==1 else 5),pady=(6 if r else 0,0))
            panel.grid_propagate(False)
            panel.columnconfigure(0,weight=1)
            header=row(panel)
            header.pack_configure(padx=11,pady=(6,2))
            title=txt(header,heading,12,HOT,True)
            title.pack(side=LEFT)
            arrow=line_button(header,'Открыть ↗',cmd)
            arrow.pack(side=RIGHT)
            self.panels.append((title,[]))
            for _ in range(4):
                b=row(panel)
                b.pack_configure(expand=True,padx=12)
                left=txt(b,'',12,INK)
                right=txt(b,'',12,MUTED)
                right.pack(side=RIGHT)
                left.pack(side=LEFT)
                self.panels[i][1].append((left,right))
            Frame(panel,bg=CARD,height=6).pack()
    def paint(self,groups):
        for i,lines in enumerate(groups):
            for (l,r),(a,b,color) in zip(self.panels[i][1],lines):
                l.configure(text=a,fg=MUTED if i==2 else INK)
                r.configure(text=b,fg=color)
                if i==2:
                    l.pack_forget()
                    r.pack_forget()
                    l.pack(side=LEFT,padx=(0,7))
                    r.pack(side=LEFT,expand=True,fill=X)

def desk_snapshot(store):
    db=store.db
    manual,idx,begin=period(db)
    totals=dict(db.execute('SELECT kind,count(*) FROM timeline WHERE id>? AND demo=0 GROUP BY kind',(idx,)))
    count=sum(totals.get(k,0) for k in ('TCP','ATM','SVBO'))
    stats=[count,totals.get('alert',0),totals.get('done',0),totals.get('note',0)]
    systems=[]
    now=stamp()
    day=now[:10]
    for key,label in [('TCP','Сеть TCP'),('ATM','ATM Closer'),('SVBO','SVBO · папки')]:
        r=db.execute('SELECT ts,body FROM timeline WHERE kind=? AND demo=0 AND id>? ORDER BY id DESC LIMIT 1',(key,idx)).fetchone()
        systems.append((label,r['ts'][11:16]+'  '+r['body'].split(' · ')[-1] if r else 'Нет данных',MUTED if not r else INK))
    systems.append(('Grafana / NSD','Нет данных',DIM))
    plan=[]
    for t,name in SLOTS:
        r=db.execute('SELECT ack,done FROM cases WHERE slot=?',(day+' '+t+' '+name,)).fetchone()
        state,color=('Отмечено',MINT) if r and r['done'] else ('Принято',GOLD) if r and r['ack'] else ('Ожидает',HOT) if r else ('По плану',MUTED) if now[11:16]<t else ('Нет отметки',DIM)
        plan.append((t+'  '+name,state,color))
    feed=[]
    for r in db.execute('SELECT * FROM timeline ORDER BY id DESC LIMIT 4'):
        feed.append((r['ts'][11:16] if r['ts'][:10]==day else r['ts'][8:10]+'.'+r['ts'][5:7],
                     ('Тест · ' if r['demo'] else '')+r['body'],GOLD if r['demo'] else HOT if r['kind']=='alert' else INK))
    if not feed:feed.append(('—','Пока нет событий',DIM))
    while len(feed)<4:feed.append(('','',DIM))
    return manual,begin,stats,(systems,plan,feed)

class ShiftWindow:
    def __init__(self,app):
        self.app=app
        self.db=app.response.store.db
        self.win=w=Toplevel(app,bg=BG,padx=18,pady=16)
        w.title('Глаз Бога   /   Передача смены')
        app._size_dialog(w,845,559)
        w.bind('<Escape>',lambda e:w.destroy())
        bar=titles(w,'Журнал смены')
        self.change=act(bar,'Начать смену',self.switch,True,RIGHT)
        self.title=txt(w,'',12,MUTED)
        self.title.pack(fill=X,pady=(0,10))
        self.old=tk.BooleanVar()
        bar=row(w,(0,10))
        prev=tick(bar,self.old,'Последняя завершённая смена')
        prev.configure(command=self.refresh)
        prev.pack(side=LEFT)
        act(bar,'Сохранить TXT',self.export,side=RIGHT)
        act(bar,'Обновить',self.refresh,side=RIGHT)
        self.note=StringVar()
        bar=row(w,(10,0),'bottom')
        self.add=act(bar,'Добавить запись',self.append,True,RIGHT)
        self.input=entry(bar,self.note)
        self.input.pack(fill=X,expand=True)
        self.input.bind('<Return>',lambda e:self.append())
        txt(w,'Без паролей и реквизитов карт. Учебные события сюда не попадают.',12,MUTED).pack(side='bottom',fill=X)
        self.body=edit(w,6,True,13)
        self.refresh()
    def refresh(self):
        active,_,start=period(self.db)
        self.change.configure(text='Завершить смену' if active else 'Начать смену')
        self.title.configure(text='Сейчас   /   '+('Начало смены ' +start if active else 'Учёт за сегодня. Нажмите «Начать смену» для отдельного периода.'))
        state='disabled' if self.old.get() else 'normal'
        self.input.configure(state=state)
        self.add.configure(state=state)
        self.change.configure(state=state)
        rows=shift_rows(self.db,self.old.get())
        replace_text(self.body,'\n\n'.join(r['ts']+'   '+r['body'] for r in rows) or 'Записей пока нет.')
    def switch(self):
        active=period(self.db)[0]
        if messagebox.askyesno('Журнал смены','Завершить смену и вернуться к сводке за сегодня?' if active else
            'Начать смену с текущего момента? Предыдущие записи останутся в журнале дня.',parent=self.win):
            self.app.record('end' if active else 'start','Смена завершена' if active else 'Смена начата')
            self.refresh()
    def append(self):
        value=self.note.get().strip()
        if self.old.get() or not value:return
        if len(value)>1000:
            return messagebox.showwarning('Журнал','До 1000 символов в одной записи.',parent=self.win)
        if self.app.record('note',value):
            self.note.set('')
            self.refresh()
    def export(self):
        rows=shift_rows(self.db,self.old.get())
        if not rows:
            return messagebox.showinfo('Журнал','Нет записей для выгрузки.',parent=self.win)
        path=filedialog.asksaveasfilename(parent=self.win,defaultextension='.txt',filetypes=[('Текст','*.txt')],
            initialfile='Smena_'+rows[-1]['ts'][:10]+'.txt')
        if path:
            with open(path,'w',encoding='utf-8-sig',newline='\r\n') as f:f.write(shift_text(rows))
            self.app.set_status('Журнал сохранён.')

CONTACT_COLS=('Контакт','Телефон','Банк / отдел','ПТК','Роль','Примечание')
ALIASES=(('имя','контакт','сотрудник','фио','ф и о','фамилия имя отчество','ответственный'),
         ('номер','тел','мобильный','телефон','номер телефона','рабочий телефон','телефон рабочий','мобильный телефон'),
         ('банк','организация','подразделение','отдел','банк отдел'),('птк','система','сервис'),
         ('роль','должность','тип'),('комментарий','заметка','примечание'))

def contact_value(values):
    data=tuple(' '.join(str(v).split()) for v in values)
    if len(data)!=6 or any(len(x)>400 or '\0' in x for x in data) or not data[0] or not re.search('[0-9]{2}',data[1]):
        raise ValueError('Укажите контакт и телефон. Максимум 400 символов на поле.')
    return data

def parse_directory(path):
    if path.stat().st_size>12*1024*1024:raise ValueError('Выберите файл до 12 МБ.')
    def records():
        ext=path.suffix.lower()
        if ext=='.xlsx':
            yield from read_xlsx(path,64)
        elif ext=='.json':
            doc=json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(doc,dict) or doc.get('type')!='glaz.contacts.1' or not isinstance(doc.get('rows'),list):
                raise ValueError('Неизвестная копия.')
            yield 'copy',1,CONTACT_COLS
            for i,r in enumerate(doc['rows']):
                if not isinstance(r,list) or len(r)!=6 or not all(isinstance(s,str) for s in r):raise ValueError('Повреждена копия.')
                yield 'copy',i+2,r
        else:
            raw=decode_text(path.read_bytes())
            if ext=='.md':
                group=0
                for i,line in enumerate(raw.splitlines()):
                    if '|' not in line:
                        group+=1
                        continue
                    if re.fullmatch(r'[| :\t-]+',line):continue
                    yield group,i,line.strip().strip('|').split('|')
            else:
                sep=max(';\t,',key=raw[:3000].count)
                for i,r in enumerate(csv.reader(io.StringIO(raw),delimiter=sep)):yield 'file',i,r
    seen=set()
    mapped={}
    skipped=0
    count=0
    for group,_,cells in records():
        count+=1
        if count>30000:raise ValueError('Слишком много строк. Выберите до 30 000.')
        if not any(cells):continue
        norm=[' '.join(re.findall(r'[а-яёa-z0-9]+',s.casefold())) for s in cells]
        indexes=[next((i for i,v in enumerate(norm) if v in aliases),None) for aliases in ALIASES]
        if None not in indexes[:2]:
            mapped[group]=indexes
            continue
        if group not in mapped:continue
        try:
            item=contact_value([cells[i] if i is not None and i<len(cells) else '' for i in mapped[group]])
            if item in seen:skipped+=1
            seen.add(item)
        except ValueError:skipped+=1
    if not seen:raise ValueError('Нет строк для импорта. Нужны заголовки «ФИО» и «Телефон».')
    return sorted(seen),skipped

def contact_db(folder):
    folder.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(folder/'contacts.db',timeout=1)
    db.execute('CREATE TABLE IF NOT EXISTS directory(id INTEGER PRIMARY KEY,name TEXT,phone TEXT,org TEXT,system TEXT,role TEXT,note TEXT,UNIQUE(name,phone,org,system,role,note))')
    return db

def add_people(db,rows):
    before=db.total_changes
    with db:
        db.executemany('INSERT OR IGNORE INTO directory VALUES(NULL,?,?,?,?,?,?)',(contact_value(r) for r in rows))
    return db.total_changes-before

class Directory:
    def __init__(self,app):
        self.app=app
        self.db=contact_db(app.profile)
        self.win=w=Toplevel(app,bg=BG,padx=16,pady=15)
        w.title('Глаз Бога   /   Контакты')
        w.bind('<Destroy>',lambda e:self.db.close() if e.widget==w else None)
        w.bind('<Escape>',lambda e:w.destroy())
        app._size_dialog(w,995,592)
        bar=titles(w,'Контакты')
        act(bar,'Копия JSON',self.backup,side=RIGHT)
        act(bar,'Импорт',self.load,side=RIGHT)
        act(bar,'Добавить',self.new,True,RIGHT)
        self.query=StringVar()
        line=row(w,(0,10))
        txt(line,'Поиск   ',13,MUTED).pack(side=LEFT)
        act(line,'Сбросить',lambda:self.query.set(''),side=RIGHT)
        self.search=entry(line,self.query)
        self.search.pack(fill=X,expand=True,padx=(0,10))
        self.search.focus_set()
        self.query.trace_add('write',lambda *a:self.refresh())
        self.status=txt(w,'',12,GOLD)
        self.status.pack(fill=X,pady=(0,9))
        line=row(w,(10,0),'bottom')
        act(line,'Копировать телефон',self.copy,True)
        act(line,'Изменить',self.edit_item)
        act(line,'Закрыть',w.destroy,side=RIGHT)
        self.info=edit(w,3,False,12)
        self.tree=table(w,list(zip(CONTACT_COLS,(160,143,139,99,104,154))))
        self.tree.bind('<<TreeviewSelect>>',self.show)
        self.tree.bind('<Double-1>',lambda e:self.copy())
        self.refresh()

    def refresh(self):
        self.rows={}
        self.tree.delete(*self.tree.get_children())
        terms=self.query.get().casefold().split()
        for i,*r in self.db.execute('SELECT * FROM directory ORDER BY name,org'):
            text=' '.join(r).casefold()+' '+re.sub(r'\D','',r[1])
            if all(t in text for t in terms):
                self.rows[str(i)]=r
                self.tree.insert('',END,iid=str(i),values=r)
        if self.rows:self.tree.selection_set(next(iter(self.rows)))
        self.status.configure(text=f'Найдено · {len(self.rows)}    /    Данные хранятся локально. Импорт добавляет записи без удаления старых.')
        self.show()

    def current(self):
        return self.tree.selection()[0] if self.tree.selection() else ''

    def show(self,e=None):
        r=self.rows.get(self.current())
        replace_text(self.info,'   ·   '.join(x for x in r if x) if r else
            'Добавьте контакт или импортируйте таблицу XLSX, CSV или Markdown. Заголовки «ФИО» и «Телефон» обязательны. Дополнительно — Банк, ПТК, Роль, Примечание.')

    def copy(self):
        if self.current():
            self.app.copy(self.rows[self.current()][1])
            self.status.configure(text='Телефон скопирован.')

    def edit_item(self):
        if self.current():self.new(self.current())

    def new(self,key=None):
        w=Toplevel(self.win,bg=BG,padx=20,pady=15)
        w.transient(self.win)
        w.title('Карточка контакта')
        self.app._size_dialog(w,578,430)
        w.grab_set()
        w.bind('<Escape>',lambda e:w.destroy())
        titles(w,'Карточка контакта')
        values=[]
        for name,x in zip(CONTACT_COLS,self.rows[key] if key else ['']*6):
            line=row(w,(0,9))
            txt(line,name,13,MUTED,width=15).pack(side=LEFT)
            var=StringVar(value=x)
            values.append(var)
            entry(line,var).pack(fill=X)
        msg=txt(w,'Контакт и телефон обязательны.',12,GOLD)
        msg.pack(fill=X,pady=5)
        def save():
            try:
                data=contact_value([v.get() for v in values])
                if key:
                    with self.db:
                        self.db.execute('UPDATE directory SET name=?,phone=?,org=?,system=?,role=?,note=? WHERE id=?',(*data,int(key)))
                elif not add_people(self.db,[data]):raise ValueError('Такой контакт уже есть.')
            except (ValueError,sqlite3.IntegrityError) as exc:
                msg.configure(text=str(exc) if isinstance(exc,ValueError) else 'Такой контакт уже есть.')
                return
            w.destroy()
            self.query.set('')
        bar=row(w)
        act(bar,'Сохранить',save,True)
        act(bar,'Отмена',w.destroy)

    def backup(self):
        records=[list(r[1:]) for r in self.db.execute('SELECT * FROM directory ORDER BY id')]
        if not records:return
        if not messagebox.askyesno('Копия справочника','Копия содержит все телефоны в открытом виде. Сохранить в разрешённой защищённой папке?',parent=self.win):return
        name=filedialog.asksaveasfilename(parent=self.win,defaultextension='.json',filetypes=[('Копия','*.json')],initialfile='Contacts_'+date.today().isoformat()+'.json')
        if name:
            if Path(name).suffix.lower()!='.json':raise ValueError('Нужен файл JSON.')
            atomic_write_json(Path(name),{'type':'glaz.contacts.1','rows':records})
            self.status.configure(text=f'В копии записей · {len(records)}')

    def load(self):
        name=filedialog.askopenfilename(parent=self.win,filetypes=[('Контакты','*.xlsx *.csv *.tsv *.md *.json')])
        if not name:return
        self.status.configure(text='Чтение таблицы…')
        def display(result,error):
            if not self.win.winfo_exists():return
            if error:
                self.status.configure(text='Не удалось прочитать таблицу. Проверьте заголовки «ФИО» и «Телефон».')
                return
            rows,skipped=result
            self.preview(rows,skipped)
        self.app.background(lambda:parse_directory(Path(name)),display)

    def preview(self,rows,skipped):
        self.refresh()
        existing={tuple(r[1:]) for r in self.db.execute('SELECT * FROM directory')}
        only=[r for r in rows if r not in existing]
        if not only:
            self.status.configure(text='Новых контактов нет.')
            return
        w=Toplevel(self.win,bg=BG,padx=16,pady=12)
        self.app._size_dialog(w,937,470)
        w.transient(self.win)
        w.grab_set()
        w.title('Проверка импорта')
        titles(w,'Проверка импорта')
        txt(w,f'Новых · {len(only)}    Уже есть · {len(rows)-len(only)}    Пропуски и повторы в таблицах · {skipped}',13,INK).pack(fill=X)
        txt(w,'Сверьте телефоны. При изменении номера старая запись тоже сохранится.',12,GOLD).pack(fill=X,pady=7)
        bar=row(w,8,'bottom')
        def commit():
            n=add_people(self.db,only)
            w.destroy()
            self.query.set('')
            self.status.configure(text=f'Добавлено контактов · {n}')
        act(bar,'Добавить в справочник',commit,True)
        act(bar,'Отмена',w.destroy)
        tree=table(w,list(zip(CONTACT_COLS,(153,157,131,94,106,141))))
        for r in only:tree.insert('',END,values=r)

class GlazBoga(Tk):
    def __init__(self, profile=None):
        super().__init__()
        self.title(f"{APP_NAME}  /  v{APP_VERSION}")
        self.configure(bg=BG)
        self.geometry(f"{min(1300, self.winfo_screenwidth()-40)}x{min(826, self.winfo_screenheight()-96)}")
        self.minsize(920, 580)
        self.store = LocalStore(profile)
        self.profile = profile or Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'GlazBoga'
        self.config_path = self.profile / 'settings.json'
        self.settings = {}
        self.readonly = False
        self.warning = ''
        self.mailbox = queue.Queue()
        self.closing = False
        if self.config_path.exists():
            try:
                self.settings = read_settings(self.config_path)
            except Exception:
                self.readonly = True
                self.warning = 'Повреждён settings.json. Запись настроек отключена.'
        elif profile is None:
            self.settings, self.warning = migrate(self.profile.parent)

        self.links = {key: [] for key in CATEGORY_ORDER}
        self.last_checks = {}
        self.status_vars = {}
        self.status_labels = {key: [] for key in CATEGORY_ORDER}
        self.count_vars = {}
        self.nav_buttons = {}
        self.pages = {}
        self.current_page = None
        self.event_queue = queue.Queue()
        self.check_worker_active = False
        self.check_cancel = threading.Event()
        self.sequence_dialog = None
        self.data_error = None
        self._build_styles()
        self._load_data()
        self.rows = []
        self._build_shell()
        self._build_pages()
        self.refresh_overview()
        self._show_page("Обзор")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.poll_job = self.after(120, self._poll_event_queue)
        if self.data_error:
            self.after_idle(self._warn_data)

    def _build_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                        borderwidth=0, relief="flat", rowheight=34, font=font(13))
        style.configure("Treeview.Heading", background=PANEL, foreground=MUTED, relief="flat",
                        borderwidth=0, padding=7, font=font(12, True))
        style.map("Treeview.Heading", background=[("active", COLORS["card_alt"])])
        style.map("Treeview", background=[("selected", "#4c2225")], foreground=[("selected", INK)])
        for axis in ("Horizontal", "Vertical"):
            style.configure(axis+".TScrollbar", background=COLORS["card_alt"], troughcolor=PANEL,
                            bordercolor=PANEL, arrowcolor=MUTED, lightcolor=PANEL, darkcolor=PANEL,
                            gripcount=0, arrowsize=11)
            style.map(axis+".TScrollbar", background=[("active", "#545454")])
        style.configure("Horizontal.TProgressbar", troughcolor=BG, bordercolor=BG,
                        lightcolor=SIGNAL, darkcolor=SIGNAL, background=SIGNAL, thickness=3)

    def _load_data(self):
        try:
            self.links = self.store.load_links()
            self.data_error = None
        except RuntimeError as exc:
            self.data_error = str(exc)

    def _warn_data(self):
        self.set_status("Не удалось прочитать настройки. Исправьте файл и снова откройте «Мониторинг».", "amber")
        messagebox.showwarning(APP_NAME, self.data_error+"\n\nФайл не изменён. Исправьте его и снова откройте «Мониторинг».", parent=self)

    def _build_shell(self):
        self.live_stop=None
        self.configure(cursor='arrow')
        style=ttk.Style(self)
        style.configure('TCombobox',fieldbackground=CARD,foreground=INK,arrowcolor=INK,background=EDGE,
                        selectbackground=CARD,selectforeground=INK,bordercolor=EDGE,lightcolor=EDGE,darkcolor=EDGE)
        style.map('TCombobox',fieldbackground=[('readonly',CARD)],foreground=[('readonly',INK)])
        self.option_add('*TCombobox*Listbox.background',CARD)
        self.option_add('*TCombobox*Listbox.foreground',INK)
        self.names=dict(SECTIONS)
        self.rail_space=Frame(self,width=218,bg=BG)
        self.rail_space.pack(side=LEFT,fill=Y)
        self.rail=Frame(self,bg=PANEL)
        self.rail.place(x=0,y=0,width=218,relheight=1)
        Frame(self.rail,bg='#2c2c2c',width=1).pack(side=RIGHT,fill=Y)
        self.logo=install_eye(self)
        brand=Canvas(self.rail,height=68,bd=0,highlightthickness=0,bg=PANEL,cursor='hand2',takefocus=True)
        self.brand=brand
        brand.pack(fill=X)
        brand.create_image(31,35,image=self.logo)
        brand.create_text(57,34,tags='words',text='ГЛАЗ БОГА',font=mono(17,True),anchor='w',fill=INK)
        brand.create_text(155,35,tags='words',text='v'+APP_VERSION,font=mono(12,True),anchor='w',fill=SIGNAL)
        for ev in ('<Button-1>','<Return>','<space>'):
            brand.bind(ev,lambda e:self._show_page('Обзор'))
        Frame(self.rail,bg=EDGE,height=1).pack(fill=X,padx=12)
        self.rail_toggle=Canvas(self.rail,height=41,bg=PANEL,bd=0,highlightthickness=0,cursor='hand2',takefocus=True)
        self.rail_toggle.pack(fill=X,pady=(4,1))
        for ev in ('<Button-1>','<Return>','<space>'):
            self.rail_toggle.bind(ev,self.toggle_menu)
        self.rail_toggle.bind('<Enter>',lambda e:self.rail_toggle.configure(bg='#1c1c1c'))
        self.rail_toggle.bind('<Leave>',lambda e:self.rail_toggle.configure(bg=PANEL))
        self.rail_toggle.bind('<FocusIn>',lambda e:self.rail_toggle.configure(bg='#241214'))
        self.rail_toggle.bind('<FocusOut>',lambda e:self.rail_toggle.configure(bg=PANEL))
        self.bind('<Control-m>',self.toggle_menu)
        self.nav_tip=Label(self,bg='#262626',fg=INK,font=mono(12,True),bd=0,padx=12,pady=8)
        self.nav_hover=None
        self.nav_focus=None
        self.menu_mode=None
        self.menu_small=False
        self.closed_menu=bool(self.settings.get('compact_nav',False))
        self.overlay=False
        self.menu_height=46
        self.nav=pane(self.rail)
        self.nav.pack(fill=BOTH,expand=True,pady=(0,8))
        for i,k in enumerate(self.names,1):
            if i in (5,8):
                Frame(self.nav,bg='#292929',height=1).pack(fill=X,padx=18,pady=5)
            item=Canvas(self.nav,bg=PANEL,bd=0,highlightthickness=0,cursor='hand2',takefocus=True,width=1,height=46)
            item.pack(fill=X,padx=8,pady=2)
            self.nav_buttons[k]=item,i
            for ev in ('<Button-1>','<Return>','<space>'):
                item.bind(ev,lambda e,n=k:self._show_page(n))
            item.bind('<Enter>',lambda e,n=k:self.menu_event(n,'in'))
            item.bind('<Leave>',lambda e,n=k:self.menu_event(n,'out'))
            item.bind('<FocusIn>',lambda e,n=k:self.menu_event(n,'focus'))
            item.bind('<FocusOut>',lambda e,n=k:self.menu_event(n,'blur'))
            item.bind('<Down>',lambda e,n=i:self.menu_focus(n))
            item.bind('<Up>',lambda e,n=i:self.menu_focus(n-2))
            self.bind(f'<Alt-Key-{i}>',lambda e,n=k:self._show_page(n))
        self.clock=txt(self.rail,'',15,INK,True)
        self.clock.pack(side='bottom',pady=(0,17))
        self.bind('<Configure>',self.rail_resize,add='+')
        self.bind('<ButtonPress-1>',self.close_overlay,add='+')
        self.rail_resize()

        foot=Frame(self,bg=PANEL,height=45)
        foot.pack(side='bottom',fill=X)
        foot.pack_propagate(False)
        txt(foot,'>_',16,SIGNAL,True).pack(side=LEFT,padx=(23,10))
        self.info_btn=Button(foot,text='Диагностика',command=self.diagnostics,font=mono(12,True),relief='flat',
                             bd=0,highlightthickness=0,bg=PANEL,fg=MUTED,cursor='hand2',activebackground=PANEL,
                             activeforeground=INK)
        self.info_btn.pack(side=RIGHT,padx=(12,23))
        self.owner_button=act(foot,'Админ-панель',lambda:self.response.open_admin(),side=RIGHT)
        self.emergency=Action(foot,'СТОП',self.stop_live,compact=True)
        self.footer_status=txt(foot,'Готово к работе',12,MUTED)
        self.footer_status.pack(side=LEFT,fill=X,expand=True)
        track=Frame(self,bg=EDGE,height=2)
        track.pack(side='bottom',fill=X)
        self.progress=ttk.Progressbar(track,mode='indeterminate')
        self.host=Frame(self,bg=BG)
        self.host.pack(fill=BOTH,expand=True,padx=24,pady=(22,18))
        self.bind('<Control-Tab>',self.next_page)
        self.bind('<Escape>',lambda e:(self.close_overlay(),self.stop_live()))
        self.bind('<F1>',lambda e:self.diagnostics())
        self.bind('<F2>',self.context_help)
        if os.name=='nt':
            self.bind('<Control-KeyPress>',self.layout_shortcuts,add='+')
        self._clock()
        self.pump_job=self.after(80,self.pump)

    def layout_shortcuts(self,event):
        if not isinstance(event.widget,(Text,tk.Entry)):
            return
        names={65:'<<SelectAll>>',67:'<<Copy>>',86:'<<Paste>>',88:'<<Cut>>'}
        if event.keycode in names and event.keysym.lower()!=chr(event.keycode).lower():
            event.widget.event_generate(names[event.keycode])
            return 'break'

    def rail_resize(self,e=None):
        if e and e.widget!=self:
            return
        w,h=(e.width,e.height) if e else (1200,790)
        small=w<1110
        if small!=self.menu_small:
            self.overlay=False
        self.menu_small=small
        narrow=(small and not self.overlay) or (not small and self.closed_menu)
        height=min(54,max(39,(h-190)//9-4))
        mode=(small,narrow,height)
        if self.menu_mode==mode:
            return
        self.menu_mode=mode
        self.menu_height=height
        self.narrow=narrow
        self.brand.itemconfigure('words',state='hidden' if narrow else 'normal')
        self.rail_space.configure(width=62 if narrow or small else 218)
        self.rail.place_configure(width=62 if narrow else 218)
        if hasattr(self,'host'):
            self.host.pack_configure(padx=13 if small else 24)
        if narrow:
            self.clock.pack_forget()
        elif not self.clock.winfo_manager():
            self.clock.pack(side='bottom',pady=(0,17))
        self.rail.lift()
        self.nav_tip.place_forget()
        c=self.rail_toggle
        c.delete('all')
        for y in (14,20,26):
            c.create_line(22,y,40,y,width=2,fill=INK if narrow else MUTED)
        if not narrow:
            c.create_text(56,21,anchor='w',text='МЕНЮ',font=mono(12,True),fill=DIM)
            c.create_line(193,16,188,21,193,26,width=2,fill=DIM)
        for name,(item,i) in self.nav_buttons.items():
            item.configure(height=height)
            self.draw_menu(name)

    def toggle_menu(self,e=None):
        if self.menu_small:
            self.overlay=not self.overlay
        else:
            self.closed_menu=not self.closed_menu
            self.save(compact_nav=self.closed_menu)
        self.rail_resize_for_window()
        return 'break'

    def rail_resize_for_window(self):
        e=tk.Event()
        e.widget=self
        e.width=self.winfo_width()
        e.height=self.winfo_height()
        self.rail_resize(e)

    def close_overlay(self,e=None):
        if self.overlay and (e is None or e.x_root>=self.winfo_rootx()+218):
            self.overlay=False
            self.rail_resize_for_window()

    def menu_focus(self,n):
        self.nav_buttons[list(self.names)[n%len(self.names)]][0].focus_set()
        return 'break'

    def menu_event(self,name,kind):
        if kind in ('in','out'):
            self.nav_hover=name if kind=='in' else None
        else:
            self.nav_focus=name if kind=='focus' else None
        self.nav_tip.place_forget()
        if self.narrow and kind in ('in','focus'):
            w,i=self.nav_buttons[name]
            self.nav_tip.configure(text=f'{self.names[name]}    Alt + {i}')
            self.nav_tip.place(x=68,y=w.winfo_rooty()-self.winfo_rooty()+self.menu_height//2,anchor='w')
            self.nav_tip.lift()
        self.draw_menu(name)

    def draw_menu(self,key):
        c,i=self.nav_buttons[key]
        active=key==self.current_page
        over=key in (self.nav_hover,self.nav_focus)
        color=INK if active or over else '#bdbdbd'
        bg=('#40181d' if over else '#321316') if active else '#1c1c1c' if over else PANEL
        c.configure(bg=bg)
        c.delete('all')
        mid=self.menu_height//2
        if active:
            c.create_rectangle(0,5,3,self.menu_height-5,fill=SIGNAL,outline='')
        self.nav_icon(c,key,22,mid,SIGNAL if active else color)
        if self.narrow:
            return
        c.create_text(44,mid,anchor='w',text='Инструкция' if key=='guide' else self.names[key],
                      fill=color,font=mono(13,active))
        c.create_text(190,mid,anchor='e',text=str(i),font=mono(11),fill=SIGNAL if active else '#858585')

    @staticmethod
    def nav_icon(c,key,x,y,color):
        def stroke(*v):
            c.create_line(*(a+(x if i%2==0 else y) for i,a in enumerate(v)),
                          fill=color,width=1.6,joinstyle='round',capstyle='round')
        def rect(a,b,u,v):
            c.create_rectangle(x+a,y+b,x+u,y+v,outline=color,width=1.5)
        if key=='Обзор':
            for dx in (-8,2):
                for dy in (-8,2):
                    rect(dx,dy,dx+6,dy+6)
        elif key=='Системы':
            stroke(-9,0,-5,0,-2,-7,2,7,5,0,9,0)
        elif key=='ATM':
            rect(-7,-9,7,9)
            rect(-4,-6,4,0)
            stroke(-3,4,3,4)
        elif key=='files':
            stroke(-1,7,-9,7,-9,-7,-3,-7,0,-4,9,-4,9,-1)
            stroke(1,4,4,7,10,0)
        elif key=='card':
            rect(-9,-7,9,7)
            stroke(-9,-2,9,-2)
            stroke(-5,3,-2,3)
        elif key=='letters':
            rect(-9,-7,9,7)
            stroke(-9,-6,0,1,9,-6)
        elif key=='response':
            stroke(-9,6,-7,3,-7,-2,-5,-6,0,-8,5,-6,7,-2,7,3,9,6,-9,6)
            stroke(-2,9,2,9)
            stroke(0,-3,0,1)
        elif key=='Anti':
            c.create_oval(x-8,y-7,x+8,y+9,width=1.6,outline=color)
            stroke(-3,-10,3,-10)
            stroke(0,-4,0,1,4,3)
        else:
            stroke(0,7,-3,5,-9,5,-9,-7,-3,-7,0,-5,3,-7,9,-7,9,5,3,5,0,7,0,-5)


    def _clock(self):
        now=datetime.now()
        self.clock.configure(text=now.strftime('%H:%M:%S'))
        if hasattr(self,'date_label') and getattr(self,'shown_day',None)!=now.date():
            self.shown_day=now.date()
            self.date_label.configure(text=f'{now.day} {MONTHS[now.month-1].upper()} {now.year}')
        self.clock_job=self.after(500,self._clock)
        self.update_board()

    def _build_pages(self):
        for name in self.names:
            self.pages[name]=pane(self.host)
        self.home()
        self._build_systems_page()
        self.atm=ATMView(self,self.pages['ATM'])
        self.omir=WorkViews(self,self.pages)
        self.anti=AntiView(self,self.pages['Anti'])
        self.guide=Guide(self,self.pages['guide'])
        self.response=ResponseView(self,self.pages['response'])
        self.update_board(True)
        self.set_status(self.warning or 'Alt + 1…9   Вкладки     F2   Помощь по разделу     F1   Диагностика',
                        'amber' if self.warning else 'muted')

    def _show_page(self,name):
        if self.current_page:
            self.pages[self.current_page].pack_forget()
        self.current_page=name
        self.close_overlay()
        self.nav_tip.place_forget()
        for key in self.nav_buttons:
            self.draw_menu(key)
        self.pages[name].pack(fill=BOTH,expand=True)
        if name=='ATM' and self.atm.dirty:self.atm.update()
        self.focus_set()
        if name=='Anti' and not self.anti.active:
            self.anti.refresh()
        elif name=='letters':
            self.omir.changed(quiet=True)
        elif name=='Системы' and self.data_error:
            self._load_data()
            if self.data_error:
                self._warn_data()
            else:
                self.sync_editors()
                self.refresh_overview()

    def context_help(self,e=None):
        if self.current_page=='guide':
            self.guide.find.focus_set()
            self.guide.find.select_range(0,END)
        else:
            self.guide.jump(self.current_page)
        return 'break'

    def next_page(self,event):
        keys=list(self.pages)
        self._show_page(keys[(keys.index(self.current_page)+1)%len(keys)])
        return 'break'

    def home(self):
        p=self.pages['Обзор']
        p.columnconfigure(0,weight=1)
        p.rowconfigure(0,weight=6,minsize=146)
        p.rowconfigure(2,weight=4,minsize=134)
        p.rowconfigure(4,weight=2,minsize=110)
        self.hero=LivingEye(p)
        self.hero.configure(highlightthickness=1,highlightbackground=EDGE)
        self.hero.enabled=bool(self.settings.get('motion',True))
        self.hero.grid(row=0,column=0,sticky='nsew')
        left=pane(self.hero)
        left.place(x=21,rely=.5,anchor='w')
        d=date.today()
        self.date_label=txt(left,f'{d.day} {MONTHS[d.month-1].upper()} {d.year}',13,SIGNAL,True)
        self.date_label.pack(anchor='w')
        txt(left,'Панель дежурного',28,INK,True).pack(anchor='w',pady=(6,0))
        self.board_status=txt(left,'Сводка за сегодня',12,MUTED)
        self.board_status.pack(anchor='w',pady=(4,10))
        actions=row(left)
        act(actions,'Дежурство',self.watch_mode,True)
        self.alert_link=act(actions,'Реагирование',lambda:self._show_page('response'))
        band=pane(p)
        band.grid(row=1,column=0,sticky='ew',pady=9)
        self.counters=[]
        for i,name in enumerate(('Проверки','Напоминания','Завершено','Заметки')):
            band.columnconfigure(i,weight=1,uniform='meters')
            cell=pane(band)
            cell.grid(row=0,column=i,sticky='w',padx=(6,0))
            t=txt(cell,'—',18,INK,True)
            t.pack(side=LEFT,padx=(0,8))
            self.counters.append(t)
            txt(cell,name,12,MUTED).pack(side=LEFT)
        act_holder=pane(band)
        act_holder.grid(row=0,column=4,sticky='e')
        act(act_holder,'Журнал смены',self.shift_window)
        mid=pane(p)
        mid.grid(row=2,column=0,sticky='nsew')
        self.board=BoardPane(mid,self)
        bar=pane(p)
        bar.grid(row=3,column=0,sticky='ew',pady=(9,6))
        txt(bar,'// ',14,SIGNAL,True).pack(side=LEFT)
        txt(bar,'БЫСТРЫЙ ЗАПУСК',14,INK,True).pack(side=LEFT)
        line_button(bar,'С чего начать',lambda:self.guide.jump('Обзор')).pack(side=RIGHT)
        line_button(bar,'Контакты   Ctrl+K',self.directory).pack(side=RIGHT,padx=18)
        self.bind('<Control-k>',lambda e:self.directory())
        self.gridboard=grid=pane(p)
        grid.grid(row=4,column=0,sticky='nsew')
        self.tiles={}
        self.lock_window=None
        self.side_eye=None
        self.last_desk=None
        self.rebuild_tiles(list(QUICK))

    def rebuild_tiles(self,keys):
        if list(self.tiles)==keys:return
        grid=self.gridboard
        for cell in grid.winfo_children():cell.destroy()
        cols=min(3,len(keys))
        for i in range(3):grid.columnconfigure(i,weight=int(i<cols),uniform='quick' if i<cols else '')
        for i in range(2):grid.rowconfigure(i,weight=int(i==0 or len(keys)>3),uniform='quick' if i==0 or len(keys)>3 else '')
        self.tiles={}
        for i,key in enumerate(keys):
            r,c=divmod(i,cols)
            cell=box(grid,takefocus=True,highlightcolor=SIGNAL)
            self.tiles[key]=cell
            cell.grid(row=r,column=c,sticky='nsew',padx=(4 if c else 0,4 if c+1<cols else 0),pady=(4 if r else 0,4 if not r and len(keys)>3 else 0))
            cell.pack_propagate(False)
            glyph=Canvas(cell,width=32,height=29,bg=CARD,bd=0,highlightthickness=0)
            glyph.pack(side=LEFT,padx=(12,9))
            if key in QUICK:self.module_icon(glyph,key)
            elif key=='directory':glyph.create_text(16,14,text='@',font=mono(20,True),fill=SIGNAL)
            else:self.nav_icon(glyph,'response' if key=='response' else 'guide',16,15,SIGNAL)
            keynum=list(SECTIONS).index(key)+1 if key in SECTIONS else None
            txt(cell,('Alt+'+str(keynum)) if keynum else '↗',11,DIM).pack(side=RIGHT,padx=(0,10))
            txt(cell,PICK_NAMES[key],15,INK,True).pack(side=LEFT)
            def go(e=None,k=key,target=cell):
                if e and e.type==tk.EventType.ButtonRelease and not (
                    0<=e.x_root-target.winfo_rootx()<target.winfo_width() and 0<=e.y_root-target.winfo_rooty()<target.winfo_height()):return
                if k=='directory':self.directory()
                elif k=='shift':self.shift_window()
                else:self._show_page(k)
            cell.bind('<Return>',go)
            cell.bind('<space>',go)
            for w in [cell,*cell.winfo_children()]:
                w.configure(cursor='hand2')
                w.bind('<Enter>',lambda e,f=cell:f.configure(highlightbackground='#9c3d46'))
                w.bind('<Leave>',lambda e,f=cell:f.configure(highlightbackground=EDGE))
                w.bind('<ButtonRelease-1>',go)

    def record(self,kind,body):
        s=self.response.store
        if s:
            try:
                with s.db:s.db.execute('INSERT INTO timeline(ts,kind,body) VALUES(?,?,?)',(stamp(),kind,body))
                self.update_board(True)
                return True
            except sqlite3.Error:pass
        self.set_status('Запись журнала недоступна.','red')
        return False

    def shift_window(self):
        if not self.response.store:return self.set_status('Журнал недоступен.','red')
        if self.exclusive(local=True):return
        if getattr(self,'shift',None) and self.shift.win.winfo_exists():
            self.shift.refresh()
            self.shift.win.lift()
        else:self.shift=ShiftWindow(self)

    def directory(self):
        if self.exclusive(local=True) or self.grab_current():return
        if getattr(self,'contacts',None) and self.contacts.win.winfo_exists():
            self.contacts.win.lift()
            self.contacts.search.focus_set()
        else:
            try:self.contacts=Directory(self)
            except sqlite3.Error:self.set_status('Не удалось открыть базу контактов. Проверьте профиль.','red')

    def watch_mode(self):
        if self.lock_window and self.lock_window.winfo_exists():
            self.lock_window.deiconify()
            self.lock_window.lift()
            return
        w=self.lock_window=Toplevel(self,bg=BG,padx=12,pady=12)
        w.title('Глаз Бога   /   Дежурство')
        self._size_dialog(w,606,616)
        w.minsize(554,546)
        w.bind('<Escape>',lambda e:w.destroy())
        self.side_eye=LivingEye(w)
        self.side_eye.small_eye=True
        self.side_eye.enabled=self.hero.enabled
        self.side_eye.configure(height=126)
        self.side_eye.pack(fill=X)
        left=pane(self.side_eye)
        left.place(x=14,rely=.5,anchor='w')
        self.mini_time=txt(left,'',24,INK,True)
        self.mini_time.pack(anchor='w')
        self.mini_status=txt(left,'',12,GOLD,True)
        self.mini_status.pack(anchor='w',pady=(5,0))
        line=row(w,7)
        self.mini_info=txt(line,'',12,MUTED)
        self.mini_info.pack(side=LEFT)
        on=tk.BooleanVar(master=w)
        pin=tick(line,on,'Поверх окон')
        pin.configure(command=lambda:w.attributes('-topmost',on.get()))
        pin.pack(side=RIGHT)
        self.mini_note=txt(w,'',13,INK,True)
        self.mini_note.pack(fill=X,pady=(0,9))
        foot=row(w,(9,0),'bottom')
        def open_cases():
            self.deiconify()
            self.lift()
            self._show_page('response')
            self.response.select(False)
        act(foot,'К событиям',open_cases,True)
        act(foot,'Контакты',self.directory)
        act(foot,'Закрыть окно',w.destroy,side=RIGHT)
        mid=pane(w)
        mid.pack(fill=BOTH,expand=True)
        self.mini=BoardPane(mid,self,True)
        self.update_board(True)

    def update_board(self,force=False):
        if not hasattr(self,'response'):return
        store=self.response.store
        mini=self.lock_window and self.lock_window.winfo_exists()
        if mini:
            self.mini_time.configure(text=datetime.now().strftime('%H:%M:%S'))
            self.side_eye.enabled=self.hero.enabled
        try:
            if not store:raise sqlite3.DatabaseError()
            db=store.db
            rev=(db.total_changes,db.execute('PRAGMA data_version').fetchone()[0],stamp()[:16])
            if not force and rev==self.last_desk:return
            manual,start,stats,groups=desk_snapshot(store)
            self.rebuild_tiles(selected_keys(store))
            for t,n in zip(self.counters,stats):t.configure(text=str(n))
            active=store.entries()
            pending=[r for r in active if not r['ack']]
            self.board.paint(groups)
            mode=('Смена с '+start[8:10]+'.'+start[5:7]+' '+start[11:16]) if manual else 'Сегодня'
            extra=f'Ожидают · {len(pending)}' if pending else f'Принято · {len(active)}' if active else 'Нет активных событий'
            color=HOT if pending else GOLD if active else MUTED
            self.board_status.configure(text=mode+'   /   '+extra,fg=color)
            self.hero.amber=bool(active and not pending)
            self.hero.alarm=bool(pending)
            if mini:
                self.side_eye.alarm=bool(pending)
                self.side_eye.amber=self.hero.amber
                self.mini.paint(groups)
                self.mini_status.configure(text=datetime.now().strftime('%d.%m.%Y'),fg=INK)
                self.mini_info.configure(text=extra,fg=color)
                r=(pending or active or [None])[0]
                self.mini_note.configure(text=(('УЧЕНИЕ   /   ' if r['demo'] else 'SVBO   /   ')+r['title']) if r else 'Локальный журнал   /   Внешние источники не подключены',fg=color)
            self.last_desk=rev
        except (sqlite3.Error,ValueError):
            self.board_status.configure(text='Журнал недоступен',fg=HOT)
            if mini:self.mini_note.configure(text='Журнал недоступен',fg=HOT)
            self.last_desk=None

    def recovered(self):
        for eye in (self.hero,self.side_eye):
            if eye and eye.winfo_exists() and eye.enabled:eye.recovery=time.monotonic()+1.3

    def module_icon(self,c,key):
        def line(*v,color=INK):
            c.create_line(*v,width=2,fill=color,joinstyle='round',capstyle='round')
        if key=='Системы':
            line(2,3,29,3,29,21,2,21,2,3)
            line(6,13,10,13,13,8,17,17,20,11,25,11,color=SIGNAL)
            line(15,21,15,26)
            line(10,26,21,26)
        elif key=='ATM':
            line(5,25,5,3,26,3,26,25,5,25)
            line(9,8,22,8,22,14,9,14,9,8)
            line(11,20,20,20,color=SIGNAL)
        elif key=='files':
            line(4,25,4,3,17,3,24,10,24,14)
            line(17,3,17,10,24,10)
            line(4,25,12,25)
            line(9,15,14,15)
            line(15,20,20,25,29,15,color=SIGNAL)
        elif key=='card':
            line(2,6,29,6,29,23,2,23,2,6)
            line(2,11,29,11)
            line(7,18,12,18,color=SIGNAL)
            line(21,18,24,18)
        elif key=='letters':
            line(2,6,29,6,29,23,2,23,2,6)
            line(3,7,15,16,28,7,color=SIGNAL)
            line(3,22,10,15)
            line(28,22,21,15)
        else:
            c.create_oval(5,5,26,26,outline=INK,width=2)
            line(11,2,20,2)
            line(15,9,15,16,20,19,color=SIGNAL)


    def live(self,name='',stop=None):
        self.live_stop=stop
        if stop:
            self.emergency.configure(text='СТОП  /  '+name)
            self.emergency.pack(side=RIGHT,before=self.footer_status,padx=8)
        else:
            self.emergency.pack_forget()

    def stop_live(self):
        if self.live_stop:
            self.live_stop()

    def exclusive(self,local=False):
        if local and self.atm.task.proc:return False
        if self.live_stop:
            if self.sequence_dialog:
                self.sequence_dialog.lift()
            self.set_status('Завершите текущее управление браузером или нажмите «СТОП».','amber')
            return True
        return False

    def save(self,**changes):
        if self.readonly:
            self.set_status(self.warning,'amber')
            return False
        updated={**self.settings,**changes}
        try:
            atomic_write_json(self.config_path,updated)
        except OSError as exc:
            self.set_status(f'Не удалось сохранить настройки. {exc}','red')
            return False
        self.settings=updated
        return True

    def copy(self,s):
        if s:
            self.clipboard_clear()
            self.clipboard_append(s)
            self.set_status('Скопировано в буфер обмена.')

    def background(self,fn,done):
        q=self.mailbox
        def work():
            try:
                q.put((done,fn(),None))
            except Exception as exc:
                q.put((done,None,str(exc) or type(exc).__name__))
        threading.Thread(target=work,daemon=True).start()

    def pump(self):
        if self.closing:
            return
        self.pump_job=self.after(90,self.pump)
        for _ in range(20):
            try:
                done,result,error=self.mailbox.get_nowait()
            except queue.Empty:
                break
            done(result,error)

    def diagnostics(self):
        win=Toplevel(self,bg=BG,padx=18,pady=16)
        win.title('Глаз Бога   /   Диагностика')
        win.transient(self)
        self._size_dialog(win,814,535)
        bar=titles(win,'Диагностика')
        motion=tk.BooleanVar(value=self.hero.enabled)
        def change():
            self.hero.enabled=motion.get()
            self.hero.resize()
            self.save(motion=motion.get())
        cb=tick(bar,motion,'Анимация глаза')
        cb.configure(command=change)
        cb.pack(side=RIGHT)
        msg=(f'Python {sys.version.split()[0]}   /   {8*C.sizeof(P)} бит   /   Tk {self.tk.call("info","patchlevel")}   /   {sys.platform}\n'
             f'Firefox · {"найден" if find_firefox_executable() else "не найден"}     KeePass 2 · {"найден" if find_keepass_executable() else "не найден"}\n'
             f'Настройки · {self.config_path}\nСсылки · {self.store.links_path}\n{self.warning}\n'
             'Автотесты работают на временных данных. Сеть и ввод в браузер не используются.\n')
        line=row(win,(10,0),'bottom')
        w=edit(win,size=13)
        replace_text(w,msg+'\nВыберите «Самопроверка» для запуска тестов.')
        task=Automation(self)
        def tests():
            btn.configure(state='disabled')
            replace_text(w,msg+'\nВыполняется…')
            def done(result,error):
                if win.winfo_exists():
                    btn.configure(state='normal')
                    replace_text(w,msg+'\n'+(error or result[0]))
                    w.see(END)
            self.background(self_test,done)
        def uia():
            def done(kind,data):
                if kind!='status':
                    replace_text(w,msg+'\n'+data)
            if os.name=='nt':
                task.start('uia',done,15)
            else:
                replace_text(w,msg+'\nUI Automation требует Windows.')
        btn=act(line,'Самопроверка',tests,True)
        act(line,'Проверить UI Automation',uia)
        act(line,'Создать ярлык',lambda:create_shortcut(win))
        act(line,'Копировать',lambda:self.copy(w.get('1.0','end-1c')),side=RIGHT)
        win.bind('<Destroy>',lambda e:task.stop() if e.widget==win else None)
        win.bind('<Escape>',lambda e:win.destroy())

    def report_callback_exception(self,typ,value,tb):
        if self.closing:
            return
        if typ not in (ValueError,RuntimeError,OSError):
            import traceback
            traceback.print_exception(typ,value,tb)
        self.set_status(str(value),'red')
        messagebox.showerror(APP_NAME,str(value) or typ.__name__,parent=self)

    def _on_close(self):
        if self.atm.task.proc and not messagebox.askyesno(APP_NAME,
                'ATM Closer ещё работает. При выходе проверка остановится, прогресс будет потерян. Закрыть программу?\n\nЧтобы продолжить в фоне, выберите «Нет» и сверните окно.'):
            return
        if self.dirty_links():
            ans=messagebox.askyesnocancel(APP_NAME,'Сохранить изменённые ссылки перед выходом?')
            if ans is None or (ans and not self.save_links()):
                return
        self.closing=True
        self.response.close()
        self.stop_live()
        self.atm.task.stop()
        self.omir.close_demo()
        if self.omir.stop:
            self.omir.stop.set()
        self.check_cancel.set()
        self.hero.stop()
        self.progress.stop()
        for job in (self.poll_job,self.pump_job,self.clock_job,self.omir.render_job):
            if job:
                self.after_cancel(job)
        self.destroy()

    def _make_button(self, parent, text, command, **kw):
        return Action(parent, text, command, **kw)

    def _build_systems_page(self):
        page=self.pages['Системы']
        self.editors={}
        toolbar=titles(page,'Мониторинг')
        self.link_save=act(toolbar,'Сохранить ссылки',self.save_links,True,RIGHT)
        act(toolbar,'Отменить правки',self.revert_links,side=RIGHT)
        self.link_state=txt(toolbar,'',12,MUTED)
        self.link_state.pack(side=LEFT,padx=15)
        txt(page,'Один адрес на строку. Не вставляйте пароли и временные токены. Ссылки открываются в Firefox.',12,MUTED).pack(anchor='w',pady=(0,12))
        panel=pane(page)
        panel.pack(fill=BOTH,expand=True)
        panel.rowconfigure(0,weight=4,minsize=206)
        panel.rowconfigure(2,weight=3,minsize=72)
        for i,key in enumerate(CATEGORY_ORDER):
            panel.columnconfigure(i,weight=1,uniform='groups')
            cell=box(panel,padx=11,pady=10)
            cell.grid(row=0,column=i,sticky='nsew',padx=(5 if i else 0,5 if i<2 else 0))
            top=row(cell,(0,7))
            glyph=Canvas(top,width=26,height=26,bg=CARD,bd=0,highlightthickness=0)
            glyph.pack(side=LEFT,padx=(0,6))
            icon(glyph,key,13,13,SIGNAL,.94)
            txt(top,CATEGORY_INFO[key]['title'],14,INK,True).pack(side=LEFT)
            self.count_vars[key]=StringVar()
            self.status_vars[key]=StringVar()
            under=row(cell,(0,8))
            txt(under,'',12,MUTED,textvariable=self.count_vars[key]).pack(side=LEFT)
            if key=='SVBO':
                txt(under,'SVBO  /  KeePass',12,DIM).pack(side=RIGHT)
            actions=row(cell,(9,0),'bottom')
            act(actions,'Проверить',lambda k=key:self.start_checks([k]))
            act(actions,'По очереди' if key=='SVBO' else 'Открыть все',lambda k=key:self.open_category(k),side=RIGHT)
            status=txt(cell,'',12,MUTED,textvariable=self.status_vars[key])
            status.pack(side='bottom',fill=X,pady=(9,0))
            self.status_labels[key].append(status)
            frame=Frame(cell,bg='#090909',highlightthickness=1,highlightbackground='#393939')
            frame.pack(fill=BOTH,expand=True)
            w=Text(frame,wrap='none',bg='#090909',fg=INK,insertbackground=SIGNAL,
                   selectbackground='#70252b',relief='flat',bd=0,highlightthickness=0,
                   padx=9,pady=8,font=mono(13),undo=True,width=1,height=1,spacing3=5)
            for axis,side,fill in [('y',RIGHT,Y),('x','bottom',X)]:
                bar=ttk.Scrollbar(frame,orient='vertical' if axis=='y' else 'horizontal',command=getattr(w,axis+'view'))
                w.configure(**{axis+'scrollcommand':bar.set})
                bar.pack(side=side,fill=fill)
            w.pack(fill=BOTH,expand=True)
            w.bind('<FocusIn>',lambda e,p=frame:p.configure(highlightbackground=SIGNAL))
            w.bind('<FocusOut>',lambda e,p=frame:p.configure(highlightbackground='#393939'))
            w.bind('<<Modified>>',self.link_changed)
            w.bind('<Control-s>',lambda e:self.save_links() or 'break')
            self.editors[key]=w
        self.sync_editors()
        toolbar=pane(panel)
        toolbar.grid(row=1,column=0,columnspan=3,sticky='ew',pady=(14,10))
        txt(toolbar,'// ',16,SIGNAL,True).pack(side=LEFT)
        txt(toolbar,'РЕЗУЛЬТАТЫ TCP',16,INK,True).pack(side=LEFT)
        act(toolbar,'Проверить все',self.check_all_categories,True,RIGHT)
        act(toolbar,'Стоп TCP',self.stop_tcp,side=RIGHT)
        table=Frame(panel,bg=CARD)
        table.grid(row=2,column=0,columnspan=3,sticky='nsew')

        specs = [("category", "Раздел", 106), ("host", "Сервер", 163), ("port", "Порт", 62),
                 ("state", "Результат", 133), ("time", "Время", 81), ("details", "Примечание", 220)]
        tree = self.results_tree = ttk.Treeview(table, columns=[s[0] for s in specs], show="headings", height=2)
        for name, title, width in specs:
            tree.heading(name, text=title, anchor="w")
            tree.column(name, width=width, minwidth=52, stretch=name in ("host", "details"), anchor="w")
        for tag, color in (("ok", "green"), ("bad", "red")):
            tree.tag_configure(tag, foreground=COLORS[color])
        scroll = ttk.Scrollbar(table, orient=VERTICAL, command=tree.yview)
        def show_scroll(first, last):
            if float(first) <= 0 and float(last) >= 1:
                scroll.pack_forget()
            elif not scroll.winfo_manager():
                scroll.pack(side=RIGHT, fill=Y, before=tree)
            scroll.set(first, last)

        tree.configure(yscrollcommand=show_scroll)
        tree.pack(fill=BOTH, expand=True)
        self.empty_result = Label(tree, text="Запустите проверку группы или нажмите «Проверить все».",
                                  fg=MUTED, bg=CARD, font=font(13))
        self._empty_table()

    def _empty_table(self):
        self.empty_result.place(relx=.5, rely=.5, y=15, anchor="center")

    def set_status(self, text, color="muted"):
        self.footer_status.configure(text=text, fg=COLORS.get(color, color))

    def _status(self, key, text, color=MUTED):
        self.status_vars[key].set(text)
        for label in self.status_labels[key]:
            label.configure(fg=color)

    def refresh_overview(self):
        self.update_link_state()
        for key in CATEGORY_ORDER:
            if key not in self.last_checks:
                self._status(key,"Проверка TCP не запускалась" if self.links[key] else "Адреса не заданы")

    def _size_dialog(self, dialog, width, height):
        width = min(width, self.winfo_screenwidth()-32)
        height = min(height, self.winfo_screenheight()-80)
        x = max(0, min(self.winfo_screenwidth()-width-10, self.winfo_rootx()+(self.winfo_width()-width)//2))
        y = max(0, min(self.winfo_screenheight()-height-60, self.winfo_rooty()+(self.winfo_height()-height)//2))
        dialog.geometry(f"{width}x{height}+{x}+{y}")

    def open_category(self, key: str) -> None:
        """Open dashboards together or start a single supervised transaction sequence."""
        if self.exclusive():
            return
        if self.sequence_dialog is not None and self.sequence_dialog.winfo_exists():
            self.sequence_dialog.lift()
            self.sequence_dialog.focus_force()
            self.set_status("Последовательное открытие уже выполняется.", "amber")
            return

        if not self.before_use([key]):
            return
        urls = list(self.links.get(key, []))
        if not urls:
            messagebox.showinfo(APP_NAME, f"Для раздела «{CATEGORY_INFO[key]['title']}» ещё не сохранены адреса.")
            self.open_settings(key)
            return

        # Charts and NSD are informational dashboards: open every saved page
        # immediately and never invoke KeePass. SVBO keeps the supervised
        # one-at-a-time KeePass workflow below.
        if key in ("Charts", "NSD"):
            opened = 0
            failed = 0
            for raw_url in urls:
                ok, host, port, details = self._launch_saved_url(raw_url)
                if ok:
                    opened += 1
                else:
                    failed += 1
            summary = f"{CATEGORY_INFO[key]['title']}. Передано Firefox ссылок: {opened} из {len(urls)}."
            if failed:
                summary += f" Не удалось открыть: {failed}. Проверьте сохранённые адреса и Firefox."
            self.set_status(summary, "green" if failed == 0 else "amber")
            messagebox.showinfo(APP_NAME, summary)
            return


        begin_sequence(self,urls)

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

    def start_checks(self, keys: list[str]) -> None:
        if self.check_worker_active:
            self.set_status("Проверка уже выполняется. Дождитесь её завершения.", "amber")
            return
        if not self.before_use(keys):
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
        self.set_status(f"Проверка TCP. Адресов в очереди: {len(endpoints)}", "amber")
        self.results_tree.delete(*self.results_tree.get_children())
        self.empty_result.place_forget()
        for key in checked_keys:
            self.last_checks[key] = {"ok": 0, "fail": 0, "time": ""}
            self._status(key, "Идёт проверка…", COLORS["amber"])
        self.progress.place(relwidth=1, relheight=1)
        self.progress.start(14)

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
                    self.progress.stop()
                    self.progress.place_forget()
                    keys = item.get("keys", [])
                    total = int(item.get("total", 0))
                    if item.get("cancelled"):
                        for k in keys:
                            self._status(k,"Проверка остановлена",COLORS["amber"])
                        self.set_status("Проверка TCP остановлена. В таблице завершённые запросы.", "amber")
                        continue
                    failed = sum(self.last_checks[k]["fail"] for k in keys)
                    self.record("TCP",f"TCP · Доступно {total-failed}/{total}")
                    self.set_status(f"Проверено адресов: {total}   ·   Доступно по TCP: {total - failed}   ·   Ошибок: {failed}",
                                    "amber" if failed else "green")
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
                    self.results_tree.insert("", END, values=(category, host or "—", port or "—", state_text, f"{elapsed} мс", details), tags=("ok" if success else "bad",))
                current = self.last_checks.setdefault(key, {"ok": 0, "fail": 0, "time": ""})
                current["ok" if success else "fail"] += 1
                current["time"] = datetime.now().astimezone().strftime("%H:%M:%S")
                self._status(key, f"Доступно {current['ok']}  /  Ошибок {current['fail']}  /  {current['time']}",
                             COLORS["amber"] if current["fail"] else COLORS["green"])
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.poll_job = self.after(120, self._poll_event_queue)

    def stop_tcp(self):
        if self.check_worker_active:
            self.check_cancel.set()
            self.set_status("Останавливаю после текущего запроса…", "amber")

    def link_changed(self,event):
        w=event.widget
        if w.edit_modified():
            w.edit_modified(False)
            self.update_link_state()

    def dirty_links(self):
        return [k for k,w in self.editors.items() if w.get('1.0','end-1c')!='\n'.join(self.links[k])]

    def update_link_state(self):
        dirty=self.dirty_links()
        for key,w in self.editors.items():
            n=sum(bool(s.strip()) and not s.strip().startswith('#') for s in w.get('1.0','end-1c').splitlines())
            self.count_vars[key].set(f'Строк с адресами · {n}'+('   *' if key in dirty else ''))
        self.link_state.configure(text='Ошибка чтения' if self.data_error else
            'Есть правки' if dirty else ('Сохранено' if any(self.links.values()) else 'Добавьте адреса'),
            fg=SIGNAL if dirty or self.data_error else DIM)

    def sync_editors(self):
        for key,w in self.editors.items():
            replace_text(w,'\n'.join(self.links[key]),False)
            w.edit_modified(False)
            if self.data_error:
                w.configure(state='disabled')
        self.update_link_state()

    def revert_links(self):
        if self.dirty_links() and not messagebox.askyesno(APP_NAME,'Отменить правки во всех трёх списках?'):
            return
        self.sync_editors()

    def open_settings(self,initial='Charts'):
        if self.current_page!='Системы':
            self._show_page('Системы')
        self.editors[initial].focus_set()

    def before_use(self,keys):
        if self.data_error:
            self.open_settings(keys[0])
            return False
        if set(self.dirty_links()).intersection(keys):
            if not messagebox.askyesno(APP_NAME,'Есть несохранённые ссылки. Сохранить все три списка и продолжить?'):
                return False
            return self.save_links()
        return True

    def save_links(self):
        if self.check_worker_active or self.sequence_dialog:
            self.set_status('Завершите проверку TCP или последовательное открытие перед сохранением.','amber')
            return False
        if self.data_error:
            self._warn_data()
            return False
        new_links={}
        for key,w in self.editors.items():
            try:
                new_links[key]=parse_links(w.get('1.0','end-1c'))
            except LinkProblem as problem:
                n=problem.number
                self.open_settings(key)
                w.mark_set('insert',f'{n}.0')
                w.see('insert')
                w.tag_remove('sel','1.0',END)
                w.tag_add('sel',f'{n}.0',f'{n}.end')
                messagebox.showwarning(APP_NAME,f'{CATEGORY_INFO[key]["title"]}, строка {n}. {problem}')
                return False
        try:
            if self.store.load_links()!=self.links:
                messagebox.showwarning(APP_NAME,'Файл ссылок изменился вне программы. Перезапустите программу, чтобы загрузить изменения.')
                return False
            if any(self.links[k] and not new_links[k] for k in CATEGORY_ORDER):
                if not messagebox.askyesno(APP_NAME,'Один или несколько списков теперь пусты. Удалить из них сохранённые ссылки?'):
                    return False
            self.store.save_links(new_links)
        except (RuntimeError,OSError) as exc:
            messagebox.showerror(APP_NAME,f'Не удалось сохранить ссылки.\n{exc}')
            return False
        if self.links!=new_links:
            self.last_checks.clear()
            self.results_tree.delete(*self.results_tree.get_children())
            self._empty_table()
        self.links=new_links
        self.sync_editors()
        self.refresh_overview()
        self.set_status('Списки ссылок сохранены.','green')
        return True


def self_test():
    """Детерминированные проверки без профиля оператора, сети, мыши и приложений Windows."""
    results=[]
    def case(name,fn):
        try:
            if not fn():
                raise AssertionError('результат отличается от ожидаемого')
            results.append((True,name))
        except Exception as exc:
            results.append((False,f'{name} — {type(exc).__name__} {exc}'))

    def rejects(fn):
        try:
            fn()
        except (ValueError,RuntimeError):
            return True
        return False

    def fake_desktop():
        desk=Desktop.__new__(Desktop)
        waiting=[]
        desk.owner=lambda h:(13,'firefox.exe')
        desk.mini=lambda h:False
        desk.visible=desk.enabled=lambda h:True
        desk.at=lambda pt:42
        desk.root=lambda h,n:h
        desk.fore=lambda:42
        desk.monitor=lambda pt,n:True
        desk.pressed=lambda k:0
        desk.position=lambda:(-50,900)
        def record(n,events,size):
            waiting.append([(e.type,e.data.key.key if e.type else e.data.mouse.flags) for e in events])
            return n
        desk.send=record
        target=(42,(13,'firefox.exe'))
        desk.keys(target,17,49)
        desk.click(target,(-50,900))
        desk.fore=lambda:43
        wrong=rejects(lambda:desk.click(target,(-50,900)))
        desk.fore=lambda:42
        desk.at=lambda pt:44
        cover=rejects(lambda:desk.click(target,(-50,900)))
        return (wrong and cover and waiting==[[(1,17),(1,49),(1,49),(1,17)],[(0,2),(0,4)]])

    case('Девять отдельных вкладок',lambda:len(SECTIONS)==9 and len(set(SECTIONS.values()))==9)
    case('Шесть плиток быстрого запуска',lambda:list(QUICK)==list(SECTIONS)[1:7])
    case('Сохранение ссылок без повторов',lambda:parse_links('site.invalid\nhttps://site.invalid\n # x')==['https://site.invalid'])
    case('Проверка строк ссылок',lambda:rejects(lambda:parse_links('site.invalid\nftp://a.invalid')))
    case('Справка для каждой рабочей вкладки',lambda:set(QUICK)<={key for key,_,_ in CHAPTERS})
    case('Все переходы из инструкции ведут на вкладки',lambda:all(key in SECTIONS and title and body.strip() for key,title,body in CHAPTERS))
    case('Поиск по тексту инструкции',lambda:bool(guide_hits('диспенсер')) and bool(guide_hits('keepass')))
    case('Красное свечение при клике',lambda:LivingEye.flash(-.1)==LivingEye.flash(1.1)==0 and
         LivingEye.flash(.095)>.99 and LivingEye.flash(.095)>LivingEye.flash(.45)>LivingEye.flash(.8)>0)
    case('Оттенки радужки и блика',lambda:all(len(p)==256 for p in LivingEye.colors(1))
         and LivingEye.colors(1)[0][82]>LivingEye.colors(0)[0][82] and LivingEye.colors(1)[0][0]==9)
    case('Названия и каталоги MC и VISA',lambda:list(CHECK_TITLES)==list(RULES)
         and RULES['1118'][0]==RULES['IPM'][0]+'/1118' and RULES['BASE2'][0].endswith('VISA/Output/BASE2'))
    case('Отдельная инструкция по аудиту',lambda:any(k=='files' and t=='Лист аудита' and 'Unsuccessful' in body for k,t,body in CHAPTERS))
    case('URL с портом',lambda:endpoint_from_url('test.invalid:8443/path')==('test.invalid',8443))
    case('HTTPS по умолчанию',lambda:normalize_url('test.invalid')=='https://test.invalid')
    case('IPv6',lambda:endpoint_from_url('http://[::1]/')==('::1',80))
    case('Отказ для неподходящих URL',lambda:all(rejects(lambda:normalize_url(v))
         for v in ('ftp://localhost','https://a:b@example.invalid','https://host:0','aa bb','https://host:70000')))
    case('23 группы SmartVista',lambda:len(set(GROUPS))==len(GROUPS)==23)
    case('Форматы BYN',lambda:all(money(s)=='1234.56' for s in ("1'234.56",'1 234,56 BYN','1\u00a0234.56')))
    case('Нулевой остаток',lambda:money('00,00')==money('0.00')=='0.00')
    case('Неясная сумма не равна нулю',lambda:all(not money(s) for s in ('','0','—','10 20.00','1.00 2.00')))
    def reasons():
        hits,unknown=analyse(GROUPS[0],{'ATM001':'0,00','ATM002':'','ATM003':'5.00'},['ATM001'],set())
        return len(hits)==1 and ' + ' in hits[0][2] and unknown==1
    case('Две причины для одного TID',reasons)
    case('Расхождение выборок',lambda:rejects(lambda:analyse(GROUPS[0],{},['ATM1'],set())))
    case('Повтор TID исключён',lambda:all(len(row[1])==0 and len(row[4])==1 for row in
         reconcile([(g,{'ATM1':'0.00'},[],'') for g in GROUPS[:2]])))
    case('Открыт и закрыт',lambda:is_open('Открыт') and not is_open('Закрыт'))
    case('Письма · 8 плановых и 7 срочных',lambda:len(PLANNED)==8 and len(URGENT)==7 and
         all('{DATE}' in v and '\n' not in k for k,v in (PLANNED|URGENT).items()))
    case('Дата високосного года',lambda:russian(date(2028,2,29))=='29 февраля 2028 года')
    case('Audit без ошибок',lambda:audit_rows('Unsuccessful<table><tr><th>Title</th></tr></table>')==[])
    case('Audit с данными на кириллице',lambda:audit_rows('Unsuccessful<table><tr><td>Сбой</td></tr></table>')==['Сбой'])
    case('Неполный HTML',lambda:rejects(lambda:audit_rows('Unsuccessful<table>')))
    case('Научная запись Excel',lambda:digits('4.01235E+05')=='401235')
    case('Ведущие нули',lambda:digits('000123.0')=='000123')
    case('Двоичные строки XLS',lambda:list(biff_strings([b'\x04\x00\x00AB',b'\x01'+'ВГ'.encode('utf-16le')],1))==['ABВГ'])
    case('Размер INPUT',lambda:C.sizeof(Input)==(40 if C.sizeof(P)==8 else 28))
    case('Обработка клавиш, перекрытия и потери фокуса на модели окна',fake_desktop)
    case('Координаты старого профиля',lambda:clean_tabs({'Tabs':[dict(Tab=3,Enabled=True,X=-320,Y=500)]})[0][3]==(True,'-320','500'))
    case('Веки закрываются и открываются',lambda:LivingEye.aperture(.08)==0 and LivingEye.aperture(.3)==1)
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        store=LocalStore(base)
        def icon_test():
            frames=icon_frames(EYE_ICO)
            return tuple(frames)==ICON_SIZES and all(png.endswith(b'IEND\xaeB\x60\x82') for png in frames.values())
        case('Значок глаза для 12 размеров',icon_test)
        def local_ico():
            script=base/'Тест программы.py'
            fallback=link_icon(script,base/'Локально')
            included=base/'Glaz_Boga.ico'
            included.write_bytes(EYE_ICO)
            return (fallback.read_bytes()==EYE_ICO and link_icon(script,base/'Локально')==included)
        case('Значок из архива и из отдельного файла',local_ico)
        def shortcut_test():
            here=base/'Папка с пробелами'
            here.mkdir()
            src=here/'Глаз Бога.py'
            cli=here/'python.exe'
            ico=here/'Глаз.ico'
            before=shortcut_params(src,cli,ico)
            gui=here/'pythonw.exe'
            gui.touch()
            return before[0]==str(cli) and shortcut_params(src,cli,ico)==(
                str(gui),f'-I -X utf8 "{src}"',str(here),str(ico))
        case('Пути ярлыка с пробелами и кириллицей',shortcut_test)
        def protect_link():
            # Проверка логики замены на тестовых данных во временной папке.
            place=base/'Черновики'
            place.mkdir()
            path=place/(APP_NAME+'.lnk')
            path.write_bytes(b'old')
            result=put_shortcut(place,lambda p:p.touch(),lambda p:False)
            return result is None and path.read_bytes()==b'old'
        case('Сохранение прежнего ярлыка при отмене',protect_link)
        def incident_test():
            book=IncidentBook(base)
            rows=[('G','ATM00001','Две причины'),('G','ATM00002','Ноль')]
            try:
                if book.add(rows+rows)!=2 or book.add(rows)!=0:return False
                book.register(1,'ABC-1')
                if not rejects(lambda:book.register(2,'abc-1')):return False
                if not rejects(lambda:book.archive(2)):return False
                book.archive(1)
                if book.add(rows)!=1:return False
            finally:
                book.close()
            book=IncidentBook(base)
            try:return len(book.items())==2 and book.items(True)[0]['ref']=='ABC-1'
            finally:book.close()
        case('Очередь, архив и повторное открытие базы',incident_test)
        mock=[('G','ATM00001','A + B')]
        case('Один черновик при двух причинах',lambda:confirmed_rows(mock,'atm00001\nATM00001')==mock)
        case('Отклонение отсутствующих TID',lambda:rejects(lambda:confirmed_rows(mock,'ATM00001\nATM00003')))
        case('Отклонение неоднозначных TID',lambda:rejects(lambda:confirmed_rows(mock+mock,'ATM00001')))
        case('Поля NSD для 23 групп',lambda:all(nsd_fields(dict(tid='ATM00123',grp=g,reason='Dispenser Down'))==('00123',g.split()[0][2:],'Неисправность диспенсера') for g in GROUPS))
        case('NSD две причины',lambda:nsd_fields(dict(tid='ATM00005',grp='BR795 WIN RCY',reason='Dispenser Down + BYN 0.00 (нет денег)'))==('00005','795','Неисправность диспенсера + Нет денег'))
        def profiles():
            atomic_write_json(store.links_path,dict(Charts='site.invalid',NSD=['test.invalid','https://test.invalid']))
            initial=store.load_links()
            store.save_links(initial)
            return initial==dict(Charts=['https://site.invalid'],SVBO=[],NSD=['https://test.invalid']) and store.load_links()==initial
        case('Совместимость links.json',profiles)
        def bad_profile():
            store.links_path.write_text('{',encoding='utf-8')
            return rejects(store.load_links) and store.links_path.read_text()=='{'
        case('Повреждённые настройки не затёрты',bad_profile)
        def folders():
            for sub,_,_ in RULES.values():
                (base/sub).mkdir(parents=True,exist_ok=True)
            test_day=date.today()
            (base/RULES['IPM'][0]/'MCI.AR.R111.P.E00086034.test').touch()
            (base/RULES['BASE2'][0]/'CTFt.VI0').touch()
            (base/RULES['1118'][0]/'file.txt').touch()
            (base/RULES['Audit'][0]/f'audit-{test_day}.html').write_bytes(
                'Unsuccessful<table><tr><td>Ошибка</td></tr></table>'.encode('cp1251'))
            log,problems=inspect_files(base,test_day,list(RULES),threading.Event())
            return len(problems)==4 and any('Ошибка' in s for _,s in log)
        case('IPM, 1118, Audit и BASE2',folders)
        def audit_list():
            d=base/'Отчёты с пробелами'
            sub=d/RULES['Audit'][0]
            sub.mkdir(parents=True,exist_ok=True)
            samples=['Unsuccessful<table><tr><th>Тема</th></tr></table>',
                     'Unsuccessful<table><tr><td>Ошибка</td></tr><tr><td>Вторая</td></tr></table>',
                     '<html>Другой документ</html>']
            for i,body in enumerate(samples):
                (sub/f'audit-{i} тест.html').write_text(body,encoding='utf-8-sig')
            (sub/'other.html').write_text('Не отчёт',encoding='utf-8-sig')
            reports=[]
            info={}
            log,problems=inspect_files(d,date.today(),['Audit'],threading.Event(),reports,info)
            return [r[2] for r in reports]==[0,2,None] and len(problems)==2 and info['Audit'][1]==SIGNAL
        case('Лист аудита с тремя исходами',audit_list)
        def local_url():
            p=base/'audit-отчёт #1.html'
            p.write_text('<html></html>')
            url=audit_target(p)
            return url.startswith('file:') and '%23' in url and '%20' in url and rejects(lambda:audit_target(base/'other.html'))
        case('Адрес HTML-отчёта для браузера',local_url)
        def cancel_check():
            stop=threading.Event()
            stop.set()
            found=[]
            return inspect_files(base,date.today(),list(RULES),stop,found)==([],[]) and not found
        case('Отмена чтения каталогов',cancel_check)
        def no_audit():
            d=base/'empty'
            (d/RULES['Audit'][0]).mkdir(parents=True,exist_ok=True)
            summary={}
            log,issues=inspect_files(d,date.today(),['Audit','1118'],threading.Event(),[],summary)
            return summary['Audit'][1]==SIGNAL and summary['1118'][1]==DIM and not issues
        case('Отсутствуют отчёты и папка 1118',no_audit)
        def xlsx():
            file=base/'test.xlsx'
            with zipfile.ZipFile(file,'w') as z:
                z.writestr('xl/workbook.xml','<workbook xmlns="urn:x" xmlns:r="urn:r"><sheets><sheet name="Test" r:id="r1"/></sheets></workbook>')
                z.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Type="x/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
                z.writestr('xl/sharedStrings.xml','<sst xmlns="urn:x"><si><t>Тест</t></si></sst>')
                z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="urn:x"><sheetData><row r="2"><c r="A2" t="s"><v>0</v></c><c r="B2"><v>4567</v></c><c r="C2"><v>4567</v></c></row></sheetData></worksheet>')
            return load_base(file)[0]==[(45670000,45679999,'Тест','Test')]
        case('XLSX без Excel',xlsx)
        def index():
            file=base/'dom.csv'
            file.write_text('Общий;4000;4999\n;5000;5001\n\n;5500;5500\nБанк;40001234;40001239',encoding='utf-8-sig')
            tok=base/'tok.csv'
            tok.write_text('40001234;900000\n40001234;900000\n41000000;900001\n42000000;900001',encoding='utf-8')
            return BinIndex(load_base(file)[0],load_base(tok,True)[0])
        case('Пересечение BIN',lambda:index().search('40001235')[0][1]=='Банк' and len(index().search('40001235')[1])==2)
        case('Граница диапазона',lambda:index().search('40001240')[0][1]=='Общий')
        case('Многострочный банк и пустая строка',lambda:index().search('5000')[0][1]=='Общий' and
             index().search('5500')[0][1]=='(не указан)')
        case('Поиск Token_BIN по префиксу',lambda:index().search('90000012')[0][1]=='Банк')
        case('Конфликт TOKN',lambda:index().search('900001')[0][1]=='Конфликт TOKN')
        case('Обратный поиск TOKN',lambda:'900000' in index().search('40001234')[0][4])
        case('Маскирование строки',lambda:index().search('4000123456789012')[0][0]=='40001234…')
    case('Порог 801 не включителен',lambda:not demo_801([10]*10,100))
    case('Учебный 801 за пять минут',lambda:demo_801([5,7,8,12,15,18,14,11,9,13],100))
    case('Не принимать неполную выборку 801',lambda:rejects(lambda:demo_801([12]*9,100)))
    case('Отказ при отрицательных данных',lambda:rejects(lambda:demo_801([-1]*10,100)))
    case('Ограничение интервала повтора',lambda:rejects(lambda:rule_values([100,0,True,True])))
    case('Проверка формата переключателя',lambda:rejects(lambda:rule_values([100,15,True,1])))
    with tempfile.TemporaryDirectory() as td:
        journal=ResponseStore(Path(td))
        try:
            case('Права владельца при запуске отсутствуют',lambda:rejects(lambda:journal.policy('backup')))
            case('История входов закрыта',lambda:rejects(journal.audit))
            ref=journal.add('801','Учебный','Проверка')
            case('Группировка одинаковых тревог',lambda:bool(ref and journal.add('801','Учебный','Проверка') is None))
            journal.mark(ref)
            case('Принял сохраняет активное событие',lambda:len(journal.entries())==1 and journal.get(ref)['ack'])
            journal.mark(ref,True)
            case('Завершённая запись в журнале',lambda:not journal.entries() and len(journal.entries(True))==1)
            case('После восстановления возможна новая тревога',lambda:journal.add('801','Учебный','Проверка')!=ref)
            start=datetime(2027,1,10,7,9,59)
            audit=start.replace(hour=8,minute=50,second=0)
            case('Напоминания выключены при первом открытии',lambda:not journal.schedule(start,audit))
            with journal.db:journal.db.execute('UPDATE owner SET rules=?',(json.dumps([100,30,True,True]),))
            case('Две задачи в 07:10, до 08:50 нет Audit',lambda:len(journal.schedule(start,audit-timedelta(seconds=1)))==2)
            case('Одна запись в 08:50 даже после повтора',lambda:len(journal.schedule(start,audit))==1 and not journal.schedule(start,audit))
            case('VISA в 10:10',lambda:len(journal.schedule(audit,audit.replace(hour=10,minute=10)))==1)
        finally:journal.close()
    case('Ограничение плиток',lambda:rejects(lambda:validate_picks(list(PICKS))))
    case('Нет пустого запуска',lambda:rejects(lambda:validate_picks([])))
    case('Повторяющиеся плитки',lambda:rejects(lambda:validate_picks(['card','card'])))
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)
        c=contact_db(root)
        try:
            a=root/'check.csv'
            a.write_text('ФИО;Телефон;ПТК\nПример;00123;Тест\nПример;00123;Тест',encoding='utf-8-sig')
            rows,n=parse_directory(a)
            case('Импорт CSV с ведущими нулями',lambda:n==1 and rows[0][1]=='00123' and rows[0][3]=='Тест')
            case('Повторный импорт',lambda:add_people(c,rows)==1 and add_people(c,rows)==0)
            a.unlink()
            case('Исходный файл удалён, запись осталась',lambda:c.execute('SELECT count(*) FROM directory').fetchone()[0]==1)
            b=root/'obsidian.md'
            b.write_text('| Телефон | Контакт | Банк |\n|---|---|---|\n| 00123 | Тест | Пример |',encoding='utf8')
            case('Таблица Obsidian',lambda:parse_directory(b)[0][0][:3]==('Тест','00123','Пример'))
            atomic_write_json(a.with_suffix('.json'),{'type':'glaz.contacts.1','rows':rows})
            case('Повторное чтение копии',lambda:parse_directory(a.with_suffix('.json'))[0]==rows)
        finally:c.close()
        s=ResponseStore(root)
        try:
            case('Плитки закрыты без входа',lambda:rejects(lambda:save_keys(s,['response'])))
            s.add('EX','Пример','Учебный')
            case('Смена без учебных тревог',lambda:not shift_rows(s.db) and desk_snapshot(s)[2][1]==0)
            with s.db:
                s.db.execute("INSERT INTO timeline(ts,kind,body) VALUES('2020-01-01 22:00:00','start','Начало')")
                s.db.execute("INSERT INTO timeline(ts,kind,body) VALUES('2020-01-02 05:00:00','note','Передача')")
            case('Ночная смена через полночь',lambda:period(s.db)[0] and len(shift_rows(s.db))==2)
            with s.db:s.db.execute("INSERT INTO timeline(ts,kind,body) VALUES('2020-01-02 09:00:00','end','Конец')")
            case('Выгрузка предыдущей смены',lambda:not period(s.db)[0] and 'Передача' in shift_text(shift_rows(s.db,True)))
        finally:s.close()
    def atm_history():
        return [(group,{f'ATM{7000+i}':'12.34'},[],'') for i,group in enumerate(GROUPS)]
    def atm_row(i,**kw):
        row=dict(g=GROUPS[i],opened={f'ATM{7000+i}':'12.34'},down=[],issue='')
        row.update(kw)
        return row
    def retry_second():
        full=atm_history()
        failed=merge_atm_result(full,atm_row(1,opened={},issue='BYN'))
        return scan_pending(failed)==[GROUPS[1]] and merge_atm_result(failed,atm_row(1))==full
    case('ATM · порядок группы 2',lambda:GROUPS[1]=='BR100 NCR' and scan_pending(atm_history()[:1])==list(GROUPS[1:]))
    case('ATM · ошибка во второй группе и продолжение',retry_second)
    case('ATM · завершённый проход',lambda:not scan_pending(atm_history()))
    case('ATM · обе группы конфликта',lambda:scan_pending(merge_atm_result(atm_history(),atm_row(1,opened={'ATM7000':'0.00'})))==list(GROUPS[:2]))
    case('ATM · повтор без читаемой суммы',lambda:scan_pending(merge_atm_result(atm_history(),atm_row(1,opened={'ATM7001':''})))==[GROUPS[1]])
    case('ATM · частично проверенная группа',lambda:scan_pending(merge_atm_result(atm_history(),atm_row(1,issue='Диспенсер')))==[GROUPS[1]])
    case('ATM · подтверждённая пустая выдача',lambda:not scan_pending(merge_atm_result(atm_history(),atm_row(1,opened={}))))
    case('ATM · несогласованный диспенсер',lambda:rejects(lambda:merge_atm_result([],atm_row(1,down=['ATM7002']))))

    passed=sum(int(v) for v,_ in results)
    lines=[('OK   ' if v else 'FAIL ')+s for v,s in results]
    lines.append(f'\nПройдено {passed} из {len(results)}. Внешние приложения не тестировались.')
    return '\n'.join(lines),passed==len(results)


def run():
    if '--self-test' in sys.argv:
        report,ok=self_test()
        print(report)
        return 0 if ok else 1
    if os.name=='nt':
        try:
            native(C.WinDLL('shell32'),'SetCurrentProcessExplicitAppUserModelID',I,C.c_wchar_p)(APP_ID)
        except (AttributeError,OSError):
            pass
        try:
            if not C.windll.user32.SetProcessDpiAwarenessContext(P(-4)):
                C.windll.user32.SetProcessDPIAware()
        except (AttributeError,OSError):
            C.windll.user32.SetProcessDPIAware()
    try:
        if '--create-shortcut' in sys.argv:
            root=Tk()
            root.withdraw()
            try:
                install_eye(root)
                return create_shortcut(root)
            finally:
                root.destroy()
        app=GlazBoga()
        app.mainloop()
        return 0
    except Exception as exc:
        import traceback
        traceback.print_exc()
        if os.name=='nt':
            C.windll.user32.MessageBoxW(None,f'Ошибка запуска. {exc}',APP_NAME,16)
        return 1


EYE_ICO=base64.b64decode(b"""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
H2Ke3r7eHlN16nb2iA3/ziF6QQx7XJCQYG+/ji73xR1hbndXJxUfIMfeXVV1hrNjlz8bwsLi3pz/31vy79wLbVVQZQLqBcUhgUldOqrAFnQHoQ
+SbKsijPas46yqz0SZTrFNwCJqTct3kNZRnl4vp1OqEiPZOTymc/zaY/81PMd3fD0KCcPnuWYm0VyTIuX70iWihXL14SFacriwty5swZth69j/
NrLfKhQXnxO99hZcMYd1eXmdaCS5IzrcqbqEwjMoFqP8gy8M1qPBsEelX5Jc25SvmswKPOcVObcrMouI4yrgX/EGUKlVlU74IsiNMVKbiuKjdQ
JrRghpz/VXPeQrlJWeTkAspEhezOVnO+jLJa5IyPjMo7S/Oye8NGXcmbXLp4VvqGBrly7aq2Wi25MzOl12/dkLPnzqg6OHv2NIUTTpw6wdLSkp
w6/TbzS/PcuHFNrty4psutJu9cushyc5Xb43dpdDX4/Je/JIsry7K0vMLE3Tu8+sarTM/NcOHqdZmYnpKNmzbJnakpOTF+R6aaTc36eukHeooi
pMtGax2NsyOx/JT5sjEV3oNnI7a12F5E2eZaNbcQMuercmES8HkQ9AYwoeT/cJC+lVVWagoAwYkr9zSUH0HkIdCWVPk3dgMzDCUJZQaL7wVfjf
UP97nq0I7Z7qv29MsKPLbibgNfY7/MMhvCySAwRy5nskLO5C2eeOA4Dx07Ln/ij/1x+kZGWb9tB+uG13Hg4AG5c+eODvQPyK3rt9mzfx+zE5Oc
P3NG73/kMfnyF74oTz76KKfeOcV9R4+xMDfPrh17uH79GseOHufKlSuMrlsv27btYMvYel2cX2B0dJ2sNVs6MjoqLzz/PHt37OJz//Sf8Nhjjz
A4OCA////6b+gaHJSra2v6pygTkA6LcAblQLUF9xFx9AMPiOOwczQUrqH04/giue5yjrs4hhRWVeVhYFQy9gwN6fmZGVn6wY/zgZ/5OW5v2owO
9JfBmSLnzsQEjSyTXFXEORYXl9i1exc3r18vYzvOCc0ms9PTcvTJxxl/8024fJn+nh5ZaDWlC5UrqFygTO5xwCZEplG+DvxhYBRlCeUk5ePHPk
CDRZBBVK+K45KqXK3iNY8gjJHJB6ShK5rLPi3kkig7cfwuOWuV4O+irKv4GOXDSR9F2EhZFGUWoR+RIUSWVlfoGRrhXz7/XdnS0ysPPPYkz7/0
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
f2aL66LH2D/Zx755Q0Gk5WVpZpNZuMrB+TidkpZpeWmF1aZI2Wdg8PMTc1ydriIosz05I50WaryeL0pM7cvKGDwyMMDQ9ra21NLl+9yuBQvwwO
9rGwMMvtm9f08uVLeu36VRaX5phdmGV1ZVn/8z/yh2Xv3j36xtyMnO8SmWwIA8AITnsQKZPblEZIe0fLupWipSzZtOGOdTZ8hlE94G8DjEFXIK
LqtX71qlKBG6gUvkzRjwP3S5UKbDqscg5K78A8ZSec4ffVVPxJPuPrh8Mj1Xl9BiiftrNMIVdcLqdWllludMtPfPQjsn7dOhlfXpbnvvsdVqcm
efnsOTmwZwcvvfWW3L19m+dffpmi1eR//5s/x/bDh/ndr3yZu3duy6//xq9J/+AgX3/2W7K8tCRvnnmH82dO09JCxicnZGpmklvjd+Xa9as6OT
crr738olybmGBydprXT7xFjxNeeOFZaXQ5+dJXvypF0dJvfOdZydfW+MKXvoQur/C5//NXZWRkWO5Mzsg/++Vf4e70NKN5wcbqcVxnS8jLW5Wy
fIZCxlG+WrTkGjlfKXKuaCHPUVCgvKYtnMLXtZBlVJ7RgiGFl1aW6MHJC1/7ClvXDekrk5PyynefZePmzbz26qvMzE7z9okTsm37Nvmd3/6CNL
Iu+e5z39VWq8kLL7wgdycm5Fd/9VflV37ll3nuuee1u6shC4uLNmirxmP04RtdU5UFEbqlDPI964RVRZZUeVtbPKvK/ZT18wYFbgjyJqo/T8FJ
Lct7daOMIBwAFhBZEtFzWpALcomywvEFVC6Tc1EKzqF8gRbf0JwL2uKfVZWOy10CyBF5i/IJSZq3GC8KmZufZ6S3h1feepPhTZt5++wZmZmd4Y
UXn5MT585w4eIZefnkCe3r75FbU7MyOT/LzbsTPPfSiwwNDvPmm29w/33HuHvnFtLbzTe/+XXuXr3KmcuXWFhZ4dlvf1taS0t88atfZWVljbfP
nWHi7l358je+qrdu3pTpuVlu3r7FydNn6Rsa5uzZs6g4nn31dR0dGZVTb7/Dsb37pOWcPH7suL588gTjRUsyJzgtH6qaVUlBtWN3IZnOJwZVZj
bsEvgU5JqXXiF7mw0I1aGbBsqUwM/3Ss9yq1irVwQqAn6QUPYc+/Jug1EsYb9CiHv7Uof+tjxX+Uw96EVURZgZ6OWmK7d4/sZf/MsUecHHPvIB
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""")


if __name__=='__main__':
    mp.freeze_support()
    sys.exit(run())

