# AMIS Apps 제작·공유 지침 (`app-design-guide`)

사용자가 반복 사용하던 레시피(`~/.amis_rpa/local/recipes/`)나 화면 동작을 **클릭 몇 번으로 쓰는 데스크톱 UI 기능 팩**으로 만들 때 이 지침을 따릅니다.

---

## 1. 아키텍처: 단일 App Host + 자체 완결 기능 팩

- **App Host (`~/.amis_rpa/local/app_host/`)**: Edge `--app` 로컬 WebView 기반 단일 데스크톱 런타임(`amis_app.py`)입니다. 바탕화면 바로가기(`AMIS Apps.lnk`)는 `pythonw.exe`로 콘솔 창 없이 이 호스트를 띄웁니다.
- **기능 팩 (`~/.amis_rpa/local/apps/<pack_id>/`)**:
  - `manifest.json`: 입력/설정 UI 스키마, 실행 버튼 라벨, `read_only`/`side_effects`, 결과 뷰 종류
  - `recipe.py`: 기존 `def run(amis, ...)` + 선택적 `def post_check(amis, result, ...)` 재사용
  - `locators.json`: 이 팩이 참조하는 화면 Locator 스냅샷(내보내기 시 자동 수집, 타 PC 이식 보장)
  - `custom_view.html`: (선택) 기본 4종 결과 뷰로 부족한 특수 화면일 때만 사용
- **개인 설정 분리 (`~/.amis_rpa/local/user_prefs.json`)**: 사용자가 바꾼 `settings` 값은 팩 폴더 밖에 저장되어 팩을 덮어써도 유지됩니다.

---

## 2. UI 단순화 & 최소 파라미터 원칙 (가장 중요)

1. **`inputs`는 0~2개로 최소화**: 실행할 때마다 매번 달라지는 핵심 입력만 메인 화면에 둡니다.
   - AMIS 화면에 이미 입력된 등록번호·상태를 그대로 쓰는 경우: `inputs: []` (입력칸 없이 버튼 1개로 즉시 실행).
   - "오늘 기준 최근 1개월" 같은 기간 조건: 시작일/종료일 `date` 2개를 만들지 말고, `recipe.py`에서 `date.today()` 기준으로 자동 계산하고 기간(`days`)은 `settings` 서랍에 기본값으로 숨기세요.
2. **자주 안 바꾸는 값은 `settings` (`⚙ 설정`) 서랍으로**: 슬립 기본값(`H20`), 조회 일수(`14`), 최대 행 수 등은 `settings`에 넣어 기본 화면을 깨끗하게 유지합니다.
3. **명확한 행동 라벨**: `action_label`은 `"실행"` 대신 `"H20 검체번호 조회"`처럼 무엇을 하는지 바로 알 수 있는 동사형으로 짓습니다.
4. **쓰기 작업 확인창**: `read_only: false`인 팩은 `side_effects`를 구체적으로 적어야 하며, 앱이 실행 전 확인 모달을 자동으로 띄웁니다.

---

## 3. `manifest.json` 스키마

```json
{
  "schema_version": 1,
  "id": "patient_specimens_by_slip",
  "name": "슬립별 검체번호 조회",
  "version": "1.0.0",
  "author": "진단면역",
  "description": "현재 등록번호를 유지한 채 지정 기간·슬립의 검체번호를 조회합니다.",
  "screen_codes": ["VSPSSLR200S"],
  "read_only": true,
  "side_effects": "",
  "action_label": "검체번호 조회",
  "inputs": [],
  "settings": [
    {"name": "slip_code", "label": "기본 슬립", "type": "text", "default": "H20"},
    {"name": "days", "label": "조회 기간(일)", "type": "int", "default": 14}
  ],
  "result_view": {
    "type": "copy_list",
    "items_field": "specimen_numbers",
    "summary_fields": [
      {"field": "row_count", "label": "조회 행"},
      {"field": "unique_specimen_count", "label": "검체 수"}
    ],
    "empty_text": "조회된 검체번호가 없습니다."
  }
}
```

- **지원 필드 타입 (`inputs` / `settings`)**: `"text"`, `"int"`, `"float"`, `"number"`, `"bool"`, `"select"` (`options: [{"value": ..., "label": ...}]`), `"date"`.
- **내장 결과 뷰 (`result_view.type`)**:
  - `copy_list`: 요약 KPI(`summary_fields`) + 문자열 목록(`items_field`) + 원클릭 개별/`전체 복사`.
  - `table`: `result`가 `{columns, rows}` 형식일 때 표 렌더링 + `표 복사(TSV)` + `CSV 저장`.
  - `cards`: `result` 키-값 요약 카드 그리드.
  - `json`: 구조화 JSON 보기 + 복사.
  - `custom`: `<iframe sandbox="allow-scripts">`로 `custom_view.html` 로드, 결과 도착 시 `window.addEventListener("message", ev => { if (ev.data?.type === "amis_result") ... })`로 데이터 수신.

---

## 4. 번들 공유 (`.amispack.zip`)

- **합치기 = 내보내기 + 가져오기**:
  - 앱 좌측 `내보내기`로 팩 1개 또는 여러 개를 묶어 `.amispack.zip` 파일로 저장하거나, CLI `amis_rpa.py app export <id...> -o shared.amispack.zip`을 실행합니다.
  - 받는 사람은 앱에 파일을 끌어다 놓거나 `+ 가져오기`(또는 `app import shared.amispack.zip --approve`)를 누르면 **PHI 리터럴·AST 정적 검사 + `read_only`/부작용 미리보기** 후 기존 앱 목록에 자동으로 합쳐집니다.
  - 동일 ID 충돌 시 **덮어쓰기(개인 설정 유지)** / **사본 저장(`_2`)** / **건너뛰기**를 고를 수 있습니다.
