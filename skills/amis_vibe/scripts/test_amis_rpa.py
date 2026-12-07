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
import json, sys

def reply(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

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
        if cmd == "status":
            if params.get("simulate_sandbox"):
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "version": "1.0.0", "self_elevated": False, "desktop": "exebox-TEST",
                    "desktop_is_default": False, "amis_process_running": True,
                    "amis_running": False, "amis_elevated": False, "uipi_ok": True,
                    "pending_message_box": None, "amis_hwnd": "", "amis_title": "",
                }, "warnings": ["isolated desktop"]})
            else:
                reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {
                    "version": "1.0.0", "self_elevated": True, "desktop": "Default",
                    "desktop_is_default": True, "amis_process_running": True,
                    "amis_running": True, "amis_elevated": True, "uipi_ok": True,
                    "pending_message_box": False, "amis_hwnd": "0x1234", "amis_title": "AMIS3"
                }, "warnings": []})
        elif cmd == "table-read":
            redact = params.get("redact", True)
            cell_val = "[REDACTED len=4 shape=ascii]" if redact else "REAL"
            reply({"id": rid, "ok": True, "command": cmd, "redacted": redact, "data": {
                "columns": ["코드", "결과"],
                "row_count": 1,
                "truncated": False,
                "rows": [{"ordinal": 2, "cells": [cell_val, cell_val]}],
            }, "warnings": []})
        elif cmd == "click":
            reply({"id": rid, "ok": False, "command": cmd, "error": {
                "code": "unexpected_message_box", "message": "AMessageBox open"
            }})
        elif cmd == "find":
            reply({"id": rid, "ok": False, "command": cmd, "error": {
                "code": "ambiguous_target", "message": "2 matches"
            }})
        elif cmd == "read":
            reply({"id": rid, "ok": False, "command": cmd, "error": {
                "code": "target_not_found", "message": "missing"
            }})
        elif cmd == "windows":
            reply({"id": rid, "ok": False, "command": cmd, "error": {
                "code": "access_denied", "message": "need admin"
            }})
        elif cmd == "pick":
            multi = bool(params.get("multi", False))
            item = {"selector": {"scope": "subwindow", "screen_code": "VTEST001S", "path": [0, 1]}, "control_type": "Button", "name": "조회"}
            items = [item, item] if multi else [item]
            reply({"id": rid, "ok": True, "command": cmd, "redacted": params.get("redact", True),
                   "data": {"cancelled": False, "multi": multi, "count": len(items), "item": item, "items": items}, "warnings": []})
        elif cmd == "highlight":
            reply({"id": rid, "ok": True, "command": cmd, "redacted": True,
                   "data": {"shown": len(params.get("items", [])), "duration_ms": params.get("duration_ms", 60000), "items": params.get("items", [])}, "warnings": []})
        elif cmd == "highlight-clear":
            reply({"id": rid, "ok": True, "command": cmd, "redacted": True, "data": {"cleared": 1}, "warnings": []})
        else:
            reply({"id": rid, "ok": True, "command": cmd, "redacted": params.get("redact", True), "data": {"echo": params}, "warnings": []})
else:
    cmd = sys.argv[1]
    idx = sys.argv.index("--json")
    params = json.loads(sys.argv[idx + 1])
    redact = params.get("redact", True)
    reply({"ok": True, "command": cmd, "redacted": redact, "data": {"single_shot": True, "redact": redact}, "warnings": []})
"""


class AmisRpaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.stub_path = Path(self.tmp.name) / "fake_ctl.py"
        self.stub_path.write_text(STUB_SCRIPT, encoding="utf-8")
        self.ctl = [sys.executable, str(self.stub_path)]

    def tearDown(self) -> None:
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
