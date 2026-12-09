"""Unit and protocol tests for amis_rpa.py (safe: uses fake stub & temp RecipeStore)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import amis_rpa  # noqa: E402


STUB_SCRIPT = r"""
import json, os, sys

def reply(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def _vsnap_tree():
    return {
        "tree": "uia", "max_depth": 12, "max_nodes": 600, "prune_tables": True,
        "tables_pruned": 1, "visited": 9, "truncated": False,
        "root": {
            "path": [], "control_type": "Window", "name": "검사결과[VSNAP01S]",
            "has_value": False, "value": "", "enabled": True, "offscreen": False,
            "children": [
                {
                    "path": [0], "control_type": "Pane", "name": "aPanelControl1",
                    "has_value": False, "value": "", "enabled": True, "offscreen": False,
                    "children": [
                        {"path": [0, 0], "control_type": "Button", "name": "조회", "has_value": False, "value": "", "enabled": True, "offscreen": False, "children": []},
                        {"path": [0, 1], "control_type": "Edit", "name": "[REDACTED len=8 shape=dddddddd]", "has_value": True, "value": "[REDACTED len=4]", "enabled": True, "offscreen": False, "children": []},
                        {
                            "path": [0, 2], "control_type": "Table", "name": "결과표",
                            "has_value": False, "value": "", "enabled": True, "offscreen": False,
                            "table_pruned": True,
                            "pattern": {"id": "table_grid", "recommended_commands": ["table-query", "table-read", "table-observe"]},
                            "table_summary": {"is_amis_table": True, "row_count": 2, "columns": ["검사코드", "D"]},
                            "children": [],
                        },
                    ],
                },
                {
                    "path": [1], "control_type": "Pane", "name": "aPanelControlDup",
                    "has_value": False, "value": "", "enabled": True, "offscreen": False,
                    "children": [
                        {"path": [1, 0], "control_type": "Button", "name": "중복1", "has_value": False, "value": "", "enabled": True, "offscreen": False, "children": []},
                    ],
                },
                {
                    "path": [2], "control_type": "Pane", "name": "aPanelControlDup",
                    "has_value": False, "value": "", "enabled": True, "offscreen": False,
                    "children": [
                        {"path": [2, 0], "control_type": "Button", "name": "중복2", "has_value": False, "value": "", "enabled": True, "offscreen": False, "children": []},
                    ],
                },
                {"path": [3], "control_type": "Text", "name": "단순 라벨", "has_value": False, "value": "", "enabled": True, "offscreen": False, "children": []},
            ],
        },
    }

_VSNAP_NODES = {
    (): ("Window", "검사결과[VSNAP01S]", False, ""),
    (0,): ("Pane", "aPanelControl1", False, ""),
    (0, 0): ("Button", "조회", False, ""),
    (0, 1): ("Edit", "[REDACTED len=8 shape=dddddddd]", True, "[REDACTED len=4]"),
    (0, 2): ("Table", "결과표", False, ""),
    (1, 0): ("Button", "중복1", False, ""),
    (2, 0): ("Button", "중복2", False, ""),
    (3,): ("Text", "단순 라벨", False, ""),
}

OPENED = set()

if len(sys.argv) > 1 and sys.argv[1] == "serve":
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        req = json.loads(raw)
        rid = req.get("id")
        cmd = req.get("command")
        params = req.get("params", {})
        if cmd == "quit":
            reply({"id": rid, "ok": True, "command": "quit", "redacted": True, "data": {"bye": True}, "warnings": []})
            break
        if (cmd in ("table-read", "click", "input") and os.environ.get("AMIS_STUB_MASK") == "1"
                and (params.get("selector") or {}).get("screen_code") in ("VOTHER01S", "VGONE01S")
                and (params.get("selector") or {}).get("screen_code") not in OPENED):
            reply({"id": rid, "ok": False, "command": cmd, "error": {
                "code": "target_not_found",
                "message": "기준 AMIS 화면을 찾지 못했습니다: " + params["selector"]["screen_code"],
            }})
            continue
        if cmd == "status":
            if params.get("simulate_sandbox"):
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "version": "1.0.0", "self_elevated": False, "desktop": "exebox-TEST",
                    "desktop_is_default": False, "amis_process_running": True,
                    "amis_running": False, "amis_elevated": False, "uipi_ok": True,
                    "pending_message_box": None, "amis_hwnd": "", "amis_title": "",
                }, "warnings": ["isolated desktop"]})
            else:
                msg_box = os.environ.get("AMIS_STUB_MSGBOX") == "1"
                uipi_block = os.environ.get("AMIS_STUB_UIPI") == "1"
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "version": "1.0.0", "self_elevated": not uipi_block, "desktop": "Default",
                    "desktop_is_default": True, "amis_process_running": True,
                    "amis_running": True, "amis_elevated": True, "uipi_ok": not uipi_block,
                    "pending_message_box": msg_box, "amis_hwnd": "0x1234", "amis_title": "AMIS3"
                }, "warnings": []})
        elif cmd == "table-read":
            redact = params.get("redact", True)
            sel = params.get("selector", {})
            if sel.get("screen_code") == "VSNAP01S":
                all_cols = ["검사코드", "D"]
                req_cols = list(params.get("columns") or all_cols)
                unred = set(params.get("unredact_columns") or [])
                col_indices = [all_cols.index(c) for c in req_cols if c in all_cols]
                emit_cols = [all_cols[i] for i in col_indices]
                raw_rows = [(0, ["AC0089", "Y"]), (1, ["AC0090", "N"])]
                unred_cols = [c for c in emit_cols if (not redact) or (c in unred)]
                out_rows = [
                    {"ordinal": ov, "cells": [vals[i] if ((not redact) or (all_cols[i] in unred)) else f"[REDACTED len={len(vals[i])}]" for i in col_indices]}
                    for ov, vals in raw_rows
                ]
                reply({"id": rid, "ok": True, "command": cmd, "redacted": len(unred_cols) < len(emit_cols), "data": {
                    "columns": emit_cols, "all_columns": all_cols, "unredacted_columns": unred_cols,
                    "row_count": len(raw_rows), "truncated": False, "rows": out_rows,
                }, "warnings": []})
            elif sel.get("screen_code") == "VQUERY01S":
                all_cols = ["등록번호", "환자명", "검사코드", "D"]
                raw_rows = [
                    (0, ["12345678", "홍길동", "AC0089", "Y"]),
                    (1, ["23456789", "김철수", "AC0090", "N"]),
                    (2, ["34567890", "이영희", "AC0093", "Y"]),
                ]
                req_cols = list(params.get("columns") or all_cols)
                unred = set(params.get("unredact_columns") or [])
                phi = {"등록번호", "환자명"}
                warnings = [f"PHI blocked: {c}" for c in unred if c in phi]
                col_indices = [all_cols.index(c) for c in req_cols if c in all_cols]
                emit_cols = [all_cols[i] for i in col_indices]
                unred_cols = [c for c in emit_cols if (not redact) or (c in unred and c not in phi)]
                out_rows = []
                for ord_v, vals in raw_rows:
                    cells = [vals[i] if ((not redact) or (all_cols[i] in unred and all_cols[i] not in phi)) else f"[REDACTED len={len(vals[i])}]" for i in col_indices]
                    out_rows.append({"ordinal": ord_v, "cells": cells})
                reply({"id": rid, "ok": True, "command": cmd, "redacted": len(unred_cols) < len(emit_cols), "data": {
                    "columns": emit_cols, "all_columns": all_cols, "unredacted_columns": unred_cols,
                    "row_count": len(raw_rows), "truncated": False, "rows": out_rows,
                }, "warnings": warnings})
            else:
                cell_val = "[REDACTED len=4 shape=ascii]" if redact else "REAL"
                reply({"id": rid, "ok": True, "command": cmd, "redacted": redact, "data": {
                    "columns": ["코드", "결과"],
                    "row_count": 1,
                    "truncated": False,
                    "rows": [{"ordinal": 2, "cells": [cell_val, cell_val]}],
                }, "warnings": []})
        elif cmd == "click":
            sel = params.get("selector", {})
            if sel.get("screen_code") == "VSNAP01S":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"clicked": True, "selector": sel, "mode": params.get("mode", "auto")}, "warnings": []})
            else:
                reply({"id": rid, "ok": False, "command": cmd, "error": {
                    "code": "unexpected_message_box", "message": "AMessageBox open"
                }})
        elif cmd == "find":
            sel = params.get("selector", {})
            if sel.get("screen_code") == "VSNAP01S":
                drift = os.environ.get("AMIS_STUB_DRIFT", "")
                if drift == "missing":
                    reply({"id": rid, "ok": False, "command": cmd, "error": {"code": "target_not_found", "message": "missing"}})
                else:
                    path = tuple(sel.get("path", []))
                    ct, nm, hv, vl = _VSNAP_NODES.get(path, ("Button", "조회", False, ""))
                    if drift == "type":
                        ct = "Text"
                    elif drift == "name":
                        nm = "삭제"
                    reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                        "total_count": 1, "truncated": False, "visited": 2, "stages": [],
                        "samples": [{"path": list(path), "control_type": ct, "name": nm, "has_value": hv, "value": vl}],
                    }, "warnings": []})
            else:
                reply({"id": rid, "ok": False, "command": cmd, "error": {
                    "code": "ambiguous_target", "message": "2 matches"
                }})
        elif cmd == "read":
            sel = params.get("selector", {})
            if sel.get("screen_code") == "VSNAP01S":
                drift = os.environ.get("AMIS_STUB_DRIFT", "")
                if drift == "missing":
                    reply({"id": rid, "ok": False, "command": cmd, "error": {"code": "target_not_found", "message": "missing"}})
                else:
                    path = tuple(sel.get("path", []))
                    _, nm, hv, vl = _VSNAP_NODES.get(path, ("Window", "검사결과[VSNAP01S]", False, ""))
                    if drift == "name" and not path:
                        nm = "다른창[VSNAP01S]"
                    reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"name": nm, "has_value": hv, "value": vl}, "warnings": []})
            else:
                reply({"id": rid, "ok": False, "command": cmd, "error": {
                    "code": "target_not_found", "message": "missing"
                }})
        elif cmd == "open-window":
            code = params.get("screen_code", "")
            if os.environ.get("AMIS_STUB_OPEN_FAIL") == "1":
                reply({"id": rid, "ok": False, "command": cmd, "error": {
                    "code": "action_failed", "message": "AMIS 창을 활성 창으로 전환하지 못했습니다."
                }})
            else:
                OPENED.add(code)
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"screen_code": code, "echo": params}, "warnings": []})
        elif cmd == "windows" and os.environ.get("AMIS_STUB_MASK") == "1":
            wins = [{"name": "검사결과[VSNAP01S]", "screen_code": "VSNAP01S", "path": [0], "enabled": True, "offscreen": False},
                    {"name": "예약현황[VOTHER01S]", "screen_code": "VOTHER01S", "path": [1], "enabled": "VOTHER01S" in OPENED, "offscreen": False}]
            if "VNEW01S" in OPENED:
                wins.append({"name": "신규[VNEW01S]", "screen_code": "VNEW01S", "path": [2], "enabled": True, "offscreen": False})
            reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"windows": wins}, "warnings": []})
        elif cmd == "windows":
            if os.environ.get("AMIS_STUB_ACTIVE") == "1":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "count": 2,
                    "active_screen_code": "VQUERY01S", "active_name": "조회화면[VQUERY01S]", "active_source": "focus",
                    "focused": {"control_type": "Button", "name": "조회", "screen_code": "VQUERY01S"},
                    "windows": [
                        {"name": "검사결과[VSNAP01S]", "screen_code": "VSNAP01S", "path": [0], "enabled": True,
                         "offscreen": False, "visible": True, "hwnd": "0x10", "active": False},
                        {"name": "조회화면[VQUERY01S]", "screen_code": "VQUERY01S", "path": [1], "enabled": True,
                         "offscreen": False, "visible": True, "hwnd": "0x20", "active": True},
                    ],
                }, "warnings": []})
            elif os.environ.get("AMIS_STUB_SURFACES") == "1":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "windows": [{"name": "검사결과[VSNAP01S]", "screen_code": "VSNAP01S", "path": [0], "enabled": True, "offscreen": False}]
                }, "warnings": []})
            else:
                reply({"id": rid, "ok": False, "command": cmd, "error": {
                    "code": "access_denied", "message": "need admin"
                }})
        elif cmd == "popups":
            if os.environ.get("AMIS_STUB_POPUP") == "1":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "open": True, "hwnd": "0x5678", "confirm_button": True,
                    "tree": {"name": "검체선택", "control_type": "Pane", "path": [], "children": []},
                    "truncated": False,
                }, "warnings": []})
            else:
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"open": False, "confirm_button": False}, "warnings": []})
        elif cmd == "pick":
            multi = bool(params.get("multi", False))
            item = {"selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 1]}, "control_type": "Button", "name": "조회"}
            items = [item, item] if multi else [item]
            reply({"id": rid, "ok": True, "command": cmd, "redacted": params.get("redact", True),
                   "data": {"cancelled": False, "multi": multi, "count": len(items), "item": item, "items": items}, "warnings": []})
        elif cmd == "tree":
            sel = params.get("selector", {})
            if sel.get("screen_code") == "VSNAP01S":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": _vsnap_tree(), "warnings": []})
            elif sel.get("screen_code") == "VQUERY01S":
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "tree": "uia", "max_depth": 12, "max_nodes": 600, "prune_tables": True,
                    "tables_pruned": 2, "visited": 5, "truncated": False,
                    "root": {
                        "path": [], "control_type": "Window", "name": "결과입력[VQUERY01S]",
                        "children": [
                            {
                                "path": [0, 1], "control_type": "Table", "name": "검사표",
                                "table_pruned": True,
                                "pattern": {"id": "table_grid", "recommended_commands": ["table-query", "table-read", "table-observe"]},
                                "table_summary": {"is_amis_table": True, "row_count": 3, "columns": ["등록번호", "환자명", "검사코드", "D"]},
                                "children": [],
                            },
                            {
                                "path": [0, 2], "control_type": "Table", "name": "단순표",
                                "table_pruned": True,
                                "pattern": {"id": "generic_control"},
                                "table_summary": {"is_amis_table": False, "columns": []},
                                "children": [],
                            },
                        ],
                    },
                }, "warnings": []})
            else:
                reply({"id": rid, "ok": True, "command": cmd, "redacted": params.get("redact", True), "data": {"echo": params}, "warnings": []})
        elif cmd == "highlight":
            reply({"id": rid, "ok": True, "command": cmd, "redacted": True,
                   "data": {"shown": len(params.get("items", [])), "duration_ms": params.get("duration_ms", 60000), "items": params.get("items", [])}, "warnings": []})
        elif cmd == "highlight-clear":
            reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"cleared": 1}, "warnings": []})
        else:
            reply({"id": rid, "ok": True, "command": cmd, "redacted": params.get("redact", True), "data": {"echo": params}, "warnings": []})
