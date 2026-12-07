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

1. **환자정보(PHI)·검사결과 원문 보호 (`--redact` 기본 ON)**
   - CLI 탐색(`tree`, `find`, `read`, `table-read`, `table-observe`, `popups`)은 기본적으로 값(`value`, 셀 내용, Edit 입력값)을 `[REDACTED len=N shape=...]`로 마스킹합니다. **에이전트 탐색 시 `--raw`를 쓰지 마세요.**
   - `AmisSession(raw_values=True)` 또는 `--raw`는 **사용자가 직접 실행하는 Python 앱/스크립트 메모리 내부 데이터 처리 전용**입니다. 에이전트는 원문(등록번호·환자명·주민번호·검사결과)을 stdout, 터미널, 대화 응답, 로그, 임시 파일에 **절대 출력하거나 저장하지 마세요.**
2. **상태 변경 전 사용자 확인 & 대화 중 허용 범위 확장**
   - **읽기 전용 명령**(`status`, `windows`, `tree`, `find`, `read`, `table-read`, `table-observe`, `popups`)은 승인 없이 자유롭게 실행할 수 있습니다.
   - **상태 변경 명령**(`open-window`, `click`, `input`, `dropdown`, `popup-check`, `popup-row`, `table-click-row`)을 에이전트가 직접 실행하기 전에는 반드시 **대상 화면·컨트롤 경로·수행 동작**을 요약해 사용자 승인을 받으세요.
   - **허용 범위 확장**: 대화 중 사용자가 명시적으로 허용 범위를 넓힌 경우(예: *"이 화면 조회 버튼 클릭까지는 확인 없이 진행해도 돼"*, *"방금 만든 조회 레시피는 자동 실행 허용"*), 해당 대화에서 합의된 대상·동작 범위에 한해 추가 확인 없이 실행하고, 범위 밖의 입력·저장·전송 동작은 다시 확인을 받으세요.
3. **예상치 못한 `AMessageBox`·모호한 대상 즉시 중단**
   - `unexpected_message_box`, `ambiguous_target`, `access_denied` 오류가 발생하면 임의로 첫 후보를 고르거나 `확인` 버튼을 누르지 말고 즉시 중단해 사용자에게 보고하세요.

---

## 2. 표준 작업 워크플로우

### Step 1: 로컬 캐시 확인 (`~/.amis_rpa/local/`)
매번 AMIS 트리를 처음부터 탐색하지 말고 먼저 검증된 경로와 레시피를 확인합니다.
```bash
python "<skill_dir>/scripts/amis_rpa.py" locators list
python "<skill_dir>/scripts/amis_rpa.py" recipes list
```
이미 검증된 `Locator`나 파라미터화된 레시피가 있으면 바로 재사용하세요. 상세 규약은 [local-recipes.md](./references/local-recipes.md)를 따릅니다.

### Step 2: 환경, 데스크톱 격리 및 UIPI 권한 진단
```bash
"<skill_dir>/scripts/bin/amis_ctl.exe" status
"<skill_dir>/scripts/bin/amis_ctl.exe" windows
```
- **`desktop_is_default: false`**: 현재 셸이 `exebox-...` 같은 샌드박스 격리 데스크톱에서 실행 중입니다. Windows 보안상 격리 데스크톱에서는 `WinSta0\Default`의 AMIS3 창이 전혀 보이지 않습니다(`amis_process_running: true`인데 `amis_running: false`로 나타남). *"AMIS 창을 띄워 달라"* 고 오진하지 말고, **샌드박스 밖 호스트 + 관리자 권한 환경**에서 실행하도록 사용자에게 안내하세요.
- **`uipi_ok: false`** (`access_denied`): AMIS가 관리자 권한인데 현재 터미널/에이전트가 일반 권한입니다(`pending_message_box`는 `null`로 미확인). 사용자에게 관리자 권한 터미널 재실행을 요청하세요(권한 우회 시도 금지).
- **`pending_message_box: true`**: 화면에 열린 `AMessageBox`가 있으므로 먼저 사용자에게 메시지 창 처리를 확인하세요.

### Step 3: 구조 탐색 및 시각적 양방향 협업 (`pick` / `highlight`)
- **부분 트리 조회** (`--redact` 유지):
  ```bash
  "<skill_dir>/scripts/bin/amis_ctl.exe" tree --screen-code VSPSSLR200S --max-depth 3 --max-nodes 150
  ```
- **사용자 클릭으로 요소 전달받기 (`pick` / `pick --multi`)**:
  말로 설명하기 어려운 버튼/입력칸/표는 사용자에게 직접 클릭해 달라고 요청해 안정적인 `Selector` JSON을 받습니다.
  - 우하단에 `녹화중 · ESC로 녹화 중단` 토스트가 뜨고, 클릭을 가로채 **실제 AMIS 버튼이 눌리지 않은 채** `aPanelControl`/`데이터 패널` 앵커·소유 팝업·MSAA 행/셀 순번까지 자동 캡처합니다(`--redact` 적용).
  - 단일 클릭(자동 종료): `"<skill_dir>/scripts/bin/amis_ctl.exe" pick --prompt "조회 버튼을 클릭해 주세요"`
  - 연속 다중 클릭(`ESC` 또는 `완료` 단추로 종료): `"<skill_dir>/scripts/bin/amis_ctl.exe" pick --multi`
