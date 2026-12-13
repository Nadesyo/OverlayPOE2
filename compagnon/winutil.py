"""Windows : raccourcis globaux (RegisterHotKey), fenêtre « clic à travers », fenêtre au premier plan.

Aucune lecture de la mémoire du jeu, aucun envoi de touches : conforme aux règles de GGG.
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
psapi = ctypes.WinDLL("psapi")

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WM_HOTKEY = 0x0312
MOD = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000

user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]


def _vk(key: str) -> int:
    k = key.upper()
    if k.startswith("F") and k[1:].isdigit():
        return 0x6F + int(k[1:])  # F1 = 0x70
    if len(k) == 1 and (k.isalnum()):
        return ord(k)
    return {"PAGEUP": 0x21, "PAGEDOWN": 0x22, "HOME": 0x24, "END": 0x23, "INSERT": 0x2D,
            "PAUSE": 0x13, "SCROLLLOCK": 0x91, "NUMPAD+": 0x6B, "NUMPAD-": 0x6D}.get(k, 0)


def parse_hotkey(spec: str) -> tuple[int, int]:
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    mods = 0
    for p in parts[:-1]:
        mods |= MOD.get(p, 0)
    return mods, _vk(parts[-1]) if parts else 0


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self.handlers: dict[int, Callable[[], None]] = {}
        self.next_id = 0xB000

    def register(self, spec: str, handler: Callable[[], None]) -> bool:
        mods, vk = parse_hotkey(spec)
        if not vk:
            return False
        hid = self.next_id
        self.next_id += 1
        if not user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
            return False
        self.handlers[hid] = handler
        return True

    def unregister_all(self) -> None:
        for hid in self.handlers:
            user32.UnregisterHotKey(None, hid)
        self.handlers.clear()

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.handlers:
                self.handlers[msg.wParam]()
                return True, 0
        return False, 0


def set_click_through(hwnd: int, enabled: bool) -> None:
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
    if enabled:
        style |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    else:
        style &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def set_transparent(hwnd: int, transparent: bool) -> None:
    """Change seulement le « clic à travers » ; la fenêtre reste non activable (le jeu garde le focus)."""
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    style = style | WS_EX_TRANSPARENT if transparent else style & ~WS_EX_TRANSPARENT
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def foreground_exe() -> str:
    """Nom de l'exécutable de la fenêtre au premier plan (ex. 'pathofexilesteam.exe')."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return "self"
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(h)
    return ""


def game_in_front() -> bool:
    exe = foreground_exe()
    return exe == "self" or exe.startswith("pathofexile")
