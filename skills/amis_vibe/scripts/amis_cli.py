"""Unified argparse CLI entrypoint for amis_vibe (`python amis_rpa.py <command> ...`)."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence

import amis_app_pack
import amis_rpa


def _print_json(obj: Any) -> None:
    # Last line of defence: never print an AMIS patient banner "(<등록번호> <성명> ...)" found in names.
    print(json.dumps(amis_rpa.scrub_patient_banner(obj), ensure_ascii=False, indent=2))


def _resolve_selector(
    args: argparse.Namespace,
    store: amis_rpa.RecipeStore,
    *,
    default_depth_type: Optional[str] = None,
) -> Dict[str, Any]:
    if getattr(args, "selector_file", None):
        return json.loads(Path(args.selector_file).read_text(encoding="utf-8"))
    if getattr(args, "selector_json", None):
        return json.loads(args.selector_json)
    if getattr(args, "locator", None):
        screen, name = args.locator
        return store.load_locator(screen, name).to_dict()

    path_str = getattr(args, "path", "") or ""
    path_vals = [int(x.strip()) for x in path_str.replace(";", ",").split(",") if x.strip()] if path_str else []
    screen_code = getattr(args, "screen_code", "") or ""
    window_name = getattr(args, "window_name", "") or ""
    scope = getattr(args, "scope", "") or ""
    popup = bool(getattr(args, "popup", False))

    if screen_code:
        loc = amis_rpa.Locator.screen(screen_code, popup=popup)
        if path_vals:
            return loc.path(*path_vals).to_dict()
        if default_depth_type:
            return loc.depth(6, control_type=default_depth_type).to_dict()
        return loc.to_dict()
    if window_name:
        loc = amis_rpa.Locator.window(window_name, popup=popup)
        if path_vals:
            return loc.path(*path_vals).to_dict()
        if default_depth_type:
            return loc.depth(6, control_type=default_depth_type).to_dict()
        return loc.to_dict()
    if scope == "root":
        sel: Dict[str, Any] = {"scope": "root", "popup": popup}
        if path_vals:
            sel["path"] = path_vals
        return sel
    if path_vals:
        raise amis_rpa.ProtocolError("--path requires --screen-code, --window-name, or --scope root", code="usage", command="selector")
    raise amis_rpa.ProtocolError(
        "대상 지정이 필요합니다: --screen-code, --locator, --selector-file, 또는 --selector-json",
        code="usage",
        command="selector",
    )


def _add_ctl_opt(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ctl", default=argparse.SUPPRESS, help="amis_ctl.exe 경로 재정의(테스트 스텁 포함)")


def _add_selector_opts(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("target_ref", nargs="?", default="", help="스냅샷 임시 참조 (예: @s1a2b3c4:e5)")
    parser.add_argument("--ref", default="", help="스냅샷 임시 참조 (--ref @s1a2b3c4:e5)")
    parser.add_argument("--screen-code", default="", help="AMIS 작업 창 화면코드 (예: VSPSSLR200S)")
    parser.add_argument("--window-name", default="", help="AMIS 창 제목")
    parser.add_argument("--scope", default="", choices=["", "root", "subwindow"], help="기준 범위 (root|subwindow)")
    parser.add_argument("--path", default="", help="0 기반 쉼표 구분 UIA 경로 (예: 0,1,2)")
    parser.add_argument("--popup", action="store_true", help="소유 WinForms 팝업 기준")
    parser.add_argument("--locator", nargs=2, metavar=("SCREEN", "NAME"), help="저장된 Locator 사용")
    parser.add_argument("--selector-file", default="", help="Selector JSON 파일 경로")
    parser.add_argument("--selector-json", default="", help="Selector JSON 문자열")


def _has_explicit_selector_opts(args: argparse.Namespace) -> bool:
    return bool(
        getattr(args, "selector_file", "")
        or getattr(args, "selector_json", "")
        or getattr(args, "locator", None)
        or getattr(args, "screen_code", "")
        or getattr(args, "window_name", "")
        or getattr(args, "scope", "")
        or getattr(args, "path", "")
    )


def _wait_target(spec: str, args: argparse.Namespace) -> Any:
    """--wait-table/--wait-value target: a Ref (@sXXXX:eN) or a comma path on --screen-code."""
    spec = spec.strip()
    if spec.startswith("@"):
        return amis_rpa.parse_qualified_ref(spec, command=args.command)[0]
    if not getattr(args, "screen_code", ""):
        raise amis_rpa.ProtocolError("경로로 대기 대상을 줄 때는 --screen-code가 필요합니다(또는 @ref 사용).",
                                     code="usage", command=args.command)
    try:
        path = [int(x) for x in spec.split(",") if x.strip()]
    except ValueError:
        raise amis_rpa.ProtocolError(f"대기 대상은 @ref 또는 0,1,2 형식 경로여야 합니다: {spec!r}",
                                     code="usage", command=args.command)
    return {"screen_code": args.screen_code, "path": path}


def _wait_arg(args: argparse.Namespace, default: Any) -> Any:
    """--wait/--no-wait/--wait-table/--wait-value/--wait-timeout-ms -> session ``wait`` argument."""
    if getattr(args, "no_wait", False):
        return False
    opts: Dict[str, Any] = {}
    if getattr(args, "wait_table", ""):
        opts["table"] = _wait_target(args.wait_table, args)
    if getattr(args, "wait_value", ""):
        spec, sep, text = args.wait_value.partition("=")
        if not sep:
            raise amis_rpa.ProtocolError("--wait-value는 대상=값 형식입니다 (예: @s1:e5=2026-12-09).",
                                         code="usage", command=args.command)
        opts["value"], opts["text"] = _wait_target(spec, args), text
    if getattr(args, "wait_timeout_ms", None):
        opts["timeout_s"] = args.wait_timeout_ms / 1000.0
    if opts or getattr(args, "wait", False):
        return opts or True
    return default


def _add_wait_opts(p: argparse.ArgumentParser, *, auto: bool) -> None:
    g = p.add_argument_group("동적 대기 (AMIS 로딩 창·알림 창 기준)")
    g.add_argument("--wait", action="store_true",
                   help="동작 뒤 동적 대기" + (" (조회·쓰기 버튼은 기본 적용)" if auto else ""))
    if auto:
        g.add_argument("--no-wait", action="store_true", help="기본 동적 대기 끄기")
    g.add_argument("--wait-table", default="", metavar="REF|PATH",
                   help="로딩·알림 창이 없을 때 이 표 내용이 바뀌면 대기 완료")
    g.add_argument("--wait-value", default="", metavar="REF|PATH=TEXT",
                   help="로딩·알림 창이 없을 때 이 입력칸 값이 TEXT가 되면 대기 완료")
    g.add_argument("--wait-timeout-ms", type=int, default=0, help="최대 대기 (기본 30000)")


def _resolve_target_arg(
    args: argparse.Namespace,
    store: amis_rpa.RecipeStore,
    *,
    default_depth_type: Optional[str] = None,
    required: bool = True,
) -> Any:
    pos_ref = (getattr(args, "target_ref", "") or "").strip()
    opt_ref = (getattr(args, "ref", "") or "").strip()
    if pos_ref and not pos_ref.startswith("@"):
        raise amis_rpa.ProtocolError(
            f"위치 인자는 @<snapshot_id>:e<N> 형식이어야 합니다: {pos_ref!r}",
            code="usage",
            command=args.command,
        )
    if pos_ref and opt_ref:
        raise amis_rpa.ProtocolError("위치 인자 ref와 --ref를 동시에 지정할 수 없습니다.", code="usage", command=args.command)
    raw_ref = pos_ref or opt_ref
    if raw_ref:
        if _has_explicit_selector_opts(args):
            raise amis_rpa.ProtocolError(
                "@ref와 --screen-code/--locator 등 선택자 옵션을 동시에 사용할 수 없습니다.",
                code="usage",
                command=args.command,
            )
        canonical_ref, _, _ = amis_rpa.parse_qualified_ref(raw_ref, command=args.command)
        return canonical_ref
    if not required and not _has_explicit_selector_opts(args):
        return None
    return _resolve_selector(args, store, default_depth_type=default_depth_type)


def _describe_target_safe(target: Any) -> Any:
    if target is None:
        return "(focused_control)"
    if isinstance(target, str):
        return target
    if isinstance(target, Mapping):
        out: Dict[str, Any] = {"scope": target.get("scope", "root")}
        if target.get("screen_code"):
            out["screen_code"] = target["screen_code"]
        if target.get("window_name"):
            out["window_name"] = target["window_name"]
        if target.get("path"):
            out["path"] = target["path"]
        return out
    return str(target)


def _parse_arg_pairs(pairs: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for item in pairs:
        if "=" not in item:
            raise amis_rpa.ProtocolError(f"--arg 형식은 KEY=VALUE 여야 합니다: {item!r}", code="usage", command="run")
        k, v = item.split("=", 1)
        key = k.strip()
        if not key:
            raise amis_rpa.ProtocolError(f"빈 파라미터 이름: {item!r}", code="usage", command="run")
        out[key] = v
    return out


def build_parser() -> argparse.ArgumentParser:
    epilog = (
        "권장 워크플로우:\n"
        "  1) amis_rpa.py context                                # 준비 상태·활성 화면·다음 단계 (AMIS가 관리자면 관리자 bridge 자동 실행, UAC 1회)\n"
        "  2) amis_rpa.py tree --screen-code ACTIVE [-i]         # 활성 화면 compact 스냅샷 + @sXXXX:eN 발급\n"
        "  3) amis_rpa.py table-query @sXXXX:e3 --where \"D=Y\"    # Ref 또는 --screen-code 로 표 조회\n"
        "  4) amis_rpa.py locators promote @sXXXX:e5 --save S N  # 검증된 Ref를 영구 Locator로 승격\n"
        "  5) amis_rpa.py open-window CODE / click @sXXXX:e5    # 조회·선택은 바로 실행, 저장·전송 등 쓰기 버튼만 --approve\n"
        "  6) amis_rpa.py run <recipe> [--arg k=v] [--args-stdin] [--dry-run]\n"
    )
    parser = argparse.ArgumentParser(
        prog="amis_rpa.py",
        description="AMIS3 Vibe-Coding & RPA Unified CLI (읽기·탐색·스냅샷Ref·표조회·미들웨어·레시피 실행)",
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--ctl", default=None, help="amis_ctl.exe 경로 재정의")
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    # 1. preflight
    p_pre = sub.add_parser("preflight", help="AMIS 환경·권한(UIPI)·격리 데스크톱·브릿지·로컬 캐시 점검")
    _add_ctl_opt(p_pre)

    # 1b. context (first call for any AMIS request)
    p_ctx = sub.add_parser(
        "context",
        help="작업 전 1회: 준비 상태·열린 창과 활성 화면·포커스·팝업·맞는 레시피/Locator·inbox·다음 단계",
    )
    _add_ctl_opt(p_ctx)
    p_ctx.add_argument("--no-elevate", action="store_true", help="AMIS가 관리자 권한이어도 관리자 bridge(UAC)를 자동 실행하지 않음")

    # 2. status
    p_st = sub.add_parser("status", help="현재 UIPI 권한·AMIS 실행 상태·AMessageBox 여부 조회")
    _add_ctl_opt(p_st)

    # 3. windows
    p_win = sub.add_parser("windows", help="열려 있는 AMIS 깊이 2 작업 창([화면코드]) 목록")
    _add_ctl_opt(p_win)

    # 3b. surfaces
    p_surf = sub.add_parser("surfaces", help="작업 창·모달 AMessageBox·열린 소유 팝업을 단일 세션에서 통합 조회")
    _add_ctl_opt(p_surf)
    p_surf.add_argument("--kind", default="", choices=["", "window", "popup", "message_box"], help="특정 표면 종류만 필터")
    p_surf.add_argument("--popup-max-depth", type=int, default=2)
    p_surf.add_argument("--popup-max-nodes", type=int, default=80)

    # 4. tree
    p_tree = sub.add_parser("tree", help="UIA/MSAA 스냅샷 트리 (기본 --compact + @sXXXX:eN + Table 요약)")
    _add_selector_opts(p_tree)
    _add_ctl_opt(p_tree)
    p_tree.add_argument("--tree", dest="tree_kind", default="uia", choices=["uia", "msaa"], help="트리 종류")
    p_tree.add_argument("--max-depth", type=int, default=12, help="최대 깊이 (1..12, 기본 12)")
    p_tree.add_argument("--max-nodes", type=int, default=600, help="최대 노드 수 (1..600, 기본 600)")
    p_tree.add_argument("--no-prune-tables", action="store_true", help="TableControl 하위 생략 끄기")
    p_tree.add_argument("-i", "--interactive", action="store_true", help="상호작용 요소·AMIS 표만 필터링")
    tree_fmt = p_tree.add_mutually_exclusive_group()
    tree_fmt.add_argument("--compact", action="store_true", help="컴팩트 한 줄 요약 출력 (기본값)")
    tree_fmt.add_argument("--full", action="store_true", help="전체 중첩 JSON 트리 출력 (snapshot_id/ref 포함)")

    # 5. find
    p_find = sub.add_parser("find", help="혼합 UIA/MSAA 검색 사슬 실행 (+ pattern 자동 판정)")
    _add_selector_opts(p_find)
    _add_ctl_opt(p_find)
    p_find.add_argument("--limit", type=int, default=20, help="표본 최대 개수")

    # 6. read
    p_read = sub.add_parser("read", help="단일 컨트롤 Name/Value 읽기 (기본 --redact ON)")
    _add_selector_opts(p_read)
    _add_ctl_opt(p_read)
    p_read.add_argument("--property", dest="prop", default="both", choices=["name", "value", "both"])
    p_read.add_argument("--timeout-ms", type=int, default=5000)

    # 7. table-read
    p_tr = sub.add_parser("table-read", help="AMIS 표 고속 MSAA 읽기 (전체 행/열 + 선택적 비-PHI 열 해제)")
    _add_selector_opts(p_tr)
    _add_ctl_opt(p_tr)
    p_tr.add_argument("--columns", default="", help="출력 열 쉼표 구분 (예: 검사코드,D)")
    p_tr.add_argument("--unredact-columns", default="", help="마스킹 해제할 비-PHI 열 (PHI 열·주민번호는 유지)")
    p_tr.add_argument("--max-rows", type=int, default=0)
    p_tr.add_argument("--timeout-ms", type=int, default=60000)

    # 8. table-query
    p_tq = sub.add_parser("table-query", help="표 1회 읽기 + 비-PHI 자동 해제 + 메모리 조건 필터")
    _add_selector_opts(p_tq)
    _add_ctl_opt(p_tq)
    p_tq.add_argument("--where", action="append", default=[], help="필터 식 (COL=VAL, !=, ~=, ^=, $=)")
    p_tq.add_argument("--select", action="append", default=[], help="반환할 열 (쉼표 구분 가능)")
    p_tq.add_argument("--unredact", "--unredact-columns", dest="unredact_cols", action="append", default=[], help="추가 비-PHI 해제 열")
    p_tq.add_argument("--limit", type=int, default=0)
    p_tq.add_argument("--timeout-ms", type=int, default=60000)
    p_tq.add_argument("--format", dest="fmt", default="json", choices=["json", "csv", "markdown"])

    # 8b. click (approval-gated)
    p_ens = sub.add_parser(
        "ensure-screens",
        help="화면들을 활성 마스크에서 쓸 수 있게 준비 (이미 활성이면 그대로, 아니면 open-window 1회 시도)",
    )
    p_ens.add_argument("screen_codes", nargs="+", help="화면코드 (공백 또는 쉼표 구분)")
    p_ens.add_argument("--timeout-ms", type=int, default=15000)
    _add_ctl_opt(p_ens)

    p_clk = sub.add_parser("click", help="단일 컨트롤 클릭 (저장·전송 등 쓰기 버튼·메시지 창 버튼만 --approve 필요)")
    _add_selector_opts(p_clk)
    _add_ctl_opt(p_clk)
    p_clk.add_argument(
        "--mode",
        default="auto",
        choices=[
            "auto", "invoke", "select", "focus", "toggle", "check", "uncheck",
            "left", "right", "middle", "double", "toolbar", "maximize", "restore",
        ],
    )
    p_clk.add_argument("--toolbar-button", default="", help="mode=toolbar 시 툴바 버튼 이름")
    p_clk.add_argument("--timeout-ms", type=int, default=15000)
    p_clk.add_argument("--allow-message-box", action="store_true")
    p_clk.add_argument("--foreground", action="store_true",
                       help="패턴 모드도 AMIS를 앞으로 가져와 포커스 후 실행 (기본: UIA 패턴은 백그라운드 실행)")
    p_clk.add_argument("--approve", action="store_true", help="쓰기 동작(저장·전송 등) 실행 승인")
    _add_wait_opts(p_clk, auto=True)

    # 8b-2. selection/opening actions (no approval: they do not write data)
    p_ow = sub.add_parser("open-window", help="화면코드로 AMIS 작업 창 열기/가져오기 (승인 불필요)")
    _add_ctl_opt(p_ow)
    p_ow.add_argument("screen_code", help="화면코드 (예: VSPSEEB039S)")
    p_ow.add_argument("--timeout-ms", type=int, default=15000)

    p_dd = sub.add_parser("dropdown", help="드롭다운 항목 선택 (승인 불필요)")
    _add_selector_opts(p_dd)
    _add_ctl_opt(p_dd)
    p_dd.add_argument("--index", required=True, help="선택할 0 기반 항목 인덱스 (쉼표 구분 가능)")
    p_dd.add_argument("--timeout-ms", type=int, default=100000)

    p_tcr = sub.add_parser("table-click-row", help="표 행 선택 (기대 열 값 검증 후 클릭, 승인 불필요)")
    _add_selector_opts(p_tcr)
    _add_ctl_opt(p_tcr)
    p_tcr.add_argument("--ordinal", type=int, required=True, help="table-read/table-query의 행 ordinal")
    p_tcr.add_argument("--expected-stdin", action="store_true", required=True,
                       help='표준입력의 JSON 배열 [{"column": "열", "value": "값"}] (값이 argv에 남지 않게)')

    # 8c. input (approval-gated + --stdin)
    p_inp = sub.add_parser("input", help="텍스트/키 입력 (--stdin 지원, Ctrl/Alt/F키 단축키만 --approve 필요)")
    _add_selector_opts(p_inp)
    _add_ctl_opt(p_inp)
    inp_src = p_inp.add_mutually_exclusive_group()
    inp_src.add_argument("--text", default=None, help="입력할 문자열")
    inp_src.add_argument("--stdin", dest="from_stdin", action="store_true", help="표준입력(stdin)에서 텍스트 읽기")
    p_inp.add_argument("--keep-trailing-newline", action="store_true", help="--stdin 끝 개행(\\r\\n/\\n) 유지")
    p_inp.add_argument("--keys", default="", help="쉼표 구분 특수키 (예: Enter 또는 Ctrl+A,Delete)")
    p_inp.add_argument("--append", action="store_true", help="기존 값 뒤에 이어 쓰기 (replace=False)")
    p_inp.add_argument("--paste", action="store_true", help="클립보드 붙여넣기 방식 사용")
    p_inp.add_argument("--key-delay-ms", type=int, default=30)
    p_inp.add_argument("--timeout-ms", type=int, default=15000)
    p_inp.add_argument("--allow-message-box", action="store_true")
    p_inp.add_argument("--foreground", action="store_true",
                       help="값 교체도 키보드 경로로 실행 (기본: 선택자+텍스트 교체는 ValuePattern 백그라운드 실행)")
    p_inp.add_argument("--approve", action="store_true", help="단축키(Ctrl/Alt/Win/F키)·메시지 창 입력 승인")
    _add_wait_opts(p_inp, auto=False)

    # 9. popups
    p_pop = sub.add_parser("popups", help="소유 WinForms 드롭다운/체크/표 팝업 창 조회")
    _add_ctl_opt(p_pop)
    p_pop.add_argument("--screen-code", default="")
    p_pop.add_argument("--window-name", default="")
    p_pop.add_argument("--max-depth", type=int, default=3)
    p_pop.add_argument("--max-nodes", type=int, default=200)

    # 10. pick
    p_pick = sub.add_parser("pick", help="클릭 가로채기 + 토스트 기반 요소 직접 캡처")
    _add_ctl_opt(p_pick)
    p_pick.add_argument("--multi", action="store_true", help="ESC/완료까지 여러 요소 연속 캡처")
    p_pick.add_argument("--max-count", type=int, default=20)
    p_pick.add_argument("--timeout-ms", type=int, default=120000)
    p_pick.add_argument("--prompt", default="")

    # 11. highlight
    p_hl = sub.add_parser("highlight", help="후보 컨트롤들에 색상 테두리 오버레이 표시")
    _add_ctl_opt(p_hl)
    p_hl.add_argument("--input-file", default="")
    p_hl.add_argument("--json", dest="raw_json", default="")
    p_hl.add_argument("--duration-ms", type=int, default=60000)
    p_hl.add_argument("--style", choices=["fill", "frame"], default="",
                      help="fill(기본): 반투명 채우기 + 짧은 번호 배지, 마우스를 올린 상자만 테두리·이름표 / frame: 예전 테두리·이름표")

    # 12. highlight-clear
    p_hlc = sub.add_parser("highlight-clear", help="표시 중인 색상 테두리 오버레이 모두 닫기")
    _add_ctl_opt(p_hlc)

    # 13. interact
    p_int = sub.add_parser("interact", help="플로팅 미들웨어 UI로 선택/승인/요소찍기/시퀀스녹화 요청")
    _add_ctl_opt(p_int)
    p_int.add_argument("--mode", default="choice", choices=["choice", "pick", "sequence"])
    p_int.add_argument("--question", default="")
    p_int.add_argument("--input-file", default="")
    p_int.add_argument("--json", dest="raw_json", default="")
    p_int.add_argument("--default-record-mode", default="block", choices=["block", "passthrough"])
    p_int.add_argument("--timeout", type=float, default=300.0)
    p_int.add_argument("--no-auto-start", action="store_true")
    p_int.add_argument("--no-ui", action="store_true")

    # 14. inbox
    p_inb = sub.add_parser("inbox", help="사용자가 플로팅 툴바에서 선제 캡처한 대기열 조회/소비")
    p_inb.add_argument("action", nargs="?", default="list", choices=["list", "pop", "clear"])

    # 15. bridge
    p_br = sub.add_parser("bridge", help="상주 플로팅 미들웨어 툴바 제어 (start|status|stop)")
    _add_ctl_opt(p_br)
    p_br.add_argument("action", choices=["start", "status", "stop"])
    p_br.add_argument("--no-ui", action="store_true")
    p_br.add_argument("--port", type=int, default=0)
    p_br_el = p_br.add_mutually_exclusive_group()
    p_br_el.add_argument("--elevated", dest="elevated", action="store_const", const=True, default=None,
                         help="관리자 권한으로 실행(UAC 승인 1회). 기본: AMIS가 관리자 권한이면 자동")
    p_br_el.add_argument("--no-elevate", dest="elevated", action="store_const", const=False, help="관리자 실행 안 함")

    # 16. stop
    sub.add_parser("stop", help="미들웨어 긴급중지 트리거 (녹화/하이라이트/실행 세션 즉시 중단)")

    # 17. locators
    p_loc = sub.add_parser("locators", help="검증된 화면 Locator 캐시 조회·Ref 승격 (~/.amis_rpa/local/locators/)")
    loc_sub = p_loc.add_subparsers(dest="loc_action", required=True, metavar="<action>")
    p_loc_ls = loc_sub.add_parser("list", help="화면별 저장된 Locator 목록")
    p_loc_ls.add_argument("screen_code", nargs="?", default=None)
    p_loc_sh = loc_sub.add_parser("show", help="특정 Locator 상세 JSON 출력")
    p_loc_sh.add_argument("screen_code")
    p_loc_sh.add_argument("name")
    p_loc_pr = loc_sub.add_parser("promote", help="스냅샷 임시 Ref(@sXXXX:eN)를 영구 Locator로 승격·저장")
    _add_ctl_opt(p_loc_pr)
    p_loc_pr.add_argument("ref", help="스냅샷 Ref (예: @s1a2b3c4:e5)")
    p_loc_pr.add_argument("--save", nargs=2, metavar=("SCREEN", "NAME"), default=None, help="승격된 Locator를 로컬 캐시에 저장")
    p_loc_pr.add_argument("--note", default="", help="저장 시 메모")
    p_loc_pr.add_argument("--verify", action="store_true", help="실시간 AMIS 화면과 대조(STALE_REF 검증) 후 승격")

    # 18. recipes
    p_rec = sub.add_parser("recipes", help="도메인 레시피 조회·상세설명·정적검증 (~/.amis_rpa/local/recipes/)")
    rec_sub = p_rec.add_subparsers(dest="rec_action", required=True, metavar="<action>")
    p_rec_ls = rec_sub.add_parser("list", help="저장된 레시피 목록 조회")
    p_rec_ls.add_argument("--screen-code", default=None)
    p_rec_ls.add_argument("--read-only", action="store_true")
    p_rec_desc = rec_sub.add_parser("describe", help="레시피 계약(인자·부작용·post_check·실행 예시) 확인")
    p_rec_desc.add_argument("name")
    p_rec_val = rec_sub.add_parser("validate", help="레시피 파일/이름의 def run/post_check 및 PHI 리터럴 정적 검사")
    p_rec_val.add_argument("target", help="저장된 레시피 이름 또는 .py 파일 경로")
    p_rec_val_mode = p_rec_val.add_mutually_exclusive_group()
    p_rec_val_mode.add_argument("--read-only", action="store_true")
    p_rec_val_mode.add_argument("--write", action="store_true")

    # 19. run
    p_run = sub.add_parser("run", help="저장된 도메인 레시피 실행 (`def run` + 선택적 `post_check` 자동 검증)")
    _add_ctl_opt(p_run)
    p_run.add_argument("name", help="실행할 레시피 이름")
    p_run.add_argument("--arg", action="append", default=[], metavar="KEY=VALUE", help="레시피 인자 전달 (반복 가능)")
    p_run.add_argument("--args-json", default="", help="JSON 객체로 레시피 인자 전달")
    p_run.add_argument("--args-file", default="", help="JSON 파일에서 레시피 인자 읽기")
    p_run.add_argument("--args-stdin", action="store_true", help="표준입력(stdin)에서 JSON 인자 객체 읽기")
    p_run.add_argument("--dry-run", action="store_true", help="실행하지 않고 인자 바인딩만 검증")
    p_run.add_argument("--approve", action="store_true", help="(호환용, 무시됨) 저장된 레시피는 승인된 동작으로 실행")
    p_run.add_argument("--no-bridge", action="store_true", help="미들웨어 브릿지 등록 비활성화")

    # 20. app (AMIS Apps desktop WebView host & .amispack.zip bundler)
    p_app = sub.add_parser("app", help="AMIS Apps 데스크톱 실행·바로가기·기능팩(.amispack.zip) 관리")
    app_sub = p_app.add_subparsers(dest="app_action", required=True, metavar="<action>")

    p_app_st = app_sub.add_parser("start", help="AMIS Apps WebView 앱 실행 (단일 인스턴스)")
    _add_ctl_opt(p_app_st)
    p_app_st.add_argument("--no-ui", action="store_true")
    p_app_st.add_argument("--port", type=int, default=0)
    p_app_st.add_argument("--foreground", action="store_true", help="백그라운드로 띄우지 않고 현재 프로세스에서 실행")

    app_sub.add_parser("stop", help="실행 중인 AMIS Apps 호스트 종료")
    app_sub.add_parser("status", help="AMIS Apps 실행 상태 및 설치된 기능팩 수 조회")

    p_app_sc = app_sub.add_parser("install-shortcut", help="자립형 app_host 동기화 + 바탕화면 바로가기(.lnk) 설치")
    p_app_sc.add_argument("--name", default="AMIS Apps", help="바로가기 이름")
    p_app_sc.add_argument("--no-admin", action="store_true", help="관리자 권한 실행 플래그 끄기")
    p_app_sc.add_argument("--desktop-dir", default="", help="바탕화면 폴더 재정의(테스트용)")

    app_sub.add_parser("list", help="설치된 기능 팩 목록 조회 (~/.amis_rpa/local/apps/)")

    p_app_val = app_sub.add_parser("validate", help="기능 팩 폴더 또는 .amispack.zip 정적/PHI 검증")
    p_app_val.add_argument("target", help="기능 팩 폴더 경로 또는 .amispack.zip 경로")

    p_app_cr = app_sub.add_parser("create-from-recipe", help="저장된 레시피를 앱 기능 팩으로 변환")
    p_app_cr.add_argument("recipe", help="레시피 이름")
    p_app_cr.add_argument("--id", dest="pack_id", default="")
    p_app_cr.add_argument("--name", dest="pack_name", default="")
    p_app_cr.add_argument("--action-label", default="")

    p_app_ex = app_sub.add_parser("export", help="하나 이상의 기능 팩을 .amispack.zip으로 묶어 내보내기")
    p_app_ex.add_argument("pack_ids", nargs="+", help="내보낼 기능 팩 ID들")
    p_app_ex.add_argument("-o", "--output", required=True, help="저장할 .amispack.zip 파일 경로")

    p_app_im = app_sub.add_parser("import", help=".amispack.zip 기능 팩 검증 및 설치 (--approve 필수)")
    p_app_im.add_argument("bundle", help="가져올 .amispack.zip 파일 경로")
    p_app_im.add_argument("--conflict", default="overwrite", choices=["overwrite", "copy", "skip"])
    p_app_im.add_argument("--approve", action="store_true", help="번들 내 Python 코드 설치 승인")

    return parser


def _force_utf8_stdio() -> None:
    """Emit UTF-8 regardless of console code page (cp949), so agents reading piped output get intact Korean."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass


