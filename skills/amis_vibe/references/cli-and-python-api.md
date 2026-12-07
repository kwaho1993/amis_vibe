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
| `windows` | — | 깊이 2 `WindowControl` 목록 (`name`, `screen_code`, `path`, `enabled`, `offscreen`) |
| `tree` | `selector`, `tree` (`uia`\|`msaa`), `max_depth` (1..12), `max_nodes` (1..600), `prune_tables` (true) | 중첩 트리 (`Table` 하위 생략 시 `table_pruned`, `pattern`, `table_summary` 첨부) + `tables_pruned`, `visited`, `truncated` |
| `find` | `selector` (`steps` 필수), `limit` | `total_count`, `truncated`, `stages`, `samples` (각 샘플에 `pattern` 판정 첨부) |
| `read` | `selector`, `property` (`name`\|`value`\|`both`), `timeout_ms` | `name`, `has_value`, `value` |
| `table-read` | `selector` (`TableControl`), `timeout_ms`, `max_rows`, `columns`, `unredact_columns` | `columns`, `all_columns`, `unredacted_columns`, `row_count`, `truncated`, `rows: [{ordinal, cells}]` (PHI 열·주민번호 패턴은 `unredact_columns`에서도 자동 차단) |
| `table-observe` | `selector` (`TableControl`), `flags` (`row_count`\|`first_row`\|`row_exists`) | `rows`, `first_exists`, `first_value` |
| `popups` | `screen_code` / `window_name`, `max_depth`, `max_nodes` (1..600), `prune_tables` (true) | `open`, `hwnd`, `confirm_button`, `tree` |
| `pick` | `multi` (false), `max_count` (20), `timeout_ms` (120000), `prompt` | 클릭 차단 + 우하단 `녹화중` 토스트 후 캡처된 `selector`, `control_type`, `name`, `value`, `bounds`, `pattern` (`items` 배열) |
| `highlight` | `items: [{selector\|bounds, color?, label?}]`, `duration_ms` (60000) | 클릭 통과 색상 테두리 오버레이 표시 후 즉시 반환 (`red`/`blue`/`green`/`orange`/`purple` 기본 순환) |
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
| `emergency_stop` | — | `EmergencyStoppedError` | 플로팅 툴바 긴급중지로 중단 |

## 4. Python `amis_rpa.py` & 플로팅 미들웨어 (`amis_bridge.py`)
- `Locator.screen(code).panel(name).depth(d, control_type=..., name=...).accessible(...)`
- `with AmisSession(raw_values=False) as amis:` (앱 메모리 처리 시에만 `raw_values=True`; 브릿지 실행 시 `긴급중지` 감시 자동 연동)
- `AmisSession.interact(mode, question="", *, options=..., allow_pick_fallback=True, default_record_mode="block", capture_keys=True)`:
  - `mode`: `"choice"` (선택/동작승인 + 색상 하이라이트), `"pick"` (요소 찍기), `"sequence"` (다중/통과 녹화)
  - 반환값: `{"ok": true, "cancelled": false, "answer_type": "choice"|"pick"|"sequence", "selected": {...}|null, "items": [{"ref": "요소1", "color": "red", "kind": "click", "selector": {...}, ...}, {"kind": "key", "text_masked": "[REDACTED len=8 shape=dddddddd]", "param_name": "환자번호", "special_keys": ["Enter"]}], "note": "요소1의 값과..."}`
- CLI 미들웨어 & 안전 표 조회 명령:
  - `python amis_rpa.py table-query (--screen-code CODE | --locator SCREEN NAME | --selector-file PATH) --where "D=Y" --select "검사코드,D" [--limit N] [--format json|csv|markdown]` (표 1회 읽기 + 비-PHI 열 자동 해제 + PHI 열 차단 + 메모리 필터)
  - `python amis_rpa.py bridge start|status|stop` (`--no-ui`로 헤드리스 테스트 가능)
  - `python amis_rpa.py interact (--input-file req.json | --mode sequence --question "...")`
  - `python amis_rpa.py inbox list|pop|clear` (사용자가 툴바에서 선제 캡처해 대기열에 저장한 `요소1..N + note` 조회)
  - `python amis_rpa.py stop` (긴급중지 트리거)
- `Table.query(where=..., select=..., limit=0)`, `Table.to_dicts()`, `Table.to_dataframe()`, `Table.find_rows(col, val)`, `Table.expected_checks(row_idx)`
- `table_query(...)` / `AmisSession.table_query(...)` (단일 호출 필터 결과 반환)
- `extract_amis_tables_from_tree(tree_data)` / `AmisSession.read_screen_tables(screen_code, ...)` (`tree`에서 판정된 AMIS 표만 `Table`/DataFrame으로 일괄 읽기)
- `RecipeStore()` (`~/.amis_rpa/local/` 관리)
