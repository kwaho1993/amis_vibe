---
name: amis_vibe
description: >-
  Use this skill when developing, debugging, or running AMIS3 Windows UI automation,
  lightweight Python RPA apps, or live AMIS screen structure inspection and diagnostics.
  Provides a headless UIA+MSAA native controller (`amis_ctl.exe`), a Python session/locator
  wrapper (`amis_rpa.py`), local verified recipe caching (`~/.amis_rpa/local/`), and
  AMIS-specific table, dropdown, popup, and safety rules.
---

# AMIS3 RPA & Vibe-Coding Skill (`amis_vibe`)

AMIS3(Windows WinForms/UIA+MSAA 기반 병원 정보시스템) 화면을 탐색·진단하고, Python RPA 스크립트나 경량 자동화 앱을 안전하게 개발·실행할 때 이 스킬을 사용합니다.

## 1. 3대 필수 안전장치 (위반 금지)

1. **환자정보(PHI)·검사결과 원문 보호 (`--redact` 기본 ON & 안전 표 조회)**
   - CLI 탐색(`tree`, `find`, `read`, 전체 `table-read`, `table-observe`, `popups`)은 기본적으로 값(`value`, 셀 내용, Edit 입력값)을 `[REDACTED len=N shape=...]`로 마스킹합니다. **임의로 `--raw`를 쓰지 마세요.**
   - **마스킹 우회·개별 셀 UIA 우회 금지**: `find`의 `starts_with` 등으로 마스킹된 값을 한 글자씩 추측해 반복 조회하거나, AMIS 표 셀을 일반 UIA로 개별 탐색하지 마세요. 비-PHI 열(검사코드·플래그·상태 등)이 필요할 때는 아래 **`table-query` / `table-read --unredact-columns`** 1회 호출을 사용합니다.
   - AMIS 화면 제목 `Pane` 이름에는 환자 배너(`(등록번호 성명 성별/나이)`)가 섞여 있습니다. 출력·응답에서는 `(<환자정보 가림>)`으로 자동 치환되며, 원문을 다시 꺼내지 마세요.
   - `AmisSession(raw_values=True)` 또는 `--raw`는 **사용자가 직접 실행하는 Python 앱/스크립트 메모리 내부 데이터 처리 전용**입니다. 에이전트는 환자 식별 원문(등록번호·환자명·주민번호·생년월일·연락처·주소)을 stdout, 터미널, 대화 응답, 로그, 임시 파일에 **절대 출력하거나 저장하지 마세요.**
2. **쓰기 동작만 사용자 승인 (코드 레벨 게이트)**
   - **단일 통합 CLI 진입점 (`amis_rpa.py`)**: 에이전트는 `python "<skill_dir>/scripts/amis_rpa.py" <command>`를 사용하세요(`--help`로 전체 명령 확인).
   - **승인 없이 실행**: 조회·탐색(`context`, `tree`, `find`, `read`, `table-read`, `table-query`, `popups`, `interact`, `inbox`, `locators`, `recipes` 등)과 데이터를 바꾸지 않는 조작입니다.
     - 화면 열기/가져오기 `open-window`
     - `조회`·`검색` 버튼과 이름 없는 버튼, `Action` 버튼 클릭
     - 조회 조건 입력 `input`(텍스트, Enter, Tab, 방향키)
     - `dropdown`, `table-click-row`(행 선택), 팝업 행/체크 선택
     - **저장된 레시피 `run`**: 저장할 때 사용자가 확인한 동작이므로 실행에는 승인이 필요 없습니다(`--approve`는 무시).
   - **승인 필요(`--approve` 없으면 `approval_required`, 종료 코드 3)**:
     - 이름에 `저장`·`전송`·`삭제`·`확정`·`승인`·`완료`·`서명`·`등록`·`수정`·`반영`·`적용`·`접수`·`취소`·`보고`가 들어간 버튼(툴바 버튼 포함). 단 `조회`/`검색`이 함께 있으면(예: `접수조회`) 읽기로 봅니다. 저장·전송·삭제는 예외 없이 승인 대상입니다.
     - 메시지 창(AMessageBox) 버튼 클릭(`--allow-message-box`)
     - 단축키 입력(`--keys`의 Ctrl/Alt/Win 조합, F1~F12)
   - 승인이 필요하면 대상·부작용을 요약해 미들웨어 UI(`interact --mode choice`)나 채팅으로 확인받은 뒤 `--approve`를 붙이세요. 차단 응답의 `recipe.name`/`matched`로 무엇이 걸렸는지 알 수 있습니다.
   - **안전한 `--stdin` 입력**: PowerShell 따옴표 문제와 명령줄 인자 내 PHI 노출을 피하려면 `input --stdin` 또는 `run --args-stdin`을 사용하세요.
   - **허용 범위 확장**: 대화 중 사용자가 쓰기 동작의 허용 범위를 넓힌 경우(예: *"이 화면 결과 저장까지는 확인 없이 진행해도 돼"*), 합의된 대상·동작 범위에 한해 추가 확인 없이 `--approve`로 실행하고, 범위 밖의 쓰기 동작은 다시 확인받으세요.
