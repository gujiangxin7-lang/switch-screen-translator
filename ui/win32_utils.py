"""Windows native Win32 helpers: DPI, click-through, capture-exclusion, window tracking, hotkeys."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from typing import List, Optional, Tuple

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.windll.kernel32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000

VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79
VK_F11 = 0x7A


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    rect: Tuple[int, int, int, int]  # (x, y, w, h) in physical screen pixels


def enable_per_monitor_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match across mss and Win32 APIs."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass


def configure_overlay_hwnd(hwnd: int, exclude_from_capture: bool = True) -> bool:
    """Apply click-through, topmost, non-activating styles and capture-exclusion affinity."""
    if not hwnd:
        return False
    try:
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    except Exception:
        pass
    return set_exclude_from_capture(hwnd, exclude_from_capture)


def set_exclude_from_capture(hwnd: int, exclude: bool) -> bool:
    """Hide a window from screen capture (mss/DXGI/BitBlt) while keeping it visible on monitor."""
    if not hwnd:
        return False
    try:
        affinity = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        return bool(user32.SetWindowDisplayAffinity(hwnd, affinity))
    except Exception:
        return False


def get_foreground_hwnd() -> int:
    """Return HWND of the currently active foreground window (0 if unavailable)."""
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def get_virtual_screen_rect() -> Tuple[int, int, int, int]:
    """Return full virtual desktop bounding rect (x, y, w, h) in physical pixels."""
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return (int(x), int(y), int(w), int(h))


def get_window_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
    """Return physical (x, y, w, h) of a window, or None if invalid/minimized."""
    if not hwnd or not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
        return None
    if user32.IsIconic(hwnd):
        return None

    rect = RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        ctypes.c_uint(DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if hr != 0:
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None

    w = rect.right - rect.left
    h = rect.bottom - rect.top
    if w < 50 or h < 50:
        return None
    return (int(rect.left), int(rect.top), int(w), int(h))


def list_visible_windows(exclude_current_pid: bool = True) -> List[WindowInfo]:
    """List visible top-level desktop windows suitable for Switch capture targeting."""
    results: List[WindowInfo] = []
    current_pid = kernel32.GetCurrentProcessId() if exclude_current_pid else -1

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True

        # Skip cloaked UWP background windows
        cloaked = ctypes.c_int(0)
        dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            ctypes.c_uint(DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        if cloaked.value:
            return True

        if exclude_current_pid:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == current_pid:
                return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True

        rect = get_window_rect(hwnd)
        if rect is None:
            return True

        results.append(WindowInfo(hwnd=int(hwnd), title=title, rect=rect))
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    return results


def register_global_hotkey(hwnd: int, hotkey_id: int, vk: int, modifiers: int = MOD_NOREPEAT) -> bool:
    try:
        return bool(user32.RegisterHotKey(hwnd, hotkey_id, modifiers, vk))
    except Exception:
        return False


def unregister_global_hotkey(hwnd: int, hotkey_id: int) -> None:
    try:
        user32.UnregisterHotKey(hwnd, hotkey_id)
    except Exception:
        pass
