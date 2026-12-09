# `amis_ctl.exe` CLI & `amis_rpa.py` API 레퍼런스

## 1. Selector / Locator JSON 스키마

모든 대상 지정 명령(`tree`, `find`, `read`, `table-read`, `table-observe`, `click`, `input`, `dropdown`, `popup-*`, `table-click-row`)은 공통 Selector JSON을 사용합니다.

```json
{
  "scope": "subwindow",
  "screen_code": "VSPSSLR200S",
  "popup": false,
  "timeout_ms": 10000,
  "steps": [
    {"mode": "depth", "tree": "uia", "depth": 1, "condition": {
      "kind": "and",
      "children": [
        {"kind": "match", "subject": "type", "control_type": "PaneControl"},
        {"kind": "match", "subject": "name", "match": "exact", "value": "aPanelControl1"}
      ]
    }},
    {"mode": "depth", "tree": "uia", "depth": 3, "condition": {
      "kind": "match", "subject": "type", "control_type": "TableControl"
    }}
  ]
}
```

- `scope`: `"root"` (AMIS3 최상위) 또는 `"subwindow"` (`screen_code` 또는 `window_name` 지정 시 자동 `"subwindow"`)
- `path`: 단순 0 기반 UIA 자식 인덱스 배열 (예: `[0, 1, 2]`)
- `accessible_path`: UIA 앵커 아래 MSAA 자식 인덱스 배열
- `steps`: `mode: "path" | "depth"`, `tree: "uia" | "msaa"` 혼합 탐색 사슬
  - `condition.kind`: `"and" | "or" | "match"`
  - `condition.subject`: `"name" | "value" | "type"`
  - `condition.match`: `"exact" | "contains" | "starts_with" | "ends_with" | "empty" | "not_empty" | "not_equal" | "not_contains"`

## 2. `amis_ctl.exe` 명령 요약

### 읽기 전용 명령 (기본 `--redact` ON)
| 명령 | 주요 파라미터 | 반환 데이터 |
| --- | --- | --- |
| `status` | — | `self_elevated`, `desktop`, `desktop_is_default`, `amis_process_running`, `amis_running`, `amis_elevated`, `uipi_ok`, `pending_message_box`(`null` 가능), `amis_hwnd`, `amis_title` |
| `windows` | — | 작업 창 `WindowControl` 목록 (`name`, `screen_code`, `path`, `enabled`, `offscreen`, `visible`, `hwnd`, `active`) + `active_screen_code`, `active_name`, `active_source` (`focus`\|`mdi`\|`zorder`\|`none`), `focused` (`control_type`, `name`, `screen_code`; 값 없음, Edit/DataItem/Document 이름은 마스킹, 없으면 `null`). 활성 창은 AMIS UI 스레드 상태(`GetGUIThreadInfo` → MDI 활성 자식 → z-order)로 판정하므로 터미널이 포그라운드여도 정확합니다. |
| `tree` | `selector`, `tree` (`uia`\|`msaa`), `max_depth` (1..12, Python/CLI 기본 12), `max_nodes` (1..600, 기본 600), `prune_tables` (true) | 중첩 트리 (`Table` 하위 생략 시 `table_pruned`, `pattern`, `table_summary` 첨부) + `tables_pruned`, `visited`, `truncated` |
| `find` | `selector` (`steps` 필수), `limit` | `total_count`, `truncated`, `stages`, `samples` (각 샘플에 `pattern` 판정 첨부) |
| `read` | `selector`, `property` (`name`\|`value`\|`both`), `timeout_ms` | `name`, `has_value`, `value` |
| `table-read` | `selector` (`TableControl`), `timeout_ms`, `max_rows`, `columns`, `unredact_columns` | `columns`, `all_columns`, `unredacted_columns`, `row_count`, `truncated`, `rows: [{ordinal, cells}]` (PHI 열·주민번호 패턴은 `unredact_columns`에서도 자동 차단) |
| `table-observe` | `selector` (`TableControl`), `flags` (`row_count`\|`first_row`\|`row_exists`) | `rows`, `first_exists`, `first_value` |
| `popups` | `screen_code` / `window_name`, `max_depth`, `max_nodes` (1..600), `prune_tables` (true) | `open`, `hwnd`, `confirm_button`, `tree` |
| `pick` | `multi` (false), `max_count` (20), `timeout_ms` (120000), `prompt` | 클릭 차단 + 우하단 `녹화중` 토스트 후 캡처된 `selector`, `control_type`, `name`, `value`, `bounds`, `pattern` (`items` 배열) |
| `highlight` | `items: [{selector\|bounds, color?, label?}]`, `duration_ms` (60000), `style` (`fill`) | 클릭 통과 오버레이 표시 후 즉시 반환 (`red`/`blue`/`green`/`orange`/`purple` 기본 순환). `fill`(기본): 반투명 채우기 + 이름표 앞부분이 3글자 이하면(`"1 · 빨강"` → `1`) 상자 안 왼쪽 위 배지로 항상 표시, 마우스를 올린 상자(겹치면 가장 작은 상자)만 테두리·전체 이름표. `frame`: 예전처럼 모든 상자에 테두리·이름표 |
| `highlight-clear` | — | 활성 `highlight` 오버레이 창 즉시 닫기 (`cleared`) |
| `record-stream` | `--mode block\|passthrough`, `--capture-keys`, `--ignore-hwnd <N>` | 미들웨어 툴바용 JSONL 연속 클릭·마스킹 키 스트림 (`stdin`으로 `set_mode`/`set_ignore_hwnd`/`stop`) |