else:
    cmd = sys.argv[1]
    if cmd == "record-stream":
        reply({"event": "ready", "mode": "block", "capture_keys": True, "redact": True})
        reply({"event": "click", "mode": "block", "item": {
            "selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 1]},
            "control_type": "Edit", "name": "", "has_value": False, "value": "",
            "bounds": {"left": 10, "top": 10, "right": 110, "bottom": 34},
            "pattern": {"id": "edit_input", "label": "입력 상자(Edit)", "confidence": "high", "recommended_commands": ["input", "read"], "rules": []},
        }})
        reply({"event": "click", "mode": "block", "item": {
            "selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 2]},
            "control_type": "Button", "name": "조회", "has_value": False, "value": "",
            "bounds": {"left": 120, "top": 10, "right": 190, "bottom": 34},
            "pattern": {"id": "standard_click", "label": "일반 클릭 요소", "confidence": "high", "recommended_commands": ["click"], "recommended_mode": "auto", "rules": []},
        }})
        reply({"event": "click", "mode": "block", "item": {
            "selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 3]},
            "control_type": "Table", "name": "", "has_value": False, "value": "",
            "bounds": {"left": 10, "top": 50, "right": 300, "bottom": 250},
            "pattern": {"id": "table_grid", "label": "AMIS 표(Grid)", "confidence": "high", "recommended_commands": ["table-query", "table-read", "table-observe"], "table_selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 3]}, "rules": []},
        }})
        reply({"event": "key", "length": 8, "text_masked": "[REDACTED len=8 shape=dddddddd]", "special_keys": ["Enter"]})
        for raw in sys.stdin:
            raw = raw.strip()
            if not raw:
                continue
            ctrl = json.loads(raw)
            if ctrl.get("cmd") == "set_mode":
                reply({"event": "mode_changed", "mode": ctrl.get("mode", "block")})
            elif ctrl.get("cmd") == "stop":
                reply({"event": "stopped", "reason": "cmd"})
                break
    elif "--input-file" in sys.argv:
        p = sys.argv[sys.argv.index("--input-file") + 1]
        with open(p, encoding="utf-8") as fh:
            params = json.load(fh)
        reply({"ok": True, "command": cmd, "redacted": True, "data": {"shown": len(params.get("items", []))}, "warnings": []})
    elif "--json" in sys.argv:
        idx = sys.argv.index("--json")
        params = json.loads(sys.argv[idx + 1])
        redact = params.get("redact", True)
        if cmd == "table-read" and params.get("selector", {}).get("screen_code") == "VQUERY01S":
            all_cols = ["등록번호", "환자명", "검사코드", "D"]
            raw_rows = [
                (0, ["12345678", "홍길동", "AC0089", "Y"]),
                (1, ["23456789", "김철수", "AC0090", "N"]),
                (2, ["34567890", "이영희", "AC0093", "Y"]),
            ]
            req_cols = list(params.get("columns") or all_cols)
            unred = set(params.get("unredact_columns") or [])
            phi = {"등록번호", "환자명"}
            col_indices = [all_cols.index(c) for c in req_cols if c in all_cols]
            emit_cols = [all_cols[i] for i in col_indices]
            unred_cols = [c for c in emit_cols if (not redact) or (c in unred and c not in phi)]
            out_rows = [{"ordinal": ov, "cells": [vals[i] if ((not redact) or (all_cols[i] in unred and all_cols[i] not in phi)) else f"[REDACTED len={len(vals[i])}]" for i in col_indices]} for ov, vals in raw_rows]
            reply({"ok": True, "command": cmd, "redacted": len(unred_cols) < len(emit_cols), "data": {
                "columns": emit_cols, "all_columns": all_cols, "unredacted_columns": unred_cols,
                "row_count": len(raw_rows), "truncated": False, "rows": out_rows,
            }, "warnings": []})
        elif cmd == "tree" and params.get("selector", {}).get("screen_code") == "VSNAP01S":
            reply({"ok": True, "command": cmd, "redacted": True, "data": _vsnap_tree(), "warnings": []})
        elif cmd == "status":
            reply({"ok": True, "command": cmd, "redacted": redact, "data": {
                "single_shot": True, "redact": redact, "version": "1.0.0",
                "self_elevated": os.environ.get("AMIS_STUB_UIPI") != "1", "desktop": "Default", "desktop_is_default": True,
                "amis_process_running": True, "amis_running": True, "amis_elevated": True,
                "uipi_ok": os.environ.get("AMIS_STUB_UIPI") != "1", "pending_message_box": False, "amis_hwnd": "0x1234", "amis_title": "AMIS3",
            }, "warnings": []})
        else:
            reply({"ok": True, "command": cmd, "redacted": redact, "data": {"single_shot": True, "redact": redact}, "warnings": []})
    else:
        reply({"ok": True, "command": cmd, "redacted": True, "data": {"cleared": 1}, "warnings": []})
"""


class EnsureScreensTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        stub = Path(self.tmp.name) / "fake_ctl.py"
        stub.write_text(STUB_SCRIPT, encoding="utf-8")
        self.ctl = [sys.executable, str(stub)]
        self._env = dict(os.environ)
        os.environ["AMIS_RPA_LOCAL_DIR"] = str(Path(self.tmp.name) / "local")
        os.environ["AMIS_RPA_TRANSPORT"] = "local"
        os.environ["AMIS_STUB_MASK"] = "1"
        os.environ.pop("AMIS_STUB_OPEN_FAIL", None)

    def tearDown(self) -> None:
        os.environ.clear(); os.environ.update(self._env)
        self.tmp.cleanup()

    def test_ready_screen_is_left_alone(self):
        with amis_rpa.AmisSession(self.ctl) as amis:
            out = amis.ensure_screens(["VSNAP01S"])
        self.assertEqual(out["screens"], [{"screen_code": "VSNAP01S", "status": "ready"}])

    def test_other_mask_and_closed_screens_are_opened(self):
        with amis_rpa.AmisSession(self.ctl) as amis:
            out = amis.ensure_screens(["VSNAP01S", "VOTHER01S", "VNEW01S"])
        self.assertEqual([(r["screen_code"], r["status"]) for r in out["screens"]],
                         [("VSNAP01S", "ready"), ("VOTHER01S", "opened"), ("VNEW01S", "opened")])
        self.assertEqual(out["screens"][1]["was"], "other_mask")
        self.assertEqual(out["screens"][2]["was"], "closed")

    def test_open_failure_raises_screens_not_in_active_mask(self):
        os.environ["AMIS_STUB_OPEN_FAIL"] = "1"
        with amis_rpa.AmisSession(self.ctl) as amis:
            with self.assertRaises(amis_rpa.ScreensUnavailableError) as cm:
                amis.ensure_screens(["VSNAP01S", "VOTHER01S"])
        self.assertEqual(cm.exception.code, "screens_not_in_active_mask")
        failed = [r for r in cm.exception.screens if r["status"] == "failed"]
        self.assertEqual([r["screen_code"] for r in failed], ["VOTHER01S"])
        self.assertEqual(failed[0]["error"]["code"], "action_failed")

    def test_cli_ensure_screens_exit_code(self):
        script = str(Path(__file__).with_name("amis_rpa.py"))
        env = dict(os.environ, PYTHONIOENCODING="utf-8", AMIS_STUB_OPEN_FAIL="1")
        res = subprocess.run([sys.executable, script, "ensure-screens", "VOTHER01S", "--ctl", self.ctl[1]],
                             capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(res.returncode, 4, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["error"]["code"], "screens_not_in_active_mask")

    def test_other_mask_action_reports_real_cause(self):
        with amis_rpa.AmisSession(self.ctl) as amis:
            with self.assertRaises(amis_rpa.ScreensUnavailableError) as cm:
                amis.click({"screen_code": "VOTHER01S", "path": [0, 2]})
            self.assertEqual(cm.exception.code, "screens_not_in_active_mask")
            self.assertIn("ensure-screens VOTHER01S", cm.exception.message)
            # A screen that is really not open keeps target_not_found.
            with self.assertRaises(amis_rpa.TargetNotFoundError):
                amis.click({"screen_code": "VGONE01S", "path": [0, 2]})

    def test_tree_warns_when_anchor_is_disabled(self):
        res = {"ok": True, "data": {"root": {"control_type": "Window", "enabled": False, "children": []}}, "warnings": []}
        data = amis_rpa._tree_data_with_warnings(res)
        self.assertIn(amis_rpa.DISABLED_TREE_WARNING, data["warnings"])
        compact = amis_rpa.format_compact_tree(data)
        self.assertIn(amis_rpa.DISABLED_TREE_WARNING, compact["warnings"])
        ok = amis_rpa._tree_data_with_warnings({"ok": True, "data": {"root": {"enabled": True, "children": []}}})
        self.assertNotIn("warnings", ok)

    def test_recipe_run_ensures_screen_codes_first(self):
        store = amis_rpa.RecipeStore(Path(self.tmp.name) / "local")
        code = "def run(amis):" + chr(10) + "    return {'ok': True}" + chr(10)
        store.save_recipe("other_mask_recipe", code, screen_codes=["VOTHER01S"], read_only=True, description="t")
        out = store.run_recipe("other_mask_recipe", ctl=self.ctl, use_bridge=False)
        self.assertEqual(out["screens"][0]["status"], "opened")
        os.environ["AMIS_STUB_OPEN_FAIL"] = "1"
        with self.assertRaises(amis_rpa.ScreensUnavailableError):
            store.run_recipe("other_mask_recipe", ctl=self.ctl, use_bridge=False)


class DynamicWaitTests(unittest.TestCase):
    def test_window_kinds(self):
        self.assertEqual(amis_rpa._wait_kind("frmLoading", "WindowsForms10.Window.8.app.0.1"), "loading")
        self.assertEqual(amis_rpa._wait_kind(" ", "WindowsForms10.Window.8.app.0.1"), "notification")
        self.assertEqual(amis_rpa._wait_kind("TimerNativeWindow", "WindowsForms10.Window.0.app.0.1"), "")
        self.assertEqual(amis_rpa._wait_kind("Default IME", "IME"), "")
        self.assertEqual(amis_rpa._wait_kind("AMIS", "WindowsForms10.Window.8.app.0.1"), "other")

    def decide(self, events, now, **kw):
        return amis_rpa.decide_wait(events, now=now, action_end=10.0, settle_s=0.5, timeout_s=30.0, **kw)

    def test_notification_ends_wait_with_or_without_loading(self):
        both = [(9.9, "SHOW", "loading"), (9.93, "HIDE", "loading"), (9.94, "SHOW", "loading"),
                (10.0, "HIDE", "loading"), (10.14, "SHOW", "notification")]
        res = self.decide(both, 10.15)
        self.assertEqual((res["type"], res["reloaded"], res["loading_count"]), ("notification", True, 2))
        only = self.decide([(10.3, "SHOW", "notification")], 10.31)
        self.assertEqual((only["type"], only["loading_count"]), ("notification", 0))

    def test_loading_only_waits_settle_after_last_hide(self):
        ev = [(9.9, "SHOW", "loading"), (10.05, "HIDE", "loading")]
        self.assertIsNone(self.decide(ev, 10.3))                  # notification may still come
        self.assertIsNone(self.decide(ev + [(10.4, "SHOW", "loading")], 11.0))  # shown again
        res = self.decide(ev, 10.6)
        self.assertEqual((res["type"], res["reloaded"]), ("loading", True))

    def test_nothing_uses_condition_or_short_settle(self):
        self.assertIsNone(self.decide([], 10.2))
        none = self.decide([], 10.5)
        self.assertEqual((none["type"], none["reloaded"]), ("none", False))
        self.assertIsNone(self.decide([], 12.0, condition=False))
        self.assertEqual(self.decide([], 12.0, condition=True)["type"], "condition")

    def test_other_window_and_timeout(self):
        self.assertEqual(self.decide([(10.2, "SHOW", "other")], 10.21)["type"], "window")
        self.assertEqual(self.decide([(9.9, "SHOW", "loading")], 40.1)["type"], "timeout")

    def test_session_runs_action_with_wait_and_marks_message_box(self):
        amis = amis_rpa.AmisSession.__new__(amis_rpa.AmisSession)
        amis._cached_amis_pid = 0
        res = amis._run_with_wait(lambda: {"clicked": True}, True)
        self.assertTrue(res["clicked"])
        self.assertEqual(res["wait"]["type"], "unavailable")   # no AMIS process to hook
        self.assertEqual(amis._run_with_wait(lambda: {"clicked": True}, False), {"clicked": True})
        amis.auto_wait  # exists
        self.assertTrue(amis.auto_wait(None, info={"name": "접수 조회", "write": False}))
        self.assertTrue(amis.auto_wait(None, info={"name": "저장", "write": True}))
        self.assertFalse(amis.auto_wait(None, info={"name": "▶", "write": False}))


class BackgroundAndBannerTests(unittest.TestCase):
    def test_scrub_patient_banner(self):
        data = {
            "lines": ['@s1:e5 [Pane] "(12345678 홍길동 남/59y) 일괄입력 및 조회[VSPSSLR020S]"'],
            "names": ["결과입력[진단검사][VSPSSLR010S]", "(AGS)표준약어 관리", "조회(1)", "(12345 짧은번호)"],
            "n": 3,
        }
        out = amis_rpa.scrub_patient_banner(data)
        self.assertNotIn("12345678", json.dumps(out, ensure_ascii=False))
        self.assertNotIn("홍길동", json.dumps(out, ensure_ascii=False))
        self.assertIn(amis_rpa.PATIENT_BANNER_MASK, out["lines"][0])
        self.assertEqual(out["names"], data["names"])
        self.assertEqual(out["n"], 3)

    def test_scrub_masks_value_named_buttons_inside_edits(self):
        node = {"control_type": "Pane", "name": "panel", "children": [
            {"control_type": "Edit", "name": "[REDACTED len=8 shape=digits]", "children": [
                {"control_type": "Edit", "name": "[REDACTED len=8 shape=digits]", "children": []},
                {"control_type": "Button", "name": "12345678", "children": []},
            ]},
            {"control_type": "ComboBox", "name": "I", "children": [
                {"control_type": "Button", "name": "오픈", "children": []},
            ]},
            {"control_type": "Button", "name": "조회", "children": []},
        ]}
        out = amis_rpa.scrub_patient_banner({"root": node})
        edit_btn = out["root"]["children"][0]["children"][1]["name"]
        self.assertEqual(edit_btn, "[REDACTED len=8 shape=digits]")
        self.assertEqual(out["root"]["children"][1]["children"][0]["name"], "오픈")
        self.assertEqual(out["root"]["children"][2]["name"], "조회")
        self.assertNotIn("12345678", json.dumps(out))
        lines = amis_rpa.format_compact_tree(out)["lines"]
        self.assertFalse(any("12345678" in l for l in lines))

    def _session(self, sent):
        amis = amis_rpa.AmisSession.__new__(amis_rpa.AmisSession)
        amis.raw_values = False
        amis.default_timeout = 5.0
        amis._resolve_target = lambda sel, command="": {"screen_code": "VTEST001S", "path": [0, 1]}
        def fake_send(command, payload, timeout):
            sent.append((command, payload))
            return {"ok": True, "data": {"name": "(12345678 홍길동 남/59y) 화면", "background": True}}
        amis._send = fake_send
        return amis

    def test_request_scrubs_banner_unless_raw(self):
        sent = []
        amis = self._session(sent)
        res = amis.request("tree", {})
        self.assertEqual(res["data"]["name"], amis_rpa.PATIENT_BANNER_MASK + " 화면")
        raw = amis.request("tree", {}, raw=True)
        self.assertIn("12345678", raw["data"]["name"])

    def test_click_and_input_background_by_default(self):
        sent = []
        amis = self._session(sent)
        amis.click("@s1:e1")
        amis.click("@s1:e1", foreground=True)
        amis.input("@s1:e2", text="20261209")
        amis.input("@s1:e2", text="20261209", foreground=True)
        self.assertNotIn("foreground", sent[0][1])
        self.assertTrue(sent[1][1]["foreground"])
        self.assertNotIn("foreground", sent[2][1])
        self.assertTrue(sent[3][1]["foreground"])

    def test_cli_exposes_foreground_flag(self):
        for sub in ("click", "input"):
            out = subprocess.run([sys.executable, str(Path(__file__).with_name("amis_rpa.py")), sub, "--help"],
                                 capture_output=True, text=True, encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            self.assertIn("--foreground", out.stdout)


class AmisRpaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.stub_path = Path(self.tmp.name) / "fake_ctl.py"
        self.stub_path.write_text(STUB_SCRIPT, encoding="utf-8")
        self.ctl = [sys.executable, str(self.stub_path)]
        self._old_local_dir = os.environ.get("AMIS_RPA_LOCAL_DIR")
        os.environ["AMIS_RPA_LOCAL_DIR"] = str(Path(self.tmp.name) / "local_default")

    def tearDown(self) -> None:
        if self._old_local_dir is None:
            os.environ.pop("AMIS_RPA_LOCAL_DIR", None)
        else:
            os.environ["AMIS_RPA_LOCAL_DIR"] = self._old_local_dir
        self.tmp.cleanup()

    def test_locator_builder_and_roundtrip(self) -> None:
        loc = (
            amis_rpa.Locator.screen("VTEST001S")
            .path(0, 1)
            .panel("데이터 패널")
            .depth(2, tree="msaa", control_type="ButtonControl", name="조회")
            .accessible(3, 0)
        )
        d = loc.to_dict()
        self.assertEqual(d["screen_code"], "VTEST001S")
        self.assertEqual(d["accessible_path"], [3, 0])
        self.assertEqual(len(d["steps"]), 3)
        self.assertEqual(d["steps"][1]["condition"]["kind"], "and")
        restored = amis_rpa.Locator.from_dict(d)
        self.assertEqual(restored.to_dict(), d)

    def test_session_redact_default_vs_raw_and_table(self) -> None:
        loc = amis_rpa.Locator.screen("VTEST001S").path(0)
        with amis_rpa.AmisSession(self.ctl) as amis:
            st = amis.status()
            self.assertTrue(st.amis_running)
            tbl = amis.table_read(loc)
            self.assertTrue(tbl.redacted)
            self.assertEqual(tbl.ordinals, [2])
            self.assertIn("REDACTED", tbl.rows[0][0])

        with amis_rpa.AmisSession(self.ctl, raw_values=True) as amis_raw:
            tbl_raw = amis_raw.table_read(loc)
            self.assertFalse(tbl_raw.redacted)
            self.assertEqual(tbl_raw.to_dicts(), [{"코드": "REAL", "결과": "REAL"}])
            self.assertEqual(tbl_raw.find_rows("코드", "REAL"), [(2, ["REAL", "REAL"])])
            checks = tbl_raw.expected_checks(0)
            self.assertEqual(checks[0]["column"], "코드")

    def test_exception_mapping(self) -> None:
        loc = amis_rpa.Locator.screen("VTEST001S").path(0)
        with amis_rpa.AmisSession(self.ctl) as amis:
            with self.assertRaises(amis_rpa.UnexpectedMessageBoxError):
                amis.click(loc)
            with self.assertRaises(amis_rpa.AmbiguousTargetError):
                amis.find(loc)
            with self.assertRaises(amis_rpa.TargetNotFoundError):
                amis.read(loc)
            with self.assertRaises(amis_rpa.AccessDeniedError):
                amis.windows()

    def test_one_shot_default_redact(self) -> None:
        res = amis_rpa.run_once("status", {}, ctl=self.ctl)
        self.assertTrue(res["redacted"])
        res_raw = amis_rpa.run_once("status", {}, ctl=self.ctl, raw_values=True)
        self.assertFalse(res_raw["redacted"])

    def test_recipe_store_and_phi_guard(self) -> None:
        store = amis_rpa.RecipeStore(Path(self.tmp.name) / "local")
        loc = amis_rpa.Locator.screen("VTEST001S").panel("aPanelControl1")
        store.save_locator("VTEST001S", "main_panel", loc, note="verified")
        loaded = store.load_locator("VTEST001S", "main_panel")
        self.assertEqual(loaded.to_dict(), loc.to_dict())

        good_code = 'def run(amis, ptid: str):\n    return ptid\n'
        store.save_recipe(
            "fetch_worklist",
            good_code,
            screen_codes=["VTEST001S"],
            read_only=True,
            description="Parameterized read recipe",
            params=["ptid"],
        )
        listed = store.list_recipes(screen_code="VTEST001S", read_only=True)
        self.assertIn("fetch_worklist", listed)
        self.assertIn("def run", store.load_recipe("fetch_worklist"))

        bad_rrn = 'def run(amis):\n    ptid = "990101-1234567"\n'
        with self.assertRaises(amis_rpa.PhiLiteralError):
            store.save_recipe("bad", bad_rrn, screen_codes=["VTEST001S"], read_only=True, description="bad")

        bad_pid = 'def run(amis, ptid="12345678"):\n    pass\n'
        with self.assertRaises(amis_rpa.PhiLiteralError):
            store.save_recipe("bad2", bad_pid, screen_codes=["VTEST001S"], read_only=True, description="bad")

    def test_status_sandbox_and_null_pending(self) -> None:
        with amis_rpa.AmisSession(self.ctl) as amis:
            res = amis.request("status", {"simulate_sandbox": True})
            info = amis_rpa._parse_status(res)
            self.assertEqual(info.desktop, "exebox-TEST")
            self.assertFalse(info.desktop_is_default)
            self.assertTrue(info.amis_process_running)
            self.assertFalse(info.amis_running)
            self.assertIsNone(info.pending_message_box)
            self.assertEqual(info.warnings, ["isolated desktop"])

    def test_pick_and_highlight_wrappers(self) -> None:
        loc = amis_rpa.Locator.screen("VTEST001S").path(0, 1)
        with amis_rpa.AmisSession(self.ctl) as amis:
            p1 = amis.pick()
            self.assertFalse(p1["cancelled"])
            self.assertEqual(p1["count"], 1)
            p2 = amis.pick(multi=True, prompt="순서대로 클릭")
            self.assertTrue(p2["multi"])
            self.assertEqual(p2["count"], 2)
            hl = amis.highlight([{"selector": loc, "color": "red"}, {"selector": loc, "color": "blue"}])
            self.assertEqual(hl["shown"], 2)
            self.assertEqual(hl["items"][0]["selector"], loc.to_dict())
            clr = amis.highlight_clear()
            self.assertEqual(clr["cleared"], 1)

    def test_bundled_exe_if_present(self) -> None:
        bundled = Path(__file__).resolve().parent / "bin" / "amis_ctl.exe"
        if not bundled.is_file():
            self.skipTest("amis_ctl.exe not built yet")
        proc = subprocess.run([str(bundled), "--version"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["data"]["version"], "1.0.0")

        st_proc = subprocess.run([str(bundled), "status"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(st_proc.returncode, 0, st_proc.stderr)
        st_json = json.loads(st_proc.stdout)
        self.assertTrue(st_json["ok"])
        for key in ("desktop", "desktop_is_default", "amis_process_running", "pending_message_box"):
            self.assertIn(key, st_json["data"])

    def test_bridge_interact_inbox_and_emergency_stop(self) -> None:
        import threading, time, urllib.request
        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("AMIS_RPA_LOCAL_DIR")
            old_ctl = os.environ.get("AMIS_CTL_PATH")
            os.environ["AMIS_RPA_LOCAL_DIR"] = tmp
            os.environ["AMIS_CTL_PATH"] = str(self.stub_path)
            client = amis_rpa.BridgeClient(tmp)
            try:
                st = client.ensure_started(open_ui=False, ctl=self.stub_path)
                self.assertEqual(st["status"], "idle")

                # 1. Agent interact (choice + note)
                result_box = {}
                def _ask():
                    result_box["res"] = client.interact(
                        {
                            "mode": "choice",
                            "question": "어느 버튼인가요?",
                            "options": [
                                {"id": "opt1", "label": "빨강 · 조회", "color": "red", "bounds": {"left": 10, "top": 10, "right": 80, "bottom": 30}},
                                {"id": "opt2", "label": "파랑 · 저장", "color": "blue", "bounds": {"left": 90, "top": 10, "right": 160, "bottom": 30}},
                            ],
                        },
                        timeout=10.0,
                        auto_start=False,
                    )
                t = threading.Thread(target=_ask, daemon=True)
                t.start()

                for _ in range(30):
                    cur = client.state()
                    if cur and cur.get("has_prompt"):
                        break
                    time.sleep(0.05)
                self.assertTrue(client.state()["has_prompt"])
                client._http("POST", "/api/submit", {
                    "selected_id": "opt1",
                    "selected_label": "빨강 · 조회",
                    "selected": {"id": "opt1", "label": "빨강 · 조회", "color": "red"},
                    "note": "조회 후 3행 확인",
                })
                t.join(timeout=5.0)
                ans = result_box["res"]
                self.assertTrue(ans["ok"])
                self.assertEqual(ans["answer_type"], "choice")
                self.assertEqual(ans["selected_id"], "opt1")
                self.assertEqual(ans["note"], "조회 후 3행 확인")

                # 2. Mode-locked capture_keys & pre-capture recording -> delete middle element -> renumber + param -> inbox
                mode_blk = client._http("POST", "/api/record/mode", {"mode": "block", "capture_keys": True})["state"]
                self.assertEqual(mode_blk["record_mode"], "block")
                self.assertFalse(mode_blk["capture_keys"])
                mode_pas = client._http("POST", "/api/record/mode", {"mode": "passthrough", "capture_keys": False})["state"]
                self.assertEqual(mode_pas["record_mode"], "passthrough")
                self.assertTrue(mode_pas["capture_keys"])

                client._http("POST", "/api/record/start", {"mode": "passthrough"})
                for _ in range(40):
                    cur = client.state()
                    if cur and cur["items_count"] >= 4:
                        break
                    time.sleep(0.05)
                cur = client.state()
                self.assertEqual(cur["items_count"], 4)
                # Delete index 1 (second click) -> remaining clicks must be 요소1(red), 요소2(blue)
                cur = client._http("POST", "/api/record/item/delete", {"index": 1})["state"]
                clicks = [x for x in cur["items"] if x["kind"] == "click"]
                self.assertEqual([c["ref"] for c in clicks], ["요소1", "요소2"])
                self.assertEqual([c["color"] for c in clicks], ["red", "blue"])
                client._http("POST", "/api/record/item/param", {"index": 2, "param_name": "환자번호"})
                sub = client._http("POST", "/api/submit", {"note": "요소1과 요소2가 같으면 대기"})
                self.assertEqual(sub["mode"], "inbox")

                entries = client.inbox_list()
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["note"], "요소1과 요소2가 같으면 대기")
                self.assertEqual(entries[0]["items"][0]["pattern"]["id"], "edit_input")
                self.assertEqual(entries[0]["items"][1]["pattern"]["id"], "table_grid")
                self.assertEqual(entries[0]["items"][1]["pattern"]["table_selector"]["screen_code"], "VTEST001S")
                self.assertEqual(entries[0]["items"][2]["param_name"], "환자번호")
                popped = client.inbox_pop()
                self.assertIsNotNone(popped)
                self.assertEqual(client.inbox_list(), [])

                # 2b. Bidirectional Prompt history: AI->User (choice interact) + User->AI (pre-capture), filtering, reuse, load, delete, clear
                ai_hist = client._http("GET", "/api/history?direction=ai_to_user")
                self.assertEqual(ai_hist["count"], 1)
                self.assertEqual(ai_hist["entries"][0]["direction"], "ai_to_user")
                self.assertEqual(ai_hist["entries"][0]["prompt_mode"], "choice")
                self.assertEqual(ai_hist["entries"][0]["question"], "어느 버튼인가요?")
                self.assertEqual(ai_hist["entries"][0]["selected_label"], "빨강 · 조회")
                self.assertEqual(ai_hist["entries"][0]["note"], "조회 후 3행 확인")
                self.assertEqual(ai_hist["entries"][0]["outcome"], "answered")

                user_hist = client._http("GET", "/api/history?direction=user_to_ai")
                self.assertEqual(user_hist["count"], 1)
                orig_id = user_hist["entries"][0]["id"]
                self.assertEqual(user_hist["entries"][0]["direction"], "user_to_ai")
                self.assertEqual(user_hist["entries"][0]["record_mode"], "passthrough")

                hist_res = client._http("GET", "/api/history")
                self.assertEqual(hist_res["count"], 2)

                reused = client._http("POST", "/api/history/reuse", {"id": orig_id, "note": "설명만 바꾼 프롬프트"})
                self.assertTrue(reused["ok"])
                self.assertIn("설명만 바꾼 프롬프트", reused["summary"])
                self.assertEqual(len(client.inbox_list()), 1)
                hist_after = client._http("GET", "/api/history")
                self.assertEqual(hist_after["count"], 3)
                self.assertEqual(hist_after["entries"][1]["note"], "요소1과 요소2가 같으면 대기")

                loaded = client._http("POST", "/api/history/load", {"id": orig_id})
                self.assertTrue(loaded["ok"])
                self.assertEqual(loaded["state"]["record_mode"], "passthrough")
                self.assertTrue(loaded["state"]["capture_keys"])
                self.assertEqual(loaded["state"]["items_count"], 3)
                client._http("POST", "/api/record/clear", {})
                client.inbox_clear()

                del_res = client._http("POST", "/api/history/delete", {"id": orig_id})
                self.assertTrue(del_res["deleted"])
                self.assertEqual(del_res["count"], 2)
                clr_res = client._http("POST", "/api/history/clear", {})
                self.assertEqual(clr_res["cleared"], 2)
                self.assertEqual(client._http("GET", "/api/history")["count"], 0)

                # 3. Emergency stop propagates to attached AmisSession
                with amis_rpa.AmisSession(self.ctl, use_bridge=True) as amis:
                    self.assertTrue(amis.status().amis_running)
                    stop_res = client.emergency_stop()
                    self.assertGreaterEqual(stop_res["stop_epoch"], 1)
                    with self.assertRaises(amis_rpa.EmergencyStoppedError):
                        amis.status()

                # 4. Root index & static UI assets reflect updated labels, tabs, and colors
                info = client._info()
                with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/", timeout=2.0) as r:
                    html = r.read().decode("utf-8")
                    self.assertIn(info["token"], html)
                    self.assertIn(info["title_marker"], html)
                    self.assertIn("클릭하여 질문", html)
                    self.assertIn("과정 전체 보여주기", html)
                    self.assertIn("히스토리", html)
                    self.assertIn("btn-emergency", html)
                    self.assertNotIn("captureKeysChk", html)
                    self.assertNotIn("inboxBadge", html)
                with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/toolbar.js", timeout=2.0) as r:
                    js = r.read().decode("utf-8")
                    self.assertIn("프롬프트 복사", js)
                    self.assertIn("AI → 나", js)
                    self.assertIn("나 → AI", js)
                    self.assertIn('"일시정지"', js)
                    self.assertIn('"녹화"', js)
                    self.assertNotIn("captureKeysChk", js)
                    self.assertNotIn("inboxBadge", js)
                with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/toolbar.css", timeout=2.0) as r:
                    css = r.read().decode("utf-8")
                    self.assertIn("--emergency:", css)
                    self.assertIn(".btn-record-lg", css)
                    self.assertNotIn(".inbox-badge", css)

                import amis_bridge
                edge_args = amis_bridge.build_edge_app_args("msedge.exe", "http://127.0.0.1:1/", Path(tmp) / "edge_profile", 320, 76, 10, 10)
                for flag in ("--disable-component-update", "--disable-background-networking", "--no-pings", "--disable-sync", "--disable-extensions"):
                    self.assertIn(flag, edge_args)

                # 5. Headless UI show/hide endpoints & BridgeState/Win32ToolbarHost tray/relaunch logic
                show_res = client.show_ui(expanded=True, activate=False)
                self.assertTrue(show_res["ok"])
                self.assertEqual(show_res["action"], "headless")
                hide_res = client.hide_ui()
                self.assertTrue(hide_res["ok"])
                self.assertFalse(hide_res["hidden"])

                cap_dir = Path(tmp) / "inbox_cap"
                cap_state = amis_bridge.BridgeState(cap_dir, [sys.executable], "tok", "AMIS")
                cap_state._save_inbox([{"id": f"e{i:02d}"} for i in range(65)])
                saved_inbox = cap_state._load_inbox()
                self.assertEqual(len(saved_inbox), amis_bridge.BridgeState.MAX_INBOX)
                self.assertEqual(saved_inbox[0]["id"], "e15")
                self.assertEqual(saved_inbox[-1]["id"], "e64")

                # 5b. BridgeState wakes UI only on interact(), never on set_working_status()
                stub_calls: list[tuple] = []

                class _FakeHost:
                    def is_window_visible(self) -> bool:
                        return False

                    def ensure_visible(self, *, expanded=None, activate: bool = False):
                        stub_calls.append(("ensure_visible", expanded, activate))
                        return {"action": "shown", "hwnd": 1}

                    def resize(self, expanded: bool) -> None:
                        stub_calls.append(("resize", expanded))

                    def hide(self) -> bool:
                        stub_calls.append(("hide",))
                        return True

                cap_state.attach_ui_host(_FakeHost())  # type: ignore[arg-type]
                cap_state.set_working_status("working")
                self.assertEqual([c for c in stub_calls if c[0] == "ensure_visible"], [])

                def _answer_soon():
                    time.sleep(0.05)
                    cap_state.submit({"selected_id": "ok", "selected_label": "확인", "note": ""})

                t_wakeup = threading.Thread(target=_answer_soon, daemon=True)
                t_wakeup.start()
                cap_state.interact({"mode": "choice", "question": "계속할까요?", "options": [{"id": "ok", "label": "확인"}]})
                t_wakeup.join(timeout=2.0)
                self.assertIn(("ensure_visible", True, False), stub_calls)
                self.assertIn(("resize", False), stub_calls)

                # 5c. Win32ToolbarHost standard minimize vs close/relaunch/toggle state transitions
                host = amis_bridge.Win32ToolbarHost(Path(tmp), "AMIS_TEST")
                host._url = "http://127.0.0.1:1/?token=t"
                win_state = {"alive": False, "visible": False, "iconic": False, "hwnd": 1001, "sw_calls": [], "bounds_calls": [], "starts": 0}
                host._is_window_handle_alive = lambda h: bool(h) and win_state["alive"]  # type: ignore[method-assign]
                host._is_window_handle_visible = lambda h: bool(h) and win_state["visible"]  # type: ignore[method-assign]
                host._is_window_handle_iconic = lambda h: bool(h) and win_state["iconic"]  # type: ignore[method-assign]
                host._find_window_by_marker = lambda include_hidden=False: win_state["hwnd"] if (win_state["alive"] and (include_hidden or win_state["visible"])) else 0  # type: ignore[method-assign]
                host._show_window = lambda h, cmd: win_state["sw_calls"].append((h, cmd))  # type: ignore[method-assign]
                host._set_foreground = lambda h: win_state["sw_calls"].append(("fg", h))  # type: ignore[method-assign]
                host._apply_bounds = lambda h, exp, activate=False: win_state["bounds_calls"].append((h, exp, activate))  # type: ignore[method-assign]
                host.start = lambda url: (win_state.__setitem__("starts", win_state["starts"] + 1) or True)  # type: ignore[method-assign]

                # Closed via OS X -> auto-relaunch once + launch cooldown guards second call
                res_relaunch = host.ensure_visible(expanded=True, activate=False)
                self.assertEqual(res_relaunch["action"], "relaunched")
                self.assertEqual(win_state["starts"], 1)
                res_cool = host.ensure_visible(expanded=True, activate=False)
                self.assertEqual(res_cool["action"], "launching")
                self.assertEqual(win_state["starts"], 1)

                # Minimized in Taskbar -> passive resize does NOT un-minimize; interact/tray restores via SW_RESTORE (9)
                win_state.update({"alive": True, "visible": True, "iconic": True})
                host.hwnd = win_state["hwnd"]
                host.resize(False)
                self.assertEqual(win_state["sw_calls"], [])
                self.assertEqual(win_state["bounds_calls"], [])
                res_restore = host.ensure_visible(expanded=True, activate=True)
                self.assertEqual(res_restore["action"], "shown")
                self.assertIn((1001, 9), win_state["sw_calls"])
                self.assertIn(("fg", 1001), win_state["sw_calls"])
                self.assertEqual(win_state["starts"], 1)

                # Visible -> toggle hides via SW_HIDE (0); hidden -> toggle shows via SW_SHOW (5)
                win_state["iconic"] = False
                win_state["sw_calls"].clear()
                self.assertEqual(host.toggle()["action"], "hidden")
                self.assertIn((1001, 0), win_state["sw_calls"])
                win_state["visible"] = False
                self.assertEqual(host.toggle()["action"], "shown")
                self.assertIn((1001, 5), win_state["sw_calls"])

                # Tray icon 32-bit BGRA bitmap buffer check
                bgra = amis_bridge._build_tray_icon_bgra(16)
                self.assertEqual(len(bgra), 16 * 16 * 4)
                self.assertTrue(any(bgra[i + 3] == 255 for i in range(0, len(bgra), 4)))
            finally:
                client.shutdown()
                if old_env is None:
                    os.environ.pop("AMIS_RPA_LOCAL_DIR", None)
                else:
                    os.environ["AMIS_RPA_LOCAL_DIR"] = old_env
                if old_ctl is None:
                    os.environ.pop("AMIS_CTL_PATH", None)
                else:
                    os.environ["AMIS_CTL_PATH"] = old_ctl

    def test_table_query_where_select_and_phi_guard(self) -> None:
        loc = amis_rpa.Locator.screen("VQUERY01S").depth(6, control_type="TableControl")
        self.assertTrue(amis_rpa.is_phi_column("환자명"))
        self.assertTrue(amis_rpa.is_phi_column("등록번호"))
        self.assertFalse(amis_rpa.is_phi_column("검사코드"))
        self.assertEqual(amis_rpa.parse_where_expr("D=Y"), ("D", "eq", "Y"))
        self.assertEqual(amis_rpa.parse_where_expr("검사코드^=AC00"), ("검사코드", "startswith", "AC00"))

        with amis_rpa.AmisSession(self.ctl, use_bridge=False) as amis:
            res = amis.table_query(loc, where=["D=Y"], select=["검사코드", "D"])
            self.assertEqual(res["total_rows"], 3)
            self.assertEqual(res["matched_rows"], 2)
            self.assertEqual(res["columns"], ["검사코드", "D"])
            self.assertEqual([r["cells"]["검사코드"] for r in res["rows"]], ["AC0089", "AC0093"])
            self.assertEqual([r["row_index"] for r in res["rows"]], [1, 3])
            self.assertFalse(res["redacted"])

            phi_res = amis.table_query(loc, where=["D!=N"], select=["환자명", "검사코드"])
            self.assertEqual(phi_res["matched_rows"], 2)
            self.assertTrue(phi_res["redacted"])
            self.assertTrue(phi_res["warnings"])
            self.assertIn("REDACTED", phi_res["rows"][0]["cells"]["환자명"])
            self.assertEqual(phi_res["rows"][0]["cells"]["검사코드"], "AC0089")

        # Direct Table.query operators & one-shot + CLI --format markdown
        one = amis_rpa.table_query(loc, where=["D=Y", "검사코드$=93"], select=["검사코드"], ctl=self.ctl)
        self.assertEqual([r["cells"]["검사코드"] for r in one["rows"]], ["AC0093"])

        md = amis_rpa._format_table_query_cli(res, "markdown")
        self.assertIn("| row_index | ordinal | 검사코드 | D |", md)
        self.assertIn("AC0089", md)
        csv_out = amis_rpa._format_table_query_cli(res, "csv")
        self.assertIn("AC0093,Y", csv_out)

    def test_tree_extract_and_read_screen_tables(self) -> None:
        with amis_rpa.AmisSession(self.ctl, use_bridge=False) as amis:
            t_data = amis.tree(amis_rpa.Locator.screen("VQUERY01S"), max_depth=12, max_nodes=600)
            extracted = amis_rpa.extract_amis_tables_from_tree(t_data)
            self.assertEqual(len(extracted), 1)
            self.assertEqual(extracted[0]["path"], [0, 1])
            self.assertEqual(extracted[0]["columns"], ["등록번호", "환자명", "검사코드", "D"])

            tables = amis.read_screen_tables("VQUERY01S", unredact_columns=["검사코드", "D"])
            self.assertEqual(len(tables), 1)
            self.assertEqual(tables[0]["path"], [0, 1])
            tbl = tables[0]["table"]
            self.assertEqual(tbl.query(where=["D=Y"], select=["검사코드"]).rows, [["AC0089"], ["AC0093"]])

    def test_unified_cli_help_and_preflight(self) -> None:
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        help_res = subprocess.run([sys.executable, script, "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for cmd_name in ("preflight", "table-query", "interact", "recipes", "run"):
            self.assertIn(cmd_name, help_res.stdout)

        run_help = subprocess.run([sys.executable, script, "run", "--help"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run_help.returncode, 0, run_help.stderr)
        self.assertIn("--approve", run_help.stdout)
        self.assertIn("--dry-run", run_help.stdout)

        # Piped output must be UTF-8 even on a cp949 console with no PYTHONIOENCODING.
        bare_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
        raw_help = subprocess.run([sys.executable, script, "--help"], capture_output=True, env=bare_env)
        self.assertEqual(raw_help.returncode, 0)
        self.assertIn("환경", raw_help.stdout.decode("utf-8"))

        # CLI click --mode must accept every mode amis_ctl.exe supports (and nothing it rejects).
        click_help = subprocess.run([sys.executable, script, "click", "--help"], capture_output=True, text=True, encoding="utf-8")
        for mode in ("select", "focus", "check", "uncheck", "left", "middle", "maximize", "restore"):
            self.assertIn(mode, click_help.stdout)
        self.assertNotIn("mouse", click_help.stdout)

        env = dict(os.environ)
        env["AMIS_RPA_LOCAL_DIR"] = str(Path(self.tmp.name) / "local_preflight")
        pre = subprocess.run(
            [sys.executable, script, "preflight", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(pre.returncode, 0, pre.stderr)
        data = json.loads(pre.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["ready"])
        self.assertEqual(data["blockers"], [])

    def test_recipe_run_post_check_dry_run_and_approval_gate(self) -> None:
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        local_dir = Path(self.tmp.name) / "local_recipes"
        store = amis_rpa.RecipeStore(local_dir)
        env = dict(os.environ)
        env["AMIS_RPA_LOCAL_DIR"] = str(local_dir)
        env["AMIS_STUB_ACTIVE"] = "1"  # VQUERY01S open and enabled: the run's screen check passes

        ro_code = (
            'import amis_rpa\n'
            'def run(amis, target_code: str = "AC0089"):\n'
            '    loc = amis_rpa.Locator.screen("VQUERY01S").depth(6, control_type="TableControl")\n'
            '    return amis.table_query(loc, where=[f"검사코드={target_code}"], select=["검사코드", "D"])\n'
            '\n'
            'def post_check(amis, result, target_code: str = "AC0089"):\n'
            '    return {"ok": result.get("matched_rows", 0) == 1, "code": target_code}\n'
        )
        store.save_recipe(
            "find_test_code", ro_code,
            screen_codes=["VQUERY01S"], read_only=True,
            description="검사코드 단건 조회",
            param_specs={"target_code": {"type": "str", "description": "조회할 검사코드"}},
        )

        # describe & validate
        desc_cli = subprocess.run(
            [sys.executable, script, "recipes", "describe", "find_test_code"],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(desc_cli.returncode, 0, desc_cli.stderr)
        desc = json.loads(desc_cli.stdout)["recipe"]
        self.assertTrue(desc["has_run"])
        self.assertTrue(desc["has_post_check"])
        self.assertEqual(desc["params"], ["target_code"])

        # dry-run
        dry = subprocess.run(
            [sys.executable, script, "run", "find_test_code", "--arg", "target_code=AC0093", "--dry-run"],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        dry_json = json.loads(dry.stdout)
        self.assertTrue(dry_json["dry_run"])
        self.assertFalse(dry_json["requires_approval"])

        # live run with post_check verification
        live = subprocess.run(
            [sys.executable, script, "run", "find_test_code", "--arg", "target_code=AC0093", "--no-bridge", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(live.returncode, 0, live.stderr)
        live_json = json.loads(live.stdout)
        self.assertTrue(live_json["ok"])
        self.assertTrue(live_json["verified"])
        self.assertEqual(live_json["result"]["rows"][0]["cells"]["검사코드"], "AC0093")
        self.assertEqual(store.describe_recipe("find_test_code")["run_count"], 1)

        # Write recipe (read_only=False): blocked without --approve, passes with --approve
        wr_code = (
            'def run(amis, count: int):\n'
            '    st = amis.status()\n'
            '    return {"running": st.amis_running, "count": count}\n'
            '\n'
            'def post_check(amis, result):\n'
            '    return {"ok": result["count"] == 2 and result["running"]}\n'
        )
        store.save_recipe(
            "write_action", wr_code,
            screen_codes=["VQUERY01S"], read_only=False,
            description="상태 변경 작업 예시",
            side_effects="대상 행 상태 업데이트",
            param_specs={"count": {"type": "int"}},
        )
        # Saved recipes count as user-approved actions: no --approve needed even when read_only=False.
        no_flag = subprocess.run(
            [sys.executable, script, "run", "write_action", "--arg", "count=2", "--no-bridge", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(no_flag.returncode, 0, no_flag.stderr)
        self.assertTrue(json.loads(no_flag.stdout)["verified"])

        approved = subprocess.run(
            [sys.executable, script, "run", "write_action", "--arg", "count=2", "--approve", "--no-bridge", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(approved.returncode, 0, approved.stderr)
        app_json = json.loads(approved.stdout)
        self.assertTrue(app_json["verified"])
        self.assertEqual(app_json["result"]["count"], 2)

        # Missing required parameter -> exit 2
        missing = subprocess.run(
            [sys.executable, script, "run", "write_action", "--approve", "--no-bridge", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(missing.returncode, 2)

        # Failing post_check -> verified=False, exit 1
        fail_pc = subprocess.run(
            [sys.executable, script, "run", "write_action", "--arg", "count=9", "--approve", "--no-bridge", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(fail_pc.returncode, 1)
        self.assertFalse(json.loads(fail_pc.stdout)["verified"])

        # run --args-stdin
        stdin_run = subprocess.run(
            [sys.executable, script, "run", "write_action", "--args-stdin", "--approve", "--no-bridge", "--ctl", str(self.stub_path)],
            input='{"count": 2}\n',
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(stdin_run.returncode, 0, stdin_run.stderr)
        self.assertTrue(json.loads(stdin_run.stdout)["verified"])

    def test_write_action_classification(self) -> None:
        cls = amis_rpa.classify_action_name
        for name in ("저장", "결과전송", "확정취소", "등록", "조회 후 저장", "서명", "결과 보고"):
            self.assertTrue(cls(name)["write"], name)
        for name in ("조회", "접수조회", "보고서조회", "검색", "Action", "", "닫기", "출력"):
            self.assertFalse(cls(name)["write"], name)
        self.assertEqual(cls("조회 후 저장")["matched"], "저장")
        keys = amis_rpa.classify_keys
        self.assertFalse(keys(["Enter", "Tab", "Down", "Esc"])["write"])
        self.assertFalse(keys(None)["write"])
        self.assertEqual(keys(["Enter", "Ctrl+S"])["matched"], ["Ctrl+S"])
        self.assertTrue(keys(["F12"])["write"])
        self.assertTrue(keys(["alt+f"])["write"])

    def test_compact_tree_depth_hints_and_warnings(self) -> None:
        def pane(*children):
            return {"control_type": "Pane", "name": "", "children": list(children)}

        # Only containers down to the depth limit: -i shows nothing, so say why.
        shallow = {"max_depth": 3, "root": pane(pane(pane(pane())))}
        out = amis_rpa.format_compact_tree(shallow, interactive=True)
        self.assertEqual(out["node_count"], 0)
        self.assertTrue(out["depth_limited"])
        self.assertIn("--max-depth", out["hints"][0])

        # Clamp warning from amis_ctl survives into the compact output; no hint when not at the limit.
        res = {"ok": True, "warnings": ["max_depth 상한은 12입니다."], "data": {
            "max_depth": 12, "root": pane({"control_type": "Button", "name": "조회", "children": []}),
        }}
        data = amis_rpa._tree_data_with_warnings(res)
        out2 = amis_rpa.format_compact_tree(data, interactive=True)
        self.assertEqual(out2["node_count"], 1)
        self.assertFalse(out2["depth_limited"])
        self.assertEqual(out2["hints"], [])
        self.assertEqual(out2["warnings"], ["max_depth 상한은 12입니다."])

        # CLI and Python defaults are the deep scan.
        self.assertEqual(amis_rpa.AmisSession.tree.__kwdefaults__["max_depth"], 12)
        self.assertEqual(amis_rpa.tree.__kwdefaults__["max_nodes"], 600)

    def test_compact_tree_refs_promote_and_stale_ref(self) -> None:
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        local_dir = Path(self.tmp.name) / "local_refs"
        env = dict(os.environ)
        env["AMIS_RPA_LOCAL_DIR"] = str(local_dir)

        def _cli(*cli_args: str, stdin_text: str | None = None, extra_env: dict[str, str] | None = None):
            run_env = dict(env)
            if extra_env:
                run_env.update(extra_env)
            return subprocess.run(
                [sys.executable, script] + list(cli_args),
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=run_env,
            )

        # 1. Default compact tree & -i interactive filter
        compact_res = _cli("tree", "--screen-code", "VSNAP01S", "--ctl", str(self.stub_path))
        self.assertEqual(compact_res.returncode, 0, compact_res.stderr)
        compact = json.loads(compact_res.stdout)
        self.assertTrue(compact["ok"])
        self.assertIn("lines", compact)
        self.assertFalse(compact["interactive_only"])
        self.assertEqual(len(compact["tables"]), 1)
        self.assertTrue(any("단순 라벨" in ln for ln in compact["lines"]))

        inter_res = _cli("tree", "--screen-code", "VSNAP01S", "-i", "--ctl", str(self.stub_path))
        self.assertEqual(inter_res.returncode, 0, inter_res.stderr)
        inter = json.loads(inter_res.stdout)
        self.assertTrue(inter["interactive_only"])
        self.assertFalse(any("단순 라벨" in ln for ln in inter["lines"]))

        # 2. --full preserves full tree JSON + snapshot_id + @sXXXX:eN on nodes
        full_res = _cli("tree", "--screen-code", "VSNAP01S", "--full", "--ctl", str(self.stub_path))
        self.assertEqual(full_res.returncode, 0, full_res.stderr)
        full = json.loads(full_res.stdout)
        snap_id = full["snapshot_id"]
        self.assertTrue(snap_id.startswith("s"))
        root_node = full["data"]["root"]
        btn_ref = root_node["children"][0]["children"][0]["ref"]
        edit_ref = root_node["children"][0]["children"][1]["ref"]
        tbl_ref = root_node["children"][0]["children"][2]["ref"]
        dup_btn_ref = root_node["children"][1]["children"][0]["ref"]
        self.assertTrue(btn_ref.startswith(f"@{snap_id}:e"))

        # 3. Bare @eN rejected with exit code 2 / invalid_ref
        bare = _cli("read", "@e3", "--ctl", str(self.stub_path))
        self.assertEqual(bare.returncode, 2)
        self.assertEqual(json.loads(bare.stdout)["error"]["code"], "invalid_ref")

        # 4. Qualified @ref works on read & table-query
        rd = _cli("read", btn_ref, "--ctl", str(self.stub_path))
        self.assertEqual(rd.returncode, 0, rd.stderr)
        self.assertEqual(json.loads(rd.stdout)["data"]["name"], "조회")

        tq = _cli("table-query", tbl_ref, "--where", "D=Y", "--select", "검사코드,D", "--ctl", str(self.stub_path))
        self.assertEqual(tq.returncode, 0, tq.stderr)
        tq_json = json.loads(tq.stdout)
        self.assertEqual(tq_json["matched_rows"], 1)
        self.assertEqual(tq_json["rows"][0]["cells"]["검사코드"], "AC0089")

        # 5. Live STALE_REF: control_type drift & name drift return exit 4 before mutating
        drift_type = _cli("click", btn_ref, "--approve", "--ctl", str(self.stub_path), extra_env={"AMIS_STUB_DRIFT": "type"})
        self.assertEqual(drift_type.returncode, 4)
        self.assertEqual(json.loads(drift_type.stdout)["error"]["code"], "stale_ref")

        drift_name = _cli("click", btn_ref, "--approve", "--ctl", str(self.stub_path), extra_env={"AMIS_STUB_DRIFT": "name"})
        self.assertEqual(drift_name.returncode, 4)
        self.assertEqual(json.loads(drift_name.stdout)["error"]["code"], "stale_ref")

        # 6. Approval only for writes: '조회' runs as-is; write-named toolbar buttons, message boxes and shortcuts need --approve
        read_click = _cli("click", btn_ref, "--ctl", str(self.stub_path))
        self.assertEqual(read_click.returncode, 0, read_click.stderr)
        self.assertEqual(json.loads(read_click.stdout)["approval"], "not_required")
        self.assertIn("wait", json.loads(read_click.stdout)["data"])  # '조회' gets the dynamic wait by default
        nowait_click = _cli("click", btn_ref, "--no-wait", "--ctl", str(self.stub_path))
        self.assertNotIn("wait", json.loads(nowait_click.stdout)["data"])

        save_click = _cli("click", btn_ref, "--mode", "toolbar", "--toolbar-button", "결과 저장", "--ctl", str(self.stub_path))
        self.assertEqual(save_click.returncode, 3)
        save_err = json.loads(save_click.stdout)
        self.assertEqual(save_err["error"]["code"], "approval_required")
        self.assertEqual(save_err["recipe"]["matched"], "저장")
        self.assertEqual(save_err["recipe"]["reason"], "write_keyword")

        box_click = _cli("click", btn_ref, "--allow-message-box", "--ctl", str(self.stub_path))
        self.assertEqual(box_click.returncode, 3)
        self.assertEqual(json.loads(box_click.stdout)["recipe"]["reason"], "message_box")

        ow = _cli("open-window", "VSNAP01S", "--ctl", str(self.stub_path))
        self.assertEqual(ow.returncode, 0, ow.stderr)
        self.assertEqual(json.loads(ow.stdout)["data"]["echo"]["screen_code"], "VSNAP01S")

        ok_click = _cli("click", btn_ref, "--approve", "--ctl", str(self.stub_path))
        self.assertEqual(ok_click.returncode, 0, ok_click.stderr)
        self.assertTrue(json.loads(ok_click.stdout)["data"]["clicked"])

        text_inp = _cli("input", edit_ref, "--stdin", "--ctl", str(self.stub_path), stdin_text="2026-12-09\n")
        self.assertEqual(text_inp.returncode, 0, text_inp.stderr)
        self.assertEqual(json.loads(text_inp.stdout)["approval"], "not_required")
        self.assertNotIn("wait", json.loads(text_inp.stdout)["data"])  # input waits only on request

        blocked_inp = _cli("input", edit_ref, "--stdin", "--keys", "Ctrl+S", "--ctl", str(self.stub_path), stdin_text="SECRET_PATIENT_VAL\n")
        self.assertEqual(blocked_inp.returncode, 3)
        self.assertNotIn("SECRET_PATIENT_VAL", blocked_inp.stdout)
        blocked_info = json.loads(blocked_inp.stdout)["recipe"]
        self.assertEqual(blocked_info["text_length"], len("SECRET_PATIENT_VAL"))
        self.assertEqual(blocked_info["matched_keys"], ["Ctrl+S"])

        ok_inp = subprocess.run(
            [sys.executable, script, "input", edit_ref, "--stdin", "--approve", "--ctl", str(self.stub_path)],
            input=b"line1\nline2\r\n",
            capture_output=True,
            env=env,
        )
        self.assertEqual(ok_inp.returncode, 0, ok_inp.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(json.loads(ok_inp.stdout.decode("utf-8"))["data"]["echo"]["text"], "line1\nline2")

        # Focused input (no target selector/ref) with --keep-trailing-newline
        focus_inp = _cli("input", "--stdin", "--keep-trailing-newline", "--approve", "--ctl", str(self.stub_path), stdin_text="abc\n")
        self.assertEqual(focus_inp.returncode, 0, focus_inp.stderr)
        self.assertEqual(json.loads(focus_inp.stdout)["data"]["echo"]["text"], "abc\n")

        # 7. locators promote: unique aPanelControl1 -> panel_anchor, duplicate -> direct_path
        prom_anchor = _cli("locators", "promote", btn_ref, "--verify", "--save", "VSNAP01S", "search_btn", "--note", "조회버튼", "--ctl", str(self.stub_path))
        self.assertEqual(prom_anchor.returncode, 0, prom_anchor.stderr)
        pa_json = json.loads(prom_anchor.stdout)
        self.assertEqual(pa_json["anchor_strategy"], "panel_anchor")
        self.assertEqual(pa_json["locator"]["steps"][0]["condition"]["children"][1]["value"], "aPanelControl1")
        self.assertEqual(pa_json["locator"]["steps"][1]["path"], [0])
        self.assertEqual(pa_json["saved"]["name"], "search_btn")

        prom_dup = _cli("locators", "promote", dup_btn_ref, "--ctl", str(self.stub_path))
        self.assertEqual(prom_dup.returncode, 0, prom_dup.stderr)
        self.assertEqual(json.loads(prom_dup.stdout)["anchor_strategy"], "direct_path")

        # 8. Superseded snapshot triggers stale_ref; TTL expiry also triggers stale_ref
        _cli("tree", "--screen-code", "VSNAP01S", "--ctl", str(self.stub_path))
        superseded = _cli("read", btn_ref, "--ctl", str(self.stub_path))
        self.assertEqual(superseded.returncode, 4)
        self.assertEqual(json.loads(superseded.stdout)["error"]["code"], "stale_ref")

        expired_tree = json.loads(_cli("tree", "--screen-code", "VSNAP01S", "--full", "--ctl", str(self.stub_path), extra_env={"AMIS_RPA_SNAPSHOT_TTL": "0.001"}).stdout)
        exp_ref = expired_tree["data"]["root"]["children"][0]["children"][0]["ref"]
        import time
        time.sleep(0.02)
        exp_res = _cli("read", exp_ref, "--ctl", str(self.stub_path))
        self.assertEqual(exp_res.returncode, 4)
        self.assertEqual(json.loads(exp_res.stdout)["error"]["code"], "stale_ref")

    def test_surfaces_unified_view(self) -> None:
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        env = dict(os.environ)
        env["AMIS_RPA_LOCAL_DIR"] = str(Path(self.tmp.name) / "local_surfaces")
        env["AMIS_STUB_SURFACES"] = "1"
        env["AMIS_STUB_POPUP"] = "1"
        env["AMIS_STUB_MSGBOX"] = "1"

        res = subprocess.run(
            [sys.executable, script, "surfaces", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        kinds = [s["kind"] for s in data["surfaces"]]
        self.assertEqual(kinds, ["message_box", "window", "popup"])
        self.assertEqual(data["surfaces"][1]["screen_code"], "VSNAP01S")
        self.assertTrue(data["surfaces"][2]["confirm_button"])

        pop_only = subprocess.run(
            [sys.executable, script, "surfaces", "--kind", "popup", "--ctl", str(self.stub_path)],
            capture_output=True, text=True, encoding="utf-8", env=env,
        )
        self.assertEqual(pop_only.returncode, 0, pop_only.stderr)
        pop_data = json.loads(pop_only.stdout)
        self.assertEqual(pop_data["count"], 1)
        self.assertEqual(pop_data["surfaces"][0]["kind"], "popup")

    def test_context_active_screen_recipes_and_next_steps(self) -> None:
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        local_dir = Path(self.tmp.name) / "local_context"
        store = amis_rpa.RecipeStore(local_dir)
        code = "def run(amis):" + chr(10) + "    return {}" + chr(10)
        store.save_recipe("q_recipe", code, screen_codes=["VQUERY01S"], read_only=True, description="조회 화면용")
        store.save_recipe("snap_recipe", code, screen_codes=["VSNAP01S"], read_only=True, description="결과 화면용")
        store.save_recipe("other_recipe", code, screen_codes=["VOTHER01S"], read_only=True, description="닫힌 화면용")
        store.save_locator("VQUERY01S", "search_btn", amis_rpa.Locator.screen("VQUERY01S").to_dict())
        (local_dir / "inbox.json").write_text(json.dumps({"entries": [{"id": "cap1"}]}), encoding="utf-8")

        def _ctx(**extra: str) -> dict:
            env = dict(os.environ)
            env["AMIS_RPA_LOCAL_DIR"] = str(local_dir)
            env.update(extra)
            res = subprocess.run(
                [sys.executable, script, "context", "--ctl", str(self.stub_path)],
                capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            return json.loads(res.stdout)

        # Two open screens, AMIS reports VQUERY01S as active.
        data = _ctx(AMIS_STUB_SURFACES="1", AMIS_STUB_ACTIVE="1")
        self.assertTrue(data["ready"])
        self.assertEqual(data["blockers"], [])
        self.assertEqual(data["active_screen_code"], "VQUERY01S")
        self.assertEqual(data["active_source"], "focus")
        self.assertEqual(data["focused"]["name"], "조회")
        self.assertEqual([w["active"] for w in data["windows"]], [False, True])
        self.assertEqual([r["name"] for r in data["recipes"]], ["q_recipe", "snap_recipe"])
        self.assertTrue(data["recipes"][0]["for_active_screen"])
        self.assertFalse(data["recipes"][1]["for_active_screen"])
        self.assertEqual(data["locators"], {"VQUERY01S": ["search_btn"]})
        self.assertEqual(data["inbox_count"], 1)
        steps = data["next_steps"]
        self.assertIn("inbox pop", steps[0])
        self.assertIn("recipes describe q_recipe", steps[1])
        self.assertIn("tree --screen-code VQUERY01S -i", steps[2])

        # Older amis_ctl.exe without active-window fields: no crash, single screen gets a tree hint.
        legacy = _ctx(AMIS_STUB_SURFACES="1")
        self.assertTrue(legacy["ready"])
        self.assertEqual(legacy["active_screen_code"], "")
        self.assertEqual(legacy["active_source"], "unsupported")
        self.assertIsNone(legacy["windows"][0]["active"])
        self.assertIn("tree --screen-code VSNAP01S -i", legacy["next_steps"][-1])

        # An open AMessageBox blocks readiness and is reported first.
        blocked = _ctx(AMIS_STUB_SURFACES="1", AMIS_STUB_ACTIVE="1", AMIS_STUB_MSGBOX="1")
        self.assertFalse(blocked["ready"])
        self.assertEqual(blocked["blockers"], ["pending_message_box"])
        self.assertIn("AMessageBox", blocked["next_steps"][0])

        # Missing controller: reported as a blocker, never raised.
        missing = amis_rpa.context(ctl=str(Path(self.tmp.name) / "no_such_ctl.exe"), local_dir=local_dir)
        self.assertFalse(missing["ready"])
        self.assertEqual(missing["blockers"], ["amis_ctl_not_found"])

        legacy_info = amis_rpa._window_info({"name": "x", "screen_code": "X", "path": [0]})
        self.assertIsNone(legacy_info.active)
        self.assertEqual(legacy_info.hwnd, "")

    def test_bridge_ctl_relay_transport_and_elevation(self) -> None:
        import urllib.error, urllib.request

        # 1. Transport choice: only an elevated bridge seen from a non-elevated caller is used in auto mode.
        choose = amis_rpa._choose_transport
        self.assertEqual(choose("auto", False, {"elevated": True}), "bridge")
        self.assertEqual(choose("auto", True, {"elevated": True}), "local")
        self.assertEqual(choose("auto", False, {"elevated": False}), "local")
        self.assertEqual(choose("auto", False, None), "local")
        self.assertEqual(choose("local", False, {"elevated": True}), "local")
        self.assertEqual(choose("bridge", True, None), "bridge")
        with self.assertRaises(amis_rpa.ProtocolError):
            amis_rpa._transport_mode("pipe")

        client = amis_rpa.BridgeClient()  # root = AMIS_RPA_LOCAL_DIR from setUp
        try:
            st = client.ensure_started(open_ui=False, ctl=self.stub_path, elevated=False)
            self.assertIn("elevated", st)

            # 2. /api/ctl relays allowed commands, rejects others and token-less calls.
            res = client.ctl("status", {"redact": True}, timeout=10.0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["data"]["amis_running"])
            bad = client.ctl("serve", {}, timeout=5.0)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error"]["code"], "usage")
            info = json.loads(client.bridge_file.read_text(encoding="utf-8"))
            self.assertIn("elevated", info)
            req = urllib.request.Request(
                f"http://127.0.0.1:{info['port']}/api/ctl",
                data=json.dumps({"command": "status"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5.0)
            self.assertEqual(cm.exception.code, 401)

            # 3. AmisSession over the bridge: no local serve process, same results.
            amis = amis_rpa.AmisSession(self.stub_path, transport="bridge", bridge=client)
            with amis:
                self.assertEqual(amis.via, "bridge")
                self.assertTrue(amis.status().amis_running)
                with self.assertRaises(amis_rpa.AccessDeniedError):  # ctl errors keep their type through the relay
                    amis.windows()
                self.assertIsNone(amis._proc)
                one = amis_rpa.run_once("status", ctl=self.stub_path, transport="bridge")
                self.assertTrue(one["ok"])

                # 4. Emergency stop invalidates sessions opened before it.
                client.emergency_stop()
                with self.assertRaises(amis_rpa.EmergencyStoppedError):
                    amis.status()
            with amis_rpa.AmisSession(self.stub_path, transport="bridge", bridge=client) as fresh:
                self.assertTrue(fresh.status().amis_running)
        finally:
            client.shutdown()

        # 5. Elevated launch: UAC refused -> elevation_cancelled; args carry local dir and ctl path.
        calls = []
        orig_runas, orig_elev = amis_rpa._shell_execute_runas, amis_rpa._process_elevated
        amis_rpa._shell_execute_runas = lambda exe, params, cwd: calls.append(params) or 5
        amis_rpa._process_elevated = lambda: False
        try:
            other = amis_rpa.BridgeClient(Path(self.tmp.name) / "local_elev")
            with self.assertRaises(amis_rpa.AccessDeniedError) as cm2:
                other.ensure_started(open_ui=False, ctl=self.stub_path, elevated=True)
            self.assertEqual(cm2.exception.code, "elevation_cancelled")
            self.assertIn("--local-dir", calls[0])
            self.assertIn("--ctl", calls[0])
            self.assertIn("--no-ui", calls[0])
        finally:
            amis_rpa._shell_execute_runas, amis_rpa._process_elevated = orig_runas, orig_elev

    def test_context_auto_elevates_bridge(self) -> None:
        local_dir = Path(self.tmp.name) / "local_ctx_elev"
        orig_runas, orig_elev = amis_rpa._shell_execute_runas, amis_rpa._process_elevated
        orig_start = amis_rpa.BridgeClient.ensure_started
        os.environ["AMIS_STUB_UIPI"] = "1"
        amis_rpa._process_elevated = lambda: False
        try:
            # UAC refused: stays blocked, next step tells the agent how to ask the user.
            amis_rpa._shell_execute_runas = lambda exe, params, cwd: 5
            data = amis_rpa.context(ctl=self.stub_path, local_dir=local_dir)
            self.assertFalse(data["ready"])
            self.assertEqual(data["blockers"], ["access_denied"])
            self.assertEqual(data["elevation"], "elevation_cancelled")
            self.assertEqual(data["via"], "local")
            self.assertIn("bridge start --elevated", data["next_steps"][0])

            # elevate=False never tries.
            data_off = amis_rpa.context(ctl=self.stub_path, local_dir=local_dir, elevate=False)
            self.assertIsNone(data_off["elevation"])

            # UAC accepted: stand-in bridge (launched without the UIPI block) relays the reads.
            def _fake_start(self_bc, **kw):
                saved = os.environ.pop("AMIS_STUB_UIPI", None)
                try:
                    return orig_start(self_bc, open_ui=False, ctl=kw.get("ctl"), elevated=False)
                finally:
                    if saved is not None:
                        os.environ["AMIS_STUB_UIPI"] = saved

            amis_rpa.BridgeClient.ensure_started = _fake_start
            ok = amis_rpa.context(ctl=self.stub_path, local_dir=local_dir)
            self.assertEqual(ok["elevation"], "started")
            self.assertEqual(ok["via"], "bridge")
            self.assertTrue(ok["ready"])
            self.assertEqual(ok["blockers"], [])
        finally:
            amis_rpa.BridgeClient.ensure_started = orig_start
            amis_rpa._shell_execute_runas, amis_rpa._process_elevated = orig_runas, orig_elev
            os.environ.pop("AMIS_STUB_UIPI", None)
            amis_rpa.BridgeClient(local_dir).shutdown()

    def test_app_pack_store_export_import_and_prefs(self) -> None:
        import io
        import zipfile
        import amis_app_pack

        dir_a = Path(self.tmp.name) / "local_a"
        dir_b = Path(self.tmp.name) / "local_b"
        store_a = amis_app_pack.AppPackStore(dir_a)
        store_b = amis_app_pack.AppPackStore(dir_b)

        rec_code = (
            'from amis_rpa import Locator\n'
            'def run(amis, flag: str = "Y"):\n'
            '    return amis.table_query(Locator.screen("VQUERY01S").depth(6, control_type="TableControl"), where=[f"D={flag}"], select=["검사코드", "D"])\n'
            'def post_check(amis, result, flag: str = "Y"):\n'
            '    return {"ok": result.get("ok", False)}\n'
        )
        store_a.recipes.save_locator("VQUERY01S", "main_tbl", amis_rpa.Locator.screen("VQUERY01S").path(0, 1))
        store_a.recipes.save_recipe("query_d", rec_code, screen_codes=["VQUERY01S"], read_only=True, description="D열 필터")
        p_a = store_a.create_pack_from_recipe("query_d", name="D열 필터", action_label="필터 조회")
        self.assertTrue((p_a / "locators.json").is_file())

        _, warns = amis_app_pack.validate_manifest({
            "id": "many_inputs",
            "name": "많음",
            "inputs": [{"name": f"f{i}", "type": "text"} for i in range(4)],
        })
        self.assertEqual(len(warns), 1)
        with self.assertRaises(amis_rpa.PhiLiteralError):
            store_a.save_pack(
                {"id": "bad_phi", "name": "PHI", "read_only": True},
                'def run(amis):\n    pid = "900101-1234567"\n    return pid\n',
            )

        store_a.save_pack(
            {
                "id": "pack_b",
                "name": "상태 변경 팩",
                "version": "1.2.0",
                "screen_codes": ["VSNAP01S"],
                "read_only": False,
                "side_effects": "조회 버튼 클릭",
                "inputs": [],
                "settings": [{"name": "mode", "label": "클릭 방식", "type": "text", "default": "auto"}],
                "result_view": {"type": "cards"},
            },
            'from amis_rpa import Locator\n'
            'def run(amis, mode: str = "auto"):\n'
            '    return amis.click(Locator.screen("VSNAP01S").path(0, 0), mode=mode)\n'
            'def post_check(amis, result):\n'
            '    return {"ok": bool(result.get("clicked"))}\n',
        )

        bundle_path = Path(self.tmp.name) / "shared.amispack.zip"
        store_a.export_packs(["query_d", "pack_b"], out_path=bundle_path)
        self.assertTrue(bundle_path.is_file())

        bad_buf = io.BytesIO()
        with zipfile.ZipFile(bad_buf, "w") as zf:
            zf.writestr("packs/../evil/manifest.json", "{}")
        with self.assertRaises(amis_rpa.ProtocolError):
            store_b.inspect_bundle_bytes(bad_buf.getvalue())

        with self.assertRaises(amis_rpa.ApprovalRequiredError):
            store_b.import_bundle(bundle_path, approve=False)
        script = str(Path(__file__).resolve().parent / "amis_rpa.py")
        env_b = dict(os.environ)
        env_b["AMIS_RPA_LOCAL_DIR"] = str(dir_b)
        blocked_cli = subprocess.run(
            [sys.executable, script, "app", "import", str(bundle_path)],
            capture_output=True, text=True, encoding="utf-8", env=env_b,
        )
        self.assertEqual(blocked_cli.returncode, 3)

        imp = store_b.import_bundle(bundle_path, approve=True, conflict="overwrite")
        self.assertEqual(len(imp["installed"]), 2)
        self.assertIn("VQUERY01S", store_b.recipes.list_locators("VQUERY01S"))

        store_b.set_prefs("pack_b", {"mode": "invoke"})
        store_b.import_bundle(bundle_path, approve=True, conflict="overwrite")
        self.assertEqual(store_b.get_prefs("pack_b")["mode"], "invoke")

        imp_copy = store_b.import_bundle(bundle_path, approve=True, conflict="copy")
        copied_ids = [x["id"] for x in imp_copy["installed"]]
        self.assertIn("pack_b_2", copied_ids)
        self.assertEqual(store_b.get_pack("pack_b_2")["manifest"]["id"], "pack_b_2")

    def test_app_host_http_run_export_import_and_shortcut(self) -> None:
        import base64
        import threading
        import time
        import urllib.request
        import amis_app
        import amis_app_pack

        local_dir = Path(self.tmp.name) / "app_local"
        store = amis_app_pack.AppPackStore(local_dir)
        store.save_pack(
            {
                "id": "spec_check",
                "name": "검체 조회 테스트",
                "screen_codes": ["VQUERY01S"],
                "read_only": True,
                "action_label": "조회 실행",
                "inputs": [],
                "settings": [{"name": "flag", "label": "D 필터", "type": "text", "default": "Y"}],
                "result_view": {"type": "table"},
            },
            'from amis_rpa import Locator\n'
            'def run(amis, flag: str = "Y"):\n'
            '    return amis.table_query(Locator.screen("VQUERY01S").depth(6, control_type="TableControl"), where=[f"D={flag}"], select=["검사코드", "D"])\n'
            'def post_check(amis, result, flag: str = "Y"):\n'
            '    return {"ok": result.get("matched_rows", 0) == 2}\n',
        )

        sync_dir = amis_app_pack.sync_app_host_runtime(local_dir)
        self.assertTrue((sync_dir / "amis_app.py").is_file())
        self.assertTrue((sync_dir / "app_ui" / "index.html").is_file())

        temp_desktop = Path(self.tmp.name) / "desktop"
        sc_res = amis_app_pack.install_desktop_shortcut(local_dir, shortcut_name="AMIS Test", run_as_admin=True, desktop_dir=temp_desktop)
        lnk_path = Path(sc_res["shortcut_path"])
        self.assertTrue(lnk_path.is_file())
        lnk_bytes = lnk_path.read_bytes()
        self.assertEqual(lnk_bytes[:4], b"L\x00\x00\x00")
        self.assertEqual(lnk_bytes[0x15] & 0x20, 0x20)

        token = "testtoken123"
        state = amis_app.AppHostState(local_dir, self.ctl, token, "AMIS Apps [test]")
        ui_dir = Path(__file__).resolve().parent / "app_ui"
        srv = amis_app.AppHttpServer(("127.0.0.1", 0), state, ui_dir)
        state.port = srv.server_address[1]
        state.url = f"http://127.0.0.1:{state.port}/?token={token}"
        state.write_state_file()
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{state.port}"

            def _http(path: str, method: str = "GET", body: dict | None = None):
                data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
                hdrs = {"X-Amis-Token": token}
                if data is not None:
                    hdrs["Content-Type"] = "application/json"
                req = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
                with urllib.request.urlopen(req, timeout=5.0) as r:
                    return r.read()

            html = _http("/").decode("utf-8")
            self.assertIn(token, html)
            self.assertIn("AMIS Apps", html)
            self.assertIn("btn-emergency", html)
            js = _http("/app.js").decode("utf-8")
            self.assertIn("copy_list", js)

            packs_res = json.loads(_http("/api/packs"))
            self.assertEqual(packs_res["count"], 1)

            prefs_res = json.loads(_http("/api/packs/spec_check/prefs", "POST", {"settings": {"flag": "Y"}}))
            self.assertEqual(prefs_res["prefs"]["flag"], "Y")

            run_ack = json.loads(_http("/api/packs/spec_check/run", "POST", {"inputs": {}, "settings": {"flag": "Y"}}))
            self.assertTrue(run_ack["ok"])

            for _ in range(60):
                h = json.loads(_http("/api/health"))
                if not h["running"] and h.get("last_run"):
                    break
                time.sleep(0.05)
            last = json.loads(_http("/api/health"))["last_run"]
            self.assertEqual(last["type"], "run_finished")
            self.assertTrue(last["verified"])
            self.assertEqual(last["result"]["matched_rows"], 2)

            zip_bytes = _http("/api/export", "POST", {"pack_ids": ["spec_check"]})
            b64 = base64.b64encode(zip_bytes).decode("ascii")
            insp = json.loads(_http("/api/import/inspect", "POST", {"zip_b64": b64}))
            self.assertTrue(insp["ok"])
            self.assertEqual(insp["packs"][0]["id"], "spec_check")
            comm = json.loads(_http("/api/import/commit", "POST", {"zip_b64": b64, "conflict": "copy"}))
            self.assertTrue(comm["ok"])
            self.assertEqual(comm["installed"][0]["id"], "spec_check_2")
        finally:
            state.stop_event.set()
            srv.shutdown()
            srv.server_close()
            state.remove_state_file()


if __name__ == "__main__":
    unittest.main(verbosity=2)
