# AMIS3 표(TableControl) 구조와 MSAA 고속 읽기

AMIS3의 데이터 그리드(`TableControl`)는 UIA만으로는 화면 밖 행과 추가 열이 누락되므로 **상위 컨테이너는 UIA, 내부 행·셀 읽기는 MSAA(`IAccessible`)** 하이브리드 방식을 사용합니다.

## 1. AMIS 표의 UI 트리 계층

```text
TableControl
├── ScrollBarControl               # 데이터량/창 크기에 따라 동적 생성·소멸 (인덱스 고정 금지!)
├── CustomControl (Name="헤더 패널")
└── CustomControl (Name="데이터 패널")
    ├── CustomControl (Name="행 1")         # MSAA role=ROW(28)
    │   ├── DataItemControl ("{컬럼0} row 0")  # MSAA role=CELL(29)
    │   ├── DataItemControl ("{컬럼1} row 0")
    │   └── ...
    ├── CustomControl (Name="행 2")
    └── ...
```

### 중요 함정 4가지
1. **`ScrollBarControl` 동적 생성**: `데이터 패널`의 자식 인덱스를 숫자로 고정하지 말고, 반드시 `CustomControl` + `Name == "데이터 패널"` 조건(Depth 1)으로 찾으세요.
2. **UIA는 보이는 구간만 노출**: 스크롤이 필요한 표에서 UIA는 화면에 보이는 10~30행과 일부 열만 나열합니다. 반면 **MSAA(`데이터 패널`의 `IAccessible`)는 화면 밖 행과 숨은 추가 열까지 전체를 노출**합니다.
3. **헤더 패널은 열 스키마와 다를 수 있음**: `헤더 패널`의 항목 수와 실제 데이터 열 수가 맞지 않는 화면이 많고, `헤더 패널`의 BoundingRectangle이 **첫 데이터 행과 같은 좌표**로 보고되는 화면도 있습니다. 따라서 `amis_ctl table-read`는 **셀이 있는 첫 MSAA 행의 `DataItem` Name에서 `" row {n}"` 접미사를 떼어 열 이름**으로 삼습니다.
4. **셀 없는 제목 줄(`accChildCount == 0`)**: 일부 표는 첫 행(`행 1`)이 제목 줄이라 셀이 0개입니다. `table-read`는 셀 없는 행을 데이터에서 제외하되 **원래 절대 MSAA 순번(`ordinal`)은 보존**합니다(예: 첫 데이터 행의 `ordinal = 1`).

## 2. 고속 행 단위 읽기 (`table-read`) 동작 원리
- AMIS 행(`CustomControl "행 n"`)은 UIA `ValuePattern`은 없지만, MSAA `accValue`가 **`"값0;값1;...;값N-1;"`** 형식으로 모든 셀 값을 `;`로 이어 반환합니다.
- `amis_ctl table-read`는:
  1. 각 행의 `accValue` 한 번으로 모든 셀을 고속 분할(`SplitRowValue`)합니다.
  2. 셀 값 자체에 `;`가 포함되어 조각 수가 `columns + 1`과 맞지 않거나 비어 있으면 **그 행만 자동으로 셀 단위 폴백**으로 읽습니다.
  3. 처음과 마지막 고속 행은 실제 셀 값과 재대조해 형식이 다르면 즉시 오류로 중단합니다.
  4. 읽기 중 `데이터 패널` 행 수·열 구조가 바뀌면 오류를 반환합니다.
- **주의**: `table-read`는 포커스 전환·스크롤·클립보드 복사를 전혀 수행하지 않는 순수 읽기 동작입니다.

## 3. COM 포인터 동일성 오탐 방지 및 `table-click-row`
- AMIS WinForms MSAA 프록시는 표/데이터 패널/행/셀을 새로 열거할 때마다 **다른 `IAccessible` `IUnknown` 포인터 주소**를 반환하는 경우가 있습니다(실제로는 같은 UI 요소임).
- 따라서:
  - 상위 컨테이너(`TableControl`, `데이터 패널`)는 UIA `CompareElements`로 동일성을 확인합니다.
  - 특정 행을 다시 클릭해야 할 때는 `table-read`가 함께 반환한 **절대 MSAA 순번(`ordinal`)** 과 **해당 행의 기대 열 값(`expected`)** 을 `table-click-row`에 넘겨, 순번과 열 값이 모두 일치할 때만 `accDoDefaultAction`으로 안전하게 선택합니다.
- **경량 로딩 대기 (`table-observe`)**: 조회 버튼 클릭 후 표 로딩 완료를 기다릴 때는 전체 `table-read` 대신 `table-observe`(`AmisSession.wait_table_change`)로 `rows` / `first_value` 변화만 가볍게 폴링하세요.
