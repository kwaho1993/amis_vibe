# 기존 `AmisMacro.exe` (`.json` 매크로) 연동 안내

이미 **AMIS Macro GUI 에디터**(`AmisMacro.exe`)로 녹화·편집해 둔 `.json` 매크로 파일이 있다면, Python에서 직접 실행해 변수/표 결과를 받아 후처리할 수 있습니다.

## 언제 무엇을 쓸까?
- **새 화면 탐색, 실시간 진단, 유연한 Python 앱 개발**: `amis_ctl.exe` + `amis_rpa.py` (`AmisSession`) 사용
- **이미 검증된 `.json` 매크로 배치 실행·조합**: 기존 `AmisMacro.exe --run` CLI 프로토콜 사용

## `AmisMacro.exe --run` 호출 규약 요약
```bash
AmisMacro.exe --run <macro.json> --output <result.json> [--input <request.json>] [--stop-event <name>] [--parent-pid <pid>]
```
- **요청 JSON (`--input`)**: `'실행시 질문'` 변수의 이름 → 값(`text`, `array<text>`, `file/folder` 절대 경로)과 선택적 `outputs` 목록 전달
- **결과 JSON (`--output`)**: 성공 시 `variables` 객체에 `text`, `date`, `array`, `table`, `row`, `cell`, `file` 값 스냅샷 반환 (컨트롤 변수는 제외)
- **직렬화·권한**: `Local\AmisMacro.Run` 뮤텍스로 GUI 재생과 실행을 직렬화하며, AMIS와 같은 관리자 권한이 필요합니다.
- 기존 `AMISMacro/python/amis_macro.py` 모듈이 있는 환경에서는 `amis_macro.exe_path = r"...\AmisMacro.exe"` 지정 후 `amis_macro.run(macro_path, inputs, outputs=...)`로 바로 호출할 수 있습니다.
