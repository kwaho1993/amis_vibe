"""Standalone AMIS Apps WebView host & HTTP/SSE API server (stdlib + Edge --app)."""
from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence
import urllib.error
import urllib.request
from urllib.parse import parse_qs, unquote, urlparse

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import amis_app_pack  # noqa: E402
import amis_bridge  # noqa: E402
import amis_rpa  # noqa: E402


class AppWindowHost:
    """Launches and centers Edge --app desktop window using a dedicated app_edge_profile."""

    def __init__(self, local_dir: Path, title_marker: str, on_close: Any = None) -> None:
        self.local_dir = local_dir
        self.title_marker = title_marker
        self.on_close = on_close
        self.proc: Optional[subprocess.Popen[bytes]] = None
        self.hwnd: int = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self, url: str) -> bool:
        edge = amis_bridge.find_edge_exe()
        if not edge:
            return False
        left, top, right, bottom = amis_bridge.get_work_area()
        w = min(980, max(720, right - left - 80))
        h = min(740, max(540, bottom - top - 80))
        x = left + max(0, (right - left - w) // 2)
        y = top + max(0, (bottom - top - h) // 2)
        profile = self.local_dir / "app_edge_profile"
        profile.mkdir(parents=True, exist_ok=True)
        args = amis_bridge.build_edge_app_args(edge, url, profile, w, h, x, y)
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(args, creationflags=creation)
        threading.Thread(target=self._watch_window, daemon=True).start()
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

    def _watch_window(self) -> None:
        deadline = time.monotonic() + 20.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            hwnd = self._find_window_by_marker()
            if hwnd:
                with self._lock:
                    self.hwnd = hwnd
                break
            time.sleep(0.25)

        if os.name == "nt" and self.hwnd:
            user32 = ctypes.windll.user32
            while not self._stop.is_set():
                if not user32.IsWindow(self.hwnd):
                    if self.on_close:
                        self.on_close()
                    return
                time.sleep(0.5)
        elif self.proc is not None:
            while not self._stop.is_set():
                if self.proc.poll() is not None:
                    if self.on_close:
                        self.on_close()
                    return
                time.sleep(0.5)

    def focus(self) -> bool:
        if os.name != "nt":
            return False
        hwnd = self.hwnd or self._find_window_by_marker()
        if not hwnd:
            return False
        self.hwnd = hwnd
        user32 = ctypes.windll.user32
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        return bool(user32.SetForegroundWindow(hwnd))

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


class AppHostState:
    """Thread-safe backend state for AMIS Apps shell."""

    def __init__(self, local_dir: Path, ctl_cmd: List[str], token: str, title_marker: str) -> None:
        self.store = amis_app_pack.AppPackStore(local_dir)
        self.store.ensure_dirs()
        self.local_dir = self.store.root
        self.state_file = self.store.state_file
        self.ctl_cmd = ctl_cmd
        self.token = token
        self.title_marker = title_marker

        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.port: int = 0
        self.url: str = ""
        self._ui_host: Optional[AppWindowHost] = None
        self._sse_clients: List[queue.Queue] = []

        self.running_pack_id: Optional[str] = None
        self.active_run_id: Optional[str] = None
        self.active_ctl_pid: int = 0
        self.stop_requested: bool = False
        self.last_run: Optional[Dict[str, Any]] = None

    def attach_ui_host(self, host: AppWindowHost) -> None:
        self._ui_host = host

    def write_state_file(self) -> None:
        payload = {
            "port": self.port,
            "token": self.token,
            "pid": os.getpid(),
            "started_at": amis_app_pack._now_iso(),
            "url": self.url,
            "title_marker": self.title_marker,
        }
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.state_file)

    def remove_state_file(self) -> None:
        try:
            if self.state_file.is_file():
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                if int(data.get("pid", 0)) == os.getpid():
                    self.state_file.unlink(missing_ok=True)
        except Exception:
            pass

    def subscribe_sse(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self.lock:
            self._sse_clients.append(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue) -> None:
        with self.lock:
            self._sse_clients = [c for c in self._sse_clients if c is not q]

    def broadcast(self, event_obj: Dict[str, Any]) -> None:
        with self.lock:
            clients = list(self._sse_clients)
        for q in clients:
            try:
                q.put_nowait(event_obj)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event_obj)
                except Exception:
                    pass

    def app_snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "ok": True,
                "running": self.running_pack_id is not None,
                "running_pack_id": self.running_pack_id,
                "active_run_id": self.active_run_id,
                "last_run": self.last_run,
                "pid": os.getpid(),
            }

    def start_run(self, pack_id: str, inputs: Mapping[str, Any], settings: Mapping[str, Any]) -> Dict[str, Any]:
        with self.lock:
            if self.running_pack_id is not None:
                return {"ok": False, "code": "busy", "error": f"이미 '{self.running_pack_id}' 실행 중입니다."}
            self.store.get_pack(pack_id)
            run_id = secrets.token_hex(6)
            self.running_pack_id = pack_id
            self.active_run_id = run_id
            self.active_ctl_pid = 0
            self.stop_requested = False

        self.broadcast({"type": "run_started", "pack_id": pack_id, "run_id": run_id})

        def _on_pid(pid: int) -> None:
            with self.lock:
                self.active_ctl_pid = pid
                abort_now = self.stop_requested
            if abort_now:
                amis_bridge._terminate_pid(pid)

        def _worker() -> None:
            out_event: Dict[str, Any]
            try:
                res = self.store.run_pack(
                    pack_id,
                    inputs=inputs,
                    settings=settings,
                    ctl=self.ctl_cmd,
                    raw_values=False,
                    on_pid=_on_pid,
                )
                with self.lock:
                    was_stopped = self.stop_requested
                if was_stopped:
                    out_event = {
                        "type": "run_error",
                        "pack_id": pack_id,
                        "run_id": run_id,
                        "code": "emergency_stop",
                        "error": "긴급중지로 작업이 중단되었습니다.",
                    }
                else:
                    out_event = {"type": "run_finished", "pack_id": pack_id, "run_id": run_id, **res}
            except amis_rpa.AmisRpaError as exc:
                out_event = {
                    "type": "run_error",
                    "pack_id": pack_id,
                    "run_id": run_id,
                    "code": exc.code or "action_failed",
                    "error": exc.message,
                }
            except Exception as exc:
                out_event = {
                    "type": "run_error",
                    "pack_id": pack_id,
                    "run_id": run_id,
                    "code": "internal",
                    "error": str(exc),
                }
            with self.lock:
                self.running_pack_id = None
                self.active_run_id = None
                self.active_ctl_pid = 0
                self.stop_requested = False
                self.last_run = out_event
            self.broadcast(out_event)

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "pack_id": pack_id, "run_id": run_id}

    def emergency_stop(self) -> Dict[str, Any]:
        with self.lock:
            self.stop_requested = True
            pid = self.active_ctl_pid
            running = self.running_pack_id
        if pid > 0:
            amis_bridge._terminate_pid(pid)
        self.broadcast({"type": "stopped", "pack_id": running, "killed_pid": pid})
        return {"ok": True, "killed_pid": pid, "running_pack_id": running}


class AppHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], state: AppHostState, ui_dir: Path) -> None:
        self.state = state
        self.ui_dir = ui_dir
        super().__init__(addr, AppHandler)


class AppHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    @property
    def state(self) -> AppHostState:
        return self.server.state  # type: ignore[attr-defined]

    @property
    def ui_dir(self) -> Path:
        return self.server.ui_dir  # type: ignore[attr-defined]

    def _check_token(self, qp: Dict[str, List[str]]) -> bool:
        hdr = self.headers.get("X-Amis-Token", "")
        qtok = (qp.get("token") or [""])[0]
        return secrets.compare_digest(hdr, self.state.token) or secrets.compare_digest(qtok, self.state.token)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def _send_bytes(self, content: bytes, ctype: str, status: int = 200, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(content)
        self.close_connection = True

    def _send_json(self, obj: Any, status: int = 200) -> None:
        self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status=status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qp = parse_qs(parsed.query)
        path = parsed.path

        if path == "/":
            html = (self.ui_dir / "index.html").read_text(encoding="utf-8")
            html = html.replace("__TITLE__", self.state.title_marker).replace("__TOKEN__", self.state.token)
            self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/app.css":
            self._send_bytes((self.ui_dir / "app.css").read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/app.js":
            self._send_bytes((self.ui_dir / "app.js").read_bytes(), "application/javascript; charset=utf-8")
            return

        if not self._check_token(qp):
            self._send_json({"ok": False, "error": "unauthorized"}, status=401)
            return

        if path.startswith("/packs/") and path.endswith("/custom_view.html"):
            parts = path.strip("/").split("/")
            if len(parts) == 3:
                try:
                    pid = amis_app_pack._safe_pack_id(unquote(parts[1]))
                    cfile = self.state.store.pack_dir(pid) / "custom_view.html"
                    if cfile.is_file():
                        self._send_bytes(cfile.read_bytes(), "text/html; charset=utf-8")
                        return
                except Exception:
                    pass
            self._send_json({"ok": False, "error": "not_found"}, status=404)
            return

        if path == "/api/health":
            self._send_json(self.state.app_snapshot())
            return

        if path == "/api/status":
            try:
                st = amis_rpa.status(ctl=self.state.ctl_cmd)
                self._send_json({
                    "ok": True,
                    "status": {
                        "version": st.version,
                        "self_elevated": st.self_elevated,
                        "desktop": st.desktop,
                        "desktop_is_default": st.desktop_is_default,
                        "amis_process_running": st.amis_process_running,
                        "amis_running": st.amis_running,
                        "amis_elevated": st.amis_elevated,
                        "uipi_ok": st.uipi_ok,
                        "pending_message_box": st.pending_message_box,
                        "amis_hwnd": st.amis_hwnd,
                        "amis_title": st.amis_title,
                        "warnings": st.warnings,
                    },
                })
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)})
            return

        if path == "/api/packs":
            packs = self.state.store.list_packs()
            self._send_json({"ok": True, "count": len(packs), "packs": packs, **self.state.app_snapshot()})
            return

        if path.startswith("/api/packs/"):
            pid_raw = unquote(path[len("/api/packs/"):]).strip("/")
            try:
                self._send_json({"ok": True, "pack": self.state.store.get_pack(pid_raw)})
            except FileNotFoundError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=404)
            except amis_rpa.ProtocolError as exc:
                self._send_json({"ok": False, "error": exc.message}, status=400)
            return

        if path == "/api/events":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            q = self.state.subscribe_sse()
            try:
                init = json.dumps({"type": "hello", **self.state.app_snapshot()}, ensure_ascii=False)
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

        try:
            if path.startswith("/api/packs/"):
                rest = path[len("/api/packs/"):].strip("/").split("/")
                if len(rest) == 2 and rest[1] == "prefs":
                    prefs = st.store.set_prefs(unquote(rest[0]), body.get("settings") or body)
                    self._send_json({"ok": True, "prefs": prefs})
                    return
                if len(rest) == 2 and rest[1] == "run":
                    out = st.start_run(unquote(rest[0]), body.get("inputs") or {}, body.get("settings") or {})
                    self._send_json(out, status=200 if out.get("ok") else 409)
                    return
                if len(rest) == 2 and rest[1] == "delete":
                    deleted = st.store.delete_pack(unquote(rest[0]))
                    st.broadcast({"type": "packs_changed"})
                    self._send_json({"ok": True, "deleted": deleted})
                    return

            if path == "/api/stop":
                self._send_json(st.emergency_stop())
                return

            if path == "/api/export":
                pack_ids = list(body.get("pack_ids") or [])
                zip_bytes = st.store.export_packs(pack_ids)
                assert isinstance(zip_bytes, bytes)
                fname = f"{pack_ids[0]}.amispack.zip" if len(pack_ids) == 1 else "amis_apps_bundle.amispack.zip"
                self._send_bytes(
                    zip_bytes,
                    "application/zip",
                    extra_headers={"Content-Disposition": f'attachment; filename="{fname}"'},
                )
                return

            if path == "/api/import/inspect":
                raw = base64.b64decode(str(body.get("zip_b64") or ""), validate=True)
                rep = st.store.inspect_bundle_bytes(raw)
                rep.pop("_internal_packs", None)
                self._send_json(rep)
                return

            if path == "/api/import/commit":
                raw = base64.b64decode(str(body.get("zip_b64") or ""), validate=True)
                conflict = str(body.get("conflict") or "overwrite")
                res = st.store.import_bundle_bytes(raw, approve=True, conflict=conflict)
                st.broadcast({"type": "packs_changed"})
                self._send_json(res)
                return

            if path == "/api/clipboard":
                copied = amis_bridge.copy_text_to_clipboard(str(body.get("text") or ""))
                self._send_json({"ok": True, "copied": copied})
                return

            if path == "/api/focus":
                focused = st._ui_host.focus() if st._ui_host else False
                self._send_json({"ok": True, "focused": focused})
                return

            if path == "/api/elevate":
                if os.name != "nt":
                    self._send_json({"ok": False, "error": "Windows only"}, status=400)
                    return
                entry = Path(__file__).resolve()
                exe = Path(sys.executable)
                pythonw = exe.with_name("pythonw.exe")
                target_exe = str(pythonw if pythonw.is_file() else exe)
                rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", target_exe, f'"{entry}"', str(entry.parent), 1)
                if rc <= 32:
                    self._send_json({"ok": False, "error": f"UAC elevation cancelled or failed (code={rc})"})
                    return
                self._send_json({"ok": True, "elevating": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()  # type: ignore[attr-defined]
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()  # type: ignore[attr-defined]
                return

            self._send_json({"ok": False, "error": "not_found"}, status=404)
        except (amis_rpa.AmisRpaError, FileNotFoundError, ValueError) as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)


def check_existing_app(local_dir: Path) -> Optional[Dict[str, Any]]:
    sf = local_dir / "app_host.json"
    if not sf.is_file():
        return None
    try:
        info = json.loads(sf.read_text(encoding="utf-8"))
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(info['port'])}/api/health",
            headers={"X-Amis-Token": str(info["token"])},
        )
        with urllib.request.urlopen(req, timeout=1.0) as resp:
            if resp.status == 200:
                return info
    except Exception:
        pass
    return None