- `table-read` CLI 옵션: `--columns "검사코드,D"` (출력 열 투영), `--unredact-columns "검사코드,D"` (명시한 비-PHI 열만 마스킹 해제; `환자명`/`등록번호`/`주민번호` 등 PHI 열 및 `XXXXXX-XXXXXXX` 패턴은 유지)
- **결정론적 패턴 판정 (`pattern`)**: `pick`, `record-stream`, `find` 항목에 `{"id": "...", "label": "...", "confidence": "high"|"medium"|"low", "recommended_commands": [...], "recommended_mode": "...", "fallback_pattern": "...", "table_selector": {...}, "rules": [...]}`가 자동 첨부됩니다. 표 행/셀(`table_row_or_cell`)은 상위 `TableControl`의 `table_selector`를 함께 제공하므로 바로 `table-query` / `table-read` / `table-click-row`에 전달하세요.

### 상태 변경 명령 (에이전트 실행 시 사용자 확인 필요, `AMessageBox` 감지 시 즉시 중단)
| 명령 | 주요 파라미터 | 설명 |
| --- | --- | --- |
| `open-window` | `screen_code`, `timeout_ms` | `Ctrl+Space` 검색으로 화면 열기/포커스 |
| `click` | `selector`, `mode` (`auto`\|`invoke`\|`select`\|`focus`\|`toggle`\|`check`\|`uncheck`\|`left`\|`right`\|`middle`\|`double`\|`toolbar`\|`maximize`\|`restore`), `toolbar_button` | 컨트롤 활성화 또는 창/툴바 동작 |
| `input` | `selector`(선택), `text`, `replace`(true), `paste`(false), `keys`, `key_delay_ms` | `Edit` `ValuePattern` 교체 또는 `SendInput`/붙여넣기 |
| `dropdown` | `selector`, `indexes`, `mode`, `select_key`, `confirm_key`, 딜레이 옵션 | 패턴 2 콤보박스 키보드 인덱스 선택 |
| `popup-check` | `selector`, `list_path`, `item_name`, `state` (`check`\|`uncheck`\|`toggle`), `popup_check_index` | 소유 팝업 체크 목록 MSAA 조작 |
| `popup-row` | `selector`, `value`, `row_index`, `confirm_delay_ms` | 소유 팝업 표 행 MSAA `활성화` + `Enter` + 닫힘 확인 |
| `table-click-row` | `selector`, `ordinal`, `expected: [{column, occurrence, value}]` | MSAA 순번 + 기대 열 값 일치 검증 후 행 클릭 |

### `serve` 상주 세션 프로토콜
- 실행: `amis_ctl.exe serve`
- 요청(UTF-8 한 줄): `{"id": 1, "command": "status", "params": {"redact": true}}`
- 종료: `{"id": 2, "command": "quit"}`
- 응답(UTF-8 한 줄): `{"id": 1, "ok": true, "command": "status", "redacted": true, "data": {...}, "warnings": []}`