3. **UIA 동작은 백그라운드가 기본 (포커스 불필요)**
   - `click`의 `auto`·`invoke`·`select`·`toggle`·`check`·`uncheck`, 그리고 선택자가 있는 `input --text/--stdin` 값 교체는 UIA 패턴(Invoke·SelectionItem·Toggle·ValuePattern)으로 **AMIS를 앞으로 가져오지 않고** 실행합니다. 터미널이 맨 앞이어도, 화면보호기 중이어도, 대상 화면이 맨 앞 MDI 창이 아니어도(같은 마스크라면) 동작합니다. 응답의 `background: true`와 `pattern`으로 확인합니다.
   - **포커스가 필요한 동작만** AMIS를 앞으로 가져옵니다: 마우스 모드(`left`·`right`·`middle`·`double`)·`focus`, 키·단축키 입력(`--keys`), `--paste`·`--append`, `open-window`(Ctrl+Space 통합검색), 툴바 버튼, 창 최대화·복원. 이 동작은 화면보호기·잠금 중에는 실패합니다.
   - 패턴이 없는 대상(예: Invoke가 없는 `Pane`)이나 검색식·MSAA 경로·팝업 대상은 자동으로 기존(포커스) 경로를 탑니다. 강제로 기존 경로를 쓰려면 `--foreground`.
   - **성공 응답은 "패턴을 호출했다"는 뜻일 뿐입니다.** 동작 뒤에는 표·값을 다시 읽어 실제로 바뀌었는지 확인하세요.
   - **동적 대기**: 이름에 `조회`가 들어간 버튼과 쓰기 키워드 버튼(승인 후)은 클릭 뒤 AMIS 로딩 창(`frmLoading`)·알림 창(제목 `" "`)을 기준으로 자동 대기합니다. 그 밖의 클릭·입력은 `--wait`를 줄 때만 대기합니다. 결과 `data.wait.type`: `notification`(알림 창 뜸) · `loading`(로딩 창만, 마지막 숨김 뒤 0.5초) · `condition`(`--wait-table`/`--wait-value` 충족) · `none`(아무 창도 없음 → `reloaded: false`, **조회가 실행되지 않았을 수 있음**) · `message_box`(메시지 창이 뜸 → 멈추고 보고) · `window`(다른 AMIS 창) · `timeout`. 고정 `sleep` 대신 이것을 쓰고, `reloaded: true`면 표 내용이 같아도 재조회된 것입니다.
   - 다른 마스크 화면(`enabled: false`)은 `tree`로 읽을 수만 있고(이때 `warnings`에 비활성 경고), 클릭·입력·표 조회는 `screens_not_in_active_mask`(종료 코드 4, "다른 마스크에 있어 비활성")로 바로 실패합니다. 정말 열려 있지 않은 화면만 `target_not_found`입니다. 먼저 활성 마스크로 가져와야 합니다.
   - **마스크**: AMIS 상단 바의 동그라미 버튼으로 화면 세트를 여러 마스크에 나눠 담습니다. 활성 마스크의 화면만 `enabled: true`입니다(`context`의 `active_mask_screens` / `other_mask_screens`). 동그라미·통합검색은 마우스 전용 `Pane`이라(UIA·MSAA 기본 동작 없음) 백그라운드로 누를 수 없습니다.
   - **작업 전 화면 준비는 `ensure-screens <CODE...>`**: 이미 활성 마스크에 있으면 그대로 두고, 닫혀 있거나 다른 마스크에 있으면 `open-window`(Ctrl+Space 검색 + `가져오기`)를 1회 시도합니다. 그래도 못 쓰면 `screens_not_in_active_mask`(종료 코드 4)와 화면별 상태를 돌려줍니다. 저장된 레시피 `run`은 레시피의 `screen_codes`로 이 검사를 먼저 자동 수행합니다.
   - **무인 실행(화면보호기·잠금) 제약**: 화면 열기·가져오기·마스크 전환·단축키는 실제 키·마우스 입력이라 할 수 없습니다. 무인으로 돌릴 레시피의 화면은 자리를 비우기 전에 한 마스크에 모아 열어 두고 그 마스크를 활성화해 두도록 사용자에게 안내하세요. 실행 중에는 활성 마스크 화면 안의 UIA 동작(조회·값 넣기·선택·표 읽기)만 사용합니다.
