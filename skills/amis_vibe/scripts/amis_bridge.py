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
from typing import Any, Dict, List, Optional, Sequence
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


class Win32ToolbarHost:
    """Manages Edge App floating toolbar subprocess and Win32 TOPMOST positioning."""

    def __init__(self, local_dir: Path, title_marker: str, on_hwnd: Any = None) -> None:
        self.local_dir = local_dir
        self.title_marker = title_marker
        self.on_hwnd = on_hwnd
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.hwnd: int = 0
        self.expanded: bool = False
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self, url: str) -> bool:
        edge = find_edge_exe()
        if not edge:
            return False
        _, _, right, bottom = get_work_area()
        w, h = 320, 76
        x = max(0, right - w - 16)
        y = max(0, bottom - h - 16)
        profile = self.local_dir / "edge_profile"
        profile.mkdir(parents=True, exist_ok=True)
        args = [
            edge,
            f"--app={url}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            f"--window-size={w},{h}",
            f"--window-position={x},{y}",
        ]
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, creationflags=creation)
        threading.Thread(target=self._watch_hwnd, daemon=True).start()
        return True

    def _find_window_by_marker(self) -> int:
        if os.name != "nt":
            return 0
        user32 = ctypes.windll.user32
        found = 0
        EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            nonlocal found
            if not user32.IsWindowVisible(hwnd):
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

    def _apply_bounds(self, hwnd: int, expanded: bool) -> None:
        if os.name != "nt" or not hwnd:
            return
        left, top, right, bottom = get_work_area()
        if expanded:
            w = min(460, max(340, right - left - 32))
            h = min(640, max(420, bottom - top - 40))
        else:
            w, h = 320, 76
        x = max(left, right - w - 16)
        y = max(top, bottom - h - 16)
        HWND_TOPMOST = wintypes.HWND(-1)
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        ctypes.windll.user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def _watch_hwnd(self) -> None:
        deadline = time.monotonic() + 18.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            hwnd = self._find_window_by_marker()
            if hwnd:
                with self._lock:
                    self.hwnd = hwnd
                    exp = self.expanded
                self._apply_bounds(hwnd, exp)
                if self.on_hwnd:
                    self.on_hwnd(hwnd)
                return
            time.sleep(0.25)

    def resize(self, expanded: bool) -> None:
        with self._lock:
            self.expanded = expanded
            hwnd = self.hwnd
        if not hwnd:
            hwnd = self._find_window_by_marker()
            if hwnd:
                with self._lock:
                    self.hwnd = hwnd
                if self.on_hwnd:
                    self.on_hwnd(hwnd)
        if hwnd:
            self._apply_bounds(hwnd, expanded)

    def close(self) -> None:
        self._stop.set()
        hwnd = self.hwnd
        if os.name == "nt" and hwnd:
            try:
                WM_CLOSE = 0x0010
                ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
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


class BridgeState:
    """Thread-safe state machine coordinating prompts, recording, highlights, inbox, history, and jobs."""

    MAX_HISTORY = 50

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
        self.port: int = 0
        self.url: str = ""

    def attach_ui_host(self, host: Win32ToolbarHost) -> None:
        self._ui_host = host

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
        self.inbox_file.write_text(
            json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=2) + "\n",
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
        rec = {
            "id": str(entry.get("id") or secrets.token_hex(4)),
            "created_at": str(entry.get("created_at") or now_iso()),
            "record_mode": "passthrough" if entry.get("record_mode") == "passthrough" else "block",
            "items": items_copy,
            "note": str(entry.get("note") or ""),
            "summary": str(entry.get("summary") or ""),
        }
        if not rec["summary"]:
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
                "pid": os.getpid(),
            }

    def subscribe_sse(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self.lock:
            self._sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue) -> None:
        with self.lock:
            self._sse_clients = [c for c in self._sse_clients if c is not q]

    def broadcast(self, event_obj: Optional[Dict[str, Any]] = None) -> None:
        msg = event_obj if event_obj is not None else {"type": "state", "state": self.snapshot()}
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
            self._ui_host.resize(True)
        self.broadcast()

        finished = ev.wait(timeout=max(1.0, timeout_sec))

        self._stop_record_proc()
        self._sync_highlights_async([])
        if self._ui_host:
            self._ui_host.resize(False)

        with self.lock:
            if self.active_prompt is prompt:
                self.active_prompt = None
            if not self.recording:
                self.status = "idle"
            resp = prompt["response"]
            self.items.clear()
        self.broadcast()

        if not finished or resp is None:
            return {
                "ok": False,
                "cancelled": True,
                "reason": "timeout",
                "answer_type": "timeout",
                "selected": None,
                "items": [],
                "note": "",
            }
        return resp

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
                if items_copy or note:
                    entry_id = secrets.token_hex(4)
                    self._record_history_entry({
                        "id": entry_id,
                        "created_at": now_iso(),
                        "record_mode": rec_mode,
                        "items": items_copy,
                        "note": note,
                        "summary": self._build_prompt_summary(entry_id, items_copy, note),
                    })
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

    def history_list(self) -> List[Dict[str, Any]]:
        with self.lock:
            return self._load_history()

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
            entries = self.state.history_list()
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
        elif path == "/api/ui/resize":
            if st._ui_host:
                st._ui_host.resize(bool(body.get("expanded", False)))
            self._send_json({"ok": True})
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
    if open_ui:
        ui_host = Win32ToolbarHost(root, title_marker, on_hwnd=state.set_toolbar_hwnd)
        state.attach_ui_host(ui_host)
        ui_host.start(state.url)

    state.write_bridge_file()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        state.stop_event.set()
        state._stop_record_proc()
        if state.active_prompt is not None:
            state.cancel()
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
    args = parser.parse_args(argv)
    ctl = resolve_ctl_cmd([args.ctl] if args.ctl else None)
    return run_bridge(port=args.port, open_ui=not args.no_ui, ctl_cmd=ctl)


if __name__ == "__main__":
    raise SystemExit(main())