def main(argv: Sequence[str]) -> int:
    _force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(list(argv))
    ctl = getattr(args, "ctl", None)
    store = amis_rpa.RecipeStore()
    cmd = args.command

    try:
        if cmd == "preflight":
            _print_json(amis_rpa.preflight(ctl=ctl))
            return 0
        if cmd == "context":
            _print_json(amis_rpa.context(ctl=ctl, elevate=not args.no_elevate))
            return 0
        if cmd == "status":
            _print_json({"ok": True, "data": asdict(amis_rpa.status(ctl=ctl))})
            return 0
        if cmd == "windows":
            wins = [asdict(w) for w in amis_rpa.windows(ctl=ctl)]
            _print_json({"ok": True, "count": len(wins), "windows": wins})
            return 0
        if cmd == "surfaces":
            data = amis_rpa.surfaces(
                kind=args.kind or None,
                popup_max_depth=args.popup_max_depth,
                popup_max_nodes=args.popup_max_nodes,
                ctl=ctl,
            )
            _print_json({"ok": True, **data})
            return 0
        if cmd == "tree":
            target = _resolve_target_arg(args, store)
            data = amis_rpa.tree(
                target,
                tree_kind=args.tree_kind,
                max_depth=args.max_depth,
                max_nodes=args.max_nodes,
                prune_tables=not args.no_prune_tables,
                ctl=ctl,
            )
            if args.full:
                _print_json({"ok": True, "snapshot_id": data.get("snapshot_id", ""), "data": data})
            else:
                _print_json({"ok": True, **amis_rpa.format_compact_tree(data, interactive=args.interactive)})
            return 0
        if cmd == "find":
            target = _resolve_target_arg(args, store)
            _print_json({"ok": True, "data": amis_rpa.find(target, limit=args.limit, ctl=ctl)})
            return 0
        if cmd == "read":
            target = _resolve_target_arg(args, store)
            _print_json({"ok": True, "data": amis_rpa.read(target, prop=args.prop, timeout_ms=args.timeout_ms, ctl=ctl)})
            return 0
        if cmd == "table-read":
            target = _resolve_target_arg(args, store, default_depth_type="TableControl")
            tbl = amis_rpa.table_read(
                target,
                timeout_ms=args.timeout_ms,
                max_rows=args.max_rows,
                columns=args.columns or None,
                unredact_columns=args.unredact_columns or None,
                ctl=ctl,
            )
            _print_json({
                "ok": True,
                "data": {
                    "columns": tbl.columns,
                    "all_columns": tbl.all_columns or tbl.columns,
                    "unredacted_columns": tbl.unredacted_columns,
                    "row_count": tbl.total_row_count,
                    "truncated": tbl.truncated,
                    "redacted": tbl.redacted,
                    "warnings": tbl.warnings,
                    "rows": [
                        {"ordinal": tbl.ordinals[i] if i < len(tbl.ordinals) else i, "cells": r}
                        for i, r in enumerate(tbl.rows)
                    ],
                },
            })
            return 0
        if cmd == "table-query":
            target = _resolve_target_arg(args, store, default_depth_type="TableControl")
            res = amis_rpa.table_query(
                target,
                where=args.where,
                select=args.select or None,
                unredact_columns=args.unredact_cols or None,
                limit=args.limit,
                timeout_ms=args.timeout_ms,
                raw_values=False,
                ctl=ctl,
            )
            print(amis_rpa._format_table_query_cli(res, args.fmt))
            return 0
        if cmd == "click":
            target = _resolve_target_arg(args, store)
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                try:
                    info = amis.describe_click_target(target, toolbar_button=args.toolbar_button)
                except amis_rpa.AmisRpaError:
                    info = {"name": "", "write": False, "matched": ""}
                if not args.approve:
                    reason = "message_box" if args.allow_message_box else ("write_keyword" if info["write"] else "")
                    if reason:
                        what = "메시지 창 버튼" if reason == "message_box" else f"쓰기 버튼('{info['matched']}' 포함)"
                        raise amis_rpa.ApprovalRequiredError(
                            f"{what} 클릭은 데이터를 저장·전송할 수 있습니다. 사용자에게 대상/부작용을 확인받은 뒤 --approve를 추가하세요.",
                            code="approval_required",
                            command="click",
                            recipe_info={
                                "action": "click",
                                "target": _describe_target_safe(target),
                                "mode": args.mode,
                                "toolbar_button": args.toolbar_button or "",
                                "name": info["name"],
                                "matched": info["matched"],
                                "reason": reason,
                            },
                        )
                res = amis.click(
                    target,
                    mode=args.mode,
                    toolbar_button=args.toolbar_button,
                    timeout_ms=args.timeout_ms,
                    allow_message_box=args.allow_message_box,
                    foreground=args.foreground,
                    wait=_wait_arg(args, amis.auto_wait(target, info=info)),
                )
            _print_json({"ok": True, "approval": "approved" if args.approve else "not_required", "data": res})
            return 0
        if cmd == "ensure-screens":
            codes = [c for item in args.screen_codes for c in item.split(",")]
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                _print_json(amis.ensure_screens(codes, timeout_ms=args.timeout_ms))
            return 0
        if cmd == "open-window":
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                res = amis.open_window(args.screen_code, timeout_ms=args.timeout_ms)
            _print_json({"ok": True, "data": res})
            return 0
        if cmd == "dropdown":
            target = _resolve_target_arg(args, store)
            idx = [int(x) for x in str(args.index).split(",") if x.strip()]
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                res = amis.dropdown(target, idx, timeout_ms=args.timeout_ms)
            _print_json({"ok": True, "data": res})
            return 0
        if cmd == "table-click-row":
            target = _resolve_target_arg(args, store, default_depth_type="TableControl")
            expected = json.loads(sys.stdin.read() or "[]")
            if not isinstance(expected, list) or not expected:
                raise amis_rpa.ProtocolError(
                    "table-click-row --expected-stdin에는 [{\"column\": ..., \"value\": ...}] 배열이 필요합니다.",
                    code="usage",
                    command="table-click-row",
                )
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                res = amis.table_click_row(target, args.ordinal, expected)
            _print_json({"ok": True, "data": res})
            return 0
        if cmd == "input":
            target = _resolve_target_arg(args, store, required=False)
            keys_list = [k.strip() for k in args.keys.split(",") if k.strip()] if args.keys else None
            text_val = args.text
            if args.from_stdin:
                raw_stdin = sys.stdin.read()
                if not args.keep_trailing_newline:
                    if raw_stdin.endswith("\r\n"):
                        raw_stdin = raw_stdin[:-2]
                    elif raw_stdin.endswith("\n"):
                        raw_stdin = raw_stdin[:-1]
                text_val = raw_stdin
            if text_val is None and not keys_list:
                raise amis_rpa.ProtocolError(
                    "input에는 --text, --stdin, 또는 --keys 중 하나 이상이 필요합니다.",
                    code="usage",
                    command="input",
                )
            key_cls = amis_rpa.classify_keys(keys_list)
            if not args.approve and (key_cls["write"] or args.allow_message_box):
                raise amis_rpa.ApprovalRequiredError(
                    "단축키(Ctrl/Alt/Win/F키)나 메시지 창 입력은 저장·전송을 일으킬 수 있습니다. 사용자에게 확인받은 뒤 --approve를 추가하세요.",
                    code="approval_required",
                    command="input",
                    recipe_info={
                        "action": "input",
                        "target": _describe_target_safe(target),
                        "has_text": text_val is not None,
                        "text_length": len(text_val) if text_val is not None else 0,
                        "keys": keys_list or [],
                        "matched_keys": key_cls["matched"],
                        "replace": not args.append,
                    },
                )
            with amis_rpa.AmisSession(ctl, use_bridge=False) as amis:
                res = amis.input(
                    target,
                    text=text_val,
                    keys=keys_list,
                    replace=not args.append,
                    paste=args.paste,
                    key_delay_ms=args.key_delay_ms,
                    timeout_ms=args.timeout_ms,
                    allow_message_box=args.allow_message_box,
                    foreground=args.foreground,
                    wait=_wait_arg(args, False),
                )
            _print_json({"ok": True, "approval": "approved" if args.approve else "not_required", "data": res})
            return 0
        if cmd == "popups":
            _print_json({
                "ok": True,
                "data": amis_rpa.popups(
                    screen_code=args.screen_code,
                    window_name=args.window_name,
                    max_depth=args.max_depth,
                    max_nodes=args.max_nodes,
                    ctl=ctl,
                ),
            })
            return 0
        if cmd == "pick":
            _print_json({
                "ok": True,
                "data": amis_rpa.pick(
                    multi=args.multi,
                    max_count=args.max_count,
                    timeout_ms=args.timeout_ms,
                    prompt=args.prompt,
                    ctl=ctl,
                ),
            })
            return 0
        if cmd == "highlight":
            payload: Dict[str, Any] = {}
            if args.input_file:
                payload.update(json.loads(Path(args.input_file).read_text(encoding="utf-8")))
            elif args.raw_json:
                payload.update(json.loads(args.raw_json))
            items = payload.get("items") or ([payload] if payload else [])
            if not items:
                raise amis_rpa.ProtocolError("highlight requires --json or --input-file with items", code="usage", command="highlight")
            _print_json({
                "ok": True,
                "data": amis_rpa.highlight(items, duration_ms=int(payload.get("duration_ms", args.duration_ms)), style=args.style or str(payload.get("style", "fill")), ctl=ctl),
            })
            return 0
        if cmd == "highlight-clear":
            _print_json({"ok": True, "data": amis_rpa.highlight_clear(ctl=ctl)})
            return 0
        if cmd == "interact":
            payload: Dict[str, Any] = {"mode": args.mode}
            if args.question:
                payload["question"] = args.question
            payload["default_record_mode"] = args.default_record_mode
            if args.input_file:
                payload.update(json.loads(Path(args.input_file).read_text(encoding="utf-8")))
            if args.raw_json:
                payload.update(json.loads(args.raw_json))
            resp = amis_rpa.BridgeClient().interact(
                payload,
                timeout=args.timeout,
                auto_start=not args.no_auto_start,
                open_ui=not args.no_ui,
                ctl=ctl,
            )
            _print_json(resp)
            return 0 if resp.get("ok") else 1
        if cmd == "inbox":
            bc = amis_rpa.BridgeClient()
            if args.action == "list":
                entries = bc.inbox_list()
                _print_json({"ok": True, "count": len(entries), "entries": entries})
            elif args.action == "pop":
                _print_json({"ok": True, "entry": bc.inbox_pop()})
            else:
                _print_json({"ok": True, "cleared": bc.inbox_clear()})
            return 0
        if cmd == "bridge":
            bc = amis_rpa.BridgeClient()
            if args.action == "start":
                _print_json({"ok": True, "state": bc.ensure_started(open_ui=not args.no_ui, port=args.port, ctl=ctl, show_if_running=not args.no_ui, elevated=args.elevated)})
            elif args.action == "stop":
                _print_json({"ok": True, "stopped": bc.shutdown()})
            else:
                st = bc.state()
                via = amis_rpa._choose_transport("auto", amis_rpa._process_elevated(), st)
                _print_json({"ok": st is not None, "running": st is not None, "elevated": bool(st and st.get("elevated")), "via": via, "state": st})
            return 0
        if cmd == "stop":
            _print_json(amis_rpa.BridgeClient().emergency_stop())
            return 0
        if cmd == "locators":
            if args.loc_action == "list":
                _print_json(store.list_locators(screen_code=args.screen_code))
            elif args.loc_action == "show":
                _print_json(store.load_locator(args.screen_code, args.name).to_dict())
            else:
                res = amis_rpa.promote_ref(
                    args.ref,
                    save=tuple(args.save) if args.save else None,
                    note=args.note,
                    verify_live=args.verify,
                    ctl=ctl,
                    store=store,
                )
                _print_json(res)
            return 0
        if cmd == "recipes":
            if args.rec_action == "list":
                ro = True if args.read_only else None
                _print_json(store.list_recipes(screen_code=args.screen_code, read_only=ro))
            elif args.rec_action == "describe":
                _print_json({"ok": True, "recipe": store.describe_recipe(args.name)})
            else:
                p = Path(args.target)
                code = p.read_text(encoding="utf-8") if p.is_file() else store.load_recipe(args.target)
                is_ro = not bool(args.write)
                rep = store.validate_recipe_code(code, read_only=is_ro, allow_phi_check=True)
                _print_json(rep)
                return 0 if rep["ok"] else 2
            return 0
        if cmd == "run":
            params: Dict[str, Any] = {}
            if args.args_file:
                params.update(json.loads(Path(args.args_file).read_text(encoding="utf-8")))
            if args.args_json:
                params.update(json.loads(args.args_json))
            if args.args_stdin:
                stdin_obj = json.loads(sys.stdin.read().strip() or "{}")
                if not isinstance(stdin_obj, dict):
                    raise amis_rpa.ProtocolError("--args-stdin은 JSON 객체여야 합니다.", code="usage", command="run")
                params.update(stdin_obj)
            params.update(_parse_arg_pairs(args.arg))
            out = store.run_recipe(
                args.name,
                params=params,
                approve=args.approve,
                dry_run=args.dry_run,
                ctl=ctl,
                use_bridge=not args.no_bridge,
            )
            _print_json(out)
            return 0 if out.get("ok") else 1
        if cmd == "app":
            import amis_app
            app_store = amis_app_pack.AppPackStore(store.root)
            act = args.app_action
            if act == "list":
                _print_json({"ok": True, "packs": app_store.list_packs()})
                return 0
            if act == "status":
                st = amis_app.check_existing_app(app_store.root)
                _print_json({
                    "ok": True,
                    "running": st is not None,
                    "state": st,
                    "pack_count": len(app_store.list_packs()),
                    "app_host": str(app_store.app_host_dir),
                })
                return 0
            if act == "stop":
                stopped = amis_app.focus_or_shutdown_existing("shutdown", app_store.root)
                _print_json({"ok": True, "stopped": stopped})
                return 0
            if act == "install-shortcut":
                res = amis_app_pack.install_desktop_shortcut(
                    app_store.root,
                    shortcut_name=args.name,
                    run_as_admin=not args.no_admin,
                    desktop_dir=args.desktop_dir or None,
                )
                _print_json(res)
                return 0
            if act == "validate":
                tp = Path(args.target)
                if tp.is_dir():
                    rep = app_store.validate_pack_dir(tp)
                else:
                    rep = app_store.inspect_bundle(tp)
                _print_json(rep)
                return 0 if rep.get("ok") else 2
            if act == "create-from-recipe":
                pdir = app_store.create_pack_from_recipe(
                    args.recipe,
                    pack_id=args.pack_id or None,
                    name=args.pack_name or None,
                    action_label=args.action_label or None,
                )
                _print_json({"ok": True, "path": str(pdir), "pack": app_store.get_pack(pdir.name)})
                return 0
            if act == "export":
                dest = app_store.export_packs(args.pack_ids, out_path=args.output)
                _print_json({"ok": True, "output": str(dest), "pack_ids": list(args.pack_ids)})
                return 0
            if act == "import":
                res = app_store.import_bundle(args.bundle, approve=args.approve, conflict=args.conflict)
                _print_json(res)
                return 0
            if act == "start":
                existing = amis_app.check_existing_app(app_store.root)
                if existing is not None:
                    if not args.no_ui:
                        amis_app.focus_or_shutdown_existing("focus", app_store.root)
                    _print_json({"ok": True, "already_running": True, "state": existing})
                    return 0
                host_dir = amis_app_pack.sync_app_host_runtime(app_store.root)
                app_py = host_dir / "amis_app.py"
                if args.foreground:
                    rc = amis_app.main(
                        (["--no-ui"] if args.no_ui else [])
                        + (["--port", str(args.port)] if args.port else [])
                        + (["--ctl", str(ctl)] if ctl else [])
                    )
                    return rc
                launch_cmd = [sys.executable, str(app_py)]
                if args.no_ui:
                    launch_cmd.append("--no-ui")
                if args.port:
                    launch_cmd.extend(["--port", str(args.port)])
                if ctl:
                    launch_cmd.extend(["--ctl", str(ctl)])
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
                env = dict(os.environ)
                env["AMIS_RPA_LOCAL_DIR"] = str(app_store.root)
                subprocess.Popen(
                    launch_cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                    close_fds=True,
                    env=env,
                )
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    st = amis_app.check_existing_app(app_store.root)
                    if st is not None:
                        _print_json({"ok": True, "already_running": False, "state": st})
                        return 0
                    time.sleep(0.15)
                raise amis_rpa.ProtocolError("AMIS Apps 호스트 시작 시간 초과", code="timeout", command="app")

    except amis_rpa.ApprovalRequiredError as exc:
        _print_json({
            "ok": False,
            "error": {"code": exc.code, "message": exc.message},
            "recipe": exc.recipe_info,
            "hint": "사용자에게 작업 내용/부작용을 확인받은 뒤 `--approve`를 추가해 실행하세요.",
        })
        return 3
    except amis_rpa.ScreensUnavailableError as exc:
        _print_json({
            "ok": False,
            "error": {"code": exc.code, "message": exc.message},
            "screens": exc.screens,
            "hint": "필요한 화면을 사용자가 AMIS 활성 마스크에 열어 두거나, 사람이 있을 때 다시 실행하세요.",
        })
        return 4
    except amis_rpa.StaleRefError as exc:
        _print_json({
            "ok": False,
            "error": {"code": exc.code or "stale_ref", "message": exc.message},
            "hint": "UI가 변경되었거나 스냅샷이 만료되었습니다. `amis_rpa.py tree ...`로 새 스냅샷을 취득하세요.",
        })
        return 4
    except amis_rpa.AccessDeniedError as exc:
        _print_json({"ok": False, "error": {"code": exc.code or "access_denied", "message": exc.message}})
        return 6
    except (amis_rpa.ProtocolError, amis_rpa.PhiLiteralError, FileNotFoundError, KeyError, ValueError) as exc:
        code = getattr(exc, "code", "usage") or "usage"
        _print_json({"ok": False, "error": {"code": code, "message": str(exc)}})
        return 2
    except amis_rpa.AmisRpaError as exc:
        _print_json({"ok": False, "error": {"code": exc.code or "action_failed", "message": exc.message}})
        return 1

    return 2
