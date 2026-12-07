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
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union
import urllib.error
import urllib.request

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
    "AmisSession",
    "BridgeClient",
    "RecipeStore",
    "preflight",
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
}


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


@dataclass
class TableObservation:
    rows: int
    first_exists: bool
    first_value: str
    redacted: bool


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

class AmisSession:
    """Persistent `amis_ctl.exe serve` session over UTF-8 JSON-Lines pipes."""

    def __init__(
        self,
        ctl: Union[str, Sequence[str], os.PathLike, None] = None,
        *,
        raw_values: bool = False,
        timeout: float = 30.0,
        use_bridge: bool = True,
    ) -> None:
        self._ctl = find_ctl(ctl)
        self.raw_values = raw_values
        self.default_timeout = timeout
        self._proc: Optional[subprocess.Popen[str]] = None
        self._lock = threading.RLock()
        self._next_id = 1
        self._bridge: Optional["BridgeClient"] = BridgeClient() if use_bridge else None
        self._stop_epoch: Optional[int] = None
        self._registered_pid: Optional[int] = None

    def _attach_proc_to_bridge(self, proc: subprocess.Popen[str]) -> None:
        if not self._bridge or proc.pid <= 0:
            return
        res = self._bridge.register_job(proc.pid, "amis_ctl serve")
        if res is not None:
            self._stop_epoch = int(res.get("stop_epoch", 0))
            self._registered_pid = proc.pid

    def start(self) -> "AmisSession":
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

            effective_timeout = self.default_timeout if timeout is None else timeout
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
            res = result_box["data"]

        if not res.get("ok"):
            _raise_for_error(command, res.get("error", {}))
        return res

    # ---- High-level Methods ----

    def status(self) -> StatusInfo:
        return _parse_status(self.request("status"))

    def windows(self) -> List[WindowInfo]:
        d = self.request("windows")["data"]
        return [
            WindowInfo(
                name=str(w.get("name", "")),
                screen_code=str(w.get("screen_code", "")),
                path=[int(x) for x in w.get("path", [])],
                enabled=bool(w.get("enabled", False)),
                offscreen=bool(w.get("offscreen", True)),
            )
            for w in d.get("windows", [])
        ]

    def tree(
        self,
        selector: Union[Locator, Mapping[str, Any]],
        *,
        tree_kind: str = "uia",
        max_depth: int = 3,
        max_nodes: int = 200,
        prune_tables: bool = True,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        return self.request(
            "tree",
            {
                "selector": _coerce_selector(selector),
                "tree": tree_kind,
                "max_depth": max_depth,
                "max_nodes": max_nodes,
                "prune_tables": prune_tables,
            },
            raw=raw,
        )["data"]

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
        selector: Union[Locator, Mapping[str, Any]],
        *,
        limit: int = 20,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        return self.request(
            "find",
            {"selector": _coerce_selector(selector), "limit": limit},
            raw=raw,
        )["data"]

    def read(
        self,
        selector: Union[Locator, Mapping[str, Any]],
        *,
        prop: str = "both",
        timeout_ms: int = 5000,
        raw: Optional[bool] = None,
    ) -> Dict[str, Any]:
        return self.request(
            "read",
            {"selector": _coerce_selector(selector), "property": prop, "timeout_ms": timeout_ms},
            raw=raw,
        )["data"]

    def table_read(
        self,
        selector: Union[Locator, Mapping[str, Any]],
        *,
        timeout_ms: int = 60000,
        max_rows: int = 0,
        columns: Union[str, Sequence[str], None] = None,
        unredact_columns: Union[str, Sequence[str], None] = None,
        raw: Optional[bool] = None,
    ) -> Table:
        params: Dict[str, Any] = {
            "selector": _coerce_selector(selector),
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
        selector: Union[Locator, Mapping[str, Any]],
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
        selector: Union[Locator, Mapping[str, Any]],
        *,
        flags: Sequence[str] = ("row_count", "first_row", "row_exists"),
        timeout_ms: int = 5000,
        raw: Optional[bool] = None,
    ) -> TableObservation:
        res = self.request(
            "table-observe",
            {"selector": _coerce_selector(selector), "flags": list(flags), "timeout_ms": timeout_ms},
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
        selector: Union[Locator, Mapping[str, Any]],
        *,
        before: Optional[TableObservation] = None,
        timeout: float = 10.0,
        poll_interval: float = 0.25,
        allow_empty: bool = False,
    ) -> TableObservation:
        deadline = time.monotonic() + timeout
        last_obs: Optional[TableObservation] = None
        while time.monotonic() < deadline:
            obs = self.table_observe(selector, raw=True)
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

    def open_window(self, screen_code: str, *, timeout_ms: int = 15000) -> Dict[str, Any]:
        return self.request("open-window", {"screen_code": screen_code, "timeout_ms": timeout_ms})["data"]

    def click(
        self,
        selector: Union[Locator, Mapping[str, Any]],
        *,
        mode: str = "auto",
        toolbar_button: str = "",
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "selector": _coerce_selector(selector),
            "mode": mode,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if toolbar_button:
            params["toolbar_button"] = toolbar_button
        return self.request("click", params)["data"]

    def input(
        self,
        selector: Optional[Union[Locator, Mapping[str, Any]]] = None,
        *,
        text: Optional[str] = None,
        keys: Optional[Sequence[str]] = None,
        replace: bool = True,
        paste: bool = False,
        key_delay_ms: int = 30,
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "replace": replace,
            "paste": paste,
            "key_delay_ms": key_delay_ms,
            "timeout_ms": timeout_ms,
            "allow_message_box": allow_message_box,
        }
        if selector is not None:
            params["selector"] = _coerce_selector(selector)
        if text is not None:
            params["text"] = text
        if keys is not None:
            params["keys"] = list(keys)
        return self.request("input", params)["data"]

    def dropdown(
        self,
        selector: Union[Locator, Mapping[str, Any]],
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
            "selector": _coerce_selector(selector),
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
        selector: Union[Locator, Mapping[str, Any]],
        item_name: str,
        *,
        state: str = "check",
        list_path: Optional[Sequence[int]] = None,
        popup_check_index: int = -1,
        timeout_ms: int = 15000,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "selector": _coerce_selector(selector),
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
        selector: Union[Locator, Mapping[str, Any]],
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
                "selector": _coerce_selector(selector),
                "value": value,
                "row_index": row_index,
                "confirm_delay_ms": confirm_delay_ms,
                "timeout_ms": timeout_ms,
                "allow_message_box": allow_message_box,
            },
        )["data"]

    def table_click_row(
        self,
        selector: Union[Locator, Mapping[str, Any]],
        ordinal: int,
        expected: Sequence[Mapping[str, Any]],
        *,
        allow_message_box: bool = False,
    ) -> Dict[str, Any]:
        return self.request(
            "table-click-row",
            {
                "selector": _coerce_selector(selector),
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
    ) -> Dict[str, Any]:
        encoded: List[Dict[str, Any]] = []
        for item in items:
            d = dict(item)
            if "selector" in d:
                d["selector"] = _coerce_selector(d["selector"])
            encoded.append(d)
        return self.request("highlight", {"items": encoded, "duration_ms": duration_ms})["data"]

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
) -> Dict[str, Any]:
    cmd = find_ctl(ctl)
    payload = dict(params or {})
    payload.setdefault("redact", not raw_values)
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
        _raise_for_error(command, res.get("error", {}))
    return res


def status(*, ctl: Any = None) -> StatusInfo:
    return _parse_status(run_once("status", {}, ctl=ctl))


def windows(*, ctl: Any = None) -> List[WindowInfo]:
    d = run_once("windows", {}, ctl=ctl)["data"]
    return [
        WindowInfo(
            name=str(w.get("name", "")),
            screen_code=str(w.get("screen_code", "")),
            path=[int(x) for x in w.get("path", [])],
            enabled=bool(w.get("enabled", False)),
            offscreen=bool(w.get("offscreen", True)),
        )
        for w in d.get("windows", [])
    ]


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
    selector: Union[Locator, Mapping[str, Any]],
    *,
    tree_kind: str = "uia",
    max_depth: int = 3,
    max_nodes: int = 200,
    prune_tables: bool = True,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    return run_once(
        "tree",
        {
            "selector": _coerce_selector(selector),
            "tree": tree_kind,
            "max_depth": max_depth,
            "max_nodes": max_nodes,
            "prune_tables": prune_tables,
        },
        ctl=ctl,
        raw_values=raw_values,
    )["data"]


def find(
    selector: Union[Locator, Mapping[str, Any]],
    *,
    limit: int = 20,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    return run_once(
        "find",
        {"selector": _coerce_selector(selector), "limit": limit},
        ctl=ctl,
        raw_values=raw_values,
    )["data"]


def read(
    selector: Union[Locator, Mapping[str, Any]],
    *,
    prop: str = "both",
    timeout_ms: int = 5000,
    raw_values: bool = False,
    ctl: Any = None,
) -> Dict[str, Any]:
    return run_once(
        "read",
        {"selector": _coerce_selector(selector), "property": prop, "timeout_ms": timeout_ms},
        ctl=ctl,
        raw_values=raw_values,
    )["data"]


def table_read(
    selector: Union[Locator, Mapping[str, Any]],
    *,
    timeout_ms: int = 60000,
    max_rows: int = 0,
    columns: Union[str, Sequence[str], None] = None,
    unredact_columns: Union[str, Sequence[str], None] = None,
    raw_values: bool = False,
    ctl: Any = None,
) -> Table:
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
    selector: Union[Locator, Mapping[str, Any]],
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
    selector: Union[Locator, Mapping[str, Any]],
    *,
    flags: Sequence[str] = ("row_count", "first_row", "row_exists"),
    timeout_ms: int = 5000,
    raw_values: bool = False,
    ctl: Any = None,
) -> TableObservation:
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
    ctl: Any = None,
) -> Dict[str, Any]:
    encoded: List[Dict[str, Any]] = []
    for item in items:
        d = dict(item)
        if "selector" in d:
            d["selector"] = _coerce_selector(d["selector"])
        encoded.append(d)
    return run_once("highlight", {"items": encoded, "duration_ms": duration_ms}, ctl=ctl)["data"]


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
        self.index_path = self.recipes_dir / "index.json"

    def ensure_dirs(self) -> None:
        self.locators_dir.mkdir(parents=True, exist_ok=True)
        self.recipes_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)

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
        example = f"python amis_rpa.py run {name}" + (f" {arg_sample}" if arg_sample else "") + ("" if read_only else " --approve")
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
    ) -> Dict[str, Any]:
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
                "requires_approval": not desc["read_only"],
            }

        if not desc["read_only"] and not approve:
            raise ApprovalRequiredError(
                f"상태 변경 레시피('{name}')는 사용자 승인 후 --approve 플래그로 실행해야 합니다.",
                code="approval_required",
                command="run",
                recipe_info=desc,
            )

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
    ) -> Dict[str, Any]:
        st = self.state()
        if st is not None:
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
    return BridgeClient().ensure_started(open_ui=open_ui, port=port, ctl=ctl)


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
        if not st.desktop_is_default:
            blockers.append("isolated_desktop")
        elif st.amis_running and not st.uipi_ok:
            blockers.append("access_denied")
        elif not st.amis_running:
            blockers.append("amis_not_running")
        if st.pending_message_box is True:
            blockers.append("pending_message_box")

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
