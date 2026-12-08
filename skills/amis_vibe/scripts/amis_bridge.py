"""Local interactive middleware bridge & floating Edge App host for amis_vibe.

Runs a lightweight stdlib HTTP + SSE server on 127.0.0.1 that connects:
- AI coding agents / Python scripts (`POST /api/interact`, `GET /api/inbox`)
- Floating toolbar Web UI (`msedge.exe --app=...` kept TOPMOST via Win32 ctypes)
- Native UIA/MSAA hook & highlight overlay engine (`amis_ctl.exe`)
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from urllib.parse import parse_qs, urlparse


PALETTE: List[tuple[str, str]] = [
    ("red", "빨강"),
    ("blue", "파랑"),
    ("green", "초록"),
    ("orange", "주황"),
    ("purple", "보라"),
]
COLOR_LABELS: Dict[str, str] = dict(PALETTE)
COLOR_LABELS.update({"cyan": "하늘", "yellow": "노랑"})


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_local_dir() -> Path:
    env = os.environ.get("AMIS_RPA_LOCAL_DIR")
    return Path(env) if env else (Path.home() / ".amis_rpa" / "local")


def resolve_ctl_cmd(explicit: Optional[Sequence[str]] = None) -> List[str]:
    if explicit:
        items = list(explicit)
        if len(items) == 1 and str(items[0]).lower().endswith(".py"):
            return [sys.executable, str(items[0])]
        return items
    env_ctl = os.environ.get("AMIS_CTL_PATH")
    if env_ctl:
        p = Path(env_ctl)
        if p.suffix.lower() == ".py":
            return [sys.executable, str(p)]
        return [str(p)]
    bundled = Path(__file__).resolve().parent / "bin" / "amis_ctl.exe"
    if bundled.is_file():
        return [str(bundled)]
    which = shutil.which("amis_ctl.exe")
    if which:
        return [which]
    return [str(bundled)]


def find_edge_exe() -> Optional[str]:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return shutil.which("msedge.exe")


def copy_text_to_clipboard(text: str) -> bool:
    if os.name != "nt" or not text:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    GMEM_MOVEABLE = 0x0002
    CF_UNICODETEXT = 13

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]

    data = (text + "\0").encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not hmem:
        return False
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        return False
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(hmem)

    for _ in range(3):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                if user32.SetClipboardData(CF_UNICODETEXT, hmem):
                    return True
            finally:
                user32.CloseClipboard()
            break
        time.sleep(0.03)
    kernel32.GlobalFree(hmem)
    return False


def get_work_area() -> tuple[int, int, int, int]:
    if os.name != "nt":
        return (0, 0, 1280, 720)
    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 1280, 720)


def build_edge_app_args(edge_exe: str, url: str, profile_dir: Path, w: int, h: int, x: int, y: int) -> List[str]:
    """Build Edge `--app` launch flags with component-update/background-networking disabled."""
    return [
        edge_exe,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-component-update",
        "--disable-background-networking",
        "--no-pings",
        "--disable-sync",
        "--disable-extensions",
        f"--window-size={w},{h}",
        f"--window-position={x},{y}",
    ]


class Win32ToolbarHost:
    """Manages Edge App floating toolbar subprocess, restore/hide, and auto-relaunch."""

    def __init__(self, local_dir: Path, title_marker: str, on_hwnd: Any = None) -> None:
        self.local_dir = local_dir
        self.title_marker = title_marker
        self.on_hwnd = on_hwnd
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.hwnd: int = 0
        self.expanded: bool = False
        self._url: str = ""
        self._launch_cooldown_until: float = 0.0
        self._watch_gen: int = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _target_bounds(self, expanded: bool) -> tuple[int, int, int, int]:
        left, top, right, bottom = get_work_area()
        if expanded:
            w = min(460, max(340, right - left - 32))
            h = min(640, max(420, bottom - top - 40))
        else:
            w, h = 320, 76
        x = max(left, right - w - 16)
        y = max(top, bottom - h - 16)
        return (x, y, w, h)

    def start(self, url: str) -> bool:
        edge = find_edge_exe()
        if not edge:
            return False
        with self._lock:
            self._url = url
            self._stop.clear()
            self._watch_gen += 1
            gen = self._watch_gen
            self._launch_cooldown_until = time.monotonic() + 3.5
            x, y, w, h = self._target_bounds(self.expanded)
        profile = self.local_dir / "edge_profile"
        profile.mkdir(parents=True, exist_ok=True)
        args = build_edge_app_args(edge, url, profile, w, h, x, y)
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, creationflags=creation)
        threading.Thread(target=self._watch_hwnd, args=(gen,), daemon=True).start()
        return True

    def _is_window_handle_alive(self, hwnd: int) -> bool:
        if os.name != "nt" or not hwnd:
            return False
        return bool(ctypes.windll.user32.IsWindow(wintypes.HWND(hwnd)))

    def _is_window_handle_visible(self, hwnd: int) -> bool:
        if os.name != "nt" or not hwnd:
            return False
        return bool(ctypes.windll.user32.IsWindowVisible(wintypes.HWND(hwnd)))

    def _is_window_handle_iconic(self, hwnd: int) -> bool:
        if os.name != "nt" or not hwnd:
            return False
        return bool(ctypes.windll.user32.IsIconic(wintypes.HWND(hwnd)))

    def _show_window(self, hwnd: int, cmd: int) -> None:
        if os.name != "nt" or not hwnd:
            return
        ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), int(cmd))

    def _set_foreground(self, hwnd: int) -> None:
        if os.name != "nt" or not hwnd:
            return
        ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(hwnd))

    def _find_window_by_marker(self, include_hidden: bool = False) -> int:
        if os.name != "nt":
            return 0
        user32 = ctypes.windll.user32
        found = 0
        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            nonlocal found
            if not include_hidden and not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if self.title_marker in buf.value:
                found = int(hwnd)
                return False
            return True

        user32.EnumWindows(EnumProc(_cb), 0)
        return found

    def _resolve_live_hwnd(self) -> int:
        with self._lock:
            hwnd = self.hwnd
        if hwnd and self._is_window_handle_alive(hwnd):
            return hwnd
        found = self._find_window_by_marker(include_hidden=True)
        if found and self._is_window_handle_alive(found):
            with self._lock:
                self.hwnd = found
            return found
        if hwnd:
            with self._lock:
                if self.hwnd == hwnd:
                    self.hwnd = 0
        return 0

    def is_window_alive(self) -> bool:
        return bool(self._resolve_live_hwnd())

    def is_window_visible(self) -> bool:
        hwnd = self._resolve_live_hwnd()
        if not hwnd:
            return False
        return self._is_window_handle_visible(hwnd) and not self._is_window_handle_iconic(hwnd)

    def _apply_bounds(self, hwnd: int, expanded: bool, *, activate: bool = False) -> None:
        if os.name != "nt" or not self._is_window_handle_alive(hwnd):
            return
        if self._is_window_handle_iconic(hwnd):
            return
        x, y, w, h = self._target_bounds(expanded)
        HWND_TOPMOST = wintypes.HWND(-1)
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        flags = SWP_SHOWWINDOW if activate else (SWP_NOACTIVATE | SWP_SHOWWINDOW)
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, x, y, w, h, flags)

    def _watch_hwnd(self, gen: int = 0) -> None:
        deadline = time.monotonic() + 18.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            with self._lock:
                if gen and gen != self._watch_gen:
                    return
            hwnd = self._find_window_by_marker()
            if hwnd:
                with self._lock:
                    if gen and gen != self._watch_gen:
                        return
                    self.hwnd = hwnd
                    exp = self.expanded
                self._apply_bounds(hwnd, exp)
                if self.on_hwnd:
                    self.on_hwnd(hwnd)
                return
            time.sleep(0.25)

    def resize(self, expanded: bool) -> None:
        with self._lock:
            self.expanded = bool(expanded)
            prev_hwnd = self.hwnd
        hwnd = self._resolve_live_hwnd()
        if not hwnd:
            if prev_hwnd and self.on_hwnd:
                self.on_hwnd(0)
            return
        if hwnd != prev_hwnd and self.on_hwnd:
            self.on_hwnd(hwnd)
        if self._is_window_handle_visible(hwnd) and not self._is_window_handle_iconic(hwnd):
            self._apply_bounds(hwnd, self.expanded)

    def ensure_visible(self, *, expanded: Optional[bool] = None, activate: bool = False) -> Dict[str, Any]:
        with self._lock:
            if expanded is not None:
                self.expanded = bool(expanded)
            exp = self.expanded
            prev_hwnd = self.hwnd
            url = self._url
            cooldown = self._launch_cooldown_until
            on_hwnd = self.on_hwnd

        hwnd = self._resolve_live_hwnd()
        if hwnd:
            if self._is_window_handle_iconic(hwnd):
                self._show_window(hwnd, 9)  # SW_RESTORE
            elif not self._is_window_handle_visible(hwnd):
                self._show_window(hwnd, 5 if activate else 4)  # SW_SHOW / SW_SHOWNOACTIVATE
            self._apply_bounds(hwnd, exp, activate=activate)
            if activate:
                self._set_foreground(hwnd)
            if hwnd != prev_hwnd and on_hwnd:
                on_hwnd(hwnd)
            return {"action": "shown", "hwnd": hwnd}

        if prev_hwnd and on_hwnd:
            on_hwnd(0)
        if time.monotonic() < cooldown:
            return {"action": "launching", "hwnd": 0}
        if url:
            with self._lock:
                if expanded is None:
                    self.expanded = False
                self._launch_cooldown_until = time.monotonic() + 3.5
            started = self.start(url)
            if not started:
                with self._lock:
                    self._launch_cooldown_until = 0.0
            return {"action": "relaunched" if started else "launch_failed", "hwnd": 0}
        return {"action": "no_url", "hwnd": 0}

    def hide(self) -> bool:
        hwnd = self._resolve_live_hwnd()
        if hwnd and self._is_window_handle_visible(hwnd):
            self._show_window(hwnd, 0)  # SW_HIDE
            return True
        return False

    def toggle(self) -> Dict[str, Any]:
        if self.is_window_visible():
            self.hide()
            return {"action": "hidden", "hwnd": self.hwnd}
        return self.ensure_visible(activate=True)

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            hwnd = self.hwnd
            self.hwnd = 0
        if os.name == "nt" and self._is_window_handle_alive(hwnd):
            try:
                WM_CLOSE = 0x0010
                ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=1.5)
            except Exception:
                try:
                    self.proc.terminate()
                except Exception:
                    pass


def _build_tray_icon_bgra(size: int = 16) -> bytes:
    """Build a crisp 32-bit BGRA rounded-badge icon with a white 'A' for the Windows System Tray."""
    buf = bytearray(size * size * 4)
    # 5x7 pixel bitmap for 'A'
    glyph = [
        "01110",
        "10001",
        "10001",
        "11111",
        "10001",
        "10001",
        "10001",
    ]
    gx0 = (size - 5) // 2
    gy0 = (size - 7) // 2
    for y in range(size):
        for x in range(size):
            idx = (y * size + x) * 4
            corner = (x in (0, size - 1) and y in (0, size - 1))
            if corner:
                continue
            in_glyph = False
            if gx0 <= x < gx0 + 5 and gy0 <= y < gy0 + 7:
                in_glyph = glyph[y - gy0][x - gx0] == "1"
            if in_glyph:
                # White (BGRA)
                buf[idx : idx + 4] = bytes((255, 255, 255, 255))
            else:
                # Subtle border on outer edge, vibrant blue fill inside (#2563eb / #1d4ed8)
                is_border = x == 0 or x == size - 1 or y == 0 or y == size - 1
                if is_border:
                    buf[idx : idx + 4] = bytes((216, 78, 29, 255))
                else:
                    buf[idx : idx + 4] = bytes((235, 99, 37, 255))
    return bytes(buf)


class _WinGUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", _WinGUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class Win32TrayIcon:
    """Windows System Tray icon (pure ctypes Shell_NotifyIconW) keeping the bridge accessible."""

    WM_TRAYICON = 0x8001
    CMD_TOGGLE = 1001
    CMD_PICK = 1002
    CMD_STOP = 1003
    CMD_QUIT = 1004

    def __init__(
        self,
        *,
        is_visible: Callable[[], bool],
        on_toggle: Callable[[], Any],
        on_start_pick: Callable[[], Any],
        on_emergency_stop: Callable[[], Any],
        on_quit: Callable[[], Any],
        tooltip: str = "AMIS Vibe 미들웨어 (대기중)",
    ) -> None:
        self._is_visible = is_visible
        self._on_toggle = on_toggle
        self._on_start_pick = on_start_pick
        self._on_emergency_stop = on_emergency_stop
        self._on_quit = on_quit
        self._tooltip = tooltip[:120]
        self._hwnd: int = 0
        self._custom_hicon: int = 0
        self._hicon: int = 0
        self._class_name = f"AmisVibeTray_{os.getpid()}_{id(self)}"
        self._hinstance = 0
        self._taskbar_created_msg = 0
        self._wndproc_ref: Any = None
        self._ready = threading.Event()
        self._closed = threading.Event()
        self._nid_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        if os.name != "nt":
            return False
        self._thread = threading.Thread(target=self._run_loop, name="AmisTrayThread", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return bool(self._hwnd)

    def _dispatch_async(self, fn: Callable[[], Any]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _create_icon(self, user32: Any, gdi32: Any) -> int:
        size = 16
        try:
            bgra = _build_tray_icon_bgra(size)
            mask = bytes(((size + 15) // 16) * 2 * size)
            hcolor = gdi32.CreateBitmap(size, size, 1, 32, bgra)
            hmask = gdi32.CreateBitmap(size, size, 1, 1, mask)
            if hcolor and hmask:
                ii = _ICONINFO(True, 0, 0, hmask, hcolor)
                hicon = user32.CreateIconIndirect(ctypes.byref(ii))
                gdi32.DeleteObject(hcolor)
                gdi32.DeleteObject(hmask)
                if hicon:
                    self._custom_hicon = int(hicon)
                    return int(hicon)
            if hcolor:
                gdi32.DeleteObject(hcolor)
            if hmask:
                gdi32.DeleteObject(hmask)
        except Exception:
            pass
        IDI_APPLICATION = wintypes.LPCWSTR(32512)
        return int(user32.LoadIconW(None, IDI_APPLICATION) or 0)

    def _add_notify_icon(self, shell32: Any, hwnd: int) -> None:
        NIM_ADD = 0x00000000
        NIF_MESSAGE = 0x00000001
        NIF_ICON = 0x00000002
        NIF_TIP = 0x00000004
        with self._nid_lock:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = wintypes.HWND(hwnd)
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = self.WM_TRAYICON
            nid.hIcon = wintypes.HICON(self._hicon)
            nid.szTip = self._tooltip[:120]
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _remove_notify_icon(self, shell32: Any, hwnd: int) -> None:
        NIM_DELETE = 0x00000002
        with self._nid_lock:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = wintypes.HWND(hwnd)
            nid.uID = 1
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def set_tooltip(self, text: str) -> None:
        tip = str(text or "AMIS Vibe 미들웨어")[:120]
        with self._nid_lock:
            if tip == self._tooltip:
                return
            self._tooltip = tip
            hwnd = self._hwnd
            if os.name != "nt" or not hwnd or self._closed.is_set():
                return
            shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
            shell32.Shell_NotifyIconW.restype = wintypes.BOOL
            NIF_TIP = 0x00000004
            NIM_MODIFY = 0x00000001
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = wintypes.HWND(hwnd)
            nid.uID = 1
            nid.uFlags = NIF_TIP
            nid.szTip = tip
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _show_context_menu(self, user32: Any, hwnd: int) -> None:
        MF_STRING = 0x00000000
        MF_SEPARATOR = 0x00000800
        TPM_RIGHTBUTTON = 0x0002
        TPM_RETURNCMD = 0x0100
        TPM_NONOTIFY = 0x0080
        WM_NULL = 0x0000
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            vis = False
            try:
                vis = bool(self._is_visible())
            except Exception:
                vis = False
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_TOGGLE, "툴바 숨기기" if vis else "툴바 열기")
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_PICK, "요소 찍기 시작")
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_STOP, "■ 긴급중지")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, self.CMD_QUIT, "미들웨어 완전 종료")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
            cmd = int(
                user32.TrackPopupMenu(
                    hmenu,
                    TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                    pt.x,
                    pt.y,
                    0,
                    wintypes.HWND(hwnd),
                    None,
                )
            )
            user32.PostMessageW(wintypes.HWND(hwnd), WM_NULL, 0, 0)
        finally:
            user32.DestroyMenu(hmenu)

        if cmd == self.CMD_TOGGLE:
            self._dispatch_async(self._on_toggle)
        elif cmd == self.CMD_PICK:
            self._dispatch_async(self._on_start_pick)
        elif cmd == self.CMD_STOP:
            self._dispatch_async(self._on_emergency_stop)
        elif cmd == self.CMD_QUIT:
            self._dispatch_async(self._on_quit)

    def _run_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        user32.RegisterClassW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.UnregisterClassW.restype = wintypes.BOOL
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.PostQuitMessage.argtypes = [ctypes.c_int]
        user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wintypes.UINT
        user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadIconW.restype = wintypes.HICON
        user32.CreateIconIndirect.argtypes = [ctypes.POINTER(_ICONINFO)]
        user32.CreateIconIndirect.restype = wintypes.HICON
        user32.DestroyIcon.argtypes = [wintypes.HICON]
        user32.DestroyIcon.restype = wintypes.BOOL
        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.AppendMenuW.restype = wintypes.BOOL
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.DestroyMenu.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        user32.TrackPopupMenu.restype = wintypes.BOOL
        gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
        gdi32.CreateBitmap.restype = wintypes.HBITMAP
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        WM_DESTROY = 0x0002
        WM_CLOSE = 0x0010
        WM_LBUTTONUP = 0x0202
        WM_RBUTTONUP = 0x0205
        WM_CONTEXTMENU = 0x007B

        self._hinstance = kernel32.GetModuleHandleW(None)
        self._taskbar_created_msg = user32.RegisterWindowMessageW("TaskbarCreated")
        self._hicon = self._create_icon(user32, gdi32)

        def _wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == self.WM_TRAYICON:
                ev = int(lparam) & 0xFFFF
                if ev == WM_LBUTTONUP:
                    self._dispatch_async(self._on_toggle)
                    return 0
                if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_context_menu(user32, int(hwnd))
                    return 0
            elif self._taskbar_created_msg and msg == self._taskbar_created_msg:
                self._add_notify_icon(shell32, int(hwnd))
                return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(wintypes.HWND(hwnd))
                return 0
            elif msg == WM_DESTROY:
                self._remove_notify_icon(shell32, int(hwnd))
                if self._custom_hicon:
                    user32.DestroyIcon(wintypes.HICON(self._custom_hicon))
                    self._custom_hicon = 0
                user32.PostQuitMessage(0)
                return 0
            return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wndproc_ref = WNDPROC(_wnd_proc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p).value
        wc.hInstance = self._hinstance
        wc.lpszClassName = self._class_name
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            self._ready.set()
            return

        WS_OVERLAPPED = 0x00000000
        hwnd = user32.CreateWindowExW(
            0, self._class_name, "AMIS Vibe Tray", WS_OVERLAPPED,
            0, 0, 0, 0, None, None, self._hinstance, None,
        )
        if not hwnd:
            user32.UnregisterClassW(self._class_name, self._hinstance)
            self._ready.set()
            return

        self._hwnd = int(hwnd)
        self._add_notify_icon(shell32, int(hwnd))
        self._ready.set()

        msg_struct = wintypes.MSG()
        while not self._closed.is_set():
            ret = user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0)
            if ret <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg_struct))
            user32.DispatchMessageW(ctypes.byref(msg_struct))

        self._remove_notify_icon(shell32, int(hwnd))
        if self._custom_hicon:
            user32.DestroyIcon(wintypes.HICON(self._custom_hicon))
            self._custom_hicon = 0
        self._hwnd = 0
        user32.UnregisterClassW(self._class_name, self._hinstance)

    def close(self) -> None:
        self._closed.set()
        hwnd = self._hwnd
        if os.name == "nt" and hwnd:
            try:
                WM_CLOSE = 0x0010
                ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)


def _terminate_pid(pid: int) -> None:
    if pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        try:
            PROCESS_TERMINATE = 0x0001
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
            if handle:
                try:
                    ctypes.windll.kernel32.TerminateProcess(handle, 1)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
                return
        except Exception:
            pass
    try:
        os.kill(pid, 15)
    except Exception:
        pass


def _capture_keys_for_mode(mode: str) -> bool:
    return mode == "passthrough"


def _process_elevated() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# amis_ctl serve commands the bridge relays for non-elevated agents (`POST /api/ctl`).
# Only what amis_rpa.AmisSession / run_once send; never serve/quit/record-stream.
CTL_PROXY_COMMANDS = frozenset({
    "status", "windows", "tree", "find", "read", "click", "input", "dropdown",
    "open-window", "pick", "popups", "popup-check", "popup-row",
    "table-read", "table-observe", "table-click-row", "highlight", "highlight-clear",
})
CTL_PROXY_MAX_TIMEOUT = 120.0


def _ctl_error(code: str, message: str, command: str = "") -> Dict[str, Any]:
    return {"ok": False, "command": command, "error": {"code": code, "message": message}, "warnings": []}


class CtlServeProxy:
    """One long-lived `amis_ctl serve` owned by the bridge, shared by all relayed requests.

    The command line is fixed when the bridge starts; requests can only pick a command name
    from CTL_PROXY_COMMANDS and its params, never the executable.
    """

    def __init__(self, ctl_cmd: Sequence[str]) -> None:
        self.ctl_cmd = list(ctl_cmd)
        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.Lock()
        self._next_id = 1

    def _ensure(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                self.ctl_cmd + ["serve"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self._proc

    def request(self, command: str, params: Mapping[str, Any], timeout: float) -> Dict[str, Any]:
        with self._lock:
            try:
                proc = self._ensure()
            except OSError as exc:
                return _ctl_error("internal", f"amis_ctl 실행 실패: {exc}", command)
            assert proc.stdin is not None and proc.stdout is not None
            req_id = self._next_id
            self._next_id += 1
            try:
                proc.stdin.write(json.dumps({"id": req_id, "command": command, "params": dict(params)}, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                self.close()
                return _ctl_error("internal", f"amis_ctl serve 쓰기 실패: {exc}", command)
            box: Dict[str, str] = {}
            reader = threading.Thread(target=lambda: box.__setitem__("line", proc.stdout.readline()), daemon=True)  # type: ignore[union-attr]
            reader.start()
            reader.join(timeout)
            if reader.is_alive():
                self.close()
                return _ctl_error("timeout", f"amis_ctl serve timed out after {timeout}s on '{command}'", command)
            line = box.get("line", "")
            if not line:
                self.close()
                return _ctl_error("internal", "amis_ctl serve closed stdout unexpectedly", command)
            try:
                return json.loads(line)
            except ValueError as exc:
                return _ctl_error("internal", f"Invalid response from amis_ctl: {exc}", command)

    def close(self) -> None:
        # No lock: emergency_stop must be able to kill a request that is still waiting.
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.kill()
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass


class BridgeState:
    """Thread-safe state machine coordinating prompts, recording, highlights, inbox, history, and jobs."""

    MAX_HISTORY = 50
    MAX_INBOX = 50

    def __init__(
        self,
        local_dir: Path,
        ctl_cmd: List[str],
        token: str,
        title_marker: str,
    ) -> None:
        self.local_dir = local_dir
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.ctl_cmd = ctl_cmd
        self.ctl_proxy = CtlServeProxy(ctl_cmd)
        self.elevated = _process_elevated()
        self.token = token
        self.title_marker = title_marker
        self.bridge_file = self.local_dir / "bridge.json"
        self.inbox_file = self.local_dir / "inbox.json"
        self.history_file = self.local_dir / "prompt_history.json"

        self.lock = threading.RLock()
        self.stop_event = threading.Event()

        self.status: str = "idle"
        self.stop_epoch: int = 0
        self.active_prompt: Optional[Dict[str, Any]] = None
        self.record_mode: str = "block"
        self.capture_keys: bool = False
        self.recording: bool = False
        self.items: List[Dict[str, Any]] = []
        self.toolbar_hwnd: int = 0
        self.history_version: int = 0

        self._record_proc: Optional[subprocess.Popen[str]] = None
        self._jobs: Dict[int, Dict[str, Any]] = {}
        self._sse_clients: List[queue.Queue] = []
        self._ui_host: Optional[Win32ToolbarHost] = None
        self._tray_icon: Optional[Win32TrayIcon] = None
        self.port: int = 0
        self.url: str = ""

    def attach_ui_host(self, host: Win32ToolbarHost) -> None:
        self._ui_host = host

    def attach_tray_icon(self, tray: Optional[Win32TrayIcon]) -> None:
        self._tray_icon = tray

    def show_ui(self, *, expanded: Optional[bool] = None, activate: bool = True) -> Dict[str, Any]:
        if not self._ui_host:
            return {"ok": True, "action": "headless", "hwnd": 0}
        res = self._ui_host.ensure_visible(expanded=expanded, activate=activate)
        return {"ok": True, **res}

    def hide_ui(self) -> bool:
        if not self._ui_host:
            return False
        return bool(self._ui_host.hide())

    def set_toolbar_hwnd(self, hwnd: int) -> None:
        with self.lock:
            self.toolbar_hwnd = hwnd
            proc = self._record_proc
        self.write_bridge_file()
        if proc and proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps({"cmd": "set_ignore_hwnd", "hwnd": hwnd}) + "\n")
                proc.stdin.flush()
            except Exception:
                pass

    def write_bridge_file(self) -> None:
        payload = {
            "port": self.port,
            "token": self.token,
            "pid": os.getpid(),
            "started_at": now_iso(),
            "url": self.url,
            "title_marker": self.title_marker,
            "toolbar_hwnd": self.toolbar_hwnd,
            "elevated": self.elevated,
        }
        tmp = self.bridge_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.bridge_file)

    def remove_bridge_file(self) -> None:
        try:
            if self.bridge_file.is_file():
                data = json.loads(self.bridge_file.read_text(encoding="utf-8"))
                if int(data.get("pid", 0)) == os.getpid():
                    self.bridge_file.unlink(missing_ok=True)
        except Exception:
            pass

    def _load_inbox(self) -> List[Dict[str, Any]]:
        if not self.inbox_file.is_file():
            return []
        try:
            data = json.loads(self.inbox_file.read_text(encoding="utf-8"))
            return list(data.get("entries", []))
        except Exception:
            return []

    def _save_inbox(self, entries: List[Dict[str, Any]]) -> None:
        self.local_dir.mkdir(parents=True, exist_ok=True)
        capped = entries[-self.MAX_INBOX :] if len(entries) > self.MAX_INBOX else entries
        self.inbox_file.write_text(
            json.dumps({"version": 1, "entries": capped}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _load_history(self) -> List[Dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        try:
            data = json.loads(self.history_file.read_text(encoding="utf-8"))
            return list(data.get("entries", []))
        except Exception:
            return []

    def _save_history(self, entries: List[Dict[str, Any]]) -> None:
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self.history_file.write_text(
            json.dumps({"version": 1, "entries": entries[: self.MAX_HISTORY]}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        self.history_version += 1

    @staticmethod
    def _build_prompt_summary(entry_id: str, items: Sequence[Mapping[str, Any]], note: str) -> str:
        refs = [str(it.get("ref")) for it in items if it.get("kind") == "click" and it.get("ref")]
        summary_parts: List[str] = []
        if refs:
            summary_parts.append(",".join(refs))
        if note:
            summary_parts.append(f'"{note}"')
        return f"[AMIS 캡처 {entry_id}] " + " · ".join(summary_parts)

    def _record_history_entry(self, entry: Mapping[str, Any]) -> None:
        items_copy = json.loads(json.dumps(list(entry.get("items", []))))
        direction = "ai_to_user" if entry.get("direction") == "ai_to_user" else "user_to_ai"
        rec: Dict[str, Any] = {
            "id": str(entry.get("id") or secrets.token_hex(4)),
            "created_at": str(entry.get("created_at") or now_iso()),
            "direction": direction,
            "record_mode": "passthrough" if entry.get("record_mode") == "passthrough" else "block",
            "prompt_mode": str(entry.get("prompt_mode") or ""),
            "question": str(entry.get("question") or ""),
            "options": json.loads(json.dumps(list(entry.get("options") or []))),
            "outcome": str(entry.get("outcome") or ""),
            "selected_id": str(entry.get("selected_id") or ""),
            "selected_label": str(entry.get("selected_label") or ""),
            "items": items_copy,
            "note": str(entry.get("note") or ""),
            "summary": str(entry.get("summary") or ""),
        }
        if not rec["summary"]:
            if direction == "ai_to_user":
                ans = rec["selected_label"] or rec["note"] or rec["outcome"]
                q_short = rec["question"].replace("\n", " ").strip()[:60]
                rec["summary"] = f"[AI 질문 {rec['id']}] {q_short} → {ans}".strip()
            else:
                rec["summary"] = self._build_prompt_summary(rec["id"], rec["items"], rec["note"])
        with self.lock:
            hist = self._load_history()
            hist.insert(0, rec)
            self._save_history(hist[: self.MAX_HISTORY])

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            prompt_view = None
            if self.active_prompt is not None:
                p = self.active_prompt
                prompt_view = {
                    "id": p["id"],
                    "mode": p["mode"],
                    "question": p["question"],
                    "options": p["options"],
                    "allow_pick_fallback": p["allow_pick_fallback"],
                }
            inbox_entries = self._load_inbox()
            hist_entries = self._load_history()
            return {
                "ok": True,
                "status": self.status,
                "stop_epoch": self.stop_epoch,
                "recording": self.recording,
                "record_mode": self.record_mode,
                "capture_keys": self.capture_keys,
                "has_prompt": prompt_view is not None,
                "prompt": prompt_view,
                "items": list(self.items),
                "items_count": len(self.items),
                "inbox_count": len(inbox_entries),
                "history_count": len(hist_entries),
                "history_version": self.history_version,
                "toolbar_hwnd": self.toolbar_hwnd,
                "ui_attached": self._ui_host is not None,
                "ui_visible": self._ui_host.is_window_visible() if self._ui_host else False,
                "pid": os.getpid(),
                "elevated": self.elevated,
            }

    def subscribe_sse(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self.lock:
            self._sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue) -> None:
        with self.lock:
            self._sse_clients = [c for c in self._sse_clients if c is not q]

    @staticmethod
    def _format_tray_tooltip(st: Mapping[str, Any]) -> str:
        if st.get("recording"):
            items = st.get("items") or []
            return f"AMIS Vibe · 녹화중 ({len(items)})"
        if st.get("prompt"):
            return "AMIS Vibe · 질문 도착"
        status = st.get("status")
        if status == "working":
            return "AMIS Vibe · 작업중"
        if status == "stopped":
            return "AMIS Vibe · 중지됨"
        return "AMIS Vibe · 대기중"

    def broadcast(self, event_obj: Optional[Dict[str, Any]] = None) -> None:
        if event_obj is None:
            snap = self.snapshot()
            msg = {"type": "state", "state": snap}
            if self._tray_icon is not None:
                try:
                    self._tray_icon.set_tooltip(self._format_tray_tooltip(snap))
                except Exception:
                    pass
        else:
            msg = event_obj
        with self.lock:
            clients = list(self._sse_clients)
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except Exception:
                    pass

    def _renumber_click_items(self) -> None:
        click_num = 0
        for item in self.items:
            if item.get("kind") == "click":
                color_name, color_label = PALETTE[click_num % len(PALETTE)]
                click_num += 1
                item["ref"] = f"요소{click_num}"
                item["color"] = color_name
                item["color_label"] = color_label

    def _run_ctl_json(self, command: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        tmp_path: Optional[Path] = None
        try:
            args = list(self.ctl_cmd) + [command, "--compact"]
            if payload is not None:
                fd, tmp_str = tempfile.mkstemp(prefix="amis_ctl_", suffix=".json")
                os.close(fd)
                tmp_path = Path(tmp_str)
                tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                args.extend(["--input-file", str(tmp_path)])
            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=8.0,
                creationflags=creation,
            )
            out = proc.stdout.strip()
            return json.loads(out) if out else {"ok": False}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _sync_highlights_async(self, hl_items: List[Dict[str, Any]]) -> None:
        items_copy = list(hl_items)

        def _worker() -> None:
            if not items_copy:
                self._run_ctl_json("highlight-clear")
                return
            self._run_ctl_json("highlight", {"duration_ms": 600000, "items": items_copy})

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_item_highlights(self) -> None:
        with self.lock:
            hl: List[Dict[str, Any]] = []
            for it in self.items:
                if it.get("kind") != "click":
                    continue
                entry: Dict[str, Any] = {
                    "color": it.get("color", "red"),
                    "label": f"{it.get('ref', '요소')} · {it.get('color_label', '')}".strip(" ·"),
                }
                if isinstance(it.get("bounds"), dict) and it["bounds"].get("right", 0) > it["bounds"].get("left", 0):
                    entry["bounds"] = it["bounds"]
                elif it.get("selector"):
                    entry["selector"] = it["selector"]
                else:
                    continue
                hl.append(entry)
        self._sync_highlights_async(hl)

    def _sync_choice_highlights(self, options: List[Dict[str, Any]]) -> None:
        hl: List[Dict[str, Any]] = []
        for idx, opt in enumerate(options):
            if not isinstance(opt, dict):
                continue
            color_name, color_label = PALETTE[idx % len(PALETTE)]
            c = str(opt.get("color") or color_name)
            lbl = str(opt.get("label") or f"{idx + 1} · {COLOR_LABELS.get(c, color_label)}")
            entry: Dict[str, Any] = {"color": c, "label": lbl}
            if isinstance(opt.get("bounds"), dict):
                entry["bounds"] = opt["bounds"]
            elif isinstance(opt.get("selector"), dict):
                entry["selector"] = opt["selector"]
            else:
                continue
            hl.append(entry)
        self._sync_highlights_async(hl)

    def _stop_record_proc(self) -> None:
        with self.lock:
            proc = self._record_proc
            self._record_proc = None
            self.recording = False
            if self.active_prompt is not None:
                self.status = "prompt"
            elif self.status == "recording":
                self.status = "idle"
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(json.dumps({"cmd": "stop"}) + "\n")
                    proc.stdin.flush()
                    proc.stdin.close()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass

    def start_recording(self, mode: Optional[str] = None, capture_keys: Optional[bool] = None) -> Dict[str, Any]:
        with self.lock:
            if mode in ("block", "passthrough"):
                self.record_mode = mode
            self.capture_keys = _capture_keys_for_mode(self.record_mode)
            if self._record_proc is not None and self._record_proc.poll() is None:
                self.recording = True
                self.status = "recording"
                self._send_record_cmd({"cmd": "set_mode", "mode": self.record_mode})
                self._send_record_cmd({"cmd": "set_capture_keys", "enabled": self.capture_keys})
                self.broadcast()
                return self.snapshot()

            cmd = list(self.ctl_cmd) + ["record-stream", "--mode", self.record_mode]
            cmd.append("--capture-keys" if self.capture_keys else "--no-capture-keys")
            if self.toolbar_hwnd:
                cmd.extend(["--ignore-hwnd", str(self.toolbar_hwnd)])

            creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                creationflags=creation,
            )
            self._record_proc = proc
            self.recording = True
            self.status = "recording"

        threading.Thread(target=self._read_record_stream, args=(proc,), daemon=True).start()
        self.broadcast()
        return self.snapshot()

    def _send_record_cmd(self, obj: Dict[str, Any]) -> None:
        proc = self._record_proc
        if proc is not None and proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except Exception:
                pass

    def _read_record_stream(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                kind = ev.get("event")
                if kind == "click":
                    item = dict(ev.get("item") or {})
                    item["kind"] = "click"
                    item["mode"] = ev.get("mode", self.record_mode)
                    with self.lock:
                        self.items.append(item)
                        self._renumber_click_items()
                    self._sync_item_highlights()
                    self.broadcast()
                elif kind == "click_ignored":
                    self.broadcast({"type": "notice", "message": ev.get("reason", "클릭이 무시되었습니다.")})
                elif kind == "key":
                    item = {
                        "kind": "key",
                        "length": int(ev.get("length", 0)),
                        "text_masked": str(ev.get("text_masked", "")),
                        "special_keys": list(ev.get("special_keys") or []),
                        "param_name": "",
                    }
                    with self.lock:
                        self.items.append(item)
                    self.broadcast()
                elif kind in ("escape", "stopped"):
                    with self.lock:
                        if self._record_proc is proc:
                            self._record_proc = None
                        self.recording = False
                        self.status = "prompt" if self.active_prompt is not None else "idle"
                    if kind == "escape":
                        self.broadcast({"type": "notice", "message": "ESC로 녹화가 중단되었습니다."})
                    self.broadcast()
        finally:
            with self.lock:
                if self._record_proc is proc:
                    self._record_proc = None
                    self.recording = False
                    self.status = "prompt" if self.active_prompt is not None else "idle"

    def set_record_mode(self, mode: Optional[str] = None, capture_keys: Optional[bool] = None) -> Dict[str, Any]:
        with self.lock:
            if mode in ("block", "passthrough"):
                self.record_mode = mode
                self._send_record_cmd({"cmd": "set_mode", "mode": mode})
            self.capture_keys = _capture_keys_for_mode(self.record_mode)
            self._send_record_cmd({"cmd": "set_capture_keys", "enabled": self.capture_keys})
        self.broadcast()
        return self.snapshot()

    def delete_item(self, index: int) -> Dict[str, Any]:
        with self.lock:
            if 0 <= index < len(self.items):
                self.items.pop(index)
                self._renumber_click_items()
        self._sync_item_highlights()
        self.broadcast()
        return self.snapshot()

    def set_item_param(self, index: int, param_name: str) -> Dict[str, Any]:
        with self.lock:
            if 0 <= index < len(self.items) and self.items[index].get("kind") == "key":
                self.items[index]["param_name"] = param_name.strip()
        self.broadcast()
        return self.snapshot()

    def clear_items(self) -> Dict[str, Any]:
        with self.lock:
            self.items.clear()
        self._sync_highlights_async([])
        self.broadcast()
        return self.snapshot()

    def interact(self, req: Dict[str, Any]) -> Dict[str, Any]:
        mode = str(req.get("mode") or "choice").lower()
        if mode not in ("choice", "pick", "sequence"):
            mode = "choice"
        question = str(req.get("question") or "")
        options = list(req.get("options") or [])
        allow_pick_fallback = bool(req.get("allow_pick_fallback", True))
        default_record_mode = "passthrough" if req.get("default_record_mode") == "passthrough" else "block"
        capture_keys = _capture_keys_for_mode(default_record_mode)
        timeout_sec = float(req.get("timeout_sec", 300.0))

        ev = threading.Event()
        prompt = {
            "id": secrets.token_hex(6),
            "mode": mode,
            "question": question,
            "options": options,
            "allow_pick_fallback": allow_pick_fallback,
            "event": ev,
            "response": None,
        }

        with self.lock:
            if self.active_prompt is not None:
                prev_ev = self.active_prompt["event"]
                self.active_prompt["response"] = {
                    "ok": False,
                    "cancelled": True,
                    "reason": "superseded",
                    "answer_type": "cancelled",
                    "selected": None,
                    "items": [],
                    "note": "",
                }
                prev_ev.set()
            self.items.clear()
            self.active_prompt = prompt
            self.record_mode = default_record_mode
            self.capture_keys = capture_keys
            self.status = "prompt"

        if mode == "choice":
            self._sync_choice_highlights(options)
        else:
            self.start_recording(mode=default_record_mode, capture_keys=capture_keys)

        if self._ui_host:
            self._ui_host.ensure_visible(expanded=True, activate=False)
        self.broadcast()

        finished = ev.wait(timeout=max(1.0, timeout_sec))

        self._stop_record_proc()
        self._sync_highlights_async([])
        if self._ui_host:
            self._ui_host.resize(False)

        with self.lock:
            final_mode = str(prompt.get("mode") or mode)
            final_rec_mode = self.record_mode
            if self.active_prompt is prompt:
                self.active_prompt = None
            if not self.recording:
                self.status = "idle"
            resp = prompt["response"]
            self.items.clear()

        if not finished or resp is None:
            final_resp: Dict[str, Any] = {
                "ok": False,
                "cancelled": True,
                "reason": "timeout",
                "answer_type": "timeout",
                "selected": None,
                "items": [],
                "note": "",
            }
            outcome = "timeout"
        else:
            final_resp = resp
            if final_resp.get("ok"):
                outcome = "answered"
            else:
                r_code = str(final_resp.get("reason") or "cancelled")
                outcome = "cancelled" if r_code == "user_cancelled" else r_code

        opts_summary = [
            {"id": str(o.get("id", "")), "label": str(o.get("label", "")), "color": str(o.get("color", ""))}
            for o in options
            if isinstance(o, Mapping)
        ]
        self._record_history_entry({
            "id": str(prompt["id"])[:8],
            "created_at": now_iso(),
            "direction": "ai_to_user",
            "record_mode": final_rec_mode,
            "prompt_mode": final_mode,
            "question": question,
            "options": opts_summary,
            "outcome": outcome,
            "selected_id": str(final_resp.get("selected_id") or ""),
            "selected_label": str(final_resp.get("selected_label") or ""),
            "items": list(final_resp.get("items") or []),
            "note": str(final_resp.get("note") or ""),
        })
        self.broadcast()
        return final_resp

    def switch_prompt_to_pick(self) -> Dict[str, Any]:
        with self.lock:
            if not self.active_prompt:
                return self.snapshot()
            self.active_prompt["mode"] = "sequence"
        self._sync_highlights_async([])
        self.start_recording(mode="block")
        return self.snapshot()

    def submit(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        note = str(payload.get("note") or "").strip()
        self._stop_record_proc()

        with self.lock:
            prompt = self.active_prompt
            items_copy = json.loads(json.dumps(list(self.items)))
            rec_mode = self.record_mode

        if prompt is not None:
            if prompt["mode"] == "choice" and "selected" in payload:
                resp = {
                    "ok": True,
                    "cancelled": False,
                    "reason": None,
                    "answer_type": "choice",
                    "selected_id": payload.get("selected_id"),
                    "selected_label": payload.get("selected_label"),
                    "selected": payload.get("selected"),
                    "items": [],
                    "note": note,
                }
            else:
                resp = {
                    "ok": True,
                    "cancelled": False,
                    "reason": None,
                    "answer_type": prompt["mode"],
                    "selected": None,
                    "items": items_copy,
                    "note": note,
                }
            with self.lock:
                prompt["response"] = resp
                prompt["event"].set()
            return {"ok": True, "mode": "interact", "copied": False}

        # Pre-capture inbox mode
        if not items_copy and not note:
            return {"ok": False, "error": "전달할 요소나 설명이 없습니다."}

        entry_id = secrets.token_hex(4)
        summary = self._build_prompt_summary(entry_id, items_copy, note)
        entry = {
            "id": entry_id,
            "created_at": now_iso(),
            "direction": "user_to_ai",
            "record_mode": rec_mode,
            "items": items_copy,
            "note": note,
            "summary": summary,
        }

        with self.lock:
            entries = self._load_inbox()
            entries.append(entry)
            self._save_inbox(entries)
            self._record_history_entry(entry)
            self.items.clear()

        self._sync_highlights_async([])
        copied = copy_text_to_clipboard(summary)
        self.broadcast()
        return {"ok": True, "mode": "inbox", "id": entry_id, "summary": summary, "copied": copied}

    def cancel(self) -> Dict[str, Any]:
        self._stop_record_proc()
        self._sync_highlights_async([])
        with self.lock:
            prompt = self.active_prompt
            self.items.clear()
            if prompt is not None:
                prompt["response"] = {
                    "ok": False,
                    "cancelled": True,
                    "reason": "user_cancelled",
                    "answer_type": "cancelled",
                    "selected": None,
                    "items": [],
                    "note": "",
                }
                prompt["event"].set()
        self.broadcast()
        return {"ok": True}

    def emergency_stop(self) -> Dict[str, Any]:
        with self.lock:
            self.stop_epoch += 1
            epoch = self.stop_epoch
            jobs = list(self._jobs.keys())
            self._jobs.clear()
            prompt = self.active_prompt
            self.items.clear()
            self.status = "stopped"

        self._stop_record_proc()
        self.ctl_proxy.close()
        self._sync_highlights_async([])

        killed: List[int] = []
        for pid in jobs:
            _terminate_pid(pid)
            killed.append(pid)

        if prompt is not None:
            with self.lock:
                prompt["response"] = {
                    "ok": False,
                    "cancelled": True,
                    "reason": "emergency_stop",
                    "answer_type": "cancelled",
                    "selected": None,
                    "items": [],
                    "note": "",
                }
                prompt["event"].set()

        self.broadcast({"type": "notice", "message": "긴급중지가 실행되었습니다."})
        self.broadcast()
        return {"ok": True, "stop_epoch": epoch, "killed_pids": killed}

    def proxy_ctl(self, body: Mapping[str, Any]) -> tuple[int, Dict[str, Any]]:
        """Relay one amis_ctl command for a (possibly non-elevated) agent. Returns (http_status, response)."""
        command = str(body.get("command") or "")
        if command not in CTL_PROXY_COMMANDS:
            return 400, _ctl_error("usage", f"bridge가 중계하지 않는 명령입니다: {command or '(없음)'}", command)
        params = body.get("params") or {}
        if not isinstance(params, dict):
            return 400, _ctl_error("usage", "params는 JSON 객체여야 합니다", command)
        try:
            epoch = body.get("stop_epoch")
            epoch = None if epoch is None else int(epoch)
            timeout = float(body.get("timeout_sec") or 30.0)
        except (TypeError, ValueError):
            return 400, _ctl_error("usage", "stop_epoch/timeout_sec 형식이 잘못되었습니다", command)
        with self.lock:
            current = self.stop_epoch
        if epoch is not None and epoch < current:
            return 200, _ctl_error("emergency_stop", "긴급중지 이후의 요청이라 거부했습니다. 새 세션으로 다시 시작하세요.", command)
        timeout = min(max(timeout, 1.0), CTL_PROXY_MAX_TIMEOUT)
        return 200, self.ctl_proxy.request(command, params, timeout)

    def register_job(self, pid: int, label: str = "") -> Dict[str, Any]:
        with self.lock:
            if pid > 0:
                self._jobs[pid] = {"pid": pid, "label": label, "registered_at": now_iso()}
            return {"ok": True, "stop_epoch": self.stop_epoch}

    def unregister_job(self, pid: int) -> Dict[str, Any]:
        with self.lock:
            self._jobs.pop(pid, None)
            return {"ok": True, "stop_epoch": self.stop_epoch}

    def set_working_status(self, status: str) -> Dict[str, Any]:
        with self.lock:
            if status in ("idle", "working") and self.active_prompt is None and not self.recording:
                self.status = status
        self.broadcast()
        return self.snapshot()

    def inbox_list(self) -> List[Dict[str, Any]]:
        with self.lock:
            return self._load_inbox()

    def inbox_pop(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            entries = self._load_inbox()
            if not entries:
                return None
            first = entries.pop(0)
            self._save_inbox(entries)
        self.broadcast()
        return first

    def inbox_clear(self) -> int:
        with self.lock:
            entries = self._load_inbox()
            n = len(entries)
            self._save_inbox([])
        self.broadcast()
        return n

    def history_list(self, direction: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            entries = self._load_history()
        if direction in ("user_to_ai", "ai_to_user"):
            return [e for e in entries if e.get("direction", "user_to_ai") == direction]
        return entries

    def history_load(self, entry_id: str) -> Dict[str, Any]:
        self._stop_record_proc()
        with self.lock:
            hist = self._load_history()
            target = next((h for h in hist if h.get("id") == entry_id), None)
            if target is None:
                return {"ok": False, "error": "히스토리 항목을 찾을 수 없습니다."}
            self.items = json.loads(json.dumps(list(target.get("items", []))))
            self._renumber_click_items()
            self.record_mode = "passthrough" if target.get("record_mode") == "passthrough" else "block"
            self.capture_keys = _capture_keys_for_mode(self.record_mode)
        self._sync_item_highlights()
        self.broadcast()
        return {"ok": True, "entry": target, "state": self.snapshot()}

    def history_reuse(self, entry_id: str, note: Optional[str] = None) -> Dict[str, Any]:
        with self.lock:
            hist = self._load_history()
            target = next((h for h in hist if h.get("id") == entry_id), None)
            if target is None:
                return {"ok": False, "error": "히스토리 항목을 찾을 수 없습니다."}
            new_note = str(target.get("note") or "") if note is None else str(note).strip()
            items_copy = json.loads(json.dumps(list(target.get("items", []))))
            if not items_copy and not new_note:
                return {"ok": False, "error": "복사할 요소나 설명이 없습니다."}
            new_id = secrets.token_hex(4)
            rec_mode = "passthrough" if target.get("record_mode") == "passthrough" else "block"
            summary = self._build_prompt_summary(new_id, items_copy, new_note)
            new_entry = {
                "id": new_id,
                "created_at": now_iso(),
                "direction": "user_to_ai",
                "record_mode": rec_mode,
                "items": items_copy,
                "note": new_note,
                "summary": summary,
            }
            entries = self._load_inbox()
            entries.append(new_entry)
            self._save_inbox(entries)
            self._record_history_entry(new_entry)

        copied = copy_text_to_clipboard(summary)
        self.broadcast()
        return {"ok": True, "mode": "inbox", "id": new_id, "summary": summary, "copied": copied}

    def history_delete(self, entry_id: str) -> Dict[str, Any]:
        with self.lock:
            hist = self._load_history()
            filtered = [h for h in hist if h.get("id") != entry_id]
            deleted = len(filtered) != len(hist)
            if deleted:
                self._save_history(filtered)
        self.broadcast()
        return {"ok": True, "deleted": deleted, "count": len(filtered)}

    def history_clear(self) -> int:
        with self.lock:
            hist = self._load_history()
            n = len(hist)
            self._save_history([])
        self.broadcast()
        return n


class BridgeHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], state: BridgeState, ui_dir: Path) -> None:
        self.state = state
        self.ui_dir = ui_dir
        super().__init__(server_address, BridgeHandler)


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return  # Keep stdout/stderr quiet when detached

    @property
    def state(self) -> BridgeState:
        return self.server.state  # type: ignore[attr-defined]

    @property
    def ui_dir(self) -> Path:
        return self.server.ui_dir  # type: ignore[attr-defined]

    def _check_token(self, query_params: Dict[str, List[str]]) -> bool:
        hdr = self.headers.get("X-Amis-Token", "")
        qtok = (query_params.get("token") or [""])[0]
        return secrets.compare_digest(hdr, self.state.token) or secrets.compare_digest(qtok, self.state.token)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def _send_json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _send_file_bytes(self, content: bytes, ctype: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(content)
        self.close_connection = True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qp = parse_qs(parsed.query)
        path = parsed.path

        if path == "/":
            html = (self.ui_dir / "toolbar.html").read_text(encoding="utf-8")
            html = html.replace("__TITLE__", self.state.title_marker).replace("__TOKEN__", self.state.token)
            self._send_file_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/toolbar.css":
            self._send_file_bytes((self.ui_dir / "toolbar.css").read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/toolbar.js":
            self._send_file_bytes((self.ui_dir / "toolbar.js").read_bytes(), "application/javascript; charset=utf-8")
            return

        if not self._check_token(qp):
            self._send_json({"ok": False, "error": "unauthorized"}, status=401)
            return

        if path in ("/api/health", "/api/state"):
            self._send_json({"ok": True, "state": self.state.snapshot()})
            return
        if path == "/api/inbox":
            entries = self.state.inbox_list()
            self._send_json({"ok": True, "count": len(entries), "entries": entries})
            return
        if path == "/api/history":
            direction = (qp.get("direction") or [""])[0] or None
            entries = self.state.history_list(direction=direction)
            self._send_json({"ok": True, "count": len(entries), "entries": entries})
            return
        if path == "/api/events":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            q = self.state.subscribe_sse()
            try:
                init = json.dumps({"type": "state", "state": self.state.snapshot()}, ensure_ascii=False)
                self.wfile.write(f"data: {init}\n\n".encode("utf-8"))
                self.wfile.flush()
                idle_ticks = 0
                while not self.state.stop_event.is_set():
                    try:
                        ev = q.get(timeout=0.5)
                        payload = json.dumps(ev, ensure_ascii=False)
                        self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        idle_ticks = 0
                    except queue.Empty:
                        idle_ticks += 1
                        if idle_ticks >= 20:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                            idle_ticks = 0
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                self.state.unsubscribe_sse(q)
            return

        self._send_json({"ok": False, "error": "not_found"}, status=404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        qp = parse_qs(parsed.query)
        if not self._check_token(qp):
            self._send_json({"ok": False, "error": "unauthorized"}, status=401)
            return

        try:
            body = self._read_json()
        except ValueError as exc:
            self._send_json({"ok": False, "error": f"invalid_json: {exc}"}, status=400)
            return

        path = parsed.path
        st = self.state

        if path == "/api/interact":
            self._send_json(st.interact(body))
        elif path == "/api/ctl":
            code, res = st.proxy_ctl(body)
            self._send_json(res, status=code)
        elif path == "/api/prompt/switch-to-pick":
            self._send_json({"ok": True, "state": st.switch_prompt_to_pick()})
        elif path == "/api/record/start":
            self._send_json({"ok": True, "state": st.start_recording(body.get("mode"), body.get("capture_keys"))})
        elif path == "/api/record/stop":
            st._stop_record_proc()
            st.broadcast()
            self._send_json({"ok": True, "state": st.snapshot()})
        elif path == "/api/record/mode":
            self._send_json({"ok": True, "state": st.set_record_mode(body.get("mode"), body.get("capture_keys"))})
        elif path == "/api/record/item/delete":
            self._send_json({"ok": True, "state": st.delete_item(int(body.get("index", -1)))})
        elif path == "/api/record/item/param":
            self._send_json({"ok": True, "state": st.set_item_param(int(body.get("index", -1)), str(body.get("param_name") or ""))})
        elif path == "/api/record/clear":
            self._send_json({"ok": True, "state": st.clear_items()})
        elif path == "/api/submit":
            self._send_json(st.submit(body))
        elif path == "/api/cancel":
            self._send_json(st.cancel())
        elif path == "/api/emergency-stop":
            self._send_json(st.emergency_stop())
        elif path == "/api/jobs/register":
            self._send_json(st.register_job(int(body.get("pid", 0)), str(body.get("label") or "")))
        elif path == "/api/jobs/unregister":
            self._send_json(st.unregister_job(int(body.get("pid", 0))))
        elif path == "/api/status":
            self._send_json({"ok": True, "state": st.set_working_status(str(body.get("status") or "idle"))})
        elif path == "/api/inbox/pop":
            entry = st.inbox_pop()
            self._send_json({"ok": True, "entry": entry})
        elif path == "/api/inbox/clear":
            self._send_json({"ok": True, "cleared": st.inbox_clear()})
        elif path == "/api/history/load":
            self._send_json(st.history_load(str(body.get("id") or "")))
        elif path == "/api/history/reuse":
            note_arg = body["note"] if "note" in body else None
            self._send_json(st.history_reuse(str(body.get("id") or ""), note_arg))
        elif path == "/api/history/delete":
            self._send_json(st.history_delete(str(body.get("id") or "")))
        elif path == "/api/history/clear":
            self._send_json({"ok": True, "cleared": st.history_clear()})
        elif path == "/api/clipboard":
            copied = copy_text_to_clipboard(str(body.get("text") or ""))
            self._send_json({"ok": True, "copied": copied})
        elif path == "/api/ui/resize":
            if st._ui_host:
                st._ui_host.resize(bool(body.get("expanded", False)))
            self._send_json({"ok": True})
        elif path == "/api/ui/show":
            exp_arg = body["expanded"] if "expanded" in body and body["expanded"] is not None else None
            res = st.show_ui(
                expanded=bool(exp_arg) if exp_arg is not None else None,
                activate=bool(body.get("activate", True)),
            )
            self._send_json(res)
        elif path == "/api/ui/hide":
            self._send_json({"ok": True, "hidden": st.hide_ui()})
        elif path == "/api/shutdown":
            self._send_json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()  # type: ignore[attr-defined]
        else:
            self._send_json({"ok": False, "error": "not_found"}, status=404)


def run_bridge(
    *,
    port: int = 0,
    open_ui: bool = True,
    ctl_cmd: Optional[Sequence[str]] = None,
    local_dir: Optional[Path] = None,
) -> int:
    root = local_dir or default_local_dir()
    ui_dir = Path(__file__).resolve().parent / "ui"
    token = secrets.token_hex(16)
    title_marker = f"AMIS Vibe Toolbar [{token[:6]}]"
    state = BridgeState(root, resolve_ctl_cmd(ctl_cmd), token, title_marker)
    server = BridgeHttpServer(("127.0.0.1", port), state, ui_dir)
    actual_port = server.server_address[1]
    state.port = actual_port
    state.url = f"http://127.0.0.1:{actual_port}/?token={token}"

    ui_host: Optional[Win32ToolbarHost] = None
    tray_icon: Optional[Win32TrayIcon] = None
    if open_ui:
        ui_host = Win32ToolbarHost(root, title_marker, on_hwnd=state.set_toolbar_hwnd)
        state.attach_ui_host(ui_host)
        ui_host.start(state.url)
        if os.name == "nt":
            def _tray_start_pick() -> None:
                state.start_recording()
                if ui_host is not None:
                    ui_host.ensure_visible(expanded=True, activate=True)

            tray_icon = Win32TrayIcon(
                is_visible=ui_host.is_window_visible,
                on_toggle=ui_host.toggle,
                on_start_pick=_tray_start_pick,
                on_emergency_stop=state.emergency_stop,
                on_quit=server.shutdown,
            )
            if tray_icon.start():
                state.attach_tray_icon(tray_icon)
            else:
                tray_icon = None

    state.write_bridge_file()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        state.stop_event.set()
        state._stop_record_proc()
        state.ctl_proxy.close()
        if state.active_prompt is not None:
            state.cancel()
        if tray_icon is not None:
            state.attach_tray_icon(None)
            tray_icon.close()
        if ui_host is not None:
            ui_host.close()
        server.server_close()
        state.remove_bridge_file()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AMIS Vibe interactive middleware bridge")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-ui", action="store_true", help="Do not launch Edge floating toolbar")
    parser.add_argument("--ctl", default="", help="Override amis_ctl path")
    parser.add_argument("--local-dir", default="", help="Local state dir (passed explicitly when relaunched elevated via UAC)")
    args = parser.parse_args(argv)
    ctl = resolve_ctl_cmd([args.ctl] if args.ctl else None)
    local_dir = Path(args.local_dir) if args.local_dir else None
    return run_bridge(port=args.port, open_ui=not args.no_ui, ctl_cmd=ctl, local_dir=local_dir)


if __name__ == "__main__":
    raise SystemExit(main())