## 3. 표준 에러 코드 및 Python 예외
| `error.code` | 종료 코드 | `amis_rpa` 예외 | 의미 |
| --- | --- | --- | --- |
| `usage` / `internal` | 2 / 1 | `ProtocolError` | 인수·JSON 형식 오류 또는 내부 오류 |
| `access_denied` | 6 | `AccessDeniedError` | AMIS가 관리자 권한인데 호출자가 일반 권한(UIPI) |
| `amis_not_running` | 1 | `AmisNotRunningError` | 실행 중인 AMIS 창 없음 |
| `unexpected_message_box` | 1 | `UnexpectedMessageBoxError` | 예상치 못한 `AMessageBox`가 열려 있어 중단 |
| `ambiguous_target` | 1 | `AmbiguousTargetError` | 후보가 2개 이상(유일성 위반) |
| `target_not_found` | 1 | `TargetNotFoundError` | 기준 화면·경로·컨트롤 없음 |
| `action_failed` | 1 | `ActionFailedError` | 패턴/동작/검증 실패 |
| `timeout` | 1 | `TimeoutError` | 제한시간 초과 |
| `approval_required` | 3 | `ApprovalRequiredError` | 쓰기 버튼(저장·전송 등) 클릭, 메시지 창 버튼, 단축키 입력을 `--approve` 없이 실행 시도 |
| `stale_ref` | 4 | `StaleRefError` | `@sXXXX:eN` 스냅샷 만료/대체 또는 라이브 UI 타입·이름 불일치 (새 `tree` 필요) |
| `emergency_stop` | — | `EmergencyStoppedError` | 플로팅 툴바 긴급중지로 중단 |

## 4. 통합 `amis_rpa.py` CLI & 도메인 레시피 실행 (`amis_cli.py`)
- `python amis_rpa.py --help` / `<command> --help`로 전체 명령과 인자를 조회합니다(`argparse` 기반 단일 진입점).
- **작업 시작 1회: `python amis_rpa.py context [--no-elevate]`**: `ready`, `blockers`, `via`(`local`\|`bridge`), `elevation`(`null`\|`started`\|오류 코드, 관리자 bridge 자동 실행 결과), `status`(요약), `active_screen_code`, `active_name`, `active_source`(`focus`\|`mdi`\|`zorder`\|`none`, 구버전 exe는 `unsupported`, 차단 시 `unchecked`), `focused`, `windows: [{screen_code, name, active, visible, offscreen, enabled}]`, `popups`, `pending_message_box`, `recipes: [{name, screen_codes, read_only, description, for_active_screen}]`(열린 화면과 맞는 것만, 활성 화면용이 먼저), `locators: {SCREEN: [NAME...]}`, `inbox_count`, `next_steps`(우선순위 순 힌트), `warnings`. 환경 문제는 예외 대신 `ready: false` + `blockers`로 반환합니다.
- 환경/표면 점검: `python amis_rpa.py preflight` (`ready`, `blockers`, `status`, `bridge_running`, `cache`), `python amis_rpa.py surfaces [--kind window|popup|message_box]` (창·메시지박스·팝업 통합 조회)
- 읽기/탐색(`@sXXXX:eN` 지원):
  - `tree [--screen-code CODE | @ref] [-i|--interactive] [--compact|--full]` (기본 `--compact`, 자동 스냅샷 저장 및 `@sXXXX:eN` 발급; `@eN` 단축형은 `invalid_ref` 차단)
  - `status`, `windows`, `surfaces`, `find`, `read`, `table-read`, `table-query`, `popups`, `pick`, `highlight`, `highlight-clear`
