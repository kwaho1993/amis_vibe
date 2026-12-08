# 도메인 레시피 제작·검증 SOP (`recipe-harness`)

반복되는 AMIS 화면 업무를 단순 1회성 클릭 시퀀스가 아니라 **인자화·검증 가능한 도메인 CLI 명령(`amis_rpa.py run <recipe>`)** 으로 승격하는 표준 절차입니다.

---

## 1. 표준 함수 계약 (`~/.amis_rpa/local/recipes/<name>.py`)

모든 재사용 레시피는 최상위 `run` 함수(필수)와 `post_check` 함수(상태 변경 레시피에 적극 권장)를 구현합니다.

```python
def run(amis, specimen_no: str, filter_flag: str = "Y"):
    """도메인 작업 본문: AmisSession(amis)과 파라미터를 받아 결과 JSON 직렬화 객체를 반환."""
    tbl_loc = ...  # Locator.screen(...).panel("aPanelControl1")...
    return amis.table_query(tbl_loc, where=[f"D={filter_flag}"], select=["검사코드", "D"])


def post_check(amis, result, specimen_no: str, filter_flag: str = "Y"):
    """선택적 사후 검증: 반환 딕셔너리의 ok(bool) 또는 bool이 verified 필드가 됨."""
    return {"ok": bool(result.get("ok")), "matched_rows": result.get("matched_rows", 0)}
```

- **PHI 하드코딩 금지**: `save_recipe` / `recipes validate`가 주민번호형 숫자 및 8자리 이상 숫자 리터럴(`check_no_phi_literals`)을 자동 차단합니다. 환자번호·검사코드·일자는 반드시 함수 인자로 받으세요.
- **동적 대기 + 상태 검증**: 상태 변경(조회 클릭·입력·저장) 뒤에는 고정 `time.sleep()` 대신 `wait_table_change()` / `table_observe()` / `read()`로 변화 완료를 검증한 뒤 결과를 반환하세요.

---

## 2. 5단계 제작 파이프라인

1. **Phase 1 — 환경·표면·기존 레시피 점검 (`preflight` / `surfaces` / `recipes` / `inbox`)**
   ```bash
   python "<skill_dir>/scripts/amis_rpa.py" preflight
   python "<skill_dir>/scripts/amis_rpa.py" surfaces
   python "<skill_dir>/scripts/amis_rpa.py" recipes list
   python "<skill_dir>/scripts/amis_rpa.py" inbox list
   ```
2. **Phase 2 — 화면 탐색 & 영구 Locator 승격 (`tree -i` → `locators promote` 또는 `interact`)**
   - `tree --screen-code <CODE> -i --max-depth 12 --max-nodes 600` (기본 컴팩트 요약 + `@sXXXX:eN` 발급 + 표 스키마 요약) 또는 플로팅 툴바(`interact --mode pick|sequence`)로 경로와 `item.pattern`을 확정합니다.
   - 탐색에서 확인한 Ref는 `locators promote @sXXXX:eN --verify --save <SCREEN> <NAME>`으로 즉시 영구 `Locator`(`aPanelControl*`/`데이터 패널` 앵커 포함)로 승격해 레시피와 분리합니다.
3. **Phase 3 — 레시피 작성 및 정적 검증 (`recipes validate`)**
   - `AmisSession` 기반 Python 함수를 작성하고 정적 검사를 통과시킵니다:
     ```bash
     python "<skill_dir>/scripts/amis_rpa.py" recipes validate path/to/recipe.py --write
     ```
4. **Phase 4 — Dry-Run·승인·사후 검증 (`run --dry-run` → `run`)**
   - 실행 전 바인딩 인자와 승인 필요 여부를 먼저 확인합니다(민감 문자열/대량 JSON은 `--args-stdin` 권장):
     ```bash
     python "<skill_dir>/scripts/amis_rpa.py" run <name> --dry-run
     ```
   - `read_only=False` 레시피는 `--approve` 없이 호출하면 코드 레벨 게이트(`approval_required`, 종료 코드 `3`)가 실행을 차단합니다. 반드시 사용자에게 `description`·`side_effects`·인자를 승인받은 뒤 `--approve`를 붙여 실행하고 응답의 `verified: true`를 확인하세요.
5. **Phase 5 — 자산화 (`save_recipe` + `recipes describe`)**
   - 검증을 통과하면 `param_specs`(타입/설명) 및 `side_effects`와 함께 저장해, 다음 세션에서 `recipes describe <name>`만 보고 1줄 명령으로 재실행할 수 있게 합니다.