4. **예상치 못한 `AMessageBox`·모호한 대상 즉시 중단**
   - `unexpected_message_box`, `ambiguous_target`, `access_denied` 오류가 발생하면 임의로 첫 후보를 고르거나 `확인` 버튼을 누르지 말고 즉시 중단해 사용자에게 보고하세요.

---

## 2. 표준 작업 워크플로우

### Step 1: `context` 1회로 현재 상태 파악
AMIS 요청을 받으면 트리를 탐색하기 전에 **반드시 `context`를 한 번** 실행합니다. 여러 조회 명령을 따로 돌리지 마세요.
```bash
python "<skill_dir>/scripts/amis_rpa.py" context
```
- **관리자 권한 AMIS**: 세션의 첫 `context` 전에 사용자에게 *"AMIS가 관리자 권한이면 UAC 창이 한 번 뜰 수 있으니 '예'를 눌러 주세요"*라고 한 줄 안내하세요. AMIS가 관리자 권한이고 에이전트는 일반 권한이면, `context`가 관리자 bridge(미들웨어 백엔드)와 툴바를 자동으로 띄우고(UAC 1회, 툴바의 긴급중지 사용 가능) 이후 모든 AMIS 명령이 그 bridge를 거쳐 실행됩니다. 결과의 `via`가 `bridge`면 정상이며, bridge는 상주하므로 다음부터는 UAC가 뜨지 않습니다.
- **한 번에 반환되는 것**: `ready`/`blockers`, 열린 작업 창 `windows`(각 `active`), `active_screen_code`/`active_source`, `focused`(포커스 컨트롤의 타입·이름, 값 없음), `popups`/`pending_message_box`, 열린 화면에 맞는 `recipes`·`locators`, `inbox_count`, 우선순위 순 `next_steps`.
- **`next_steps`를 위에서부터 따르세요**: blocker 해결 → `inbox pop` → 활성 화면 레시피 `recipes describe` → `tree --screen-code <활성 화면>`.
- **"이 화면", "지금 화면", "여기" 요청은 `active_screen_code`가 대상입니다.** AMIS UI 스레드에서 직접 읽으므로 터미널이 포그라운드여도 정확합니다. `active_source`가 `none`/`unsupported`이고 창이 2개 이상이면 추측하지 말고 `interact --mode pick`으로 대상을 받으세요.
- 맞는 레시피가 있으면 `recipes describe <name>`으로 계약·인자를 확인하고 `run <name> --arg key=val` 한 줄로 재사용하세요(저장된 레시피는 승인 없이 실행).
- `inbox_count > 0`이거나 사용자가 채팅에 `[AMIS 캡처 ...]`를 붙여넣었으면 `inbox pop`으로 `요소1, 요소2...`의 `Selector` JSON·`pattern`·`note`를 먼저 읽어 반영하세요. 상세 규약은 [local-recipes.md](./references/local-recipes.md)와 [recipe-harness.md](./references/recipe-harness.md)를 따릅니다.
- **blocker별 대응**:
  - `isolated_desktop`: 셸이 `exebox-...` 같은 샌드박스 격리 데스크톱에서 실행 중입니다. Windows 보안상 `WinSta0\Default`의 AMIS3 창이 보이지 않습니다(`amis_process_running: true`인데 `amis_running: false`). *"AMIS 창을 띄워 달라"*고 오진하지 말고, **샌드박스 밖 호스트 + 관리자 권한 환경**에서 실행하도록 안내하세요.
  - `access_denied`: AMIS는 관리자 권한인데 관리자 bridge가 없습니다(`elevation: "elevation_cancelled"`면 사용자가 UAC를 거부, `pending_message_box`는 `null`, 미확인). 사용자에게 UAC 승인을 다시 요청하고 `bridge start --elevated` → `context`를 다시 실행하세요. 거부하면 관리자 권한 터미널에서 실행하도록 요청합니다(UAC·권한 우회 시도 금지).
  - `pending_message_box`: 열린 `AMessageBox`가 있습니다. 임의로 `확인`을 누르지 말고 사용자에게 처리를 확인하세요.
  - `amis_not_running`: AMIS3 실행·로그인을 요청한 뒤 `context`를 다시 실행하세요.
