# 로컬 경로·레시피 캐시(`~/.amis_rpa/local/`)와 허용 범위 확장 규약

성공한 화면 경로(`Locator`)와 재사용 스크립트를 사용자 공용 로컬 폴더에 축적해, 다른 프로젝트나 다음 대화에서도 AMIS 트리를 처음부터 다시 탐색하지 않고 빠르게 재사용합니다.

## 1. 폴더 구조
기본 위치: `~/.amis_rpa/local/` (`AMIS_RPA_LOCAL_DIR` 환경변수로 변경 가능)

```text
~/.amis_rpa/local/
├── locators/
│   └── <SCREEN_CODE>.json   # 화면별 검증된 탐색 사슬(Locator) 모음
├── recipes/
│   ├── index.json           # 레시피 메타데이터 (screen_codes, read_only, params, verified_at). screen_codes는 실행 전 `ensure_screens` 대상
│   └── <recipe_name>.py     # 파라미터화된 재사용 Python 함수/스크립트
└── scratch/                 # 일회성 진단/테스트용 임시 스크립트
```

- Git 저장소 바깥의 로컬 사용자 홈 디렉터리에 두므로 프로젝트 Git 커밋이 오염되지 않습니다.

## 2. 저장 규칙 (자동 저장 vs 승인 저장)

| 대상 | 저장 조건 | 비고 |
| --- | --- | --- |
| **Locator (`save_locator`)** | 탐색/읽기 검증 성공 시 **자동 저장** | UI 구조 경로만 담으며 PHI 없음 |
| **읽기 전용 레시피 (`read_only=True`)** | 실행 검증 성공 시 **자동 저장** | `RecipeStore.save_recipe`가 PHI 리터럴 검사 수행 |
| **상태 변경 레시피 (`read_only=False`)** | **사용자 확인 후 저장** | 클릭·입력·선택·저장 포함 스크립트 |

## 3. 도메인 레시피 계약 (`def run` / `def post_check`) & 실행 게이트
- 저장하는 재사용 레시피는 `def run(amis, **params)` 및(상태 변경 시 권장) `def post_check(amis, result, **params)` 계약을 따르면 `amis_rpa.py run <name>`으로 바로 실행할 수 있습니다(상세 SOP: [recipe-harness.md](./recipe-harness.md)).
- 상태 변경 레시피는 **저장할 때** 사용자 확인을 받습니다. 저장된 레시피는 사용자가 승인한 동작으로 보고 `amis_rpa.py run`에 `--approve` 없이 실행합니다.

## 4. PHI 파라미터화 필수 규칙
- 재사용 레시피에는 **환자 등록번호, 주민등록번호, 이름, 특정 일자 등 개인정보/식별자를 절대 하드코딩하지 마세요.**
- 모든 입력값은 함수 인자 또는 `argparse` CLI 인자로 받아야 합니다.
- `RecipeStore.save_recipe()`는 `check_no_phi_literals()`로 주민번호형 숫자나 8자리 이상 숫자 문자열 리터럴을 탐지하면 `PhiLiteralError`로 저장을 차단합니다.

## 4. 대화 중 허용 범위 확장 처리
1. 기본 원칙은 **읽기 자유 / 쓰기 확인**입니다.
2. 사용자가 대화 중에 명시적으로 허용 범위를 넓힌 경우(예: *"이 화면 조회까지는 확인 없이 실행해도 돼"*, *"방금 검증된 레시피는 이 세션에서 바로 실행해"*):
   - 합의된 **화면코드·동작/레시피 이름** 범위 내에서만 추가 확인을 생략하고 실행합니다.
   - 합의 범위 밖의 동작(예: 입력, 저장, 전송, 다른 화면 조작)이나 예상치 못한 `AMessageBox`가 나타나면 즉시 멈추고 다시 승인을 요청합니다.
3. 필요 시 `recipes/index.json`의 `description`에 해당 레시피의 주의사항(사전 조건, 부작용 등)을 명확히 기록해 다음 세션에서도 안전하게 판단할 수 있게 합니다.
