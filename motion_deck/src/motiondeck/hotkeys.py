"""Windows global hotkeys using RegisterHotKey, never a keyboard logger."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import sys
import threading
from typing import Callable

MODIFIERS = {"ALT": 0x0001, "CTRL": 0x0002, "SHIFT": 0x0004, "WIN": 0x0008}
NAMED_KEYS = {
    "SPACE": 0x20, "TAB": 0x09, "ENTER": 0x0D, "ESC": 0x1B,
    "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
    "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22,
}
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


@dataclass(frozen=True)
class HotkeyChord:
    modifiers: int
    key: int
    display: str


def parse_hotkey(value: str) -> HotkeyChord:
    parts = [part.strip().upper() for part in str(value).split("+") if part.strip()]
    if len(parts) < 2:
        raise ValueError("a global hotkey must include a modifier and one key")
    modifiers = 0
    keys: list[str] = []
    normalized: list[str] = []
    for part in parts:
        alias = {"CONTROL": "CTRL", "WINDOWS": "WIN", "ESCAPE": "ESC"}.get(part, part)
        if alias in MODIFIERS:
            modifiers |= MODIFIERS[alias]
            if alias not in normalized:
                normalized.append(alias)
        else:
            keys.append(alias)
    if modifiers == 0 or len(keys) != 1:
        raise ValueError("a hotkey needs at least one modifier and exactly one key")
    name = keys[0]
    if len(name) == 1 and name.isalnum():
        key = ord(name)
    elif name.startswith("F") and name[1:].isdigit() and 1 <= int(name[1:]) <= 24:
        key = 0x70 + int(name[1:]) - 1
    elif name in NAMED_KEYS:
        key = NAMED_KEYS[name]
    else:
        raise ValueError(f"unsupported hotkey key: {name}")
    return HotkeyChord(modifiers, key, "+".join([*normalized, name]))


class GlobalHotkeyManager:
    def __init__(self, loop: asyncio.AbstractEventLoop | None = None):
        self.loop = loop
        self._bindings: dict[int, tuple[HotkeyChord, Callable[[], None]]] = {}
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._error: Exception | None = None

    def add(self, identifier: int, chord: str, callback: Callable[[], None]) -> None:
        if identifier <= 0:
            raise ValueError("hotkey identifier must be positive")
        parsed = parse_hotkey(chord)
        if any(item[0] == parsed for item in self._bindings.values()):
            raise ValueError(f"duplicate global hotkey: {parsed.display}")
        self._bindings[identifier] = (parsed, callback)

    def start(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("global hotkeys are supported on Windows only")
        if self._thread and self._thread.is_alive():
            return
        self.loop = self.loop or asyncio.get_running_loop()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="motiondeck-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        if self._error:
            raise self._error
        if not self._ready.is_set():
            raise RuntimeError("global hotkey thread did not start")

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        registered: list[int] = []
        try:
            for identifier, (chord, _callback) in self._bindings.items():
                if not user32.RegisterHotKey(None, identifier, chord.modifiers, chord.key):
                    raise RuntimeError(f"global hotkey is unavailable: {chord.display}")
                registered.append(identifier)
            self._ready.set()
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == WM_HOTKEY and int(message.wParam) in self._bindings:
                    callback = self._bindings[int(message.wParam)][1]
                    if self.loop:
                        self.loop.call_soon_threadsafe(callback)
        except Exception as exc:
            self._error = exc
            self._ready.set()
        finally:
            for identifier in registered:
                user32.UnregisterHotKey(None, identifier)

    def close(self) -> None:
        if self._thread_id and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout=2.0)
        self._thread = None
        self._thread_id = None