- 세부 진단이 필요할 때만 `preflight`, `status`, `windows`, `surfaces`(`--kind window|popup|message_box`), `recipes list`, `locators list`를 개별 실행합니다.

### Step 2: 구조 탐색(`tree` 컴팩트 + `@ref`) 및 플로팅 미들웨어 UI 협업 (`interact` / `pick` / `highlight`)
- **컴팩트 스냅샷 & 임시 Ref (`tree`, 기본 `--compact`, 표 하위 자동 생략)**:
  ```bash
  python "<skill_dir>/scripts/amis_rpa.py" tree --screen-code VSPSSLR200S -i
  ```
  `tree`는 기본 `--compact` 한 줄 요약 + 표 하위 자동 생략(`prune_tables=true`, `table_summary`에 `is_amis_table`/`columns`/`row_count` 첨부, 기본 `max_depth 12`·`max_nodes 600`이 상한)으로 동작하며(AMIS 화면은 Pane이 5~6겹이라 조작 요소가 깊이 6~9에 있습니다. 표 하위를 생략하므로 깊이 12도 보통 3초 이내), 결과에 `depth_limited`/`hints`가 있으면 하위 패널 Ref를 대상으로 다시 조회하세요. `-i`/`--interactive`로 상호작용 요소와 AMIS 표만 추려 토큰을 최소화할 수 있습니다(전체 중첩 JSON이 필요하면 `--full`).
- **스냅샷 한정 Ref (`@sXXXX:eN`)와 엄격한 `STALE_REF` 검증**:
  - `tree`는 각 노드에 `@s1a2b3c4:e7` 형식의 스냅샷 Ref를 발급해 `read @s1a2b3c4:e7`, `table-query @s1a2b3c4:e3 --where "D=Y"`, `click @s1a2b3c4:e7`(쓰기 버튼이면 `--approve`), `input @s1a2b3c4:e5 --stdin`, `locators promote @s1a2b3c4:e7 --save SCREEN NAME`에서 바로 재사용할 수 있습니다.
  - 단발 `@e7`은 거부되며(`invalid_ref`, 종료 코드 2), 같은 스코프에 새 `tree`가 찍히거나 TTL(기본 300초)이 지나거나 실행 직전 라이브 컨트롤의 타입·이름이 달라지면 **`stale_ref`(종료 코드 4)** 로 차단됩니다. 새 `tree`를 다시 취득하세요.