- 단발 조작(쓰기만 `--approve`, `--stdin` 안전 입력). 성공 응답에 `approval: "not_required"|"approved"`가 붙습니다.
  - `python amis_rpa.py open-window <SCREEN_CODE>`: 화면 열기/다른 마스크에서 가져오기(승인 불필요, 키 입력이라 AMIS 포커스 필요)
  - `python amis_rpa.py ensure-screens <CODE> [CODE ...]` / `AmisSession.ensure_screens(codes)`: 활성 마스크에서 이미 `enabled`인 화면은 `ready`, 닫힘(`was: closed`)·다른 마스크(`was: other_mask`)면 `open-window` 1회 시도 후 `opened`. 실패가 하나라도 있으면 `ScreensUnavailableError`(`screens_not_in_active_mask`, CLI 종료 코드 4, `screens`에 화면별 `status`·`error`). `RecipeStore.run_recipe`는 레시피 `screen_codes`로 먼저 호출하며 결과를 `screens`에 담습니다(`ensure_screens=False`로 생략).
  - `context` 출력의 `active_mask_screens` / `other_mask_screens`: 화면코드를 활성 마스크(`enabled`)와 다른 마스크(비활성)로 나눈 목록.
  - 화면 대상 명령(`click`·`input`·`table-read`·`table-query` 등)이 "기준 AMIS 화면을 찾지 못했습니다"로 실패하면 열린 창을 한 번 더 확인해, 그 화면이 열려 있지만 비활성이면 `ScreensUnavailableError`(`screens_not_in_active_mask`, 종료 코드 4, `screens[0].status: "disabled"`)로 바꿔 알려 줍니다. `tree`는 대상이 비활성이면 `warnings`에 `DISABLED_TREE_WARNING`을 넣습니다.
  - `python amis_rpa.py click <@ref | selector> [--mode auto|...] [--toolbar-button NAME] [--foreground] [--approve]`: 실행 전 대상 이름을 확인해(Ref는 스냅샷, 그 밖에는 `read` 1회) `classify_action_name` 규칙으로 쓰기 버튼이면 차단합니다. `--allow-message-box`는 항상 승인이 필요합니다.
    - **백그라운드 기본**: `auto`(Button·RadioButton·MenuItem·Hyperlink→Invoke, ListItem·TabItem→Select, CheckBox→Toggle)·`invoke`·`select`·`toggle`·`check`·`uncheck`는 경로 선택자(Ref 포함)면 UIA 패턴만 호출하고 AMIS 포커스·맨 앞 전환을 하지 않습니다. 응답 `data.background: true`, `data.pattern`(`invoke`·`msaa_default_action`·`selection_item`·`toggle`).
    - 패턴이 없거나(예: `Pane`) 검색식·MSAA 경로·팝업 선택자는 기존 포커스 경로(`background: false`). `--foreground`로 강제할 수 있습니다. 마우스 모드·`focus`·`toolbar`·`maximize`·`restore`는 항상 포커스 경로입니다.
    - 비활성 컨트롤(다른 마스크 화면)은 `action_failed`("대상 컨트롤이 비활성 상태"), 경로가 없으면 `target_not_found`.
    - **동적 대기** (`--wait`, `--no-wait`, `--wait-table REF|PATH`, `--wait-value REF|PATH=TEXT`, `--wait-timeout-ms`; Python `click(..., wait=None|True|False|{"table": sel}|{"value": sel, "text": ...})`):
      - 기본 적용: 이름에 `조회`가 들어간 버튼, 쓰기 키워드 버튼. 그 밖(`▶`, 체크박스 등)과 `input`은 `--wait`/조건 옵션을 줄 때만.
      - 동작 **전에** AMIS 프로세스 최상위 창 이벤트(WinEvent 훅, 일반 권한에서 관리자 AMIS도 수신)를 기록하기 시작합니다. 30ms짜리 로딩 창 깜빡임도 놓치지 않습니다.
      - 완료 기준: 알림 창(제목 `" "`) 표시 → `notification` / 그 밖의 AMIS 창 표시 → `window`(메시지 창이면 `message_box`) / 로딩 창만 → 마지막 숨김 뒤 0.5초 `loading` / 둘 다 없음 → 조건이 있으면 충족 시 `condition`, 없으면 0.5초 뒤 `none`(`reloaded: false`) / 30초 → `timeout`(`warning: wait_timeout`).
      - 결과 `data.wait = {type, reloaded, loading_count, ms}`. `ms`는 동작 응답 뒤 완료 기준 이벤트까지의 시간입니다. 실측: 환자별 작업현황 `조회` → `loading`(알림 없음), 결과입력 `조회`·`▶` → `notification`(약 0.2초).
  - `python amis_rpa.py input [<@ref | selector>] (--stdin | --text ...) [--keys Enter] [--foreground] [--approve]`: 텍스트·Enter·Tab·방향키는 승인 불필요, Ctrl/Alt/Win 조합과 F1~F12는 승인 필요(`classify_keys`). 선택자 + 텍스트 교체(`--keys`·`--paste`·`--append` 없음)는 Edit `ValuePattern`으로 백그라운드 실행(`data.background: true`, `pattern: "value"`)하고, 그 밖에는 키보드 경로(AMIS 포커스 필요)입니다. `--stdin`은 끝 개행 1개 자동 제거, `--keep-trailing-newline`으로 보존.
  - `python amis_rpa.py dropdown <@ref | selector> --index N[,N]`: 드롭다운 항목 선택(승인 불필요)
  - `python amis_rpa.py table-click-row <@ref | selector> --ordinal N --expected-stdin`: stdin의 `[{"column","value"}]`로 행을 검증한 뒤 클릭(승인 불필요)
  - 쓰기 키워드: `amis_rpa.WRITE_KEYWORDS`(저장·전송·삭제·확정·승인·완료·서명·등록·수정·반영·적용·접수·취소·보고). 이름에 `조회`/`검색`이 있으면 저장·전송·삭제가 없는 한 읽기로 봅니다.
