# amis_vibe (`amis_vibe`)

AMIS3 Windows UI 자동화·RPA 스크립트 개발·경량 앱 제작·실시간 화면 구조 탐색/진단을 위한 코딩 에이전트 스킬 패키지입니다.  
네이티브 C++ UIA+MSAA 헤드리스 컨트롤러(`amis_ctl.exe`)와 표준 라이브러리 Python 래퍼(`amis_rpa.py`)가 포함되어 있어 **추가 빌드나 Python 서드파티 설치 없이** 등록 즉시 사용할 수 있습니다.

## 프롬프트만으로 스킬 등록하기

코딩 에이전트(Antigravity, Claude Code, Codex 등)에게 아래처럼 요청하면 자동으로 등록할 수 있습니다.

> `"https://github.com/kwaho1993/amis_vibe.git 스킬 등록해줘"`

### CLI / 수동 설치 방법

- **`npx skills` 사용 (범용)**:
  ```bash
  npx skills add kwaho1993/amis_vibe
  ```
- **수동 복사 (Antigravity / Claude Code / Codex)**:
  1. 이 저장소를 클론하거나 다운로드합니다.
  2. `skills/amis_vibe/` 폴더 전체(내부 `scripts/bin/amis_ctl.exe` 포함)를 아래 위치에 복사합니다.
     - 워크스페이스 전용: `<project>/.agents/skills/amis_vibe/`
     - PC 전역(Antigravity): `~/.gemini/config/skills/amis_vibe/`

## 실행 전제 조건

- **OS**: Windows x64 (`amis_ctl.exe` 실행)
- **Python**: Python 3.8 이상 (표준 라이브러리만 사용, `Table.to_dataframe()` 사용 시에만 `pandas` 선택 설치)
- **권한(UIPI) & 데스크톱**: AMIS3가 관리자 권한으로 실행 중이면 터미널/에이전트/Python 프로세스도 **관리자 권한**이어야 하며, 격리된 샌드박스 데스크톱(`exebox-...`)이 아닌 **기본 데스크톱(`WinSta0\Default`)** 에서 실행되어야 AMIS3 창이 보입니다.

## 빠른 시작 (Python 앱 / 스크립트)

```python
from amis_rpa import AmisSession, Locator

with AmisSession(raw_values=True) as amis:
    st = amis.status()
    if st.amis_running and not st.pending_message_box:
        tbl_loc = (
            Locator.screen("SCREEN_CODE")
            .panel("aPanelControl1")
            .depth(2, control_type="TableControl")
        )
        table = amis.table_read(tbl_loc)
        print(f"columns={table.columns}, rows={table.total_row_count}")
```

## 핵심 안전장치

1. **환자정보(PHI) 보호 기본 ON & 표 생략 트리·1회 표 조회(`table-query`)**: `tree` 탐색(`max_depth<=12`, `max_nodes<=600`)은 `TableControl` 하위를 자동 생략하고 `pattern`·열 요약만 추출하며, 조건별 표 조회가 필요할 때는 `amis_rpa.py table-query --where "D=Y" --select "검사코드,D"` (또는 `amis_ctl.exe table-read --unredact-columns`)로 표를 한 번에 읽어 필터링합니다(`환자명`·`등록번호`·주민번호 패턴은 자동 차단).
2. **예상치 못한 팝업·모호한 대상 즉시 중단**: `AMessageBox`가 열려 있거나 탐색 후보가 2개 이상이면 임의로 선택하지 않고 즉시 오류(`unexpected_message_box`, `ambiguous_target`)로 중단합니다.
3. **상태 변경 전 확인 및 도메인 레시피 CLI 승격**: `amis_rpa.py preflight`로 환경을 점검하고, 검증된 업무 스크립트는 `~/.amis_rpa/local/recipes/`에 저장해 `amis_rpa.py run <recipe> --arg ...`로 재사용합니다. `read_only=False` 레시피는 `--approve` 없이는 실행이 차단되며 `def post_check` 사후 검증을 지원합니다.
4. **시각적 양방향 협업 & 자동 패턴 판정 (`interact` / `pick` / `highlight`)**:
   - **상주 플로팅 툴바 (`amis_bridge.py` + `amis_rpa.py interact`)**: 평소 작은 알약 바로 떠 있다가 에이전트의 선택/승인/시퀀스 녹화 요청 시 펼쳐져 마우스 클릭, 라이브 번호 테두리(`요소1`, `요소2`...), AMIS 특이 패턴 자동 판정 배지(표/드롭다운 3패턴/소유 팝업 등), 마스킹 키 입력 파라미터 지정, 추가 설명(`note`) 전달, 선제 캡처(`inbox`), 원클릭 긴급중지(`stop`)를 지원합니다.
   - `amis_ctl.exe pick` (`--multi` 지원): 클릭을 가로채 실제 AMIS를 건드리지 않고 우하단 `녹화중` 토스트와 함께 클릭한 요소의 안정적 `Locator`를 에이전트에 전달합니다 (`ESC`로 녹화 중단).
   - `amis_ctl.exe highlight` / `highlight-clear`: 에이전트가 여러 후보 컨트롤에 빨강/파랑/초록 테두리를 화면 위에 표시해 사용자에게 어느 요소인지 되묻고 바로 지울 수 있습니다.