- **미들웨어 UI 호출 트리거 기준표 (채팅 대신 언제 툴바를 띄울지)**:
  | 상황 (트리거 조건) | 호출 모드 | 판단 기준 |
  | --- | --- | --- |
  | 후보 2개 이상 (`ambiguous_target`) | `interact --mode choice` | 표/버튼 후보가 2개 이상이면 색상별 테두리 + 버튼으로 즉시 질문 (임의 추측 금지) |
  | 쓰기 동작 승인 필요 | `interact --mode choice` | 저장·전송 등 쓰기 버튼·단축키·메시지 창 버튼 실행 전 대상 테두리 + `[이번만 승인 / 이 화면 허용 / 거절]` |
  | 지칭 불명확 / 1~2회 탐색 실패 | `interact --mode pick` | *"저 옆 칸"*, *"아래 표"* 등 명칭이 모호하거나 `tree`/`find` 1~2회 안에 유일 대상이 안 잡히면 더 헤매지 말고 즉시 `pick` |
  | 2단계 이상 팝업·화면 전환 흐름 | `interact --mode sequence` | 탭·드롭다운·팝업·조회 등 다단계 흐름이나 복합 조건은 `과정 전체 보여주기` + `추가 설명`으로 전달받기 |
  | 유일 특정 읽기 요청 / 허용 범위 내 | 미들웨어 없이 바로 실행 | 화면·표·열이 1개로 명확하면 즉시 `table-query` 또는 `read_screen_tables()` 실행 |
- **플로팅 미들웨어 UI로 질문·승인·요소/시퀀스 전달받기 (`amis_rpa.py interact`)**:
  사용자의 AMIS 요청이 모호하거나 후보가 여러 개이거나 상태 변경 승인이 필요하면, 채팅으로 길게 타이핑하게 하지 말고 플로팅 툴바 UI를 띄워 마우스 클릭과 짧은 추가 설명으로 답을 받으세요(미실행 시 자동 기동, `desktop_is_default: false` 등 격리 환경이면 채팅 질문으로 폴백).
  - **선택지 고르기 / 동작 승인 (`choice`)**: 후보 `selector`에 색상 테두리(`빨강`/`파랑`/`초록`...)를 띄우고 툴바 버튼(`[조회]`, `[이번만 승인]`, `[직접 요소 찍기]`) + `추가 설명`을 받습니다.
    ```bash
    python "<skill_dir>/scripts/amis_rpa.py" interact --input-file choice.json
    ```
  - **요소 찍기 & 시퀀스 녹화 (`pick` / `sequence`) + 자동 패턴 판정(`item.pattern`)**:
    - 툴바 상단 탭에서 **`클릭하여 질문`**(차단·키 입력 미포함) ↔ **`과정 전체 보여주기`**(통과·키 입력 자동 포함) ↔ **`히스토리`**(지난 프롬프트 편집 불러오기·설명만 바꿔 `프롬프트 복사`) 전환을 지원합니다. 통과 모드에서는 키보드 입력 길이·형태만 `[REDACTED len=N shape=...]`로 마스킹해 기록하고, 사용자가 `파라미터명`(예: `{환자번호}`)을 달아 전달할 수 있습니다.
    - 다중 요소 캡처 시 AMIS 화면에 `요소1(빨강)`, `요소2(파랑)`, `요소3(초록)`... 테두리가 라이브로 표시되며, 응답 JSON의 `items`와 `note`(예: *"요소1의 값과 요소2의 값이 같은 경우 요소3에 1개 이상의 행이 나타날 때까지 대기"*)를 함께 받아 조건/대기/루프 로직을 정확히 구현합니다.
    - **`item.pattern` 결정론적 패턴 준수**: `pick` / `record-stream` / `interact` / `inbox` / `find`는 컨트롤 타입·Name·부모/자식 2층을 분석해 `pattern`(`id`, `recommended_commands`, `recommended_mode`, `table_selector`, `rules`)을 자동 첨부합니다. **에이전트는 추측하지 말고 `pattern.recommended_commands`(표 셀이면 함께 첨부된 `pattern.table_selector`)를 그대로 사용하세요.**
  - **경량 1회성 CLI (`pick` / `highlight`)**:
    - 툴바 없이 단일 토스트만 필요하면 `"<skill_dir>/scripts/bin/amis_ctl.exe" pick --multi`, 단순 테두리 표시/해제는 `highlight` / `highlight-clear`를 직접 쓸 수 있습니다.
  - **상주 툴바 제어**: `python "<skill_dir>/scripts/amis_rpa.py" bridge start|status|stop`, `stop`(긴급중지) 지원. AMIS가 관리자 권한이면 `bridge start`/`interact`도 bridge를 관리자로 띄웁니다(`--elevated` 강제, `--no-elevate` 끔). `AmisSession` 실행 중 툴바 `긴급중지`를 누르면 `EmergencyStoppedError`로 즉시 중단됩니다.