- 미들웨어 협업: `bridge start|status|stop`, `interact`, `inbox list|pop|clear`, `stop`
  - `bridge start [--elevated|--no-elevate]`: 기본은 자동입니다. AMIS가 관리자 권한이고 호출자가 일반 권한이면 `ShellExecute runas`로 bridge를 관리자로 띄웁니다(UAC 1회, 최대 90초 대기, 거부 시 `elevation_cancelled`). 일반 권한 bridge가 떠 있으면 내리고 다시 띄웁니다. `bridge status`는 `elevated`와 `via`를 함께 보여 줍니다.
  - **관리자 bridge 중계(`POST /api/ctl`)**: 토큰 인증, body `{command, params, timeout_sec, stop_epoch}`. bridge가 상주 `amis_ctl serve` 1개로 실행해 원본 응답을 돌려줍니다. 허용 명령은 `status`, `windows`, `tree`, `find`, `read`, `click`, `input`, `dropdown`, `open-window`, `pick`, `popups`, `popup-check`, `popup-row`, `table-read`, `table-observe`, `table-click-row`, `highlight`, `highlight-clear`뿐이고, 실행 파일 경로는 bridge 시작 인자로만 정해집니다. 긴급중지 이전 `stop_epoch`의 요청은 `emergency_stop`으로 거부됩니다.
  - **전송 경로 선택**: `AmisSession(transport="auto"|"local"|"bridge")`, `run_once(..., transport=...)`, 환경변수 `AMIS_RPA_TRANSPORT`. `auto`는 관리자 bridge가 떠 있고 호출자가 일반 권한일 때만 bridge를 거칩니다. `session.via`로 확인할 수 있습니다. 승인 게이트(`--approve`)와 PHI 마스킹 기본값은 경로와 상관없이 같습니다.
- 레시피·Locator 캐시 & 실행:
  - `python amis_rpa.py locators list [SCREEN]` / `show <SCREEN> <NAME>` / `promote @sXXXX:eN [--verify] [--save SCREEN NAME] [--note TEXT]`
  - `python amis_rpa.py recipes list [--screen-code CODE] [--read-only]`
  - `python amis_rpa.py recipes describe <NAME>` / `validate <NAME_OR_PATH> [--read-only|--write]`
  - `python amis_rpa.py run <NAME> [--arg KEY=VAL ...] [--args-stdin] [--dry-run]` (저장된 레시피는 승인된 동작으로 보고 바로 실행, `--approve`는 호환용으로 무시) (`def run(amis, ...)` 실행 후 `def post_check(amis, result, ...)` 존재 시 자동 검증)
- 데스크톱 앱 호스트 & 기능 팩 (`.amispack.zip`):
  - `python amis_rpa.py app start|stop|status`
  - `python amis_rpa.py app install-shortcut [--name "AMIS Apps"] [--no-admin]`
  - `python amis_rpa.py app list|validate <TARGET>|create-from-recipe <RECIPE>|export <IDS...> -o <OUT>|import <ZIP> [--conflict overwrite|copy|skip] [--approve]`
- Python API:
  - `Locator.screen(code).panel(name).depth(d, control_type=..., name=...).accessible(...)`
  - `with AmisSession(raw_values=False) as amis:` (`surfaces()`, `resolve_ref()`, `read_screen_tables()`, `tree(..., save_snapshot=True)` 및 모든 조작 메서드에 `@sXXXX:eN` 직접 전달 가능)
  - `context()`, `SnapshotStore`, `format_compact_tree(...)`, `promote_ref(...)`, `surfaces(...)`, `table_query(...)`, `Table.query(...)`, `extract_amis_tables_from_tree(...)`, `RecipeStore.run_recipe(...)`, `preflight()`
