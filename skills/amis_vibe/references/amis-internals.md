# AMIS3 UI 내부 구조와 탐색 원칙

AMIS3(WinForms + MSAA 프록시 기반)를 UI Automation으로 안정적으로 제어하기 위해 실환경에서 확인된 핵심 사실과 함정을 정리한 문서입니다.

## 1. UIA Raw View 통일
- AMIS3의 UI 트리는 반드시 **Raw View**(`RawViewWalker`) 기준으로 탐색해야 합니다.
- Control View나 Content View를 섞으면 같은 0 기반 형제 순번(`path`)이 전혀 다른 컨트롤을 가리킬 수 있습니다.

## 2. 비영속 ID와 가변 루트 인덱스
- **`AutomationId` / `RuntimeId` 저장 금지**: 하위 컨트롤의 `AutomationId`와 `RuntimeId`는 AMIS 재시작마다 바뀝니다. 영구 경로로 사용하지 마세요.
- **루트 아래 작업 창 순번 금지**: 작업 창(`WindowControl`, 예: `환자별 작업현황[VSPSSLR200S]`)은 열린 순서에 따라 AMIS 루트 아래 형제 인덱스가 바뀝니다.
- **기준 화면 규칙**:
  - AMIS 루트는 제목에 `AMIS3` 또는 `LoginForm`이 포함된 최상위 창입니다.
  - 작업 창은 AMIS 루트 아래 **깊이 2**에서 찾습니다.
  - 제목 끝의 `[화면코드]`(예: `VSPSSLR200S`)로 식별하고, 코드가 없는 창만 전체 제목 완전 일치로 찾습니다.
  - `Smart Toolbar` 등 작업 창 바깥의 공통 UI는 `scope: "root"`를 사용합니다.

## 3. 자동 패널 앵커 (`aPanelControl*` · `데이터 패널`)
- 데이터 행 선택, 라디오 버튼, 분할 패널 등 화면 상태에 따라 중간 형제 인덱스가 밀릴 수 있습니다.
- `PaneControl` 중 이름이 `aPanelControl{숫자}`인 컨테이너와 `TableControl` 아래 `CustomControl` 중 이름이 정확히 `데이터 패널`인 요소는 **직계 부모 아래 UIA Type+Name 완전 일치(Depth 1)** 앵커로 잡으면 순번 밀림에 매우 강합니다.

## 4. UIPI 권한 (관리자 권한) 및 데스크톱 격리
- AMIS3가 관리자 권한(Elevated)으로 실행 중이면 `amis_ctl.exe` 및 호출 Python 프로세스도 **관리자 권한**이어야 UIA 접근과 `SendInput` 키/마우스 입력이 동작합니다. 일반 권한에서 접근하면 `access_denied`(종료 코드 6)로 차단됩니다.
- **관리자 bridge 경유**: 에이전트를 일반 권한으로 둔 채 쓰려면 `amis_bridge.py`를 관리자로 한 번 띄우고(`context`/`bridge start`가 자동으로 수행, UAC 1회) 명령을 127.0.0.1 HTTP로 중계합니다. 로컬 HTTP는 UIPI 대상이 아닙니다. 관리자 권한은 bridge 프로세스만 가지며, 중계는 허용된 `amis_ctl` 명령으로 제한됩니다.
- **남는 위험**: bridge 스크립트와 `amis_ctl.exe`가 사용자 쓰기 가능 폴더에 있으면, 일반 권한 악성코드가 파일을 바꿔 다음 관리자 실행 때 관리자로 실행될 수 있습니다. 관리자 터미널에서 같은 스크립트를 실행하는 것과 같은 수준의 위험입니다.
- **샌드박스 데스크톱 격리 주의**: 에이전트가 Windows 샌드박스(예: `WinSta0\exebox-...`) 안에서 명령을 실행하면 `WinSta0\Default`에 있는 실제 AMIS3 창이 `EnumWindows` / UIA에 전혀 보이지 않습니다(`amis_ctl status`에서 `desktop_is_default: false`, `amis_process_running: true`, `amis_running: false`로 진단됨). 이 경우 샌드박스 밖의 호스트 관리자 권한 환경에서 실행해야 합니다.
- 참고: `WindowInteractionState == 0`을 "다른 마스크에 있음"으로 오해석하지 마세요. 창 열기는 `Ctrl+Space` → `globalSearchPanelControl`의 세 번째 `EditControl`에 화면코드 입력 + `Enter` 흐름을 사용합니다.

## 5. `AMessageBox` 처리 규칙
- AMIS 루트 아래 Raw View **깊이 2**에서 Name 또는 ClassName에 `AMessageBox`가 포함되고 `IsOffscreen=false`, `IsEnabled=true`인 요소를 메시지 창으로 감지합니다.
- `open-window` 중 `"다른 마스크에 존재합니다"`는 `"가져오기"` 버튼으로 자동 전환하며, `"권한이 없습니다"`는 즉시 중단합니다.
- 일반 상태 변경(`click`, `input`, `dropdown`, `popup-*`, `table-click-row`) 전에는 예상치 못한 `AMessageBox`가 있으면 즉시 `unexpected_message_box` 오류로 중단합니다.

## 6. 알려진 클라이언트 함정과 한계
- **PowerShell `System.Windows.Automation` 금지**: 같은 AMIS 창을 PowerShell 매니지드 UIA 클라이언트로 읽으면 WinForms 요소 대신 단순 `Pane`(자식 없음)으로 잘못 보이는 경우가 확인되었습니다. 구조 탐색은 반드시 네이티브 `CUIAutomation8` 기반인 `amis_ctl.exe`로 수행하세요.
- **직접 그린 Pane 한계**: 일부 문서 보기 `PaneControl`(예: `VMCMRDR004S`의 본문 영역 등)은 UIA `ValuePattern`/`TextPattern`은 물론 MSAA `accValue`/`accName`/자식도 모두 비어 있는 직접 그리기(owner-drawn) 컨트롤입니다. 이런 경우 빈 문자열을 정상 본문으로 오인하지 말고 클립보드 복사 기능 유무 등 별도 확인이 필요합니다.
- **유일성 원칙**: 탐색 후보가 2개 이상(`ambiguous_target`)일 때 첫 번째 후보를 임의로 선택하지 마세요. 중간 패널 앵커나 `Name`/`ControlType` 조건을 보강해 정확히 1개가 되게 좁혀야 합니다.