- **안정적 경로 설계 원칙**:
  - AMIS는 `AutomationId`/`RuntimeId`가 재시작마다 바뀌고, 작업 창 열림 순서에 따라 루트 직계 인덱스도 바뀝니다. 항상 `[화면코드]`(`screen_code`)를 기준으로 잡고, 중간에 `Pane / aPanelControl{N}` 또는 `Custom / 데이터 패널` 이름 앵커를 끼워 탐색 사슬(`steps`)을 만드세요.
  - **표 조회/필터링은 항상 1회 `table-query` (또는 `table-read` → `Table`/DataFrame)**: 사용자가 표의 특정 조건/열 값을 물으면(예: *"D열이 Y인 검사코드 알려줘"*), `table-query` 한 번으로 전체 표를 MSAA 고속 읽기(`table-read`)한 뒤 메모리에서 즉시 필터링하세요. 비-PHI 열(`D`, `검사코드` 등)은 자동 해제되고, PHI 열(`환자명`, `등록번호`, `주민번호` 등)과 주민번호 패턴은 네이티브/Python 가드가 자동 차단합니다.
    ```bash
    python "<skill_dir>/scripts/amis_rpa.py" table-query --screen-code VSPSSLR200S --where "D=Y" --select "검사코드,D"
    ```
    (화면 내 표가 여러 개면 `ambiguous_target`으로 중단되므로 `--locator <화면> <표이름>` 또는 `--selector-json`으로 특정 표를 지정하세요. Python 코드에서는 `amis.read_screen_tables(code)`로 화면 내 모든 AMIS 표를 `Table`/DataFrame으로 한 번에 읽거나 `table.query(where=..., select=...)` / `table.to_dataframe()`을 사용합니다.)
  - 드롭다운·소유 WinForms 팝업은 [popups-and-dropdowns.md](./references/popups-and-dropdowns.md)의 3패턴 규칙을 따르세요(소유 팝업 조작 시 부모 화면으로 포커스 이동 금지).

### Step 3: Python 앱/스크립트 작성 또는 실행
- 1회성 탐색은 `amis_ctl.exe <cmd>`, 연속 제어와 앱 개발은 [amis_rpa.py](./scripts/amis_rpa.py)의 `AmisSession`(내부적으로 `amis_ctl.exe serve` JSON-Lines 상주 세션 유지)을 사용하세요.
- 템플릿은 [minimal_app_template.py](./examples/minimal_app_template.py), 전체 API 스펙은 [cli-and-python-api.md](./references/cli-and-python-api.md)를 참고하세요.