- **색상별 테두리로 사용자에게 되묻기 (`highlight` / `highlight-clear`)**:
  후보가 여러 개이거나 사용자가 말한 요소가 불확실하면, 화면에 색상별 테두리(기본 순서: 빨강 / 파랑 / 초록 / 주황 / 보라)를 띄워 질문하세요.
  ```bash
  "<skill_dir>/scripts/bin/amis_ctl.exe" highlight --json '{"items":[{"selector":...,"color":"red","label":"1 · 빨강"},{"selector":...,"color":"blue","label":"2 · 파랑"}]}'
  ```
  - 명령은 즉시 반환되며(기본 60초 유지, `ESC`로도 닫힘) 에이전트가 *"화면의 빨강 / 파랑 중 어느 쪽인가요?"* 라고 질문한 뒤, 답변을 받으면 `"<skill_dir>/scripts/bin/amis_ctl.exe" highlight-clear`로 테두리를 지웁니다.
- **안정적 경로 설계 원칙**:
  - AMIS는 `AutomationId`/`RuntimeId`가 재시작마다 바뀌고, 작업 창 열림 순서에 따라 루트 직계 인덱스도 바뀝니다. 항상 `[화면코드]`(`screen_code`)를 기준으로 잡고, 중간에 `Pane / aPanelControl{N}` 또는 `Custom / 데이터 패널` 이름 앵커를 끼워 탐색 사슬(`steps`)을 만드세요.
  - 표는 `TableControl`까지 UIA로 찾은 뒤 `table-read`(MSAA 행 단위 고속 읽기)를 사용하세요. 화면 밖 행·열까지 모두 읽고 절대 MSAA 순번(`ordinal`)을 함께 반환합니다.
  - 드롭다운·소유 WinForms 팝업은 [popups-and-dropdowns.md](./references/popups-and-dropdowns.md)의 3패턴 규칙을 따르세요(소유 팝업 조작 시 부모 화면으로 포커스 이동 금지).

### Step 4: Python 앱/스크립트 작성 또는 실행
- 1회성 탐색은 `amis_ctl.exe <cmd>`, 연속 제어와 앱 개발은 [amis_rpa.py](./scripts/amis_rpa.py)의 `AmisSession`(내부적으로 `amis_ctl.exe serve` JSON-Lines 상주 세션 유지)을 사용하세요.
- 템플릿은 [minimal_app_template.py](./examples/minimal_app_template.py), 전체 API 스펙은 [cli-and-python-api.md](./references/cli-and-python-api.md)를 참고하세요.

### Step 5: 성공 케이스 자산화 (`~/.amis_rpa/local/`)
- **탐색 경로(`Locator`) 및 읽기 전용 레시피**: 검증에 성공하면 즉시 `RecipeStore.save_locator(...)` / `RecipeStore.save_recipe(..., read_only=True)`로 자동 저장하세요.
- **상태 변경 레시피**: 클릭·입력·선택 등이 포함된 스크립트는 사용자 확인 후 `read_only=False`로 저장하세요.
- **PHI 파라미터화 필수**: 저장하는 모든 레시피에서 환자번호·날짜·코드 등 입력값은 반드시 함수 인자나 CLI `--arg`로 분리하세요(`RecipeStore.save_recipe`가 하드코딩된 숫자/주민번호 패턴을 자동 차단합니다).

---

## 3. 참고 문서 (`references/`)

| 문서 | 읽어야 할 때 |
| --- | --- |
| [amis-internals.md](./references/amis-internals.md) | AMIS Raw View 구조, 앵커 규칙, UIPI 권한, PowerShell 클라이언트 함정, 접근성 한계 |
| [tables-and-msaa.md](./references/tables-and-msaa.md) | `TableControl`→`데이터 패널`→MSAA 행 고속 읽기, `;` 분할, 헤더 겹침 보정, COM 포인터 오탐 방지 |
| [popups-and-dropdowns.md](./references/popups-and-dropdowns.md) | 드롭다운 3패턴(내부 `ListItem` / 키보드 인덱스 / 소유 WinForms 팝업 체크·행 선택) |
| [cli-and-python-api.md](./references/cli-and-python-api.md) | `amis_ctl.exe` 전체 명령·JSON 스키마·오류 코드·`AmisSession`·`Locator`·`Table` API |
| [local-recipes.md](./references/local-recipes.md) | `~/.amis_rpa/local/` 경로·레시피 캐시 구조, 자동/승인 저장 규칙, 허용 범위 확장 |
| [amis-macro-interop.md](./references/amis-macro-interop.md) | 기존 GUI 에디터로 만든 매크로(`.json`)를 `AmisMacro.exe --run`으로 호출하는 방법 |
