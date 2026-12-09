"""Headless AMIS3 RPA Python wrapper & local recipe store (stdlib only; pandas optional)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import ast
import csv
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union
import urllib.error
import urllib.request
import uuid

__all__ = [
    "ctl_path",
    "find_ctl",
    "Condition",
    "SearchStep",
    "Locator",
    "Selector",
    "Table",
    "Row",
    "Cell",
    "StatusInfo",
    "WindowInfo",
    "TableObservation",
    "SnapshotStore",
    "AmisSession",
    "BridgeClient",
    "RecipeStore",
    "preflight",
    "SNAPSHOT_TTL_SEC",
    "is_ref_like",
    "parse_qualified_ref",
    "format_compact_tree",
    "promote_ref",
    "surfaces",
    "check_no_phi_literals",
    "extract_amis_tables_from_tree",
    "is_phi_column",
    "parse_where_expr",
    "run_once",
    "status",
    "windows",
    "tree",
    "find",
    "read",
    "table_read",
    "table_query",
    "table_observe",
    "popups",
    "pick",
    "highlight",
    "highlight_clear",
    "bridge_start",
    "bridge_stop",
    "bridge_status",
    "interact",
    "inbox_list",
    "inbox_pop",
    "inbox_clear",
    "emergency_stop",
    "AmisRpaError",
    "CtlNotFoundError",
    "AccessDeniedError",
    "AmisNotRunningError",
    "UnexpectedMessageBoxError",
    "AmbiguousTargetError",
    "TargetNotFoundError",
    "ActionFailedError",
    "TimeoutError",
    "ProtocolError",
    "PhiLiteralError",
    "EmergencyStoppedError",
    "ApprovalRequiredError",
    "StaleRefError",
]

ctl_path: Union[str, os.PathLike, None] = None


# ---- Exceptions ----

class AmisRpaError(Exception):
    def __init__(self, message: str = "", *, code: str = "", command: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.command = command


class CtlNotFoundError(AmisRpaError):
    pass


class AccessDeniedError(AmisRpaError):
    pass


class AmisNotRunningError(AmisRpaError):
    pass


class UnexpectedMessageBoxError(AmisRpaError):
    pass


class AmbiguousTargetError(AmisRpaError):
    pass


class TargetNotFoundError(AmisRpaError):
    pass


class ActionFailedError(AmisRpaError):
    pass


class TimeoutError(AmisRpaError):  # noqa: A001
    pass


class ProtocolError(AmisRpaError):
    pass


class PhiLiteralError(AmisRpaError):
    pass


class EmergencyStoppedError(AmisRpaError):
    pass


class ApprovalRequiredError(AmisRpaError):
    def __init__(
        self,
        message: str = "",
        *,
        code: str = "approval_required",
        command: str = "run",
        recipe_info: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message, code=code, command=command)
        self.recipe_info = recipe_info


class StaleRefError(AmisRpaError):
    pass


class ScreensUnavailableError(AmisRpaError):
    """Required screens are not usable in the active AMIS mask and could not be opened/brought in."""

    def __init__(self, message: str = "", *, code: str = "screens_not_in_active_mask",
                 command: str = "ensure-screens", screens: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message, code=code, command=command)
        self.screens = list(screens or [])


_ERROR_MAP = {
    "access_denied": AccessDeniedError,
    "amis_not_running": AmisNotRunningError,
    "unexpected_message_box": UnexpectedMessageBoxError,
    "ambiguous_target": AmbiguousTargetError,
    "target_not_found": TargetNotFoundError,
    "action_failed": ActionFailedError,
    "timeout": TimeoutError,
    "usage": ProtocolError,
    "internal": ProtocolError,
    "emergency_stop": EmergencyStoppedError,
    "approval_required": ApprovalRequiredError,
    "stale_ref": StaleRefError,
    "screens_not_in_active_mask": ScreensUnavailableError,
}


# ---- Write-action classification (approval gate) ----
# Only actions that persist or send data need user approval: buttons whose name contains one of
# these words, shortcut keys, and buttons inside an AMessageBox. Everything else (조회, open-window,
# selection, text entry) runs without approval.
CORE_WRITE_KEYWORDS: Tuple[str, ...] = ("저장", "전송", "삭제")
WRITE_KEYWORDS: Tuple[str, ...] = CORE_WRITE_KEYWORDS + (
    "확정", "승인", "완료", "서명",
    "등록", "수정", "반영", "적용",
    "접수", "취소", "보고",
)
READ_EXEMPT_KEYWORDS: Tuple[str, ...] = ("조회", "검색")
_MODIFIER_KEYS = frozenset({"ctrl", "control", "alt", "win", "lwin", "rwin", "meta"})


# AMIS screen captions embed a patient banner such as "(<등록번호> <성명> <성별>/<나이>)" in control *names*.
# Names are not covered by value redaction, so every redacted response is scrubbed of this pattern.
PATIENT_BANNER_RE = re.compile(r"\(\s*\d{6,10}\s+[^()\r\n]{1,40}\)")
PATIENT_BANNER_MASK = "(<환자정보 가림>)"


# AMIS "button edits" (Edit/ComboBox with an inner Button) name that Button after the field's *value*
# (e.g. the 병원등록번호 field's button is named with the registration number). Values are redacted but
# names are not, so inner Button names are masked unless they are fixed UI words.
EDIT_BUTTON_UI_NAMES = frozenset({"", "오픈", "닫기", "열기", "...", "▼", "▲", "◀", "▶", "검색", "조회", "삭제", "지우기"})
_VALUE_CONTAINER_TYPES = frozenset({"Edit", "ComboBox"})


def _mask_value_like(text: str) -> str:
    if text.isdigit():
        shape = "digits"
    elif re.fullmatch(r"[가-힣\s]+", text):
        shape = "hangul"
    else:
        shape = "mixed"
    return f"[REDACTED len={len(text)} shape={shape}]"


def scrub_patient_banner(obj: Any) -> Any:
    """Return a copy of ``obj`` with PHI hidden in control *names*: patient banners in every string,
    and value-carrying Button names inside Edit/ComboBox tree nodes."""
    if isinstance(obj, str):
        return PATIENT_BANNER_RE.sub(PATIENT_BANNER_MASK, obj) if "(" in obj else obj
    if isinstance(obj, dict):
        out = {k: scrub_patient_banner(v) for k, v in obj.items()}
        children = out.get("children")
        if out.get("control_type") in _VALUE_CONTAINER_TYPES and isinstance(children, list):
            for ch in children:
                if (isinstance(ch, dict) and ch.get("control_type") == "Button"
                        and isinstance(ch.get("name"), str) and ch["name"].strip() not in EDIT_BUTTON_UI_NAMES):
                    ch["name"] = _mask_value_like(ch["name"])
        return out
    if isinstance(obj, list):
        return [scrub_patient_banner(v) for v in obj]
    return obj


def classify_action_name(name: Any) -> Dict[str, Any]:
    """{'write': bool, 'matched': keyword}. '조회'/'검색' names are reads unless they hold a core write word."""
    text = re.sub(r"\s+", "", str(name or ""))
    core = next((k for k in CORE_WRITE_KEYWORDS if k in text), "")
    if core:
        return {"write": True, "matched": core}
    if any(k in text for k in READ_EXEMPT_KEYWORDS):
        return {"write": False, "matched": ""}
    hit = next((k for k in WRITE_KEYWORDS if k in text), "")
    return {"write": bool(hit), "matched": hit}


def classify_keys(keys: Optional[Sequence[str]]) -> Dict[str, Any]:
    """Ctrl/Alt/Win combinations and F-keys can trigger save shortcuts, so they count as writes."""
    matched: List[str] = []
    for key in keys or []:
        parts = [p.strip().lower() for p in str(key).split("+") if p.strip()]
        if any(p in _MODIFIER_KEYS or re.fullmatch(r"f\d{1,2}", p) for p in parts):
            matched.append(str(key))
    return {"write": bool(matched), "matched": matched}


# ---- Dynamic wait (AMIS loading/notification windows) ----
# AMIS shows a pooled top-level ``frmLoading`` window while a query runs (sometimes twice in a row,
# for a few ms each) and then a notification window titled " " for ~3 s. A WinEvent hook on the AMIS
# process sees every SHOW/HIDE in order, so even a 30 ms flash is not missed. Works from a
# non-elevated agent against an elevated AMIS (out-of-context hook).
LOADING_TITLE = "frmLoading"
NOTIFICATION_TITLE = " "
WAIT_SETTLE_S = 0.5
WAIT_TIMEOUT_S = 30.0
_IGNORED_WINDOW_CLASSES = ("IME", "MSCTFIME UI", "SysShadow", "tooltips_class32", "#32774")
_IGNORED_WINDOW_TITLES = ("TimerNativeWindow", "Default IME", "MSCTFIME UI")


def _wait_kind(title: str, cls: str) -> str:
    if title == LOADING_TITLE:
        return "loading"
    if title == NOTIFICATION_TITLE:
        return "notification"
    if cls in _IGNORED_WINDOW_CLASSES or title in _IGNORED_WINDOW_TITLES:
        return ""
    return "other"


def decide_wait(
    events: Sequence[Tuple[float, str, str]],
    *,
    now: float,
    action_end: float,
    settle_s: float = WAIT_SETTLE_S,
    timeout_s: float = WAIT_TIMEOUT_S,
    condition: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """Decide whether a dynamic wait is over. ``events`` are (time, "SHOW"|"HIDE", kind) in order,
    kind in loading/notification/other. Returns the result dict, or None to keep waiting.

    - notification shown (with or without loading)      -> done at the notification
    - another AMIS window shown (message box, popup)    -> done, caller classifies it
    - loading only                                     -> done ``settle_s`` after the last loading hide
    - nothing, condition given                         -> done when the condition holds
    - nothing, no condition                            -> done ``settle_s`` after the action (reloaded=False)
    """
    loading_count = sum(1 for _, ev, kind in events if ev == "SHOW" and kind == "loading")
    base = {"loading_count": loading_count}
    for t, ev, kind in events:
        if ev == "SHOW" and kind == "notification":
            return {"type": "notification", "reloaded": True, "at": t, **base}
        if ev == "SHOW" and kind == "other":
            return {"type": "window", "reloaded": loading_count > 0, "at": t, **base}
    if now - action_end >= timeout_s:
        return {"type": "timeout", "reloaded": loading_count > 0, "at": now, **base}
    if loading_count:
        last = [e for e in events if e[2] == "loading"][-1]
        if last[1] == "HIDE" and now - max(last[0], action_end) >= settle_s:
            return {"type": "loading", "reloaded": True, "at": last[0], **base}
        return None
    if condition is not None:
        return {"type": "condition", "reloaded": None, "at": now, **base} if condition else None
    if now - action_end >= settle_s:
        return {"type": "none", "reloaded": False, "at": now, **base}
    return None


class AmisWindowEvents:
    """Record SHOW/HIDE of the AMIS process's top-level windows (WinEvent hook on its own thread).

    Start it *before* the action: background Invoke only returns after AMIS has finished the query,
    so the loading window may already have come and gone."""

    def __init__(self, pid: int) -> None:
        self.pid = int(pid)
        self.events: List[Tuple[float, str, str]] = []
        self.installed = False
        self._tid = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="amis-winevent", daemon=True)

    def _run(self) -> None:
        import ctypes
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        proc_t = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        user32.SetWinEventHook.restype = wt.HANDLE
        user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, proc_t, wt.DWORD, wt.DWORD, wt.DWORD]
        names = {0x8002: "SHOW", 0x8003: "HIDE"}

        def callback(_hook, event, hwnd, id_obj, id_child, _thread, _ms):
            if id_obj != 0 or id_child != 0 or not hwnd or event not in names:
                return
            if user32.GetWindowLongW(hwnd, -16) & 0x40000000:  # WS_CHILD
                return
            title = ctypes.create_unicode_buffer(64)
            cls = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, title, 64)
            user32.GetClassNameW(hwnd, cls, 64)
            kind = _wait_kind(title.value, cls.value)
            if kind:
                self.events.append((time.monotonic(), names[event], kind))

        self._proc = proc_t(callback)
        self._tid = ctypes.windll.kernel32.GetCurrentThreadId()
        hook = user32.SetWinEventHook(0x8002, 0x8003, None, self._proc, self.pid, 0, 0)
        self.installed = bool(hook)
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if hook:
            user32.UnhookWinEvent(hook)

    def start(self) -> "AmisWindowEvents":
        if os.name == "nt" and self.pid > 0:
            self._thread.start()
            self._ready.wait(2.0)
        return self

    def stop(self) -> None:
        if self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
            self._thread.join(2.0)

    def wait(
        self,
        *,
        action_end: float,
        condition: Optional[Callable[[], bool]] = None,
        settle_s: float = WAIT_SETTLE_S,
        timeout_s: float = WAIT_TIMEOUT_S,
        poll_s: float = 0.05,
        condition_poll_s: float = 0.3,
    ) -> Dict[str, Any]:
        next_cond = 0.0
        cond_value: Optional[bool] = None
        while True:
            now = time.monotonic()
            if condition is not None and now >= next_cond:
                try:
                    cond_value = bool(condition())
                except AmisRpaError:
                    cond_value = False
                next_cond = time.monotonic() + condition_poll_s
                now = time.monotonic()
            res = decide_wait(list(self.events), now=now, action_end=action_end, settle_s=settle_s,
                              timeout_s=timeout_s, condition=cond_value)
            if res is not None:
                res["ms"] = int(round((res.pop("at") - action_end) * 1000)) if res["type"] != "timeout" else int(timeout_s * 1000)
                return res
            time.sleep(poll_s)


def _raise_for_error(command: str, err: Mapping[str, Any]) -> None:
    code = str(err.get("code", "action_failed"))
    message = str(err.get("message", "Unknown AMIS error"))
    exc_cls = _ERROR_MAP.get(code, AmisRpaError)
    raise exc_cls(message, code=code, command=command)


# ---- Binary Discovery ----

def find_ctl(explicit: Union[str, Sequence[str], os.PathLike, None] = None) -> List[str]:
    if explicit is not None:
        if isinstance(explicit, (str, os.PathLike)):
            p = Path(explicit).resolve()
            if not p.is_file():
                raise CtlNotFoundError(f"amis_ctl not found: {p}", code="ctl_not_found")
            if p.suffix.lower() == ".py":
                return [sys.executable, str(p)]
            return [str(p)]
        parts = [os.fspath(x) for x in explicit]
        if not parts:
            raise CtlNotFoundError("Empty ctl command sequence", code="ctl_not_found")
        return parts

    candidates: List[Tuple[str, Union[str, os.PathLike, None]]] = [
        ("amis_rpa.ctl_path", ctl_path),
        ("AMIS_CTL_EXE", os.environ.get("AMIS_CTL_EXE")),
        ("bundled", Path(__file__).resolve().parent / "bin" / "amis_ctl.exe"),
    ]
    for source, val in candidates:
        if not val:
            continue
        p = Path(val).resolve()
        if p.is_file():
            return [str(p)]
        if source != "bundled":
            raise CtlNotFoundError(f"{source} points to missing file: {p}", code="ctl_not_found")
    raise CtlNotFoundError(
        "amis_ctl.exe not found. Build it or set AMIS_CTL_EXE / amis_rpa.ctl_path.",
        code="ctl_not_found",
    )


# ---- Locator & Condition Builders ----

@dataclass
class Condition:
    kind: str = "match"  # "match" | "and" | "or"
    subject: str = "name"  # "name" | "value" | "type"
    match: str = "exact"  # "exact" | "contains" | "starts_with" | "ends_with" | "empty" | "not_empty" | "not_equal" | "not_contains"
    value: str = ""
    control_type: Union[str, int, None] = None
    children: List["Condition"] = field(default_factory=list)

    @classmethod
    def by_type(cls, control_type: Union[str, int]) -> "Condition":
        return cls(kind="match", subject="type", control_type=control_type)

    @classmethod
    def by_name(cls, value: str, match: str = "exact") -> "Condition":
        return cls(kind="match", subject="name", match=match, value=value)

    @classmethod
    def by_value(cls, value: str, match: str = "exact") -> "Condition":
        return cls(kind="match", subject="value", match=match, value=value)

    @classmethod
    def all_of(cls, *children: "Condition") -> "Condition":
        return cls(kind="and", children=list(children))

    @classmethod
    def any_of(cls, *children: "Condition") -> "Condition":
        return cls(kind="or", children=list(children))

    def to_dict(self) -> Dict[str, Any]:
        if self.kind in ("and", "or"):
            return {
                "kind": self.kind,
                "children": [c.to_dict() for c in self.children],
            }
        out: Dict[str, Any] = {"kind": "match", "subject": self.subject}
        if self.subject == "type":
            out["control_type"] = self.control_type
        else:
            out["match"] = self.match
            out["value"] = self.value
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Condition":
        kind = str(data.get("kind", "match"))
        if kind in ("and", "or"):
            return cls(
                kind=kind,
                children=[cls.from_dict(c) for c in data.get("children", [])],
            )
        return cls(
            kind="match",
            subject=str(data.get("subject", "name")),
            match=str(data.get("match", "exact")),
            value=str(data.get("value", "")),
            control_type=data.get("control_type"),
        )


@dataclass
class SearchStep:
    mode: str = "path"  # "path" | "depth"
    tree: str = "uia"  # "uia" | "msaa"
    path: List[int] = field(default_factory=list)
    depth: int = 2
    condition: Optional[Condition] = None
    preferred_index: int = -1

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"mode": self.mode, "tree": self.tree}
        if self.mode == "path":
            out["path"] = list(self.path)
        else:
            out["depth"] = self.depth
            if self.condition is not None:
                out["condition"] = self.condition.to_dict()
            if self.preferred_index >= 0:
                out["preferred_index"] = self.preferred_index
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SearchStep":
        cond = data.get("condition")
        return cls(
            mode=str(data.get("mode", "path")),
            tree=str(data.get("tree", "uia")),
            path=[int(x) for x in data.get("path", [])],
            depth=int(data.get("depth", 2)),
            condition=Condition.from_dict(cond) if isinstance(cond, Mapping) else None,
            preferred_index=int(data.get("preferred_index", -1)),
        )


@dataclass
class Locator:
    scope: str = "root"  # "root" | "subwindow"
    screen_code: str = ""
    window_name: str = ""
    popup: bool = False
    path_indexes: List[int] = field(default_factory=list)
    accessible_path: List[int] = field(default_factory=list)
    steps: List[SearchStep] = field(default_factory=list)
    timeout_ms: int = 10000
    x_ratio: float = 0.5
    y_ratio: float = 0.5
    popup_check_index: int = -1

    @classmethod
    def screen(cls, screen_code: str, *, popup: bool = False, timeout_ms: int = 10000) -> "Locator":
        return cls(scope="subwindow", screen_code=screen_code, popup=popup, timeout_ms=timeout_ms)

    @classmethod
    def window(cls, window_name: str, *, popup: bool = False, timeout_ms: int = 10000) -> "Locator":
        return cls(scope="subwindow", window_name=window_name, popup=popup, timeout_ms=timeout_ms)

    @classmethod
    def root(cls, *, popup: bool = False, timeout_ms: int = 10000) -> "Locator":
        return cls(scope="root", popup=popup, timeout_ms=timeout_ms)

    def _clone(self) -> "Locator":
        return Locator(
            scope=self.scope,
            screen_code=self.screen_code,
            window_name=self.window_name,
            popup=self.popup,
            path_indexes=list(self.path_indexes),
            accessible_path=list(self.accessible_path),
            steps=[SearchStep.from_dict(s.to_dict()) for s in self.steps],
            timeout_ms=self.timeout_ms,
            x_ratio=self.x_ratio,
            y_ratio=self.y_ratio,
            popup_check_index=self.popup_check_index,
        )

    def path(self, *indexes: int, tree: str = "uia") -> "Locator":
        loc = self._clone()
        if tree == "uia" and not loc.steps:
            loc.path_indexes.extend(int(i) for i in indexes)
        else:
            if loc.path_indexes and not loc.steps:
                loc.steps.append(SearchStep(mode="path", tree="uia", path=list(loc.path_indexes)))
                loc.path_indexes.clear()
            loc.steps.append(SearchStep(mode="path", tree=tree, path=[int(i) for i in indexes]))
        return loc

    def accessible(self, *indexes: int) -> "Locator":
        loc = self._clone()
        loc.accessible_path.extend(int(i) for i in indexes)
        return loc

    def depth(
        self,
        depth: int = 2,
        *,
        tree: str = "uia",
        control_type: Union[str, int, None] = None,
        name: Optional[str] = None,
        name_match: str = "exact",
        value: Optional[str] = None,
        value_match: str = "exact",
        condition: Optional[Condition] = None,
        preferred_index: int = -1,
    ) -> "Locator":
        loc = self._clone()
        if loc.path_indexes and not loc.steps:
            loc.steps.append(SearchStep(mode="path", tree="uia", path=list(loc.path_indexes)))
            loc.path_indexes.clear()

        if condition is None:
            parts: List[Condition] = []
            if control_type is not None:
                parts.append(Condition.by_type(control_type))
            if name is not None:
                parts.append(Condition.by_name(name, match=name_match))
            if value is not None:
                parts.append(Condition.by_value(value, match=value_match))
            if not parts:
                raise ValueError("Specify condition or at least one of control_type/name/value.")
            condition = parts[0] if len(parts) == 1 else Condition.all_of(*parts)

        loc.steps.append(
            SearchStep(
                mode="depth",
                tree=tree,
                depth=depth,
                condition=condition,
                preferred_index=preferred_index,
            )
        )
        return loc

    def panel(self, name: str) -> "Locator":
        ct = "CustomControl" if name == "데이터 패널" else "PaneControl"
        return self.depth(1, tree="uia", control_type=ct, name=name, name_match="exact")

    def as_popup(self, enabled: bool = True) -> "Locator":
        loc = self._clone()
        loc.popup = enabled
        return loc

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "scope": self.scope,
            "popup": self.popup,
            "timeout_ms": self.timeout_ms,
        }
        if self.screen_code:
            out["screen_code"] = self.screen_code
        if self.window_name:
            out["window_name"] = self.window_name
        if self.path_indexes:
            out["path"] = list(self.path_indexes)
        if self.accessible_path:
            out["accessible_path"] = list(self.accessible_path)
        if self.steps:
            out["steps"] = [s.to_dict() for s in self.steps]
        if self.x_ratio != 0.5:
            out["x_ratio"] = self.x_ratio
        if self.y_ratio != 0.5:
            out["y_ratio"] = self.y_ratio
        if self.popup_check_index >= 0:
            out["popup_check_index"] = self.popup_check_index
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Locator":
        return cls(
            scope=str(data.get("scope", "subwindow" if (data.get("screen_code") or data.get("window_name")) else "root")),
            screen_code=str(data.get("screen_code", "")),
            window_name=str(data.get("window_name", "")),
            popup=bool(data.get("popup", False)),
            path_indexes=[int(x) for x in data.get("path", [])],
            accessible_path=[int(x) for x in data.get("accessible_path", [])],
            steps=[SearchStep.from_dict(s) for s in data.get("steps", [])],
            timeout_ms=int(data.get("timeout_ms", 10000)),
            x_ratio=float(data.get("x_ratio", 0.5)),
            y_ratio=float(data.get("y_ratio", 0.5)),
            popup_check_index=int(data.get("popup_check_index", -1)),
        )


Selector = Locator


# ---- Data Models ----

class Cell(str):
    column: str = ""

    def __new__(cls, value: str, column: str = "") -> "Cell":
        obj = super().__new__(cls, value)
        obj.column = column
        return obj


@dataclass
class Row:
    columns: List[str]
    values: List[str]
    ordinal: int = -1


_PHI_COLUMN_SUBSTRINGS = (
    "등록번호",
    "환자번호",
    "병록번호",
    "차트번호",
    "환자명",
    "성명",
    "주민번호",
    "주민등록",
    "생년월일",
    "전화",
    "연락처",
    "휴대폰",
    "핸드폰",
    "주소",
    "patient",
    "ptid",
    "rrn",
    "birth",
    "phone",
    "mobile",
    "address",
)


def is_phi_column(name: str) -> bool:
    """Return True if column header looks like patient/PHI identifier."""
    low = name.strip().lower()
    if not low:
        return False
    if low in ("이름", "name"):
        return True
    return any(tok in low for tok in _PHI_COLUMN_SUBSTRINGS)


def _normalize_col_list(cols: Union[str, Sequence[str], None]) -> List[str]:
    if cols is None:
        return []
    raw_items: Iterable[str]
    if isinstance(cols, str):
        raw_items = re.split(r"[,;]", cols)
    else:
        raw_items = (part for item in cols for part in re.split(r"[,;]", str(item)))
    seen: set[str] = set()
    out: List[str] = []
    for item in raw_items:
        tok = item.strip()
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def parse_where_expr(expr: Union[str, Tuple[str, str, str]]) -> Tuple[str, str, str]:
    """Parse 'COL=VAL', 'COL!=VAL', 'COL~=VAL', 'COL^=VAL', 'COL$=VAL', or (col, op, val)."""
    if isinstance(expr, tuple):
        if len(expr) != 3:
            raise ValueError(f"Expected 3-tuple (col, op, val), got {expr!r}")
        col, op, val = str(expr[0]).strip(), str(expr[1]).strip().lower(), str(expr[2])
        if op not in ("eq", "ne", "contains", "startswith", "endswith"):
            raise ValueError(f"Unsupported filter operator: {op!r}")
        return col, op, val
    text = str(expr)
    for sep, op in (("!=", "ne"), ("~=", "contains"), ("^=", "startswith"), ("$=", "endswith"), ("=", "eq")):
        idx = text.find(sep)
        if idx > 0:
            return text[:idx].strip(), op, text[idx + len(sep):]
    raise ValueError(f"Invalid where filter expression: {expr!r} (expected COL=VAL)")


@dataclass
class Table:
    columns: List[str]
    rows: List[List[str]]
    ordinals: List[int] = field(default_factory=list)
    redacted: bool = True
    truncated: bool = False
    total_row_count: int = 0
    all_columns: List[str] = field(default_factory=list)
    unredacted_columns: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    source_row_indices: List[int] = field(default_factory=list)

    def to_dicts(self) -> List[Dict[str, str]]:
        if not self.columns or len(set(self.columns)) != len(self.columns) or "" in self.columns:
            raise ValueError("Duplicate or empty column names cannot be converted to dict; use .columns and .rows.")
        return [dict(zip(self.columns, row)) for row in self.rows]

    def to_dataframe(self) -> Any:
        import pandas  # optional dependency
        return pandas.DataFrame(self.rows, columns=self.columns or None)

    def column_index(self, column: str, occurrence: int = 0) -> int:
        matches = [i for i, name in enumerate(self.columns) if name == column]
        if not matches:
            trimmed = column.strip()
            matches = [i for i, name in enumerate(self.columns) if name.strip() == trimmed]
        if not matches:
            raise KeyError(f"Column not found: {column}")
        if occurrence == 0:
            if len(matches) > 1:
                raise ValueError(f"Ambiguous duplicate column '{column}'; pass 1-based occurrence.")
            return matches[0]
        if occurrence < 1 or occurrence > len(matches):
            raise IndexError(f"Column '{column}' occurrence {occurrence} out of range (1..{len(matches)})")
        return matches[occurrence - 1]

    def find_rows(self, column: str, value: str, *, occurrence: int = 0) -> List[Tuple[int, List[str]]]:
        col_idx = self.column_index(column, occurrence=occurrence)
        found: List[Tuple[int, List[str]]] = []
        for idx, row in enumerate(self.rows):
            if col_idx < len(row) and row[col_idx] == value:
                ordinal = self.ordinals[idx] if idx < len(self.ordinals) else idx
                found.append((ordinal, row))
        return found

    def query(
        self,
        *,
        where: Union[str, Sequence[Union[str, Tuple[str, str, str]]]] = (),
        select: Union[str, Sequence[str], None] = None,
        limit: int = 0,
    ) -> "Table":
        """Filter rows by predicates and optionally project selected columns."""
        raw_preds = [where] if isinstance(where, str) else list(where)
        preds = [(self.column_index(col), op, val) for col, op, val in (parse_where_expr(p) for p in raw_preds)]

        sel_names = _normalize_col_list(select)
        if sel_names:
            proj_indices = [self.column_index(c) for c in sel_names]
            out_cols = [self.columns[i] for i in proj_indices]
        else:
            proj_indices = list(range(len(self.columns)))
            out_cols = list(self.columns)

        out_rows: List[List[str]] = []
        out_ordinals: List[int] = []
        out_src_indices: List[int] = []

        for r_idx, row in enumerate(self.rows):
            matched = True
            for c_idx, op, target in preds:
                cell = row[c_idx] if c_idx < len(row) else ""
                if op == "eq":
                    matched = cell == target
                elif op == "ne":
                    matched = cell != target
                elif op == "contains":
                    matched = target in cell
                elif op == "startswith":
                    matched = cell.startswith(target)
                elif op == "endswith":
                    matched = cell.endswith(target)
                if not matched:
                    break
            if not matched:
                continue
            out_rows.append([row[i] if i < len(row) else "" for i in proj_indices])
            out_ordinals.append(self.ordinals[r_idx] if r_idx < len(self.ordinals) else r_idx)
            out_src_indices.append(self.source_row_indices[r_idx] if r_idx < len(self.source_row_indices) else (r_idx + 1))
            if limit > 0 and len(out_rows) >= limit:
                break

        return Table(
            columns=out_cols,
            rows=out_rows,
            ordinals=out_ordinals,
            redacted=self.redacted,
            truncated=self.truncated,
            total_row_count=self.total_row_count or len(self.rows),
            all_columns=list(self.all_columns or self.columns),
            unredacted_columns=list(self.unredacted_columns),
            warnings=list(self.warnings),
            source_row_indices=out_src_indices,
        )

    def expected_checks(
        self,
        row_index: int,
        columns: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        row = self.rows[row_index]
        target_cols = list(columns) if columns is not None else self.columns
        checks: List[Dict[str, Any]] = []
        seen_counts: Dict[str, int] = {}
        for col_name in target_cols:
            if columns is None:
                occ = seen_counts.get(col_name, 0) + 1
                seen_counts[col_name] = occ
                total_same = sum(1 for c in self.columns if c == col_name)
                use_occ = occ if total_same > 1 else 0
            else:
                use_occ = 0
            idx = self.column_index(col_name, occurrence=use_occ)
            checks.append({"column": col_name, "occurrence": use_occ, "value": row[idx]})
        return checks


@dataclass
class StatusInfo:
    version: str
    self_elevated: bool
    amis_running: bool
    amis_elevated: bool
    uipi_ok: bool
    pending_message_box: Optional[bool]
    amis_hwnd: str
    amis_title: str
    desktop: str = ""
    desktop_is_default: bool = True
    amis_process_running: bool = False
    warnings: List[str] = field(default_factory=list)


def _parse_status(res: Mapping[str, Any]) -> StatusInfo:
    d = res.get("data", {})
    raw_pmb = d.get("pending_message_box")
    pmb: Optional[bool] = None if raw_pmb is None else bool(raw_pmb)
    return StatusInfo(
        version=str(d.get("version", "")),
        self_elevated=bool(d.get("self_elevated", False)),
        amis_running=bool(d.get("amis_running", False)),
        amis_elevated=bool(d.get("amis_elevated", False)),
        uipi_ok=bool(d.get("uipi_ok", True)),
        pending_message_box=pmb,
        amis_hwnd=str(d.get("amis_hwnd", "")),
        amis_title=str(d.get("amis_title", "")),
        desktop=str(d.get("desktop", "")),
        desktop_is_default=bool(d.get("desktop_is_default", True)),
        amis_process_running=bool(d.get("amis_process_running", False)),
        warnings=[str(w) for w in res.get("warnings", [])],
    )


@dataclass
class WindowInfo:
    name: str
    screen_code: str
    path: List[int]
    enabled: bool
    offscreen: bool
    # None when the bundled amis_ctl.exe predates active-window detection.
    active: Optional[bool] = None
    visible: Optional[bool] = None
    hwnd: str = ""


def _opt_bool(value: Any) -> Optional[bool]:
    return None if value is None else bool(value)


def _window_info(w: Mapping[str, Any]) -> WindowInfo:
    return WindowInfo(
        name=str(w.get("name", "")),
        screen_code=str(w.get("screen_code", "")),
        path=[int(x) for x in w.get("path", [])],
        enabled=bool(w.get("enabled", False)),
        offscreen=bool(w.get("offscreen", True)),
        active=_opt_bool(w.get("active")),
        visible=_opt_bool(w.get("visible")),
        hwnd=str(w.get("hwnd", "")),
    )


@dataclass
class TableObservation:
    rows: int
    first_exists: bool
    first_value: str
    redacted: bool


SNAPSHOT_TTL_SEC = 300.0
_QUALIFIED_REF_RE = re.compile(r"^@(s[0-9a-f]{6,12}):(e[1-9][0-9]*)$", re.IGNORECASE)
_INTERACTIVE_CONTROL_TYPES = frozenset({
    "Button",
    "Edit",
    "ComboBox",
    "CheckBox",
    "RadioButton",
    "TabItem",
    "ListItem",
    "MenuItem",
    "MenuBar",
    "SplitButton",
    "Hyperlink",
    "TreeItem",
    "Slider",
    "Spinner",
    "Table",
    "DataGrid",
    "DataItem",
})


def _get_snapshot_ttl(ttl_sec: Optional[float] = None) -> float:
    if ttl_sec is not None:
        return float(ttl_sec)
    raw = os.environ.get("AMIS_RPA_SNAPSHOT_TTL", "").strip()
    if raw:
        try:
            return float(raw)
        except ValueError:
            pass
    return SNAPSHOT_TTL_SEC


def _normalize_control_type(ct: Any) -> str:
    s = str(ct or "").strip()
    if len(s) > 7 and s.lower().endswith("control"):
        return s[:-7]
    return s


def is_ref_like(value: Any) -> bool:
    """Return True when value looks like a snapshot ref (`@sXXXX:eN` or invalid bare `@eN`)."""
    return isinstance(value, str) and value.strip().startswith("@")


def parse_qualified_ref(ref: str, *, command: str = "ref") -> Tuple[str, str, str]:
    """Parse and normalize a snapshot-qualified ref `@sXXXX:eN` (rejects bare `@eN`)."""
    raw = str(ref or "").strip()
    m = _QUALIFIED_REF_RE.fullmatch(raw)
    if not m:
        raise ProtocolError(
            f"Qualified ref required: @<snapshot_id>:e<N> (bare @eN is not allowed), got {ref!r}",
            code="invalid_ref",
            command=command,
        )
    snap_id = m.group(1).lower()
    node_id = m.group(2).lower()
    return f"@{snap_id}:{node_id}", snap_id, node_id


def _is_panel_anchor(norm_ct: str, name: str) -> Optional[str]:
    """Return full Locator control_type string when node is an AMIS panel anchor."""
    if not name or name.startswith("[REDACTED"):
        return None
    if norm_ct == "Pane" and name.startswith("aPanelControl"):
        return "PaneControl"
    if norm_ct == "Custom" and name == "데이터 패널":
        return "CustomControl"
    return None


def _build_node_selectors(
    base_selector: Mapping[str, Any],
    tree_kind: str,
    node_path: Sequence[int],
    anchor_stack: Sequence[Tuple[str, str, List[int]]],
    anchor_counts: Mapping[str, int],
) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    base_loc = Locator.from_dict(base_selector)
    exact_loc = base_loc.path(*node_path, tree=tree_kind) if node_path else base_loc
    exact_sel = exact_loc.to_dict()

    can_anchor = (
        tree_kind.lower() == "uia"
        and base_selector.get("scope") == "subwindow"
        and not base_selector.get("steps")
        and not base_selector.get("path")
    )
    if can_anchor:
        for anchor_name, anchor_ct, anchor_path in reversed(anchor_stack):
            if anchor_path and anchor_counts.get(anchor_name, 0) == 1:
                prom = Locator.from_dict(base_selector).depth(
                    len(anchor_path),
                    tree="uia",
                    control_type=anchor_ct,
                    name=anchor_name,
                    name_match="exact",
                )
                rel_tail = list(node_path[len(anchor_path):])
                if rel_tail:
                    prom = prom.path(*rel_tail, tree="uia")
                return exact_sel, prom.to_dict(), "panel_anchor"

    return exact_sel, dict(exact_sel), "direct_path"


DISABLED_TREE_WARNING = (
    "대상 화면/컨트롤이 비활성(enabled: false)입니다. 다른 마스크의 화면이면 읽기만 되고 클릭·입력·표 조회는 "
    "실패합니다. 조작하려면 먼저 `ensure-screens <CODE>`로 활성 마스크에 가져오세요."
)


def _tree_data_with_warnings(res: Mapping[str, Any]) -> Any:
    """`tree` payload with the response warnings (e.g. max_depth clamped to 12) kept alongside it,
    plus a warning when the scanned anchor is disabled (e.g. a screen in another AMIS mask)."""
    data = res.get("data")
    if isinstance(data, dict) and res.get("warnings"):
        data.setdefault("warnings", list(res.get("warnings") or []))
    if isinstance(data, dict) and isinstance(data.get("root"), Mapping) and data["root"].get("enabled") is False:
        warnings = data.setdefault("warnings", [])
        if DISABLED_TREE_WARNING not in warnings:
            warnings.append(DISABLED_TREE_WARNING)
    return data


_MISSING_SCREEN_MARK = "기준 AMIS 화면을 찾지 못했습니다"


def _payload_screen_code(payload: Mapping[str, Any]) -> str:
    sel = payload.get("selector")
    sel = sel if isinstance(sel, Mapping) else payload
    return str(sel.get("screen_code") or "")


def _explain_missing_screen(
    command: str,
    payload: Mapping[str, Any],
    exc: AmisRpaError,
    list_windows: Callable[[], List[Mapping[str, Any]]],
) -> None:
    """amis_ctl only resolves *enabled* screens for actions/table reads, so a screen open in another
    mask fails as "기준 AMIS 화면을 찾지 못했습니다". Check the open windows once and, if the screen is
    open but disabled, raise the real cause (`screens_not_in_active_mask`) instead."""
    code = _payload_screen_code(payload)
    if not code or _MISSING_SCREEN_MARK not in (exc.message or ""):
        return
    try:
        wins = [w for w in list_windows() if str(w.get("screen_code") or "") == code]
    except AmisRpaError:
        return
    if wins and all(w.get("enabled") is False for w in wins):
        raise ScreensUnavailableError(
            f"{code} 화면은 열려 있지만 다른 마스크에 있어 비활성입니다(읽기만 가능). "
            f"조작하려면 먼저 `ensure-screens {code}`로 활성 마스크에 가져오세요.",
            command=command,
            screens=[{"screen_code": code, "was": "other_mask", "status": "disabled"}],
        ) from exc


def _deepest_depth(node: Any, depth: int = 0) -> int:
    if not isinstance(node, Mapping):
        return -1
    return max([depth] + [_deepest_depth(ch, depth + 1) for ch in node.get("children", []) or []])


def format_compact_tree(tree_data: Mapping[str, Any], *, interactive: bool = False) -> Dict[str, Any]:
    """Format an annotated `tree` payload into ultra-compact single-line ref entries."""
    root = tree_data.get("root")
    lines: List[str] = []
    tables: List[Dict[str, Any]] = []

    def _is_interactive_node(node: Mapping[str, Any], norm_ct: str) -> bool:
        if norm_ct in _INTERACTIVE_CONTROL_TYPES:
            return True
        summary = node.get("table_summary")
        if isinstance(summary, Mapping) and summary.get("is_amis_table") is True:
            return True
        pat = node.get("pattern")
        if isinstance(pat, Mapping) and pat.get("id") not in (None, "", "generic_control", "container", "static_text"):
            return True
        return False

    def _walk(node: Any, depth: int) -> None:
        if not isinstance(node, Mapping):
            return
        norm_ct = _normalize_control_type(node.get("control_type", ""))
        summary = node.get("table_summary")
        is_amis_tbl = isinstance(summary, Mapping) and summary.get("is_amis_table") is True
        if is_amis_tbl:
            tables.append({
                "ref": node.get("ref", ""),
                "name": str(node.get("name", "")),
                "path": [int(x) for x in node.get("path", [])],
                "row_count": summary.get("row_count"),
                "columns": list(summary.get("columns", [])),
            })

        include = (not interactive) or _is_interactive_node(node, norm_ct)
        if include:
            indent = "  " * depth
            ref = str(node.get("ref", "") or "-")
            name = str(node.get("name", ""))
            parts = [f"{indent}{ref} [{norm_ct or 'Control'}] {json.dumps(name, ensure_ascii=False)}"]
            path = node.get("path")
            if isinstance(path, Sequence) and not isinstance(path, (str, bytes)) and len(path) > 0:
                parts.append(f"path=[{','.join(str(int(x)) for x in path)}]")
            if node.get("enabled") is False:
                parts.append("disabled")
            if node.get("offscreen") is True:
                parts.append("offscreen")
            if node.get("has_value") and node.get("value"):
                parts.append(f"value={json.dumps(str(node.get('value', '')), ensure_ascii=False)}")
            if is_amis_tbl:
                cols = json.dumps(list(summary.get("columns", [])), ensure_ascii=False)
                parts.append(f"AMIS_TABLE rows={summary.get('row_count')} cols={cols}")
            elif node.get("table_pruned"):
                parts.append("TABLE(pruned)")
            pat = node.get("pattern")
            if isinstance(pat, Mapping) and pat.get("id") and pat.get("id") != "generic_control":
                parts.append(f"pattern={pat.get('id')}")
            lines.append(" ".join(parts))

        for ch in node.get("children", []) or []:
            _walk(ch, depth + 1)

    _walk(root, 0)
    max_depth = tree_data.get("max_depth")
    depth_limited = isinstance(max_depth, (int, float)) and _deepest_depth(root) >= int(max_depth)
    hints: List[str] = []
    if depth_limited:
        if int(max_depth) < 12:
            hints.append(f"깊이 {int(max_depth)} 제한에 도달했습니다. 더 깊은 요소가 있을 수 있으니 --max-depth를 올리세요(최대 12).")
        else:
            hints.append("최대 깊이 12에 도달했습니다. 더 깊은 요소는 하위 패널의 path/Ref를 대상으로 tree를 다시 실행하세요.")
    if tree_data.get("truncated"):
        hints.append("노드 수 제한으로 잘렸습니다. --max-nodes를 올리거나(최대 600) 하위 패널을 대상으로 다시 실행하세요.")
    return {
        "snapshot_id": str(tree_data.get("snapshot_id", "")),
        "scope_key": str(tree_data.get("scope_key", "")),
        "interactive_only": bool(interactive),
        "node_count": len(lines),
        "total_visited": int(tree_data.get("visited", len(lines))),
        "tables_pruned": int(tree_data.get("tables_pruned", 0)),
        "truncated": bool(tree_data.get("truncated", False)),
        "max_depth": max_depth,
        "depth_limited": bool(depth_limited),
        "lines": lines,
        "tables": tables,
        "hints": hints,
        "warnings": list(tree_data.get("warnings", []) or []),
    }


class SnapshotStore:
    """Short-lived snapshot index storing `@snapshot_id:eN` refs under ~/.amis_rpa/local/snapshots/."""

    MAX_SNAPSHOTS = 12

    def __init__(self, root: Union[str, os.PathLike, None] = None) -> None:
        base = RecipeStore(root).snapshots_dir
        self.dir = base
        self.index_path = base / "index.json"

    @staticmethod
    def scope_key_for(base_selector: Mapping[str, Any], tree_kind: str = "uia") -> str:
        key_obj = {
            "scope": str(base_selector.get("scope", "root")),
            "screen_code": str(base_selector.get("screen_code", "")),
            "window_name": str(base_selector.get("window_name", "")),
            "popup": bool(base_selector.get("popup", False)),
            "path": list(base_selector.get("path", [])),
            "steps": list(base_selector.get("steps", [])),
            "tree": str(tree_kind or "uia").lower(),
        }
        return json.dumps(key_obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def _load_index(self) -> Dict[str, Any]:
        if not self.index_path.is_file():
            return {"latest_by_scope": {}, "history": []}
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("latest_by_scope", {})
                data.setdefault("history", [])
                return data
        except Exception:
            pass
        return {"latest_by_scope": {}, "history": []}

    def _save_index(self, index: Mapping[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def save_from_tree(
        self,
        tree_data: Dict[str, Any],
        base_selector: Mapping[str, Any],
        *,
        tree_kind: str = "uia",
        ttl_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        root = tree_data.get("root")
        if not isinstance(root, dict):
            return {}

        anchor_counts: Dict[str, int] = {}

        def _count_anchors(node: Any) -> None:
            if not isinstance(node, Mapping):
                return
            norm_ct = _normalize_control_type(node.get("control_type", ""))
            name = str(node.get("name", ""))
            if _is_panel_anchor(norm_ct, name):
                anchor_counts[name] = anchor_counts.get(name, 0) + 1
            for ch in node.get("children", []) or []:
                _count_anchors(ch)

        _count_anchors(root)

        snap_id = "s" + uuid.uuid4().hex[:8]
        scope_key = self.scope_key_for(base_selector, tree_kind)
        refs: Dict[str, Dict[str, Any]] = {}
        counter = 0

        def _assign(node: Any, anchor_stack: List[Tuple[str, str, List[int]]]) -> None:
            nonlocal counter
            if not isinstance(node, dict):
                return
            counter += 1
            ref_id = f"@{snap_id}:e{counter}"
            node["ref"] = ref_id

            norm_ct = _normalize_control_type(node.get("control_type", ""))
            name = str(node.get("name", ""))
            node_path = [int(x) for x in node.get("path", [])]
            anchor_ct = _is_panel_anchor(norm_ct, name)
            next_stack = anchor_stack + ([(name, anchor_ct, node_path)] if anchor_ct else [])

            exact_sel, prom_loc, strategy = _build_node_selectors(
                base_selector, tree_kind, node_path, next_stack, anchor_counts
            )
            entry: Dict[str, Any] = {
                "ref": ref_id,
                "path": node_path,
                "control_type": norm_ct,
                "name": name,
                "name_redacted": name.startswith("[REDACTED"),
                "has_value": bool(node.get("has_value", False)),
                "value": str(node.get("value", "")),
                "enabled": bool(node.get("enabled", True)),
                "offscreen": bool(node.get("offscreen", False)),
                "selector": exact_sel,
                "promoted_locator": prom_loc,
                "anchor_strategy": strategy,
                "panel_anchors": [a[0] for a in next_stack],
            }
            if isinstance(node.get("pattern"), Mapping):
                entry["pattern"] = dict(node["pattern"])
            if isinstance(node.get("table_summary"), Mapping):
                entry["table_summary"] = dict(node["table_summary"])
            refs[ref_id] = entry

            for ch in node.get("children", []) or []:
                _assign(ch, next_stack)

        _assign(root, [])
        effective_ttl = _get_snapshot_ttl(ttl_sec)
        created_at = time.time()
        snap_doc = {
            "snapshot_id": snap_id,
            "scope_key": scope_key,
            "tree": str(tree_kind or "uia").lower(),
            "base_selector": dict(base_selector),
            "created_at": created_at,
            "ttl_sec": effective_ttl,
            "ref_count": len(refs),
            "refs": refs,
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{snap_id}.json").write_text(
            json.dumps(snap_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        index = self._load_index()
        index["latest_by_scope"][scope_key] = snap_id
        history = [h for h in index.get("history", []) if h != snap_id]
        history.append(snap_id)
        while len(history) > self.MAX_SNAPSHOTS:
            old_id = history.pop(0)
            old_path = self.dir / f"{old_id}.json"
            if old_path.is_file():
                try:
                    old_path.unlink()
                except OSError:
                    pass
        index["history"] = history
        self._save_index(index)

        tree_data["snapshot_id"] = snap_id
        tree_data["scope_key"] = scope_key
        return snap_doc

    def load_snapshot(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        path = self.dir / f"{snapshot_id}.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def lookup_ref(
        self,
        ref: str,
        *,
        command: str = "ref",
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        canonical_ref, snap_id, _ = parse_qualified_ref(ref, command=command)
        snap = self.load_snapshot(snap_id)
        if snap is None:
            raise StaleRefError(
                f"스냅샷 '{snap_id}'를 찾을 수 없습니다. `tree` 명령으로 새 스냅샷을 취득하세요.",
                code="stale_ref",
                command=command,
            )

        index = self._load_index()
        scope_key = str(snap.get("scope_key", ""))
        latest = index.get("latest_by_scope", {}).get(scope_key)
        if latest and latest != snap_id:
            raise StaleRefError(
                f"스냅샷 '{snap_id}'가 같은 화면의 최신 스냅샷('{latest}')으로 대체되었습니다. 새 ref를 사용하세요.",
                code="stale_ref",
                command=command,
            )

        cur_now = time.time() if now is None else now
        ttl = float(snap.get("ttl_sec", _get_snapshot_ttl()))
        created_at = float(snap.get("created_at", 0.0))
        if ttl > 0 and (cur_now - created_at) > ttl:
            raise StaleRefError(
                f"스냅샷 '{snap_id}'가 만료되었습니다 (TTL {int(ttl)}초 초과). `tree` 명령으로 새 스냅샷을 취득하세요.",
                code="stale_ref",
                command=command,
            )

        entry = snap.get("refs", {}).get(canonical_ref)
        if not isinstance(entry, dict):
            raise StaleRefError(
                f"스냅샷 '{snap_id}' 안에 참조 '{canonical_ref}'가 없습니다.",
                code="stale_ref",
                command=command,
            )
        return snap, entry


def _verify_ref_live(
    find_fn: Any,
    canonical_ref: str,
    entry: Mapping[str, Any],
    *,
    read_fn: Any = None,
    command: str = "ref",
) -> Dict[str, Any]:
    """Verify ref against live UIA/MSAA target (control_type & non-redacted name match)."""
    sel = entry.get("selector", {})
    has_chain = bool(sel.get("path") or sel.get("steps"))
    if not has_chain:
        if read_fn is None:
            return {"control_type": entry.get("control_type", ""), "name": entry.get("name", "")}
        try:
            live = read_fn(sel)
        except (TargetNotFoundError, AmbiguousTargetError) as exc:
            raise StaleRefError(
                f"대상 {canonical_ref}가 현재 화면에서 더 이상 유효하지 않습니다: {exc.message}",
                code="stale_ref",
                command=command,
            ) from exc
        exp_name = str(entry.get("name", ""))
        exp_ct = _normalize_control_type(entry.get("control_type", ""))
        live_name = str(live.get("name", ""))
        if (
            exp_name
            and not entry.get("name_redacted")
            and not exp_name.startswith("[REDACTED")
            and exp_ct not in ("Edit", "Document", "DataItem")
            and live_name != exp_name
        ):
            raise StaleRefError(
                f"대상 {canonical_ref}의 이름이 변경되었습니다 ({exp_name!r} -> {live_name!r}). 새 `tree` 스냅샷을 취득하세요.",
                code="stale_ref",
                command=command,
            )
        return live

    try:
        res = find_fn(sel, 2)
    except TargetNotFoundError as exc:
        raise StaleRefError(
            f"대상 {canonical_ref}가 현재 화면에서 사라졌습니다: {exc.message}",
            code="stale_ref",
            command=command,
        ) from exc
    except AmbiguousTargetError as exc:
        raise StaleRefError(
            f"대상 {canonical_ref}가 현재 화면에서 모호해졌습니다: {exc.message}",
            code="stale_ref",
            command=command,
        ) from exc

    samples = res.get("samples") or []
    total = int(res.get("total_count", len(samples)))
    if total == 0 or not samples:
        raise StaleRefError(
            f"대상 {canonical_ref}가 현재 화면에 존재하지 않습니다. 새 `tree` 스냅샷을 취득하세요.",
            code="stale_ref",
            command=command,
        )
    if total > 1:
        raise StaleRefError(
            f"대상 {canonical_ref}가 현재 화면에서 {total}개로 모호해졌습니다.",
            code="stale_ref",
            command=command,
        )

    live = samples[0]
    exp_ct = _normalize_control_type(entry.get("control_type", ""))
    live_ct = _normalize_control_type(live.get("control_type", ""))
    if exp_ct and live_ct and exp_ct.lower() != live_ct.lower():
        raise StaleRefError(
            f"대상 {canonical_ref}의 컨트롤 타입이 변경되었습니다 ({exp_ct} -> {live_ct}). 새 `tree` 스냅샷을 취득하세요.",
            code="stale_ref",
            command=command,
        )

    exp_name = str(entry.get("name", ""))
    live_name = str(live.get("name", ""))
    if (
        exp_name
        and not entry.get("name_redacted")
        and not exp_name.startswith("[REDACTED")
        and exp_ct not in ("Edit", "Document", "DataItem")
        and live_name != exp_name
    ):
        raise StaleRefError(
            f"대상 {canonical_ref}의 이름이 변경되었습니다 ({exp_name!r} -> {live_name!r}). 새 `tree` 스냅샷을 취득하세요.",
            code="stale_ref",
            command=command,
        )
    return live


def _coerce_selector(selector: Union[Locator, Mapping[str, Any]]) -> Dict[str, Any]:
    if isinstance(selector, Locator):
        return selector.to_dict()
    if isinstance(selector, Mapping):
        return dict(selector)
    raise TypeError(f"Expected Locator or dict, got {type(selector).__name__}")


def _parse_table(res: Mapping[str, Any]) -> Table:
    data = res.get("data", {})
    raw_rows = data.get("rows", [])
    rows = [list(r.get("cells", [])) for r in raw_rows]
    ordinals = [int(r.get("ordinal", idx)) for idx, r in enumerate(raw_rows)]
    cols = list(data.get("columns", []))
    return Table(
        columns=cols,
        rows=rows,
        ordinals=ordinals,
        redacted=bool(res.get("redacted", True)),
        truncated=bool(data.get("truncated", False)),
        total_row_count=int(data.get("row_count", len(rows))),
        all_columns=list(data.get("all_columns") or cols),
        unredacted_columns=list(data.get("unredacted_columns", [])),
        warnings=[str(w) for w in res.get("warnings", [])],
        source_row_indices=[idx + 1 for idx in range(len(rows))],
    )


def _prepare_safe_table_query(
    where: Union[str, Sequence[Union[str, Tuple[str, str, str]]]],
    select: Union[str, Sequence[str], None],
    unredact_columns: Union[str, Sequence[str], None],
    raw_values: bool,
) -> Tuple[List[Tuple[str, str, str]], List[str], Optional[List[str]], List[str], List[str]]:
    raw_preds = [where] if isinstance(where, str) else list(where)
    parsed_preds = [parse_where_expr(p) for p in raw_preds]
    sel_list = _normalize_col_list(select)
    explicit_unredact = _normalize_col_list(unredact_columns)

    candidates: List[str] = []
    for c in [col for col, _, _ in parsed_preds] + sel_list + explicit_unredact:
        if c not in candidates:
            candidates.append(c)

    safe_unredact: List[str] = []
    phi_warnings: List[str] = []
    if not raw_values:
        for c in candidates:
            if is_phi_column(c):
                phi_warnings.append(f"PHI 보호 대상 열은 자동 해제되지 않습니다: {c}")
            else:
                safe_unredact.append(c)

    fetch_cols: Optional[List[str]] = None
    if sel_list:
        fetch_cols = list(sel_list)
        for col, _, _ in parsed_preds:
            if col not in fetch_cols:
                fetch_cols.append(col)

    return parsed_preds, sel_list, fetch_cols, safe_unredact, phi_warnings


def _format_table_query_result(tbl: Table, source_total: int, extra_warnings: Sequence[str] = ()) -> Dict[str, Any]:
    filtered_warnings: List[str] = []
    for w in list(tbl.warnings) + list(extra_warnings):
        if w not in filtered_warnings:
            filtered_warnings.append(w)
    unique_cols = len(set(tbl.columns)) == len(tbl.columns) and "" not in tbl.columns
    rows_out: List[Dict[str, Any]] = []
    for idx, row in enumerate(tbl.rows):
        entry: Dict[str, Any] = {
            "row_index": tbl.source_row_indices[idx] if idx < len(tbl.source_row_indices) else (idx + 1),
            "ordinal": tbl.ordinals[idx] if idx < len(tbl.ordinals) else idx,
            "cells": dict(zip(tbl.columns, row)) if unique_cols else list(row),
        }
        rows_out.append(entry)
    return {
        "ok": True,
        "total_rows": source_total,
        "matched_rows": len(rows_out),
        "columns": list(tbl.columns),
        "all_columns": list(tbl.all_columns or tbl.columns),
        "unredacted_columns": list(tbl.unredacted_columns),
        "redacted": tbl.redacted,
        "warnings": filtered_warnings,
        "rows": rows_out,
    }


# ---- Session & One-Shot Execution ----

_TRANSPORTS = ("auto", "local", "bridge")


def _process_elevated() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _transport_mode(explicit: Optional[str] = None) -> str:
    mode = (explicit or os.environ.get("AMIS_RPA_TRANSPORT") or "auto").strip().lower()
    if mode not in _TRANSPORTS:
        raise ProtocolError(f"Unknown transport '{mode}' (auto|local|bridge)", code="usage", command="transport")
    return mode


def _choose_transport(mode: str, self_elevated: bool, bridge_state: Optional[Mapping[str, Any]]) -> str:
    """auto: go through the bridge only when it is elevated and we are not (UIPI blocks us)."""
    if mode in ("local", "bridge"):
        return mode
    if not self_elevated and bridge_state is not None and bool(bridge_state.get("elevated")):
        return "bridge"
    return "local"


def _needs_elevated_bridge(st: "StatusInfo") -> bool:
    """AMIS runs elevated and this (non-elevated) side is blocked by UIPI."""
    return bool(st.desktop_is_default and st.amis_running and st.amis_elevated and not st.uipi_ok and not st.self_elevated)


class AmisSession:
    """Persistent `amis_ctl.exe serve` session over UTF-8 JSON-Lines pipes."""

    def __init__(
        self,
        ctl: Union[str, Sequence[str], os.PathLike, None] = None,
        *,
        raw_values: bool = False,
        timeout: float = 30.0,
        use_bridge: bool = True,
        transport: Optional[str] = None,
        bridge: Optional["BridgeClient"] = None,
    ) -> None:
        self._ctl = find_ctl(ctl)
        self._transport = _transport_mode(transport)
        self._bridge_client = bridge
        self._via: Optional[str] = None
        self._bridge_epoch: Optional[int] = None
        self.raw_values = raw_values
        self.default_timeout = timeout
        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.RLock()
        self._next_id = 1
        self._bridge: Optional["BridgeClient"] = BridgeClient() if use_bridge else None
        self._stop_epoch: Optional[int] = None
        self._registered_pid: Optional[int] = None

    @property
    def via(self) -> str:
        """'bridge' when commands are relayed through the elevated amis_bridge, else 'local'."""
        return self._select_transport()

    def _select_transport(self) -> str:
        if self._via is not None:
            return self._via
        state: Optional[Dict[str, Any]] = None
        client = self._bridge_client or BridgeClient()
        if self._transport != "local":
            state = client.state()
        via = _choose_transport(self._transport, _process_elevated(), state)
        if via == "bridge":
            if state is None:
                raise ProtocolError("AMIS bridge is not running (transport=bridge)", code="internal", command="transport")
            self._bridge_client = client
            self._bridge_epoch = int(state.get("stop_epoch", 0))
        self._via = via
        return via

    def _attach_proc_to_bridge(self, proc: subprocess.Popen[str]) -> None:
        if not self._bridge or proc.pid <= 0:
            return
        res = self._bridge.register_job(proc.pid, "amis_ctl serve")
        if res is not None:
            self._stop_epoch = int(res.get("stop_epoch", 0))
            self._registered_pid = proc.pid

    def start(self) -> "AmisSession":
        if self._select_transport() == "bridge":
            return self
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self
            self._proc = subprocess.Popen(
                self._ctl + ["serve"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
            self._attach_proc_to_bridge(self._proc)
            return self

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            reg_pid = self._registered_pid
            self._proc = None
            self._registered_pid = None
            self._stop_epoch = None
            if self._bridge and reg_pid:
                self._bridge.unregister_job(reg_pid)
            if proc is None:
                return
            try:
                if proc.poll() is None and proc.stdin is not None:
                    req = json.dumps({"id": self._next_id, "command": "quit"}, ensure_ascii=False) + "\n"
                    self._next_id += 1
                    proc.stdin.write(req)
                    proc.stdin.flush()
                    proc.stdin.close()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    proc.kill()
            finally:
                for stream in (proc.stdin, proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass

    def __enter__(self) -> "AmisSession":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _check_emergency_stop(self, command: str) -> None:
        if not self._bridge or self._stop_epoch is None:
            return
        st = self._bridge.state()
        if st is not None and int(st.get("stop_epoch", 0)) > self._stop_epoch:
            self.close()
            raise EmergencyStoppedError("Stopped via AMIS Vibe toolbar", code="emergency_stop", command=command)

    def request(
        self,
        command: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        raw: Optional[bool] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        payload = dict(params or {})
        use_raw = self.raw_values if raw is None else raw
        payload.setdefault("redact", not use_raw)
        effective_timeout = self.default_timeout if timeout is None else timeout
        res = self._send(command, payload, effective_timeout)
        if not res.get("ok"):
            try:
                _raise_for_error(command, res.get("error", {}))
            except TargetNotFoundError as exc:
                def list_windows() -> List[Mapping[str, Any]]:
                    wr = self._send("windows", {"redact": True}, effective_timeout)
                    if not wr.get("ok"):
                        raise ProtocolError("windows failed", code="internal", command="windows")
                    return list((wr.get("data") or {}).get("windows", []))
                _explain_missing_screen(command, payload, exc, list_windows)
                raise
        if payload.get("redact", True):
            res = scrub_patient_banner(res)
        return res

    def _send(self, command: str, payload: Dict[str, Any], effective_timeout: float) -> Dict[str, Any]:
        if self._select_transport() == "bridge":
            assert self._bridge_client is not None
            return self._bridge_client.ctl(command, payload, timeout=effective_timeout, stop_epoch=self._bridge_epoch)
        with self._lock:
            self._check_emergency_stop(command)
            if self._proc is None or self._proc.poll() is not None:
                self._proc = subprocess.Popen(
                    self._ctl + ["serve"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                )
                self._attach_proc_to_bridge(self._proc)
            proc = self._proc
            assert proc.stdin is not None and proc.stdout is not None
            req_id = self._next_id
            self._next_id += 1
            line = json.dumps({"id": req_id, "command": command, "params": payload}, ensure_ascii=False) + "\n"
            proc.stdin.write(line)
            proc.stdin.flush()

            result_box: Dict[str, Any] = {}
            err_box: List[BaseException] = []

            def _read_line() -> None:
                try:
                    raw_line = proc.stdout.readline()  # type: ignore[union-attr]
                    if not raw_line:
                        err_box.append(ProtocolError("amis_ctl serve closed stdout unexpectedly", code="internal", command=command))
                        return
                    result_box["data"] = json.loads(raw_line)
                except BaseException as exc:
                    err_box.append(exc)

            reader = threading.Thread(target=_read_line, daemon=True)
            reader.start()
            reader.join(effective_timeout)
            if reader.is_alive():
                try:
                    proc.kill()
                except Exception:
                    pass
                self._proc = None
                raise TimeoutError(f"amis_ctl serve timed out after {effective_timeout}s on '{command}'", code="timeout", command=command)
            if err_box:
                exc = err_box[0]
                if isinstance(exc, AmisRpaError):
                    raise exc
                raise ProtocolError(f"Invalid response from amis_ctl: {exc}", code="internal", command=command)
            return result_box["data"]

    # ---- High-level Methods ----

    def status(self) -> StatusInfo:
        return _parse_status(self.request("status"))

    def windows(self) -> List[WindowInfo]:
        d = self.request("windows")["data"]
        return [_window_info(w) for w in d.get("windows", [])]

    def resolve_ref(
        self,
        ref: str,
        *,
        verify_live: bool = True,
        command: str = "ref",
        store: Optional[SnapshotStore] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        snap_store = store or SnapshotStore()
        snap, entry = snap_store.lookup_ref(ref, command=command, now=now)
        live: Optional[Dict[str, Any]] = None
        if verify_live:
            live = _verify_ref_live(
                lambda sel, limit=2: self.find(sel, limit=limit),
                entry["ref"],
                entry,
                read_fn=lambda sel: self.read(sel, prop="name", timeout_ms=3000),
                command=command,
            )
        return {
            "ref": entry["ref"],
            "snapshot_id": snap["snapshot_id"],
            "entry": entry,
            "selector": dict(entry["selector"]),
            "promoted_locator": dict(entry.get("promoted_locator", entry["selector"])),
            "anchor_strategy": str(entry.get("anchor_strategy", "direct_path")),
            "live": live,
        }

    def _resolve_target(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        command: str,
        verify_ref: bool = True,
    ) -> Dict[str, Any]:
        if is_ref_like(selector):
            return self.resolve_ref(str(selector), verify_live=verify_ref, command=command)["selector"]
        return _coerce_selector(selector)

    def tree(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        tree_kind: str = "uia",
        max_depth: int = 12,
        max_nodes: int = 600,
        prune_tables: bool = True,
        save_snapshot: bool = True,
        snapshot_store: Optional[SnapshotStore] = None,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        resolved_sel = self._resolve_target(selector, command="tree")
        res = self.request(
            "tree",
            {
                "selector": resolved_sel,
                "tree": tree_kind,
                "max_depth": max_depth,
                "max_nodes": max_nodes,
                "prune_tables": prune_tables,
            },
            raw=raw,
        )
        data = _tree_data_with_warnings(res)
        if save_snapshot and isinstance(data, dict) and isinstance(data.get("root"), dict):
            (snapshot_store or SnapshotStore()).save_from_tree(data, resolved_sel, tree_kind=tree_kind)
        return data

    def read_screen_tables(
        self,
        screen_code: str,
        *,
        max_depth: int = 12,
        max_nodes: int = 600,
        unredact_columns: Union[str, Sequence[str], None] = None,
        raw: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Scan screen tree once (pruning table subtrees) and fast-read every detected AMIS table."""
        t_data = self.tree(
            Locator.screen(screen_code),
            max_depth=max_depth,
            max_nodes=max_nodes,
            prune_tables=True,
        )
        found = extract_amis_tables_from_tree(t_data)
        results: List[Dict[str, Any]] = []
        for entry in found:
            loc = Locator.screen(screen_code).path(*entry["path"])
            tbl = self.table_read(loc, unredact_columns=unredact_columns, raw=raw)
            results.append(
                {
                    "path": entry["path"],
                    "name": entry["name"],
                    "columns": list(tbl.columns),
                    "row_count": tbl.total_row_count,
                    "pattern": entry.get("pattern"),
                    "table": tbl,
                }
            )
        return results

    def find(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        limit: int = 20,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        resolved_sel = self._resolve_target(selector, command="find")
        return self.request(
            "find",
            {"selector": resolved_sel, "limit": limit},
            raw=raw,
        )["data"]

    def read(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        prop: str = "both",
        timeout_ms: int = 5000,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        resolved_sel = self._resolve_target(selector, command="read")
        return self.request(
            "read",
            {"selector": resolved_sel, "property": prop, "timeout_ms": timeout_ms},
            raw=raw,
        )["data"]

    def table_read(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        timeout_ms: int = 60000,
        max_rows: int = 0,
        columns: Union[str, Sequence[str], None] = None,
        unredact_columns: Union[str, Sequence[str], None] = None,
        raw: Optional[bool] = None,
    ) -> Table:
        params: Dict[str, Any] = {
            "selector": self._resolve_target(selector, command="table-read"),
            "timeout_ms": timeout_ms,
        }
        if max_rows > 0:
            params["max_rows"] = max_rows
        col_list = _normalize_col_list(columns)
        if col_list:
            params["columns"] = col_list
        unredact_list = _normalize_col_list(unredact_columns)
        if unredact_list:
            params["unredact_columns"] = unredact_list
        res = self.request("table-read", params, raw=raw, timeout=max(self.default_timeout, timeout_ms / 1000.0 + 10.0))
        return _parse_table(res)

    def table_query(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        where: Union[str, Sequence[Union[str, Tuple[str, str, str]]]] = (),
        select: Union[str, Sequence[str], None] = None,
        unredact_columns: Union[str, Sequence[str], None] = None,
        limit: int = 0,
        timeout_ms: int = 60000,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        use_raw = self.raw_values if raw is None else raw
        parsed_preds, sel_list, fetch_cols, safe_unredact, phi_warnings = _prepare_safe_table_query(
            where, select, unredact_columns, use_raw
        )
        tbl = self.table_read(
            selector,
            timeout_ms=timeout_ms,
            columns=fetch_cols,
            unredact_columns=safe_unredact or None,
            raw=use_raw,
        )
        filtered = tbl.query(where=parsed_preds, select=sel_list or None, limit=limit)
        return _format_table_query_result(filtered, tbl.total_row_count or len(tbl.rows), phi_warnings)

    def table_observe(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        flags: Sequence[str] = ("row_count", "first_row", "row_exists"),
        timeout_ms: int = 5000,
        raw: Optional[bool] = None,
    ) -> TableObservation:
        res = self.request(
            "table-observe",
            {"selector": self._resolve_target(selector, command="table-observe"), "flags": list(flags), "timeout_ms": timeout_ms},
            raw=raw,
        )
        d = res["data"]
        return TableObservation(
            rows=int(d.get("rows", 0)),
            first_exists=bool(d.get("first_exists", False)),
            first_value=str(d.get("first_value", "")),
            redacted=bool(res.get("redacted", True)),
        )

    def wait_table_change(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        before: Optional[TableObservation] = None,
        timeout: float = 10.0,
        poll_interval: float = 0.25,
        allow_empty: bool = False,
    ) -> TableObservation:
        resolved_sel = self._resolve_target(selector, command="wait_table_change")
        deadline = time.monotonic() + timeout
        last_obs: Optional[TableObservation] = None
        while time.monotonic() < deadline:
            obs = self.table_observe(resolved_sel, raw=True)
            last_obs = obs
            if before is None:
                if obs.first_exists or (allow_empty and obs.rows == 0):
                    return obs
            else:
                if obs.rows != before.rows or obs.first_value != before.first_value:
                    if obs.rows > 0 or allow_empty:
                        return obs
            time.sleep(poll_interval)
        if allow_empty and last_obs is not None and last_obs.rows == 0:
            return last_obs
        raise TimeoutError(f"Table did not change within {timeout}s", code="timeout", command="wait_table_change")

    def popups(
        self,
        *,
        screen_code: str = "",
        window_name: str = "",
        max_depth: int = 3,
        max_nodes: int = 200,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"max_depth": max_depth, "max_nodes": max_nodes}
        if screen_code:
            params["screen_code"] = screen_code
        if window_name:
            params["window_name"] = window_name
        return self.request("popups", params, raw=raw)["data"]

    def surfaces(
        self,
        *,
        kind: Optional[str] = None,
        popup_max_depth: int = 2,
        popup_max_nodes: int = 80,
        status: Optional[StatusInfo] = None,
    ) -> Dict[str, Any]:
        """Return unified active AMIS windows, modal message boxes, and open WinForms popups.

        `active_screen_code` is the work window active inside AMIS (read from the AMIS UI thread,
        so it is correct even while the agent's terminal holds the foreground).
        """
        st = status if status is not None else self.status()
        items: List[Dict[str, Any]] = []
        warnings: List[str] = list(st.warnings)
        active_screen_code = ""
        active_name = ""
        active_source = "unchecked"
        focused: Optional[Dict[str, Any]] = None

        if st.pending_message_box is True:
            items.append({
                "kind": "message_box",
                "name": "AMessageBox",
                "blocking": True,
                "selector": {"scope": "root", "popup": False},
            })

        if st.amis_running and st.uipi_ok:
            try:
                win_data = self.request("windows")["data"]
                active_screen_code = str(win_data.get("active_screen_code", ""))
                active_name = str(win_data.get("active_name", ""))
                # Older amis_ctl.exe builds do not report an active window at all.
                active_source = str(win_data.get("active_source", "unsupported"))
                raw_focus = win_data.get("focused")
                if isinstance(raw_focus, Mapping):
                    focused = {k: raw_focus.get(k, "") for k in ("control_type", "name", "screen_code")}
                for w in (_window_info(x) for x in win_data.get("windows", [])):
                    items.append({
                        "kind": "window",
                        "screen_code": w.screen_code,
                        "name": w.name,
                        "path": list(w.path),
                        "enabled": w.enabled,
                        "offscreen": w.offscreen,
                        "active": w.active,
                        "visible": w.visible,
                        "selector": (
                            Locator.screen(w.screen_code).to_dict()
                            if w.screen_code
                            else Locator.window(w.name).to_dict()
                        ),
                    })
            except AmisRpaError as exc:
                warnings.append(f"windows 조회 건너뜀: {exc.message}")

            try:
                pop = self.popups(max_depth=popup_max_depth, max_nodes=popup_max_nodes)
                if pop.get("open"):
                    p_tree = pop.get("tree") if isinstance(pop.get("tree"), Mapping) else {}
                    items.append({
                        "kind": "popup",
                        "hwnd": str(pop.get("hwnd", "")),
                        "name": str(p_tree.get("name", "")),
                        "control_type": _normalize_control_type(p_tree.get("control_type", "")),
                        "confirm_button": bool(pop.get("confirm_button", False)),
                        "truncated": bool(pop.get("truncated", False)),
                        "selector": {"scope": "root", "popup": True},
                    })
            except AmisRpaError as exc:
                warnings.append(f"popups 조회 건너뜀: {exc.message}")

        if kind:
            k_norm = kind.strip().lower()
            items = [s for s in items if s.get("kind") == k_norm]

        return {
            "amis_running": st.amis_running,
            "uipi_ok": st.uipi_ok,
            "desktop_is_default": st.desktop_is_default,
            "pending_message_box": st.pending_message_box,
            "active_screen_code": active_screen_code,
            "active_name": active_name,
            "active_source": active_source,
            "focused": focused,
            "count": len(items),
            "surfaces": items,
            "warnings": warnings,
        }

    def open_window(self, screen_code: str, *, timeout_ms: int = 15000) -> Dict[str, Any]:
        return self.request("open-window", {"screen_code": screen_code, "timeout_ms": timeout_ms})["data"]

    def ensure_screens(self, screen_codes: Sequence[str], *, timeout_ms: int = 15000) -> Dict[str, Any]:
        """Make sure every screen is open and enabled in the active AMIS mask.

        Screens already usable are left alone. Any other screen (closed, or open in another mask and
        therefore disabled) gets one `open-window` attempt (Ctrl+Space search + "가져오기"), which needs
        the AMIS foreground and real keyboard input: it works when someone is at the PC and fails under a
        screen saver/lock. If a screen is still not usable afterwards, raises `ScreensUnavailableError`
        (`screens_not_in_active_mask`) listing each screen's state and the open error.
        """
        codes = [c for c in dict.fromkeys(str(c).strip() for c in screen_codes) if c]

        def usable() -> Dict[str, bool]:
            return {w.screen_code: bool(w.enabled) for w in self.windows() if w.screen_code}

        before = usable()
        report: List[Dict[str, Any]] = []
        for code in codes:
            if before.get(code):
                report.append({"screen_code": code, "status": "ready"})
                continue
            entry: Dict[str, Any] = {"screen_code": code, "was": "other_mask" if code in before else "closed"}
            try:
                self.open_window(code, timeout_ms=timeout_ms)
                entry["status"] = "opened"
            except AmisRpaError as exc:
                entry["status"] = "failed"
                entry["error"] = {"code": exc.code, "message": exc.message}
            report.append(entry)
        if any(r["status"] != "ready" for r in report):
            after = usable()
            for r in report:
                if r["status"] == "opened" and not after.get(r["screen_code"]):
                    r["status"] = "failed"
                    r.setdefault("error", {"code": "not_enabled", "message": "열기 후에도 활성 마스크에서 사용할 수 없는 상태입니다."})
        failed = [r for r in report if r["status"] == "failed"]
        if failed:
            names = ", ".join(f"{r['screen_code']}({r['was']})" for r in failed)
            raise ScreensUnavailableError(
                f"활성 마스크에서 사용할 수 없는 화면: {names}. 화면 열기/가져오기는 키보드 입력이 필요해 "
                "화면보호기·잠금 중(무인)에는 할 수 없습니다. 필요한 화면을 활성 마스크에 열어 두세요.",
                screens=report,
            )
        return {"ok": True, "screens": report}

    def _amis_pid(self) -> int:
        pid = getattr(self, "_cached_amis_pid", None)
        if pid is None:
            pid = 0
            if os.name == "nt":
                try:
                    import ctypes
                    import ctypes.wintypes as wt
                    hwnd = int(self.status().amis_hwnd or "0", 16)
                    out = wt.DWORD()
                    if hwnd:
                        ctypes.windll.user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(out))
                    pid = int(out.value)
                except (AmisRpaError, ValueError, OSError):
                    pid = 0
            self._cached_amis_pid = pid
        return pid

    def _wait_condition(self, wait: Mapping[str, Any]) -> Optional[Callable[[], bool]]:
        """Build the 4th-type condition: {"table": selector} (table content changes) or
        {"value": selector, "text": str} (Edit value equals text). Values stay in memory."""
        if wait.get("table") is not None:
            sel = wait["table"]
            def table_hash() -> str:
                tb = self.table_read(sel, raw=True)
                return repr([getattr(r, "__dict__", r) for r in tb.rows])
            before = table_hash()
            return lambda: table_hash() != before
        if wait.get("value") is not None:
            sel, want = wait["value"], str(wait.get("text", ""))
            return lambda: str(self.read(sel, prop="value", raw=True).get("value", "")).strip() == want.strip()
        return None

    def _run_with_wait(self, action: Callable[[], Dict[str, Any]], wait: Any) -> Dict[str, Any]:
        """Run ``action`` with a dynamic wait (see ``decide_wait``) when ``wait`` is truthy.
        ``wait`` may be True or a dict with table/value condition and settle_s/timeout_s."""
        if not wait:
            return action()
        opts: Dict[str, Any] = dict(wait) if isinstance(wait, Mapping) else {}
        condition = self._wait_condition(opts)
        rec = AmisWindowEvents(self._amis_pid()).start()
        try:
            data = action()
            action_end = time.monotonic()
            if not rec.installed and condition is None:
                info: Dict[str, Any] = {"type": "unavailable", "reloaded": None, "loading_count": 0, "ms": 0}
            else:
                info = rec.wait(action_end=action_end, condition=condition,
                                settle_s=float(opts.get("settle_s", WAIT_SETTLE_S)),
                                timeout_s=float(opts.get("timeout_s", WAIT_TIMEOUT_S)))
        finally:
            rec.stop()
        if info["type"] == "window":
            try:
                if self.status().pending_message_box:
                    info["type"] = "message_box"
            except AmisRpaError:
                pass
        if info["type"] == "timeout":
            info["warning"] = "wait_timeout"
        out = dict(data) if isinstance(data, Mapping) else {"result": data}
        out["wait"] = info
        return out

    def describe_click_target(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        toolbar_button: str = "",
    ) -> Dict[str, Any]:
        """Name/type of what a click would hit, classified by `classify_action_name` (no click)."""
        if toolbar_button:
            name, ctype, source = toolbar_button, "ToolbarButton", "toolbar_button"
        elif is_ref_like(selector):
            _, entry = SnapshotStore().lookup_ref(str(selector), command="click")
            name, ctype, source = str(entry.get("name", "")), str(entry.get("control_type", "")), "snapshot"
        else:
            data = self.read(selector, prop="name", timeout_ms=3000)
            name, ctype, source = str(data.get("name", "")), "", "live"
        return {"name": name, "control_type": ctype, "source": source, **classify_action_name(name)}

    def click(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        *,
        mode: str = "auto",
        toolbar_button: str = "",
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
        foreground: bool = False,
        wait: Any = None,
    ) -> Dict[str, Any]:
        """Click a control. Pattern modes (auto/invoke/select/toggle/check/uncheck) run in the background
        by default (UIA patterns only: no AMIS focus/foreground needed, works under a screen saver).
        Mouse modes, focus, toolbar and window actions still bring AMIS to the foreground.
        ``foreground=True`` forces the old focus-first path.

        ``wait``: dynamic wait after the click (loading/notification windows, see ``decide_wait``).
        None = auto (on for '조회' buttons and write-keyword buttons), True/False, or a dict
        {"table": selector} / {"value": selector, "text": ...} for screens without those windows.
        The result then carries ``wait: {type, reloaded, loading_count, ms}``."""
        if wait is None:
            wait = self.auto_wait(selector, toolbar_button=toolbar_button)
        params: Dict[str, Any] = {
            "selector": self._resolve_target(selector, command="click"),
            "mode": mode,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if foreground:
            params["foreground"] = True
        if toolbar_button:
            params["toolbar_button"] = toolbar_button
        return self._run_with_wait(lambda: self.request("click", params)["data"], wait)

    def auto_wait(self, selector: Any, *, toolbar_button: str = "", info: Optional[Mapping[str, Any]] = None) -> bool:
        """Default dynamic-wait rule: '조회' buttons (AMIS query pattern) and write-keyword buttons."""
        if info is None:
            try:
                info = self.describe_click_target(selector, toolbar_button=toolbar_button)
            except AmisRpaError:
                return False
        return "조회" in re.sub(r"\s+", "", str(info.get("name", ""))) or bool(info.get("write"))

    def input(
        self,
        selector: Union[str, Locator, Mapping[str, Any], None] = None,
        *,
        text: Optional[str] = None,
        keys: Optional[Sequence[str]] = None,
        replace: bool = True,
        paste: bool = False,
        key_delay_ms: int = 30,
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
        foreground: bool = False,
        wait: Any = False,
    ) -> Dict[str, Any]:
        """Type into a control. Replacing an Edit's text (selector + text, no keys/paste/append) runs in
        the background via ValuePattern by default; keys, paste and append use real keyboard input and
        need the AMIS foreground. ``foreground=True`` forces the keyboard path."""
        params: Dict[str, Any] = {
            "replace": replace,
            "paste": paste,
            "key_delay_ms": key_delay_ms,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if selector is not None:
            params["selector"] = self._resolve_target(selector, command="input")
        if text is not None:
            params["text"] = text
        if keys is not None:
            params["keys"] = list(keys)
        if foreground:
            params["foreground"] = True
        return self._run_with_wait(lambda: self.request("input", params)["data"], wait)

    def dropdown(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        indexes: Union[int, Sequence[int]],
        *,
        mode: Optional[str] = None,
        select_key: Optional[str] = None,
        confirm_key: str = "enter",
        open_delay_ms: int = 100,
        key_delay_ms: int = 10,
        confirm_delay_ms: int = 100,
        timeout_ms: int = 100000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        idx_list = [indexes] if isinstance(indexes, int) else list(indexes)
        params: Dict[str, Any] = {
            "selector": self._resolve_target(selector, command="dropdown"),
            "indexes": idx_list,
            "confirm_key": confirm_key,
            "open_delay_ms": open_delay_ms,
            "key_delay_ms": key_delay_ms,
            "confirm_delay_ms": confirm_delay_ms,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if mode is not None:
            params["mode"] = mode
        if select_key is not None:
            params["select_key"] = select_key
        return self.request("dropdown", params)["data"]

    def popup_check(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        item_name: str,
        *,
        state: str = "check",
        list_path: Optional[Sequence[int]] = None,
        popup_check_index: int = -1,
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "selector": self._resolve_target(selector, command="popup-check"),
            "item_name": item_name,
            "state": state,
            "popup_check_index": popup_check_index,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if list_path is not None:
            params["list_path"] = list(list_path)
        return self.request("popup-check", params)["data"]

    def popup_row(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        value: str,
        *,
        row_index: int = -1,
        confirm_delay_ms: int = 200,
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        return self.request(
            "popup-row",
            {
                "selector": self._resolve_target(selector, command="popup-row"),
                "value": value,
                "row_index": row_index,
                "confirm_delay_ms": confirm_delay_ms,
                "timeout_ms": timeout_ms,
                "allow_message_box": allow_message_box,
            },
        )["data"]

    def table_click_row(
        self,
        selector: Union[str, Locator, Mapping[str, Any]],
        ordinal: int,
        expected: Sequence[Mapping[str, Any]],
        *,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        return self.request(
            "table-click-row",
            {
                "selector": self._resolve_target(selector, command="table-click-row"),
                "ordinal": ordinal,
                "expected": [dict(e) for e in expected],
                "allow_message_box": allow_message_box,
            },
        )["data"]

    def pick(
        self,
        *,
        multi: bool = False,
        max_count: int = 20,
        timeout_ms: int = 120000,
        prompt: str = "",
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "multi": multi,
            "max_count": max_count,
            "timeout_ms": timeout_ms,
        }
        if prompt:
            params["prompt"] = prompt
        wait_sec = max(self.default_timeout, timeout_ms / 1000.0 + 10.0)
        return self.request("pick", params, raw=raw, timeout=wait_sec)["data"]

    def highlight(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        duration_ms: int = 60000,
        style: str = "fill",
    ) -> Dict[str, Any]:
        """Highlight controls. style "fill" (default): translucent filled boxes, short label heads
        ("1 · 빨강" -> "1") as an always-on badge, border + full label only while the mouse hovers
        a box. style "frame": the old always-on border + label."""
        encoded: List[Dict[str, Any]] = []
        for item in items:
            d = dict(item)
            if "selector" in d:
                d["selector"] = _coerce_selector(d["selector"])
            encoded.append(d)
        return self.request("highlight", {"items": encoded, "duration_ms": duration_ms, "style": style})["data"]

    def highlight_clear(self) -> Dict[str, Any]:
        return self.request("highlight-clear", {})["data"]

    def interact(
        self,
        mode: str = "choice",
        question: str = "",
        *,
        options: Optional[Sequence[Mapping[str, Any]]] = None,
        allow_pick_fallback: bool = True,
        default_record_mode: str = "block",
        capture_keys: bool = True,
        timeout: float = 300.0,
        auto_start: bool = True,
        open_ui: bool = True,
    ) -> Dict[str, Any]:
        client = self._bridge or BridgeClient()
        ctl_override: Optional[str] = self._ctl[0] if len(self._ctl) == 1 else (self._ctl[1] if len(self._ctl) >= 2 and self._ctl[1].endswith(".py") else None)
        return client.interact(
            {
                "mode": mode,
                "question": question,
                "options": list(options or []),
                "allow_pick_fallback": allow_pick_fallback,
                "default_record_mode": default_record_mode,
                "capture_keys": capture_keys,
                "timeout_sec": timeout,
            },
            timeout=timeout,
            auto_start=auto_start,
            open_ui=open_ui,
            ctl=ctl_override,
        )


def run_once(
    command: str,
    params: Optional[Mapping[str, Any]] = None,
    *,
    ctl: Union[str, Sequence[str], os.PathLike, None] = None,
    raw_values: bool = False,
    timeout: float = 30.0,
    transport: Optional[str] = None,
) -> Dict[str, Any]:
    payload = dict(params or {})
    payload.setdefault("redact", not raw_values)
    mode = _transport_mode(transport)
    if mode != "local":
        client = BridgeClient()
        bstate = client.state()
        if _choose_transport(mode, _process_elevated(), bstate) == "bridge":
            if bstate is None:
                raise ProtocolError("AMIS bridge is not running (transport=bridge)", code="internal", command=command)
            res = client.ctl(command, payload, timeout=timeout)
            if not res.get("ok"):
                _raise_run_once_error(command, payload, res, ctl=ctl, transport=transport)
            return scrub_patient_banner(res) if payload.get("redact", True) else res
    cmd = find_ctl(ctl)
    args = cmd + [command, "--compact", "--json", json.dumps(payload, ensure_ascii=False)]
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    out = proc.stdout.strip()
    if not out:
        raise ProtocolError(
            f"amis_ctl exited ({proc.returncode}) with no output: {proc.stderr.strip()}",
            code="internal",
            command=command,
        )
    try:
        res = json.loads(out)
    except ValueError as exc:
        raise ProtocolError(f"Invalid JSON from amis_ctl: {exc}", code="internal", command=command) from exc
    if not res.get("ok"):
        _raise_run_once_error(command, payload, res, ctl=ctl, transport=transport)
    return scrub_patient_banner(res) if payload.get("redact", True) else res


def _raise_run_once_error(command: str, payload: Mapping[str, Any], res: Mapping[str, Any], *, ctl: Any, transport: Optional[str]) -> None:
    try:
        _raise_for_error(command, res.get("error", {}))
    except TargetNotFoundError as exc:
        _explain_missing_screen(
            command, payload, exc,
            lambda: list((run_once("windows", {}, ctl=ctl, transport=transport).get("data") or {}).get("windows", [])),
        )
        raise


def status(*, ctl: Any = None) -> StatusInfo:
    return _parse_status(run_once("status", {}, ctl=ctl))


def windows(*, ctl: Any = None) -> List[WindowInfo]:
    d = run_once("windows", {}, ctl=ctl)["data"]
    return [_window_info(w) for w in d.get("windows", [])]


def extract_amis_tables_from_tree(tree_data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Collect pruned/annotated AMIS tables (is_amis_table=True) from a `tree` response."""
    root = tree_data.get("root") if "root" in tree_data else tree_data
    found: List[Dict[str, Any]] = []

    def _walk(node: Any) -> None:
        if not isinstance(node, Mapping):
            return
        summary = node.get("table_summary")
        if isinstance(summary, Mapping) and summary.get("is_amis_table") is True:
            found.append(
                {
                    "path": [int(x) for x in node.get("path", [])],
                    "name": str(node.get("name", "")),
                    "columns": list(summary.get("columns", [])),
                    "row_count": summary.get("row_count"),
                    "pattern": node.get("pattern"),
                    "table_summary": dict(summary),
                }
            )
        for ch in node.get("children", []) or []:
            _walk(ch)

    _walk(root)
    return found


def tree(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    tree_kind: str = "uia",
    max_depth: int = 12,
    max_nodes: int = 600,
    prune_tables: bool = True,
    save_snapshot: bool = True,
    snapshot_store: Optional[SnapshotStore] = None,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    if is_ref_like(selector):
        with AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            return amis.tree(
                selector,
                tree_kind=tree_kind,
                max_depth=max_depth,
                max_nodes=max_nodes,
                prune_tables=prune_tables,
                save_snapshot=save_snapshot,
                snapshot_store=snapshot_store,
                raw=raw_values,
            )
    sel = _coerce_selector(selector)
    res = run_once(
        "tree",
        {
            "selector": sel,
            "tree": tree_kind,
            "max_depth": max_depth,
            "max_nodes": max_nodes,
            "prune_tables": prune_tables,
        },
        ctl=ctl,
        raw_values=raw_values,
    )
    data = _tree_data_with_warnings(res)
    if save_snapshot and isinstance(data, dict) and isinstance(data.get("root"), dict):
        (snapshot_store or SnapshotStore()).save_from_tree(data, sel, tree_kind=tree_kind)
    return data


def find(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    limit: int = 20,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    if is_ref_like(selector):
        with AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            return amis.find(selector, limit=limit, raw=raw_values)
    return run_once(
        "find",
        {"selector": _coerce_selector(selector), "limit": limit},
        ctl=ctl,
        raw_values=raw_values,
    )["data"]


def read(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    prop: str = "both",
    timeout_ms: int = 5000,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    if is_ref_like(selector):
        with AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            return amis.read(selector, prop=prop, timeout_ms=timeout_ms, raw=raw_values)
    return run_once(
        "read",
        {"selector": _coerce_selector(selector), "property": prop, "timeout_ms": timeout_ms},
        ctl=ctl,
        raw_values=raw_values,
    )["data"]


def table_read(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    timeout_ms: int = 60000,
    max_rows: int = 0,
    columns: Union[str, Sequence[str], None] = None,
    unredact_columns: Union[str, Sequence[str], None] = None,
    raw_values: bool = False,
    ctl: Any = None,
) -> Table:
    if is_ref_like(selector):
        with AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            return amis.table_read(
                selector,
                timeout_ms=timeout_ms,
                max_rows=max_rows,
                columns=columns,
                unredact_columns=unredact_columns,
                raw=raw_values,
            )
    params: Dict[str, Any] = {"selector": _coerce_selector(selector), "timeout_ms": timeout_ms}
    if max_rows > 0:
        params["max_rows"] = max_rows
    col_list = _normalize_col_list(columns)
    if col_list:
        params["columns"] = col_list
    unredact_list = _normalize_col_list(unredact_columns)
    if unredact_list:
        params["unredact_columns"] = unredact_list
    res = run_once("table-read", params, ctl=ctl, raw_values=raw_values, timeout=max(30.0, timeout_ms / 1000.0 + 10.0))
    return _parse_table(res)


def table_query(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    where: Union[str, Sequence[Union[str, Tuple[str, str, str]]]] = (),
    select: Union[str, Sequence[str], None] = None,
    unredact_columns: Union[str, Sequence[str], None] = None,
    limit: int = 0,
    timeout_ms: int = 60000,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    """Read an AMIS table once, filter/project in memory, and shield PHI columns."""
    parsed_preds, sel_list, fetch_cols, safe_unredact, phi_warnings = _prepare_safe_table_query(
        where, select, unredact_columns, raw_values
    )
    tbl = table_read(
        selector,
        timeout_ms=timeout_ms,
        columns=fetch_cols,
        unredact_columns=safe_unredact or None,
        raw_values=raw_values,
        ctl=ctl,
    )
    filtered = tbl.query(where=parsed_preds, select=sel_list or None, limit=limit)
    return _format_table_query_result(filtered, tbl.total_row_count or len(tbl.rows), phi_warnings)


def table_observe(
    selector: Union[str, Locator, Mapping[str, Any]],
    *,
    flags: Sequence[str] = ("row_count", "first_row", "row_exists"),
    timeout_ms: int = 5000,
    raw_values: bool = False,
    ctl: Any = None,
) -> TableObservation:
    if is_ref_like(selector):
        with AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            return amis.table_observe(selector, flags=flags, timeout_ms=timeout_ms, raw=raw_values)
    res = run_once(
        "table-observe",
        {"selector": _coerce_selector(selector), "flags": list(flags), "timeout_ms": timeout_ms},
        ctl=ctl,
        raw_values=raw_values,
    )
    d = res["data"]
    return TableObservation(
        rows=int(d.get("rows", 0)),
        first_exists=bool(d.get("first_exists", False)),
        first_value=str(d.get("first_value", "")),
        redacted=bool(res.get("redacted", True)),
    )


def surfaces(
    *,
    kind: Optional[str] = None,
    popup_max_depth: int = 2,
    popup_max_nodes: int = 80,
    ctl: Any = None,
) -> Dict[str, Any]:
    """Return unified active AMIS windows, modal AMessageBox state, and open popups in one session."""
    with AmisSession(ctl, use_bridge=False) as amis:
        return amis.surfaces(
            kind=kind,
            popup_max_depth=popup_max_depth,
            popup_max_nodes=popup_max_nodes,
        )


def promote_ref(
    ref: str,
    *,
    save: Optional[Tuple[str, str]] = None,
    note: str = "",
    verify_live: bool = False,
    ctl: Any = None,
    store: Optional["RecipeStore"] = None,
) -> Dict[str, Any]:
    """Promote an ephemeral `@snapshot_id:eN` ref to a durable Locator (and optionally save to RecipeStore)."""
    recipe_store = store or RecipeStore()
    snap_store = SnapshotStore(recipe_store.root)
    if verify_live:
        with AmisSession(ctl, use_bridge=False) as amis:
            resolved = amis.resolve_ref(ref, verify_live=True, command="locators", store=snap_store)
        entry = resolved["entry"]
        snap_id = resolved["snapshot_id"]
    else:
        snap, entry = snap_store.lookup_ref(ref, command="locators")
        snap_id = snap["snapshot_id"]

    promoted = dict(entry.get("promoted_locator") or entry["selector"])
    out: Dict[str, Any] = {
        "ok": True,
        "ref": entry["ref"],
        "snapshot_id": snap_id,
        "anchor_strategy": entry.get("anchor_strategy", "direct_path"),
        "panel_anchors": list(entry.get("panel_anchors", [])),
        "control_type": entry.get("control_type", ""),
        "name": entry.get("name", ""),
        "verified_live": bool(verify_live),
        "locator": promoted,
        "exact_selector": dict(entry["selector"]),
    }
    if save is not None:
        screen_code, name = save
        effective_screen = screen_code or str(promoted.get("screen_code", ""))
        if not effective_screen:
            raise ProtocolError(
                "로케이터 저장에는 screen_code가 필요합니다.",
                code="usage",
                command="locators",
            )
        saved_path = recipe_store.save_locator(effective_screen, name, promoted, note=note)
        out["saved"] = {
            "screen_code": effective_screen,
            "name": name,
            "path": str(saved_path),
        }
    return out


def popups(
    *,
    screen_code: str = "",
    window_name: str = "",
    max_depth: int = 3,
    max_nodes: int = 200,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {"max_depth": max_depth, "max_nodes": max_nodes}
    if screen_code:
        params["screen_code"] = screen_code
    if window_name:
        params["window_name"] = window_name
    return run_once("popups", params, ctl=ctl, raw_values=raw_values)["data"]


def pick(
    *,
    multi: bool = False,
    max_count: int = 20,
    timeout_ms: int = 120000,
    prompt: str = "",
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    params: Dict[str, Any] = {
        "multi": multi,
        "max_count": max_count,
        "timeout_ms": timeout_ms,
    }
    if prompt:
        params["prompt"] = prompt
    return run_once("pick", params, ctl=ctl, raw_values=raw_values, timeout=timeout_ms / 1000.0 + 10.0)["data"]


def highlight(
    items: Sequence[Mapping[str, Any]],
    *,
    duration_ms: int = 60000,
    style: str = "fill",
    ctl: Any = None,
) -> Dict[str, Any]:
    encoded: List[Dict[str, Any]] = []
    for item in items:
        d = dict(item)
        if "selector" in d:
            d["selector"] = _coerce_selector(d["selector"])
        encoded.append(d)
    return run_once("highlight", {"items": encoded, "duration_ms": duration_ms, "style": style}, ctl=ctl)["data"]


def highlight_clear(*, ctl: Any = None) -> Dict[str, Any]:
    return run_once("highlight-clear", {}, ctl=ctl)["data"]


# ---- Local Recipe & Locator Store (~/.amis_rpa/local/) ----

_RRN_RE = re.compile(r"""["']\d{6}-?\d{7}["']""")
_PATIENT_ID_LITERAL_RE = re.compile(r"""(?:ptid|patient_id|pid|등록번호|환자번호)\s*=\s*["']\d{6,12}["']""", re.IGNORECASE)
_BARE_LONG_DIGITS_RE = re.compile(r"""["']\d{8,13}["']""")


def check_no_phi_literals(code: str) -> List[str]:
    """Static check rejecting obvious hardcoded RRN/patient IDs inside reusable recipes."""
    issues: List[str] = []
    if _RRN_RE.search(code):
        issues.append("Detected RRN-like literal (6+7 digits). Parameterize inputs instead.")
    if _PATIENT_ID_LITERAL_RE.search(code):
        issues.append("Detected hardcoded patient ID default/assignment. Pass patient ID via CLI/args.")
    if _BARE_LONG_DIGITS_RE.search(code):
        issues.append("Detected suspicious 8-13 digit string literal; ensure it is not a hardcoded patient/specimen ID.")
    return issues


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", name):
        raise ValueError(f"Invalid identifier name: {name!r}")
    return name


class RecipeStore:
    """Manages reusable verified AMIS locators and parameterized scripts in ~/.amis_rpa/local/."""

    def __init__(self, root: Union[str, os.PathLike, None] = None) -> None:
        env_dir = os.environ.get("AMIS_RPA_LOCAL_DIR")
        base = Path(root) if root is not None else (Path(env_dir) if env_dir else (Path.home() / ".amis_rpa" / "local"))
        self.root = base
        self.locators_dir = base / "locators"
        self.recipes_dir = base / "recipes"
        self.scratch_dir = base / "scratch"
        self.snapshots_dir = base / "snapshots"
        self.index_path = self.recipes_dir / "index.json"

    def ensure_dirs(self) -> None:
        self.locators_dir.mkdir(parents=True, exist_ok=True)
        self.recipes_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    # -- Locators --

    def _locator_file(self, screen_code: str) -> Path:
        return self.locators_dir / f"{_safe_name(screen_code)}.json"

    def save_locator(
        self,
        screen_code: str,
        name: str,
        selector: Union[Locator, Mapping[str, Any]],
        *,
        note: str = "",
        verified_at: Optional[str] = None,
    ) -> Path:
        self.ensure_dirs()
        _safe_name(name)
        path = self._locator_file(screen_code)
        data: Dict[str, Any] = {"screen_code": screen_code, "locators": {}}
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("locators", {})[name] = {
            "selector": _coerce_selector(selector),
            "note": note,
            "verified_at": verified_at or _now_iso(),
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def load_locator(self, screen_code: str, name: str) -> Locator:
        path = self._locator_file(screen_code)
        if not path.is_file():
            raise FileNotFoundError(f"No locators saved for screen {screen_code}")
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data.get("locators", {}).get(name)
        if not entry:
            raise KeyError(f"Locator '{name}' not found under screen {screen_code}")
        return Locator.from_dict(entry["selector"])

    def list_locators(self, screen_code: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        if not self.locators_dir.is_dir():
            return {}
        files = [self._locator_file(screen_code)] if screen_code else sorted(self.locators_dir.glob("*.json"))
        result: Dict[str, Dict[str, Any]] = {}
        for f in files:
            if not f.is_file():
                continue
            payload = json.loads(f.read_text(encoding="utf-8"))
            code = payload.get("screen_code", f.stem)
            result[code] = payload.get("locators", {})
        return result

    # -- Recipes --

    def _load_index(self) -> Dict[str, Any]:
        if not self.index_path.is_file():
            return {"version": 1, "recipes": {}}
        return json.loads(self.index_path.read_text(encoding="utf-8"))

    def recipe_path(self, name: str) -> Path:
        return self.recipes_dir / f"{_safe_name(name)}.py"

    def save_recipe(
        self,
        name: str,
        code: str,
        *,
        screen_codes: Sequence[str],
        read_only: bool,
        description: str,
        params: Sequence[str] = (),
        param_specs: Optional[Mapping[str, Mapping[str, Any]]] = None,
        side_effects: str = "",
        allow_phi_check: bool = True,
    ) -> Path:
        self.ensure_dirs()
        _safe_name(name)
        report = self.validate_recipe_code(code, read_only=read_only, allow_phi_check=allow_phi_check)

        script_path = self.recipe_path(name)
        script_path.write_text(code, encoding="utf-8")

        idx = self._load_index()
        prev = idx.get("recipes", {}).get(name, {})
        inferred_params = list(params) if params else list(report["params"])
        idx.setdefault("recipes", {})[name] = {
            "file": script_path.name,
            "screen_codes": list(screen_codes),
            "read_only": bool(read_only),
            "description": description,
            "side_effects": side_effects,
            "params": inferred_params,
            "required_params": list(report["required_params"]),
            "param_specs": {str(k): dict(v) for k, v in (param_specs or {}).items()},
            "has_run": bool(report["has_run"]),
            "has_post_check": bool(report["has_post_check"]),
            "warnings": list(report["warnings"]),
            "verified_at": _now_iso(),
            "last_run_at": prev.get("last_run_at"),
            "last_verified": prev.get("last_verified"),
            "run_count": int(prev.get("run_count", 0)),
        }
        self.index_path.write_text(json.dumps(idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return script_path

    def validate_recipe_code(
        self,
        code: str,
        *,
        read_only: bool = True,
        allow_phi_check: bool = True,
    ) -> Dict[str, Any]:
        """Static AST + PHI check verifying `def run(amis, ...)` / optional `def post_check(...)`."""
        try:
            tree_ast = ast.parse(code)
        except SyntaxError as exc:
            raise ProtocolError(f"Recipe syntax error: {exc}", code="usage", command="validate_recipe") from exc

        if allow_phi_check:
            issues = check_no_phi_literals(code)
            if issues:
                raise PhiLiteralError(" / ".join(issues), code="phi_literal", command="save_recipe")

        run_fn: Optional[ast.FunctionDef] = None
        post_fn: Optional[ast.FunctionDef] = None
        for node in tree_ast.body:
            if isinstance(node, ast.FunctionDef):
                if node.name == "run":
                    run_fn = node
                elif node.name == "post_check":
                    post_fn = node

        params_list: List[str] = []
        required_list: List[str] = []
        warnings: List[str] = []

        if run_fn is None:
            warnings.append("레시피를 `amis_rpa.py run`으로 실행하려면 최상위 `def run(amis, ...)` 함수가 필요합니다.")
        else:
            pos_args = list(getattr(run_fn.args, "posonlyargs", [])) + list(run_fn.args.args)
            rest_pos = pos_args[1:] if pos_args else []
            n_defaults = len(run_fn.args.defaults)
            req_cutoff = max(0, len(rest_pos) - n_defaults)
            for idx_a, a in enumerate(rest_pos):
                params_list.append(a.arg)
                if idx_a < req_cutoff:
                    required_list.append(a.arg)
            for idx_k, ka in enumerate(run_fn.args.kwonlyargs):
                params_list.append(ka.arg)
                if idx_k < len(run_fn.args.kw_defaults) and run_fn.args.kw_defaults[idx_k] is None:
                    required_list.append(ka.arg)

        if not read_only and post_fn is None:
            warnings.append("상태 변경 레시피(read_only=False)에는 사후 상태 검증용 `def post_check(amis, result, **params)` 정의를 권장합니다.")

        return {
            "ok": run_fn is not None,
            "has_run": run_fn is not None,
            "has_post_check": post_fn is not None,
            "params": params_list,
            "required_params": required_list,
            "warnings": warnings,
        }

    def describe_recipe(self, name: str) -> Dict[str, Any]:
        path = self.recipe_path(name)
        meta = self._load_index().get("recipes", {}).get(name)
        if not path.is_file() or meta is None:
            raise FileNotFoundError(f"Recipe not found: {name}")
        code = path.read_text(encoding="utf-8")
        report = self.validate_recipe_code(code, read_only=bool(meta.get("read_only", True)), allow_phi_check=False)
        params = list(meta.get("params") or report["params"])
        required = list(meta.get("required_params") if "required_params" in meta else report["required_params"])
        arg_sample = " ".join(f"--arg {p}=<{p}>" for p in required[:2])
        read_only = bool(meta.get("read_only", True))
        example = f"python amis_rpa.py run {name}" + (f" {arg_sample}" if arg_sample else "")
        return {
            "name": name,
            "file": path.name,
            "path": str(path),
            "screen_codes": list(meta.get("screen_codes", [])),
            "read_only": read_only,
            "description": str(meta.get("description", "")),
            "side_effects": str(meta.get("side_effects", "")),
            "params": params,
            "required_params": required,
            "param_specs": dict(meta.get("param_specs", {})),
            "has_run": report["has_run"],
            "has_post_check": report["has_post_check"],
            "warnings": list(report["warnings"]),
            "verified_at": meta.get("verified_at"),
            "last_run_at": meta.get("last_run_at"),
            "last_verified": meta.get("last_verified"),
            "run_count": int(meta.get("run_count", 0)),
            "example_cli": example,
        }

    @staticmethod
    def _coerce_param_value(val: Any, spec: Optional[Mapping[str, Any]]) -> Any:
        if not spec or not isinstance(val, str):
            return val
        t = str(spec.get("type", "str")).lower()
        if t == "int":
            return int(val)
        if t == "float":
            return float(val)
        if t == "bool":
            low = val.strip().lower()
            if low in ("1", "true", "yes", "y", "on"):
                return True
            if low in ("0", "false", "no", "n", "off"):
                return False
            raise ValueError(f"Invalid boolean literal: {val!r}")
        if t == "json":
            return json.loads(val)
        return val

    def run_recipe(
        self,
        name: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        approve: bool = False,
        dry_run: bool = False,
        raw_values: bool = False,
        ctl: Any = None,
        use_bridge: bool = True,
        ensure_screens: bool = True,
    ) -> Dict[str, Any]:
        """Run a saved recipe. Its `screen_codes` are first made usable in the active mask
        (`AmisSession.ensure_screens`: open/bring in if needed, else `screens_not_in_active_mask`)."""
        desc = self.describe_recipe(name)
        if not desc["has_run"]:
            raise ProtocolError(f"Recipe '{name}' does not define `def run(amis, ...)`", code="usage", command="run")

        specs = desc.get("param_specs", {})
        bound: Dict[str, Any] = {}
        for k, v in (params or {}).items():
            try:
                bound[str(k)] = self._coerce_param_value(v, specs.get(str(k)))
            except ValueError as exc:
                raise ProtocolError(f"Invalid value for parameter '{k}': {exc}", code="usage", command="run") from exc

        missing = [p for p in desc["required_params"] if p not in bound]
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "recipe": desc,
                "bound_params": bound,
                "missing_params": missing,
                "requires_approval": False,
            }
        # Saved recipes are actions the user already approved; `approve` is kept for compatibility.

        if missing:
            raise ProtocolError(
                f"Missing required recipe parameter(s): {', '.join(missing)}",
                code="usage",
                command="run",
            )

        mod_name = f"_amis_recipe_{re.sub(r'[^A-Za-z0-9_]', '_', name)}"
        spec = importlib.util.spec_from_file_location(mod_name, desc["path"])
        if spec is None or spec.loader is None:
            raise ProtocolError(f"Failed to load recipe module: {desc['path']}", code="internal", command="run")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        run_fn = getattr(mod, "run", None)
        if not callable(run_fn):
            raise ProtocolError(f"Recipe '{name}' `run` is not callable", code="usage", command="run")

        t0 = time.monotonic()
        pc_out: Any = None
        verified: Optional[bool] = None
        with AmisSession(ctl, raw_values=raw_values, use_bridge=use_bridge) as amis:
            screens = amis.ensure_screens(desc.get("screen_codes") or [])["screens"] if ensure_screens else []
            result = run_fn(amis, **bound)
            pc_fn = getattr(mod, "post_check", None)
            if callable(pc_fn):
                sig = inspect.signature(pc_fn)
                accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                pc_kwargs = dict(bound) if accepts_varkw else {
                    k: v for k, v in bound.items() if k in sig.parameters
                }
                pc_out = pc_fn(amis, result, **pc_kwargs)
                if isinstance(pc_out, Mapping):
                    verified = bool(pc_out.get("ok", True))
                else:
                    verified = bool(pc_out)

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        idx = self._load_index()
        if name in idx.get("recipes", {}):
            meta = idx["recipes"][name]
            meta["last_run_at"] = _now_iso()
            meta["last_verified"] = verified
            meta["run_count"] = int(meta.get("run_count", 0)) + 1
            self.index_path.write_text(json.dumps(idx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        return {
            "ok": (verified is not False),
            "recipe": name,
            "read_only": desc["read_only"],
            "screens": screens,
            "result": result,
            "post_check": pc_out,
            "verified": verified,
            "duration_ms": elapsed_ms,
        }

    def load_recipe(self, name: str) -> str:
        path = self.recipe_path(name)
        if not path.is_file():
            raise FileNotFoundError(f"Recipe not found: {name}")
        return path.read_text(encoding="utf-8")

    def list_recipes(
        self,
        *,
        screen_code: Optional[str] = None,
        read_only: Optional[bool] = None,
    ) -> Dict[str, Dict[str, Any]]:
        recipes = self._load_index().get("recipes", {})
        filtered: Dict[str, Dict[str, Any]] = {}
        for name, meta in recipes.items():
            if screen_code and screen_code not in meta.get("screen_codes", []):
                continue
            if read_only is not None and bool(meta.get("read_only")) != read_only:
                continue
            filtered[name] = meta
        return filtered


# ---- Floating Middleware Bridge Client & CLI ----

def _encode_interact_payload(payload: Mapping[str, Any]) -> Dict[str, Any]:
    out = dict(payload)
    encoded_opts: List[Dict[str, Any]] = []
    for opt in out.get("options") or []:
        d = dict(opt)
        if "selector" in d and d["selector"] is not None:
            d["selector"] = _coerce_selector(d["selector"])
        encoded_opts.append(d)
    if "options" in out or encoded_opts:
        out["options"] = encoded_opts
    return out


def _shell_execute_runas(exe: str, params: str, cwd: str) -> int:
    """ShellExecuteW 'runas' with a hidden window. Blocks through the UAC prompt; >32 means launched."""
    if os.name != "nt":
        return 0
    import ctypes

    shell_execute = ctypes.windll.shell32.ShellExecuteW
    shell_execute.restype = ctypes.c_void_p
    return int(shell_execute(None, "runas", exe, params, cwd, 0) or 0)


class BridgeClient:
    """HTTP client communicating with local amis_bridge.py (~/.amis_rpa/local/bridge.json)."""

    def __init__(self, root: Union[str, os.PathLike, None] = None) -> None:
        self._store = RecipeStore(root)

    @property
    def bridge_file(self) -> Path:
        return self._store.root / "bridge.json"

    def _info(self) -> Optional[Dict[str, Any]]:
        if not self.bridge_file.is_file():
            return None
        try:
            data = json.loads(self.bridge_file.read_text(encoding="utf-8"))
            if "port" in data and "token" in data:
                return data
        except Exception:
            pass
        return None

    def _http(
        self,
        method: str,
        path: str,
        body: Optional[Mapping[str, Any]] = None,
        *,
        timeout: float = 5.0,
        error_body: bool = False,
    ) -> Dict[str, Any]:
        info = self._info()
        if not info:
            raise ProtocolError("AMIS bridge is not running", code="internal", command=path)
        url = f"http://127.0.0.1:{int(info['port'])}{path}"
        headers = {"X-Amis-Token": str(info["token"])}
        raw_bytes: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            raw_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=raw_bytes, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if error_body:
                try:
                    return json.loads(exc.read().decode("utf-8"))
                except Exception:
                    pass
            raise ProtocolError(f"AMIS bridge returned HTTP {exc.code} for {path}", code="internal", command=path) from exc
        except urllib.error.URLError as exc:
            raise ProtocolError(f"Failed to reach AMIS bridge: {exc}", code="internal", command=path) from exc

    def is_running(self) -> bool:
        return self.state() is not None

    def state(self) -> Optional[Dict[str, Any]]:
        if not self._info():
            return None
        try:
            res = self._http("GET", "/api/health", timeout=1.5)
            return res.get("state") if res.get("ok") else None
        except Exception:
            return None

    def ensure_started(
        self,
        *,
        open_ui: bool = True,
        port: int = 0,
        ctl: Union[str, os.PathLike, None] = None,
        wait_sec: float = 6.0,
        show_if_running: bool = False,
        elevated: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Start the bridge if needed.

        elevated=None (default) decides by itself: when AMIS runs elevated and this process does not,
        the bridge is relaunched as administrator (one UAC prompt the user must accept) so it can relay
        amis_ctl commands past UIPI. True forces that, False never elevates.
        """
        st = self.state()
        if st is not None and not st.get("elevated"):
            want = self._amis_needs_elevation(ctl) if elevated is None else elevated
            if want and not _process_elevated():
                self.shutdown()
                st = None
        if st is None:
            want = self._amis_needs_elevation(ctl) if elevated is None else elevated
            if want and not _process_elevated():
                return self._launch_elevated(open_ui=open_ui, port=port, ctl=ctl)
        if st is not None:
            if open_ui and show_if_running:
                try:
                    self.show_ui(activate=True)
                    st = self.state() or st
                except Exception:
                    pass
            return st
        bridge_script = Path(__file__).resolve().parent / "amis_bridge.py"
        if not bridge_script.is_file():
            raise ProtocolError(f"amis_bridge.py not found: {bridge_script}", code="internal", command="bridge")
        args = [sys.executable, str(bridge_script), "--port", str(port)]
        if not open_ui:
            args.append("--no-ui")
        if ctl is not None and str(ctl):
            args.extend(["--ctl", os.fspath(ctl)])
        env = dict(os.environ)
        env["AMIS_RPA_LOCAL_DIR"] = str(self._store.root)
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen(
            args,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            st = self.state()
            if st is not None:
                return st
            time.sleep(0.12)
        raise ProtocolError("Timed out waiting for amis_bridge to start", code="timeout", command="bridge")

    @staticmethod
    def _amis_needs_elevation(ctl: Union[str, os.PathLike, None]) -> bool:
        if _process_elevated():
            return False
        try:
            st = _parse_status(run_once("status", {}, ctl=ctl, timeout=10.0, transport="local"))
        except AmisRpaError:
            return False
        return _needs_elevated_bridge(st)

    def _launch_elevated(
        self,
        *,
        open_ui: bool,
        port: int,
        ctl: Union[str, os.PathLike, None],
        wait_sec: float = 90.0,
    ) -> Dict[str, Any]:
        bridge_script = Path(__file__).resolve().parent / "amis_bridge.py"
        if not bridge_script.is_file():
            raise ProtocolError(f"amis_bridge.py not found: {bridge_script}", code="internal", command="bridge")
        cmd = find_ctl(ctl)
        ctl_arg = cmd[-1] if len(cmd) == 2 and cmd[-1].lower().endswith(".py") else cmd[0]
        args = [str(bridge_script), "--port", str(port), "--local-dir", str(self._store.root), "--ctl", str(Path(ctl_arg).resolve())]
        if not open_ui:
            args.append("--no-ui")
        rc = _shell_execute_runas(sys.executable, subprocess.list2cmdline(args), str(bridge_script.parent))
        if rc <= 32:
            raise AccessDeniedError(
                f"관리자 bridge를 실행하지 못했습니다. UAC 승인이 거부되었거나 실행에 실패했습니다 (code={rc}).",
                code="elevation_cancelled",
                command="bridge",
            )
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            st = self.state()
            if st is not None and st.get("elevated"):
                return st
            time.sleep(0.25)
        raise TimeoutError("관리자 bridge가 시작되지 않았습니다 (UAC 대기 시간 초과)", code="timeout", command="bridge")

    def ctl(
        self,
        command: str,
        params: Optional[Mapping[str, Any]] = None,
        *,
        timeout: float = 30.0,
        stop_epoch: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Relay one amis_ctl command through the bridge (raw response; caller raises on ok=false)."""
        body: Dict[str, Any] = {"command": command, "params": dict(params or {}), "timeout_sec": float(timeout)}
        if stop_epoch is not None:
            body["stop_epoch"] = int(stop_epoch)
        return self._http("POST", "/api/ctl", body, timeout=float(timeout) + 5.0, error_body=True)

    def show_ui(self, *, expanded: Optional[bool] = None, activate: bool = True) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"activate": bool(activate)}
        if expanded is not None:
            payload["expanded"] = bool(expanded)
        return self._http("POST", "/api/ui/show", payload, timeout=3.0)

    def hide_ui(self) -> Dict[str, Any]:
        return self._http("POST", "/api/ui/hide", {}, timeout=3.0)

    def shutdown(self) -> bool:
        if not self._info():
            return False
        try:
            self._http("POST", "/api/shutdown", {}, timeout=2.0)
        except Exception:
            pass
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and self.bridge_file.is_file():
            time.sleep(0.1)
        return True

    def interact(
        self,
        payload: Mapping[str, Any],
        *,
        timeout: float = 300.0,
        auto_start: bool = True,
        open_ui: bool = True,
        ctl: Union[str, os.PathLike, None] = None,
    ) -> Dict[str, Any]:
        if auto_start:
            self.ensure_started(open_ui=open_ui, ctl=ctl)
        encoded = _encode_interact_payload(payload)
        encoded.setdefault("timeout_sec", timeout)
        return self._http("POST", "/api/interact", encoded, timeout=max(5.0, float(encoded["timeout_sec"]) + 5.0))

    def emergency_stop(self) -> Dict[str, Any]:
        return self._http("POST", "/api/emergency-stop", {}, timeout=5.0)

    def register_job(self, pid: int, label: str = "") -> Optional[Dict[str, Any]]:
        if not self._info():
            return None
        try:
            return self._http("POST", "/api/jobs/register", {"pid": pid, "label": label}, timeout=1.0)
        except Exception:
            return None

    def unregister_job(self, pid: int) -> None:
        if not self._info():
            return
        try:
            self._http("POST", "/api/jobs/unregister", {"pid": pid}, timeout=1.0)
        except Exception:
            pass

    def set_working(self, working: bool) -> Optional[Dict[str, Any]]:
        if not self._info():
            return None
        try:
            return self._http("POST", "/api/status", {"status": "working" if working else "idle"}, timeout=1.0)
        except Exception:
            return None

    def inbox_list(self) -> List[Dict[str, Any]]:
        if self.is_running():
            return list(self._http("GET", "/api/inbox", timeout=3.0).get("entries", []))
        inbox_path = self._store.root / "inbox.json"
        if not inbox_path.is_file():
            return []
        try:
            return list(json.loads(inbox_path.read_text(encoding="utf-8")).get("entries", []))
        except Exception:
            return []

    def inbox_pop(self) -> Optional[Dict[str, Any]]:
        if self.is_running():
            return self._http("POST", "/api/inbox/pop", {}, timeout=3.0).get("entry")
        inbox_path = self._store.root / "inbox.json"
        if not inbox_path.is_file():
            return None
        entries = list(json.loads(inbox_path.read_text(encoding="utf-8")).get("entries", []))
        if not entries:
            return None
        first = entries.pop(0)
        inbox_path.write_text(json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return first

    def inbox_clear(self) -> int:
        if self.is_running():
            return int(self._http("POST", "/api/inbox/clear", {}, timeout=3.0).get("cleared", 0))
        inbox_path = self._store.root / "inbox.json"
        if not inbox_path.is_file():
            return 0
        entries = list(json.loads(inbox_path.read_text(encoding="utf-8")).get("entries", []))
        n = len(entries)
        inbox_path.write_text(json.dumps({"version": 1, "entries": []}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return n


def bridge_start(*, open_ui: bool = True, port: int = 0, ctl: Union[str, os.PathLike, None] = None) -> Dict[str, Any]:
    return BridgeClient().ensure_started(open_ui=open_ui, port=port, ctl=ctl, show_if_running=open_ui)


def bridge_stop() -> bool:
    return BridgeClient().shutdown()


def bridge_status() -> Optional[Dict[str, Any]]:
    return BridgeClient().state()


def interact(
    mode: str = "choice",
    question: str = "",
    *,
    options: Optional[Sequence[Mapping[str, Any]]] = None,
    allow_pick_fallback: bool = True,
    default_record_mode: str = "block",
    capture_keys: bool = True,
    timeout: float = 300.0,
    auto_start: bool = True,
    open_ui: bool = True,
    ctl: Union[str, os.PathLike, None] = None,
) -> Dict[str, Any]:
    return BridgeClient().interact(
        {
            "mode": mode,
            "question": question,
            "options": list(options or []),
            "allow_pick_fallback": allow_pick_fallback,
            "default_record_mode": default_record_mode,
            "capture_keys": capture_keys,
            "timeout_sec": timeout,
        },
        timeout=timeout,
        auto_start=auto_start,
        open_ui=open_ui,
        ctl=ctl,
    )


def inbox_list() -> List[Dict[str, Any]]:
    return BridgeClient().inbox_list()


def inbox_pop() -> Optional[Dict[str, Any]]:
    return BridgeClient().inbox_pop()


def inbox_clear() -> int:
    return BridgeClient().inbox_clear()


def emergency_stop() -> Dict[str, Any]:
    return BridgeClient().emergency_stop()


def _status_blockers(st: StatusInfo) -> List[str]:
    """Readiness blockers derived from `status` (shared by preflight and context)."""
    blockers: List[str] = []
    if not st.desktop_is_default:
        blockers.append("isolated_desktop")
    elif st.amis_running and not st.uipi_ok:
        blockers.append("access_denied")
    elif not st.amis_running:
        blockers.append("amis_not_running")
    if st.pending_message_box is True:
        blockers.append("pending_message_box")
    return blockers


_BLOCKER_HINTS = {
    "amis_ctl_not_found": "scripts/bin/amis_ctl.exe가 없습니다. 스킬 설치 상태를 사용자에게 확인하세요.",
    "isolated_desktop": "격리(샌드박스) 데스크톱이라 AMIS 창이 보이지 않습니다. 샌드박스 밖 호스트·관리자 권한 환경에서 실행하도록 안내하세요.",
    "access_denied": "AMIS는 관리자 권한, 현재 터미널은 일반 권한입니다. 사용자에게 'UAC 창이 뜨면 예를 눌러 주세요'라고 안내한 뒤 `amis_rpa.py bridge start --elevated`를 실행하고 context를 다시 실행하세요. 사용자가 거부하면 관리자 권한 터미널 사용을 요청하세요(권한 우회 금지).",
    "amis_not_running": "AMIS3 창이 없습니다. AMIS 실행·로그인 후 다시 context를 실행하세요.",
    "pending_message_box": "AMessageBox가 열려 있습니다. 임의로 확인을 누르지 말고 사용자에게 처리를 확인하세요.",
}


def context(
    *,
    ctl: Any = None,
    local_dir: Union[str, os.PathLike, None] = None,
    elevate: bool = True,
) -> Dict[str, Any]:
    """One call to learn where things stand before any AMIS work.

    Combines readiness (`preflight` blockers), open work windows with the one active inside AMIS,
    the focused control (name only, never values), popups/message boxes, local recipes/locators
    matching the open screens, the inbox count, and ordered `next_steps` hints.
    Never raises for environment problems: they come back as `ready: false` + `blockers`.
    When AMIS runs elevated and this process does not, it first starts the elevated bridge
    (one UAC prompt) and reads through it, unless `elevate=False`.
    """
    store = RecipeStore(local_dir)
    bc = BridgeClient(local_dir)
    blockers: List[str] = []
    warnings: List[str] = []
    st_dict: Optional[Dict[str, Any]] = None
    surf: Dict[str, Any] = {}
    via = "local"
    elevation: Optional[str] = None
    try:
        with AmisSession(ctl, use_bridge=False, bridge=bc) as amis:
            st = amis.status()
            via = amis.via
            if elevate and via == "local" and _needs_elevated_bridge(st):
                try:
                    # With the toolbar: it is the resident middleware (emergency stop) and a headless bridge cannot add a UI later.
                    bc.ensure_started(open_ui=True, ctl=ctl, elevated=True)
                    amis.close()
                    amis = AmisSession(ctl, use_bridge=False, transport="bridge", bridge=bc)
                    st = amis.status()
                    via = amis.via
                    elevation = "started"
                except AmisRpaError as exc:
                    elevation = exc.code
                    warnings.append(f"관리자 bridge 실행 실패({exc.code}): {exc.message}")
            blockers = _status_blockers(st)
            warnings.extend(st.warnings)
            st_dict = {
                "self_elevated": st.self_elevated,
                "desktop_is_default": st.desktop_is_default,
                "amis_process_running": st.amis_process_running,
                "amis_running": st.amis_running,
                "amis_elevated": st.amis_elevated,
                "uipi_ok": st.uipi_ok,
                "pending_message_box": st.pending_message_box,
                "amis_title": st.amis_title,
            }
            if st.desktop_is_default and st.amis_running and st.uipi_ok:
                surf = amis.surfaces(status=st)
                warnings.extend(w for w in surf.get("warnings", []) if w not in warnings)
    except CtlNotFoundError as exc:
        blockers.append("amis_ctl_not_found")
        warnings.append(exc.message)
    except AmisRpaError as exc:
        warnings.append(f"context 조회 실패: {exc.message}")

    items = list(surf.get("surfaces", []))
    windows_out = [
        {k: s.get(k) for k in ("screen_code", "name", "active", "visible", "offscreen", "enabled")}
        for s in items
        if s.get("kind") == "window"
    ]
    popups_out = [
        {k: s.get(k) for k in ("name", "control_type", "confirm_button")}
        for s in items
        if s.get("kind") == "popup"
    ]
    open_codes = [str(w["screen_code"]) for w in windows_out if w.get("screen_code")]
    active_mask = [str(w["screen_code"]) for w in windows_out if w.get("screen_code") and w.get("enabled") is not False]
    other_mask = [str(w["screen_code"]) for w in windows_out if w.get("screen_code") and w.get("enabled") is False]
    active_code = str(surf.get("active_screen_code", ""))
    active_source = str(surf.get("active_source", "unchecked"))

    matching_recipes: List[Dict[str, Any]] = []
    for name, meta in store.list_recipes().items():
        codes = [str(c) for c in meta.get("screen_codes", [])]
        if not set(codes) & set(open_codes):
            continue
        matching_recipes.append({
            "name": name,
            "screen_codes": codes,
            "read_only": bool(meta.get("read_only")),
            "description": str(meta.get("description", "")),
            "for_active_screen": bool(active_code) and active_code in codes,
        })
    matching_recipes.sort(key=lambda r: (not r["for_active_screen"], r["name"]))
    locators_out = {
        code: sorted(locs.keys())
        for code in dict.fromkeys(open_codes)
        for locs in [store.list_locators(code).get(code, {})]
        if locs
    }
    try:
        inbox_count = len(bc.inbox_list())
    except Exception as exc:  # bridge HTTP hiccup must not break the snapshot
        inbox_count = 0
        warnings.append(f"inbox 조회 실패: {exc}")

    next_steps: List[str] = [_BLOCKER_HINTS.get(b, b) for b in blockers]
    if not blockers or blockers == ["pending_message_box"]:
        if inbox_count:
            next_steps.append(f"amis_rpa.py inbox pop  # 사용자가 미리 캡처한 {inbox_count}건을 먼저 반영")
        for r in [r for r in matching_recipes if r["for_active_screen"]][:3]:
            next_steps.append(f"amis_rpa.py recipes describe {r['name']}  # 활성 화면용 검증 레시피")
        if active_code:
            next_steps.append(f"amis_rpa.py tree --screen-code {active_code} -i  # 사용자가 보고 있는 활성 화면")
        elif len(windows_out) >= 2:
            next_steps.append("amis_rpa.py interact --mode pick  # 활성 화면을 판정하지 못함: 대상 화면을 사용자에게 지정받기")
        elif len(windows_out) == 1 and windows_out[0].get("screen_code"):
            next_steps.append(f"amis_rpa.py tree --screen-code {windows_out[0]['screen_code']} -i  # 유일하게 열린 화면")
        elif not windows_out:
            next_steps.append("열린 작업 창이 없습니다. 어떤 화면에서 작업할지 사용자에게 확인하세요.")
        if other_mask:
            next_steps.append(
                f"amis_rpa.py ensure-screens <CODE>  # 다른 마스크 화면 {len(other_mask)}개는 비활성: "
                "작업 전 활성 마스크로 가져오기(키 입력 필요, 무인 상태면 실패)"
            )

    return {
        "ok": True,
        "ready": not blockers,
        "blockers": blockers,
        "via": via,
        "elevation": elevation,
        "status": st_dict,
        "active_screen_code": active_code,
        "active_name": str(surf.get("active_name", "")),
        "active_source": active_source,
        "focused": surf.get("focused"),
        "windows": windows_out,
        "active_mask_screens": active_mask,
        "other_mask_screens": other_mask,
        "popups": popups_out,
        "pending_message_box": (st_dict or {}).get("pending_message_box"),
        "recipes": matching_recipes,
        "locators": locators_out,
        "inbox_count": inbox_count,
        "next_steps": next_steps,
        "warnings": warnings,
    }


def preflight(*, ctl: Any = None, local_dir: Union[str, os.PathLike, None] = None) -> Dict[str, Any]:
    """Check binary, UIPI, desktop isolation, AMIS status, bridge state, and local cache counts."""
    store = RecipeStore(local_dir)
    bc = BridgeClient(local_dir)
    blockers: List[str] = []
    status_dict: Optional[Dict[str, Any]] = None
    try:
        ctl_cmd = find_ctl(ctl)
    except CtlNotFoundError as exc:
        ctl_cmd = []
        blockers.append(f"amis_ctl_not_found: {exc.message}")

    if ctl_cmd:
        st = status(ctl=ctl)
        status_dict = {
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
        }
        blockers.extend(_status_blockers(st))

    bridge_state = bc.state()
    locs = store.list_locators()
    recipes = store.list_recipes()
    inbox_entries = bc.inbox_list()
    return {
        "ok": True,
        "ready": len(blockers) == 0,
        "blockers": blockers,
        "ctl": ctl_cmd,
        "status": status_dict,
        "bridge_running": bridge_state is not None,
        "bridge_state": bridge_state,
        "cache": {
            "local_dir": str(store.root),
            "locator_screens": len(locs),
            "locator_count": sum(len(v) for v in locs.values()),
            "recipes": len(recipes),
            "inbox": len(inbox_entries),
        },
    }


# ---- CLI Utility Entrypoint (delegates to unified argparse CLI in amis_cli.py) ----

def _format_table_query_cli(res: Mapping[str, Any], fmt: str) -> str:
    fmt = fmt.lower()
    if fmt == "json":
        return json.dumps(res, ensure_ascii=False, indent=2)
    cols = ["row_index", "ordinal"] + list(res.get("columns", []))
    rows = res.get("rows", [])
    def _row_vals(r: Mapping[str, Any]) -> List[str]:
        cells = r.get("cells")
        base = [str(r.get("row_index", "")), str(r.get("ordinal", ""))]
        if isinstance(cells, Mapping):
            return base + [str(cells.get(c, "")) for c in res.get("columns", [])]
        return base + [str(v) for v in (cells or [])]
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(cols)
        for r in rows:
            w.writerow(_row_vals(r))
        return buf.getvalue().rstrip("\n")
    if fmt == "markdown":
        lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
        for r in rows:
            vals = [v.replace("|", "\\|").replace("\r", " ").replace("\n", " ") for v in _row_vals(r)]
            lines.append("| " + " | ".join(vals) + " |")
        return "\n".join(lines)
    raise ValueError(f"Unsupported format: {fmt}")


def _cli_main(argv: Sequence[str]) -> int:
    scripts_dir = str(Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import amis_cli  # noqa: E402
    return amis_cli.main(argv)


if __name__ == "__main__":
    raise SystemExit(_cli_main(sys.argv[1:]))