### Step 4: 도메인 레시피 승격 및 사후 검증 (`~/.amis_rpa/local/`)
- **임시 Ref → 영구 `Locator` 승격 및 읽기 전용 레시피**: 탐색 중 확정된 Ref는 `python "<skill_dir>/scripts/amis_rpa.py" locators promote @sXXXX:eN --verify --save <SCREEN> <NAME>`로 `aPanelControl*`/`데이터 패널` 앵커 기반 영구 `Locator`로 승격·저장하세요. 읽기 전용 레시피는 `RecipeStore.save_recipe(..., read_only=True)`로 저장해 다음 세션부터 `amis_rpa.py run <name>`으로 재사용합니다.
- **상태 변경 레시피**: 클릭·입력·선택 등이 포함된 스크립트는 `def run(amis, **params)` + `def post_check(amis, result, **params)` 계약과 `side_effects`를 명시해 사용자 확인 후 `read_only=False`로 저장하고, `recipes validate` + `run --dry-run`으로 검증합니다. 제작/검증 전체 절차는 [recipe-harness.md](./references/recipe-harness.md)를 따릅니다.
- **PHI 파라미터화 필수**: 저장하는 모든 레시피에서 환자번호·날짜·코드 등 입력값은 반드시 함수 인자나 `--arg` 파라미터로 분리하세요(`RecipeStore.save_recipe`가 하드코딩된 숫자/주민번호 패턴을 자동 차단합니다).
- **재사용 데스크톱 앱 팩 (`AMIS Apps`)**: 사용자가 원하는 기능을 재사용 가능한 UI로 만들어 달라고 하면 [app-design-guide.md](./references/app-design-guide.md)에 따라 `~/.amis_rpa/local/apps/<pack_id>/` 기능 팩(`manifest.json` + `recipe.py`)을 생성하세요. 핵심 입력은 0~2개로 최소화하고, 기간·기본값은 `settings` 서랍에 분리합니다. 동료 공유는 `.amispack.zip` 묶음 내보내기/가져오기(`amis_rpa.py app export|import`)로 처리하며, `amis_rpa.py app install-shortcut`으로 `~/.amis_rpa/local/app_host/` 실행 파일과 바탕화면 바로가기를 설치할 수 있습니다.

---

## 3. 참고 문서 (`references/`)

| 문서 | 읽어야 할 때 |
| --- | --- |
| [amis-internals.md](./references/amis-internals.md) | AMIS Raw View 구조, 앵커 규칙, UIPI 권한, PowerShell 클라이언트 함정, 접근성 한계 |
| [tables-and-msaa.md](./references/tables-and-msaa.md) | `TableControl`→`데이터 패널`→MSAA 행 고속 읽기, `;` 분할, 헤더 겹침 보정, COM 포인터 오탐 방지 |
| [popups-and-dropdowns.md](./references/popups-and-dropdowns.md) | 드롭다운 3패턴(내부 `ListItem` / 키보드 인덱스 / 소유 WinForms 팝업 체크·행 선택) |
| [cli-and-python-api.md](./references/cli-and-python-api.md) | `amis_ctl.exe` 전체 명령·JSON 스키마·오류 코드·`AmisSession`·`Locator`·`Table` API |
| [local-recipes.md](./references/local-recipes.md) | `~/.amis_rpa/local/` 경로·레시피 캐시 구조, 자동/승인 저장 규칙, 허용 범위 확장 |
| [recipe-harness.md](./references/recipe-harness.md) | 도메인 레시피(`def run`/`def post_check`) 제작·검증·CLI 승격 5단계 SOP |
| [app-design-guide.md](./references/app-design-guide.md) | `AMIS Apps` 기능 팩(`manifest.json`) UX 원칙·최소 입력 설계·`.amispack.zip` 번들 공유·바탕화면 바로가기 |
| [amis-macro-interop.md](./references/amis-macro-interop.md) | 기존 GUI 에디터로 만든 매크로(`.json`)를 `AmisMacro.exe --run`으로 호출하는 방법 |