def focus_or_shutdown_existing(action: str, local_dir: Path) -> bool:
    info = check_existing_app(local_dir)
    if not info:
        return False
    ep = "/api/focus" if action == "focus" else "/api/shutdown"
    req = urllib.request.Request(
        f"http://127.0.0.1:{int(info['port'])}{ep}",
        data=b"{}",
        method="POST",
        headers={"X-Amis-Token": str(info["token"]), "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def run_app(
    *,
    port: int = 0,
    open_ui: bool = True,
    ctl_cmd: Optional[Sequence[str]] = None,
    local_dir: Optional[Path] = None,
) -> int:
    root = local_dir or amis_bridge.default_local_dir()
    if open_ui and check_existing_app(root):
        focus_or_shutdown_existing("focus", root)
        return 0

    ui_dir = Path(__file__).resolve().parent / "app_ui"
    token = secrets.token_hex(16)
    title_marker = f"AMIS Apps [{token[:6]}]"
    ctl = amis_bridge.resolve_ctl_cmd(ctl_cmd)
    state = AppHostState(root, ctl, token, title_marker)
    server = AppHttpServer(("127.0.0.1", port), state, ui_dir)
    state.port = server.server_address[1]
    state.url = f"http://127.0.0.1:{state.port}/?token={token}"

    ui_host: Optional[AppWindowHost] = None
    if open_ui:
        ui_host = AppWindowHost(root, title_marker, on_close=lambda: threading.Thread(target=server.shutdown, daemon=True).start())
        state.attach_ui_host(ui_host)
        ui_host.start(state.url)

    state.write_state_file()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        state.stop_event.set()
        if state.active_ctl_pid > 0:
            amis_bridge._terminate_pid(state.active_ctl_pid)
        if ui_host is not None:
            ui_host.close()
        server.server_close()
        state.remove_state_file()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="AMIS Apps standalone WebView launcher")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-ui", action="store_true", help="Do not launch Edge app window")
    parser.add_argument("--ctl", default="", help="Override amis_ctl path")
    args = parser.parse_args(argv)
    ctl = amis_bridge.resolve_ctl_cmd([args.ctl] if args.ctl else None)
    return run_app(port=args.port, open_ui=not args.no_ui, ctl_cmd=ctl)


if __name__ == "__main__":
    raise SystemExit(main())
