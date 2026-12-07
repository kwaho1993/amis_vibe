# AMIS3 드롭다운 및 소유 팝업 창 제어 (3패턴)

AMIS3의 콤보박스·드롭다운은 내부 구현이 3가지 패턴으로 나뉘며, 잘못된 방식으로 조작하면 아무 반응이 없거나 팝업이 즉시 닫힙니다.

## 패턴 1: 내부 `ListControl` + `ListItemControl` 포함
```text
ComboBoxControl
├── TextControl 또는 EditControl (표시용)
├── ButtonControl (Name="오픈" 또는 "닫기")
└── ListControl
    ├── ListItemControl ("항목 A")
    └── ...
```
- **특징**: 드롭다운을 펼치지 않아도 하위에 `ListItemControl`이 노출됩니다.
- **제어법**: `ListControl` 아래 원하는 `ListItemControl`을 `Name` 조건으로 찾아 `click(mode="auto")` 또는 `click(mode="select")`를 호출합니다(내부적으로 UIA `SelectionItemPattern.Select` 실행).

## 패턴 2: `ListControl` 미포함 (키보드 인덱스 선택)
```text
EditControl (또는 컨테이너)
├── EditControl (표시용)
└── ButtonControl (Name="오픈" 또는 "닫기")
```
- **특징**: 하위에 선택 가능한 `ListItemControl` 목록이 없습니다.
- **제어법**: `오픈/닫기` `ButtonControl`을 대상으로 `dropdown` 명령을 사용합니다.
  - 내부 순서: `Invoke`로 펼침 → `open_delay_ms` 대기 → `Ctrl+Home` → `Down` × index → (`select_key`) → `confirm_delay_ms` 대기 → `confirm_key`(`Enter`).
  - 단일 선택은 `mode="single"`, 다중 선택은 `mode="multiple"`(중복 제거·오름차순 정렬, `select_key="space"`).

## 패턴 3: 소유 최상위 WinForms 팝업 창 (`popup=True`)
`ComboBox` 아래 `ListControl`은 있지만 `ListItemControl`이 0개인 콤보, 또는 검색형 콤보의 `오픈` 버튼을 누르면 **별도의 최상위 `WindowsForms10.Window.*` 창**이 뜹니다.

### 필수 주의사항: 소유 화면 포커스 이동 금지!
- 이 팝업 창은 UIA 부모가 작업 화면이지만, 작업 화면의 자식 목록에는 나타나지 않습니다.
- **소유 작업 화면에 `SetFocus`를 보내면 팝업이 즉시 닫힙니다.** 따라서 `amis_ctl`의 `popups`, `popup-check`, `popup-row`는 모두 `popup=True` 플래그로 동작하며 부모 화면에 포커스를 옮기지 않습니다.
- 팝업을 먼저 열어야 하므로, 앞 단계에서 `오픈` 버튼을 `click(mode="invoke")`한 뒤 `popups`로 열린 상태를 확인하세요.

### 3-A. 체크 목록 팝업 (`popup-check`)
- 팝업 내부에 `확인` / `취소` 버튼과 `List` → `CheckBox` 항목들이 있습니다.
- UIA는 화면에 보이는 11~12개만 나열하므로, **MSAA(`IAccessible`)로 전체 항목을 조회/조작**합니다.
- `popup-check`는:
  1. 팝업의 `ListControl` 경로(`list_path`)까지 UIA로 해석하고,
  2. `popup_check_index` 힌트가 있으면 MSAA 순번+Name을 1회 확인하며, 불일치 시 목록 내부에서 MSAA Name 완전일치로 찾습니다.
  3. 원하는 체크 상태(`check` / `uncheck` / `toggle`)와 이미 같으면 아무것도 하지 않고, 다를 때만 `accDoDefaultAction` 후 상태 비트(`STATE_SYSTEM_CHECKED`) 변화를 검증합니다.

### 3-B. 단일 선택 표 팝업 (`popup-row`)
- `확인` 버튼이 없고 내부에 `TableControl`(`데이터 패널` → `행 N` → `DataItemControl`)이 있으며 `취소` 버튼만 있는 단일 선택 팝업입니다.
- 일반 UIA `Invoke` / `SetFocus`는 아무 일도 하지 않으며, 물리 클릭은 화면에 보이는 행에만 동작합니다.
- `popup-row`는:
  1. `row_index` 힌트 또는 MSAA 전체 행 목록에서 `accValue`(`"코드;이름;"`)의 `;`로 나눈 칸 중 하나가 `value`와 정확히 일치하는 유일 행을 찾습니다(모호하거나 없으면 즉시 중단).
  2. 행의 MSAA `accDoDefaultAction`(`활성화`)으로 화면 밖 행도 현재 행으로 스크롤한 뒤 `confirm_delay_ms`(기본 200ms) 대기합니다.
  3. 활성 창이 AMIS 팝업 프로세스인지 확인한 후 `Enter`를 전송하고, 최대 2초 내에 팝업 창이 닫혔는지 검증합니다.
