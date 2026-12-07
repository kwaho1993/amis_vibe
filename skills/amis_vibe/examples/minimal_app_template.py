"""Generic lightweight AMIS3 RPA application template.

Usage (from an elevated Administrator terminal when AMIS3 is elevated):
    python minimal_app_template.py --screen-code YOUR_SCREEN --panel aPanelControl1
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

# Allow importing amis_rpa from skills/amis_vibe/scripts when run directly
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from amis_rpa import (  # noqa: E402
    AccessDeniedError,
    AmbiguousTargetError,
    AmisNotRunningError,
    AmisSession,
    Locator,
    RecipeStore,
    TargetNotFoundError,
    UnexpectedMessageBoxError,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Minimal AMIS3 lightweight RPA template")
    parser.add_argument("--screen-code", required=True, help="Target AMIS3 screen code (e.g. VSPSSLR200S)")
    parser.add_argument("--panel", default="", help="Optional anchor panel name (e.g. aPanelControl1)")
    args = parser.parse_args()

    store = RecipeStore()

    try:
        # raw_values=True allows in-memory business logic to read actual cell strings.
        # Never print or log raw patient/result values to stdout or files!
        with AmisSession(raw_values=True) as amis:
            st = amis.status()
            if not st.desktop_is_default:
                print(f"Running inside isolated desktop '{st.desktop}'; AMIS windows on WinSta0\\Default are hidden.")
                return 1
            if not st.amis_running:
                print("AMIS3 window is not visible.")
                return 1
            if st.pending_message_box:
                print("Pending AMessageBox detected. Resolve it in AMIS before running.")
                return 1

            loc = Locator.screen(args.screen_code)
            if args.panel:
                loc = loc.panel(args.panel)
            table_loc = loc.depth(4, control_type="TableControl")

            table = amis.table_read(table_loc)
            # Save verified locator for fast reuse across sessions
            store.save_locator(args.screen_code, "main_table", table_loc, note="Verified via minimal template")

            # Print structural summary only (safe from PHI leaks)
            print(f"Read table OK: columns={len(table.columns)}, rows={table.total_row_count}")
            return 0

    except AccessDeniedError as exc:
        print(f"Elevation mismatch (run terminal as Administrator): {exc}", file=sys.stderr)
        return 6
    except UnexpectedMessageBoxError as exc:
        print(f"Aborted due to unexpected AMessageBox: {exc}", file=sys.stderr)
        return 1
    except (AmbiguousTargetError, TargetNotFoundError, AmisNotRunningError) as exc:
        print(f"Target resolution error [{exc.code}]: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
