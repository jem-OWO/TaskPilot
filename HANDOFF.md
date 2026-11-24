# TaskPilot 개발 인수인계 문서

> 마지막 갱신: 2026-11-24
> 기준 브랜치: `main`

## 문서 사용 규칙

- 새로운 개발 세션을 시작할 때 이 문서를 먼저 읽고 현재 프로젝트 상태를 파악한다.
- 실제 코드와 Git 이력을 기준으로 문서 내용이 여전히 유효한지 확인한다.
- 작업을 완료할 때마다 구현 내용, 테스트 결과, 미해결 문제, 다음 작업을 갱신한다.
- 확인되지 않은 사항은 완료된 것으로 기록하지 않는다.
- API 키, 비밀번호 등 민감한 정보는 문서에 기록하지 않는다.

---

## 현재 개발 진행 상황

## TaskPilot 분석 보고: 현재 진행 상황과 다음 작업

> 최초 분석 시점에는 옛 `response_mime_type` 형식이 문제였으나 이후 수정했습니다(아래 3번 및 "최근 작업 기록" 참고).

### 최근 작업 기록 (2026-11-24): Gemini Interactions API 스트리밍(`stream=True`) 전환

실제 Gemini API 호출 `0`회, `.env`·`app.py`·DB·프런트엔드·모델·JSON Schema·프롬프트·`store`·45초 전체 예산·재시도/Fallback 정책 무변경.

1. **구현·수정한 내용**:
   - **`services/gemini_service.py` 스트리밍 전환**: `_AsyncSdkCaller.call()`에서 `client.aio.interactions.create(..., stream=True)`를 호출하고 `_consume_interaction_stream()`으로 SSE 이벤트를 소비합니다.
   - **SSE 이벤트 처리 및 검증**: `step.start`/`step.delta`/`step.stop`의 step `index`와 `type`을 추적해 **`model_output` step의 `delta.type == "text"`만 순서대로 누적**합니다(`thought`, `thought_summary`, 기타 step 제외). `interaction.completed` 수신 시 `status == "requires_continuation"`은 SDK 자동 이어받기 중간 hop으로 처리해 계속 누적하고, 최종 `status == "completed"` 확인 후에만 기존 `parse_and_validate_result()`로 JSON 파싱·스키마 검증을 수행합니다. 완료 이벤트 누락, `failed`/`incomplete`/`cancelled` 상태, 잘못된 이벤트 순서, 빈 텍스트 델타는 `GeminiResponseError`로 차단합니다.
   - **`error` 이벤트 매핑**: `_StreamErrorEventException`을 통해 SSE `error` 이벤트의 `code`(`resource_exhausted`→429, `unavailable`→503, `gateway_timeout`→504, `invalid_argument`→400 등)를 기존 예외 분류·재시도/Fallback 정책에 그대로 연결했습니다.
   - **자원 정리·예산 유지**: `_AsyncSdkCaller.call()`의 `try/finally`에서 `_close_stream_safely()`로 `await stream.close()`를 보장하며(종료 오류가 원래 예외를 덮어쓰지 않음), 기존 `GEMINI_TIMEOUT_SECONDS = 40`, `GEMINI_CONNECT_TIMEOUT_SECONDS = 5`, `41초` 개별 하드 제한, `45초` 전체 `Deadline`이 스트림 생성·이벤트 소비·JSON 검증 전체를 감쌉니다.
   - **진단 로그 보강**: `gemini_api_call`에 민감 정보 없이 `stream_used`, `first_event_ms`, `stream_completed_ms`, `text_delta_count`, `completed_event_received` 메타데이터를 추가했습니다.
2. **변경된 파일과 역할**:
   - `services/gemini_service.py`: `stream=True` 호출, `_consume_interaction_stream()`, `_close_stream_safely()`, `_StreamErrorEventException`, `_StreamMetrics` 추가 및 진단 로그 연동
   - `tests/support.py`: `FakeAsyncStream`, `fake_sse_events()`, `fake_async_stream()` 헬퍼 추가
   - `tests/gemini_local_server.py`: `stream=True` 요청 시 `text/event-stream` SSE 응답(`ok`, `slow_ok`, `drip`, `sse_thought`, `sse_error`, `sse_incomplete`, `sse_no_completed`) 및 `stream_flags` 추적 추가
   - `tests/test_gemini_service.py`: 스트리밍 mock 갱신 및 `test_23_streaming_events_edge_cases_logging_and_cleanup` 추가
   - `tests/test_gemini_deadline.py`: 스트리밍 mock 갱신 및 `test_20`/`test_21`(로컬 SSE 서버 정상·오류·미완료), `ClientLifecycleTest.test_05`(41초 하드 컷·45초 예산 취소 시 `stream.close()` 및 예외 보존) 추가
   - `tests/test_gemini_sdk_contract.py`: `SdkStreamingContractTest` 2건 추가(`AsyncStream` SSE `thought`/텍스트 델타/완료 및 `error` 이벤트 파싱 계약 고정)
   - `tests/test_task_create_flow.py`, `tests/test_task_create_edge_cases.py`: `_make_fake_interaction()`을 `fake_async_stream()` 반환으로 갱신
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest discover -s tests` (샌드박스 외부 실행): **`Ran 210 tests in 145.600s` `OK`** (실패 0건, 건너뜀 0건; 첫 전체 실행에서는 기존 기준선 Windows 시계 해상도 의존성 테스트 `DeadlineClockTest.test_01` 1건이 `0.009s` 오차로 실패했으나 재실행에서 210건 전원 통과)
   - `git diff --check`: 오류 없음(종료 코드 `0`)
4. **현재 확인된 문제와 미확인·남은 위험**:
   - 실제 Gemini Live API(`gemini-3.5-flash-lite`) 및 Railway 배포 환경에서의 실제 SSE 응답 타이밍(`first_event_ms`, `stream_completed_ms`, `text_delta_count`)은 이번 작업에서 실호출 없이 Mock/로컬 서버로만 검증했습니다.
   - 실제 서버가 `interaction.created` 이후 첫 `step.delta`까지 40초 이상 아무 이벤트도 보내지 않으면 `ReadTimeout`이 여전히 발생할 수 있으며, 전체 스트림이 41초/45초를 넘기면 기존 정책대로 `read_timeout` 또는 `budget_exceeded`로 종료됩니다.
   - `scripts/benchmark_models.py`는 기존 동기 `client.interactions.create()` 경로를 유지했습니다(이번 운영 경로 전환 범위 밖).
5. **다음 작업에서 진행할 항목**:
   - Railway 재배포 후 실제 공지 분석 요청에서 `gemini_api_call`의 `stream_used=True`, `first_event_ms`, `stream_completed_ms`, `text_delta_count`, `completed_event_received` 로그 및 AI Studio Logs 대조 확인.

### 최근 작업 기록 (2026-11-24): Gemini `read` timeout 상향 (`30초 → 40초`, 전체 45초 예산 및 정책 유지)

실제 Gemini API 호출 `0`회, `.env`·`app.py`·DB·프런트엔드(`task_form.js`)·재시도/Fallback 정책 무변경.

1. **변경 이유 및 수정 내용**:
   - **원인·배경**: Railway 배포 환경(`gthread`, workers 1, threads 4, Gunicorn `--timeout 60`)에서 `gemini-3.5-flash-lite` 호출 시 약 `30.3초` 시점에 `APITimeoutError`(`cause_exception=ReadTimeout`, `attempt_limit_s=31.0`, `retry_decision=read_timeout_blocked`)가 발생했으나 같은 시각 AI Studio Logs에는 `completed, HTTP 200 OK`로 기록되었습니다. 기존 파일럿에서도 `35~45초`대 정상 응답이 관측되어, HTTPX `read` 상한(`30초`)이 정상 완료 직전의 응답을 먼저 끊는 것으로 진단되었습니다.
   - **서비스 변경 (`services/gemini_service.py`)**: `GEMINI_TIMEOUT_SECONDS`만 `30` → `40`으로 변경(및 `analyze_notice` docstring 문구 `30초` → `40초` 동기화). `GEMINI_CONNECT_TIMEOUT_SECONDS = 5`, `GEMINI_REQUEST_BUDGET_SECONDS = 45.0`, `GEMINI_ATTEMPT_HARD_LIMIT_GRACE_SECONDS = 1.0`, `GEMINI_MIN_ATTEMPT_REMAINING_SECONDS = 10.0`, `ReadTimeout` 재시도·Fallback 차단 정책은 모두 유지했습니다.
   - **동작·우선순위 검증**: 1차 시도는 `read=40.0초`, 개별 하드 컷 `_attempt_hard_limit(45.0) = 41.0초`(41초 < 45초)로 동작하며, `40초 ReadTimeout` 발생 시 `GeminiTimeoutError`(`code="read_timeout"`, `read_timeout_blocked`)로 분류되고 `45초` 백스톱 만료 시에만 `GeminiBudgetExceededError`(`code="budget_exceeded"`)로 분류됩니다. 잔여 예산이 `41.0초` 이하인 2차 재시도 진입 시에는 `attempt_limit_s=none`으로 45초 전체 예산이 우선합니다. 프런트엔드(`static/js/task_form.js`)의 `"최대 약 45초"` / `"최대 45초 안에 종료"` 안내와 모순이 없습니다.
2. **변경된 파일과 역할**:
   - `services/gemini_service.py`: `GEMINI_TIMEOUT_SECONDS = 40` 변경 및 `analyze_notice` docstring 반영
   - `tests/test_gemini_deadline.py`: 상수·하드 컷 `41.0초` 기대값 갱신 및 `test_04_read_timeout_at_40s_remains_blocked_and_classified_with_41s_hard_limit` 추가
   - `tests/test_gemini_sdk_contract.py`: `test_07_production_http_options_preserve_5s_connect_and_40s_read` 추가(`(5.0, 40.0, 40.0, 40.0)`, `max_retries=0`, `timeout_ms=None` SDK 계약 고정)
   - `tests/test_gemini_service.py`: `_attempt_hard_limit` 및 로그 `attempt_limit_s=41.0` 기대값 갱신
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest tests.test_gemini_deadline tests.test_gemini_sdk_contract tests.test_gemini_service -v` (샌드박스 외부 실행): **`Ran 95 tests in 75.244s` `OK`**
   - `.venv\Scripts\python.exe -m unittest discover -s tests` (샌드박스 외부 실행): **`Ran 204 tests in 154.811s` `OK`**
4. **현재 확인된 문제와 제한·남은 위험**:
   - **재시도·Fallback 잔여 예산 제약**: 전체 예산 `45초`와 최소 잔여 예산 `10.0초`가 유지되므로, 1차 시도가 `35초` 이상 소요된 뒤 `HTTP 5xx` 등으로 실패하면 잔여 예산 부족(`budget_exhausted`)으로 같은 모델 재시도나 Fallback이 시작되지 않습니다.
   - **40초/45초 초과 응답**: 모델 응답이 `40초`(드립 응답은 `41초`) 또는 전체 `45초`(클라이언트 생성 지연 포함)를 넘기면 여전히 `ReadTimeout` 또는 `budget_exceeded`로 실패합니다.
   - **미확인 사항**: 실제 Gemini Live API 호출 및 Railway 배포 환경 재테스트는 수행하지 않았습니다.
5. **다음 작업에서 진행할 항목**:
   - Railway 재배포 후 실제 공지 분석 요청에서 31~40초 구간 응답이 정상 완료되는지 모니터링(`gemini_api_call` 로그 및 AI Studio Logs 대조).

### 최근 작업 기록 (2026-11-24): SQLite `DATABASE_PATH` 환경변수 지원 (`app.py`·`.env`·DB 파일 미변경)

실제 Gemini API 호출 `0`회, 기존 `database.db` 및 `.env`·`app.py`·Railway 설정 무변경.

1. **구현·수정한 내용**:
   - `db.py`에 `DEFAULT_DATABASE_PATH = BASE_DIR / "database.db"`, `_read_env_database_path()`, `get_database_path()`, `_ensure_parent_directory()`를 추가했습니다.
   - 경로 결정 우선순위를 `(1) 명시적 db_path 인자 → (2) 비어 있지 않은 DATABASE_PATH 환경변수 → (3) 테스트 격리 등에서 재지정된 db.DATABASE_PATH → (4) BASE_DIR / "database.db"` 순으로 정리해, `app.py`의 `load_dotenv()` 이후 `init_db()` 호출과 기존 `IsolatedDbTestCase`가 모두 충돌 없이 동작하도록 했습니다.
   - `DATABASE_PATH` 환경변수가 없거나 빈 문자열·공백이면 기존 기본 경로(`BASE_DIR / "database.db"`)를 그대로 사용합니다.
   - `get_db_connection()`에서 `sqlite3.connect()` 직전에 `_ensure_parent_directory()`를 호출하여 존재하지 않는 상위 디렉터리를 자동 생성(`mkdir(parents=True, exist_ok=True)`)하며, 모듈 `import db`만으로는 디렉터리나 DB 파일을 생성하지 않습니다.
   - `tests/support.py`의 부트스트랩 및 `IsolatedDbTestCase`가 `os.environ["DATABASE_PATH"]`까지 함께 격리·복원하도록 보강하고, `tests/test_checklist_api.py`에 `DatabasePathConfigTest`(6개)를 추가했습니다.
2. **변경된 파일과 역할**:
   - `db.py`: `DATABASE_PATH` 환경변수 해석, 경로 우선순위 결정(`get_database_path`), 연결 시 상위 디렉터리 자동 생성(`_ensure_parent_directory`)
   - `tests/support.py`: 부트스트랩(`app` import) 및 `IsolatedDbTestCase` 실행 중 외부 `DATABASE_PATH` 환경변수 격리·복원
   - `tests/test_checklist_api.py`: `DatabasePathConfigTest` 6개 단위 테스트 추가(기본 경로, 환경변수 경로 CRUD, 빈/공백 환경변수, import 시 미생성 및 연결 시 상위 디렉터리 생성, `db_path` 인자 우선, 테스트 간 환경변수 무오염)
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest tests.test_checklist_api -v`: **`Ran 20 tests` `OK`** (1.171s; 기존 14 + 신규 6)
   - `.venv\Scripts\python.exe -m unittest discover -s tests`: **`Ran 202 tests in 138.256s` `OK`** (Windows 샌드박스 내 루프백 소켓 제약으로 `test_gemini_deadline`이 대기하는 문제가 있어 샌드박스 외부에서 전체 실행)
4. **현재 확인된 문제와 미해결 사항**:
   - 로컬 테스트 환경 검증만 완료되었으며, 실제 Railway Persistent Volume(`/app/data/database.db`) 마운트·재시작 시 파일 영속성은 아직 배포 환경에서 확인하지 못했습니다.
5. **다음 작업에서 진행할 항목**:
   - Railway 배포 설정 시 Persistent Volume 마운트 경로에 맞춰 `DATABASE_PATH=/app/data/database.db` 환경변수 지정 및 재배포 후 데이터 유지 확인.

### 최근 작업 기록 (2026-11-24): 프런트엔드 Gemini 분석 취소 UI (서비스 계층·`app.py`·DB·`.env` 미변경)

실제 Gemini API 호출 `0`회(`api.analyzeNotice`/`fetch`는 테스트에서 가짜로 대체). `services/gemini_service.py`, `app.py`, 프롬프트·Schema, DB, `.env`, API 응답 계약은 이번 작업에서 수정하지 않았습니다(작업 트리의 해당 파일 diff는 이전 서비스 계층 작업분입니다).

1. **구현·수정한 내용**:
   - **진행 안내**: 요청 시작 직후 / 10초 / 30초 3단계 안내(`#analyze-progress`, `role="status"` `aria-live="polite"` `aria-atomic`, `data-stage` = `start`/`slow`/`long`). 단계는 요청 시작 시각(`performance.now`) 대비 **경과 시간**으로 결정하고 다음 단계 타이머 1개만 예약하므로 타이머가 늦게 실행돼도(백그라운드 탭 등) 올바른 단계가 표시됩니다. 기존 `AI 분석 중...` 버튼 문구는 유지했고 분석 중 버튼에 회전 표시(`prefers-reduced-motion`이면 정지)를 추가했습니다.
   - **취소 버튼**(`#analyze-cancel-btn`): 분석 중에만 표시. `AbortController`를 요청마다 생성해 `api.analyzeNotice(rawNotice, { signal })`로 전달하고, 취소 시 시퀀스 증가 → 소유권 해제 → 타이머·진행 안내 정리 → `abort()` 순으로 즉시 UI를 복원합니다. 취소 안내(`alert-info`)는 요청된 문구("화면에서의 대기만 취소했습니다. 이미 전송된 요청은 서버에서 최대 45초 안에 종료되며, 그동안 다시 분석하면 API 사용량이 늘 수 있습니다.")를 그대로 사용합니다.
   - **`AbortError` 구분**: `api.js`가 취소를 `ApiError`(네트워크 오류)와 구분되는 `AbortError`(`aborted=true`)로 던지고 `api.isAbortError(e)`를 제공합니다(fetch 중·본문 수신 중 취소 모두). `task_form.js`는 이를 오류로 표시하지 않습니다. signal 없이 호출하면 fetch 옵션 모양은 이전과 같습니다.
   - **경쟁 상태**: `activeAnalysis`(요청 id·controller·시작 시각·진행 타이머) 소유권 객체를 도입해 응답·`catch`·`finally`가 `isCurrentAnalysis()`일 때만 UI를 바꿉니다. 이전 코드는 시퀀스 불일치와 원문 변경을 한 조건으로 묶어 취소·대체된 요청에도 "원문이 변경되어…" 경고를 띄웠으나, 이제 시퀀스 불일치(취소·대체)는 조용히 폐기하고 **유효한 요청에서 원문이 바뀐 경우에만** 경고합니다.
   - **재분석 제한**: 취소 후 3초간 분석 버튼을 `aria-disabled`(+문구 "잠시 후 다시 분석 가능")로 제한하고 클릭을 무시합니다. `disabled`가 아닌 `aria-disabled`를 써서 키보드 포커스를 유지하며, 취소/완료 시 취소 버튼에 있던 포커스는 분석 버튼으로 옮깁니다. **UI 클릭만 제어**하며 서버에서 실행 중인 이전 요청을 종료하거나 중복 API 호출을 막지 않습니다. 과제 등록 버튼은 제한하지 않습니다.
   - `setSubmitting`/`setAnalyzing`의 버튼 상태 갱신을 `syncBusyState()`로 통합(제출 중 라벨 `등록 완료!`가 재분석 제한 종료로 덮어써지지 않도록 라벨은 `setSubmitting`에만 둠).
2. **변경된 파일과 역할**:
   - `static/js/api.js`: `signal` 전달, `isAbortError`/`createAbortError`, `analyzeNotice(rawNotice, options)`
   - `static/js/task_form.js`: 진행 단계, 취소, 재분석 제한, `activeAnalysis` 소유권, `syncBusyState`
   - `templates/task_form.html`: `#analyze-cancel-btn`(초기 `hidden`), `#analyze-progress`(항상 DOM에 존재하는 라이브 영역), `.analyze-btn-group`
   - `static/css/pages.css`: `.alert-info`, 분석 중 스피너, 버튼 그룹, 진행 안내(30초는 경고색), 모바일(<=480px) 세로 배치
   - 신규 `tests/test_task_form_analyze_cancel.py`: 7개(아래 3번)
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest discover -s tests`: **`Ran 196 tests` `OK`** (약 137초; 기존 189 + 신규 7)
   - 신규 7개: 마크업 1, 진행 안내 0/10/30초·타이머 정리 5시나리오, 취소·AbortController·AbortError 오류 미표시 4, 3초 제한·포커스 4, 요청 경쟁(취소 후 새 요청, 이전 응답/`finally`, 이전 진행 타이머, 원문 변경, 취소·완료 겹침 2방향, 이중 취소) 8, 모바일 390px·접근성 3, `api.js` signal/AbortError 7. 10초·30초·3초는 가짜 시계(`performance.now`·1000ms 이상 `setTimeout` 대체)로 실시간 대기 없이 검증합니다.
   - **변이 검사**: 소스를 임시로 망가뜨려(무조건 finally 정리, `abort()` 제거, 쿨다운 1초, 무효 요청에 원문 변경 경고, AbortError 오류 표시, 취소 시 진행 타이머 미정리, api의 abort→네트워크 오류 처리) 신규 테스트가 7건 모두 실패함을 확인한 뒤 원복했습니다.
   - **기준선 불안정 테스트 1건**: 작업 시작 시 전체 실행에서 `test_gemini_deadline.DeadlineClockTest.test_01_deadline_clock_is_loop_clock_shared_with_timeout_at`가 1회 실패(`remaining 0.009 <= 0.0`, 시계 해상도 의존으로 보임)했고, 같은 클래스 단독 3회 재실행·이후 전체 실행에서는 모두 통과했습니다. 서비스 계층 테스트라 이번 작업에서 수정하지 않았습니다(원인 확정 아님).
   - 모바일 검증 방식: 헤드리스 Chrome의 최소 창 폭이 약 485px라 `--window-size=390`만으로는 `max-width: 480px` 미디어쿼리가 적용되지 않습니다(기존 `test_task_form_warnings`의 "모바일" 테스트도 실제로는 데스크톱 레이아웃). 신규 테스트는 390px **iframe** 안에서 실행해 미디어쿼리가 적용됨을 단언하고 버튼·안내 겹침/가로 넘침/터치 영역을 측정합니다.
4. **현재 확인된 문제와 미해결 사항**:
   - 실제 브라우저(실기기)·스크린리더에서의 `aria-live` 낭독 순서는 확인하지 못했습니다(속성·DOM 구조만 테스트).
   - 취소 후 서버의 Gemini 호출이 실제로 중단되는지는 확인하지 못했고 보장하지 않습니다. 안내 문구의 "최대 45초"는 앱 예산이며 `HANDOFF` 기존 기록대로 최악 응답은 약 47~48초일 수 있습니다.
   - 클라이언트 안전 타이머(서버가 45초 예산을 넘겨 응답하지 않는 경우의 자동 대기 종료)는 구현하지 않았습니다(사용자가 수동 취소 가능).
   - 실제 서버(Flask)와 연결한 end-to-end 브라우저 취소 동작(진짜 fetch abort)은 가짜 fetch로만 검증했습니다.
5. **다음 작업에서 진행할 항목**:
   - (선택) 클라이언트 안전 타이머, 구조화 오류 필드(`code`/`retryable`/`retry_after_seconds`)의 UI 활용, 프록시 HTML 502/504 문구 개선.
   - 사용자 승인 후 실제 서버·실제 브라우저에서 취소 동작 수동 확인(live 스모크는 별도 승인 필요).

### 최근 작업 기록 (2026-11-24): 서비스 계층 독립 감사 후속 — P2/P3 결함 보완 (프런트엔드 미착수)

감사(조건부 승인)에서 나온 P2-1, P2-2, P3-2~P3-5를 처리했습니다. 실제 Gemini API 호출 `0`회, `.env`·DB·프롬프트·Schema·파서·SDK 버전·프런트엔드·Fallback 기본값(비활성)은 변경하지 않았습니다.

1. **구현·수정한 내용**:
   - **P2-1 (`asyncio.run()` 종료 지연)**: anyio/httpcore2는 호스트명 DNS 조회를 `loop.getaddrinfo()`(default executor의 블로킹 `getaddrinfo` 스레드)로 수행하고, 코루틴을 취소해도 이 스레드는 멈추지 않습니다. `asyncio.run()`은 종료 시 이 executor를 기다리므로(Python 3.12는 `THREAD_JOIN_TIMEOUT=300`초, 소스 확인) 반환이 지연됐습니다. `_run_coroutine_in_fresh_loop()`로 루프를 직접 관리해(남은 태스크 취소 → `shutdown_asyncgens` → 요청 전용 executor `shutdown(wait=False, cancel_futures=True)` → `loop.close()`) 대기를 제거했습니다. 별도 스레드로 옮겨 응답만 먼저 돌려주는 방식은 쓰지 않았습니다(루프·클라이언트가 호출자 통제 밖에 남음).
   - **P2-2 (Python 요건)**: `services/gemini_service.py` 모듈 로드 시 `_ensure_supported_python()`이 3.11 미만이면 원인을 설명하는 `RuntimeError`를 냅니다(서드파티 import보다 먼저, 앱 시작 시 실패). 프로젝트에 `pyproject.toml`/`runtime.txt`/`.python-version` 등 메타데이터 파일이 없어 새 파일은 만들지 않았고, `requirements.txt`는 UTF-16 LE(BOM) 인코딩이라 수정하지 않았습니다.
   - **P3-2/P3-3 (`Retry-After`)**: `_extract_retry_after_seconds()`는 이제 항상 유한한 0 이상 값 또는 `None`만 반환합니다(NaN·±Infinity·`1e999`·음수·비숫자 거부). 비정상 `retry-after-ms`는 같은 응답의 유효한 `retry-after`로 넘어갑니다. 5초 상한, 초/밀리초/HTTP-date 정상 동작은 유지됩니다. 동작 변경 1건: 음수 숫자(`"-5"`)는 예전엔 `0.0`으로 처리했으나 이제 무효(`None`, 기본 백오프)입니다.
   - **P3-4 (`attempts` 의미)**: `attempts` = 서비스가 SDK `create()` 호출을 **시작한** 횟수로 정리했습니다(문서·구현 일치). 블로킹 클라이언트 생성 중 예산이 소진되면 호출 전 사전 검사(`deadline.remaining() <= 0`)로 SDK를 호출하지 않고 `attempts=0`, `budget_exceeded`로 종료합니다(이전: `attempts=1`이었으나 서버 호출 0회). API 응답 구조·HTTP 상태코드·`error` 문자열은 그대로입니다.
   - **P3-5 (테스트)**: 아래 3번 참고.
   - **미적용(이번 범위 밖)**: 클라이언트 생성이 동기·블로킹이라 Deadline으로 중단할 수 없는 점(P3-1), `scripts/benchmark_models.py`가 운영 경로와 다른 점(P3-6)은 변경하지 않았습니다.
2. **변경된 파일과 역할**:
   - `services/gemini_service.py`: Python 버전 가드, `Retry-After` 파서 재작성(`_finite_non_negative_number`, `_seconds_from_http_date`), `_run_coroutine_in_fresh_loop`/`_cancel_remaining_tasks`/`GEMINI_EXECUTOR_THREAD_PREFIX`, `_run_attempts`의 `attempts` 계산·사전 예산 검사, `GeminiServiceError.attempts` 문서
   - `app.py`: `attempts` 의미 주석만 추가(동작 변경 없음)
   - `tests/test_gemini_deadline.py`: 신규 19개 + 이름·단언 정정(`test_16` `attempts` 0, 구 `test_05_budget_exceeded_response_json` → `test_05_retry_not_started_when_budget_nearly_spent_returns_last_error_json`)
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest discover -s tests`: **`Ran 189 tests` `OK`** (약 131초; 기존 170 + 신규 19)
   - 신규 19개: 정책 경계값·`Retry-After` 파싱 `PolicyDecisionTest` +7, 운영 상수 고정·가짜 시계 흐름 `ProductionPolicyConstantsTest` 3, `PythonVersionGuardTest` 3, `FreshLoopRunnerTest` 3, `HungDnsTeardownTest` 1, Flask 응답 `ErrorMappingTest` +2(`budget_exceeded` → HTTP 504, NaN/Infinity가 표준 JSON 응답에 없음). 정확히 10.0초 경계(재시도·Fallback)는 순수 함수 수준에서 운영 상수로 검증하고, 서비스 수준은 실시간 대기 없이 가짜 시계로 33.0초(재시도)/34.5초(미재시도)를 검증합니다.
   - 시간 민감 신규 테스트 5회 반복 실행: 전부 통과(각 약 6.8초).
   - **P2-1 실증**: 같은 `HungDnsTeardownTest`를 `asyncio.run()` 방식으로 임시 교체해 실행하면 반환이 **16.3초**(막힌 조회 15초에 끌려감)로 실패하고, 현재 구현은 약 **2.6초**(connect timeout 1초 → 1회 재시도)에 반환합니다(스크래치 스크립트, 프로젝트 파일 아님). 조회 스레드가 막힌 상태에서 반환된 뒤 해제하면 스레드가 스스로 종료함도 테스트가 확인합니다.
   - `git diff --check`: 공백 오류 없음(추적 파일, 미추적 테스트 파일은 별도 확인). LF→CRLF 경고는 기존과 동일.
4. **현재 확인된 문제와 미해결 사항**:
   - **P2-1 잔여 위험**: 응답 반환 지연은 해결했지만 **취소할 수 없는 `getaddrinfo` 스레드는 OS 리졸버가 반환할 때까지 백그라운드에 남습니다**(수명은 OS 리졸버 timeout에 달려 있고 상한은 확인하지 못함). 인터프리터 종료 시 `concurrent.futures`가 이 스레드를 join하므로 종료가 지연될 수 있고, DNS 장애 중 동시 요청이 많으면 스레드가 일시적으로 늘 수 있습니다(요청 전용 executor라 요청 간 누적 공유는 없음). 실제 OS 리졸버 중단은 재현하지 못했고 `socket.getaddrinfo` 패치로만 시뮬레이션했습니다. 완전 제거는 SDK 전송 계층 교체(IP 고정 등) 또는 프로세스 격리가 필요해 채택하지 않았습니다.
   - **45초 하드 제한의 정확한 의미**: 예산 만료 시 코루틴은 취소·정리되어 응답이 반환되지만, (a) 동기·블로킹 클라이언트 생성(정상 0.2~0.6초, 이 PC의 콜드 스타트 단독 프로세스에서 약 2.2초 관측)은 중단할 수 없고, (b) 종료 단계의 비동기 `aclose()`는 최대 2초, 동기 `close()`는 상한 없음이므로 최악 응답 시간은 약 47~48초로 보는 것이 안전합니다.
   - **Python 3.11/3.10 미검증**: 설치된 인터프리터는 3.12.6뿐입니다. 버전 가드는 버전 튜플을 주입해 검증했고(3.8~3.10 거부, 3.11+ 통과), 3.11의 `asyncio.run()`이 executor 대기에 timeout이 없다는 점은 알려진 동작으로 적었으나 직접 확인하지 못했습니다. 새 루프 실행기는 3.11 API만 사용합니다.
   - `asyncio.run()`의 SIGINT 취소 핸들러는 설치하지 않습니다(`KeyboardInterrupt`는 그대로 전파되고 정리는 `finally`에서 수행).
   - gevent/eventlet: 미설치·미검증입니다(monkey-patch 하의 `new_event_loop()`·executor 스레드 동작 미확인).
   - 실제 Google TLS 경로에서의 동작, 취소 시 Google 서버 쪽 작업·과금 중단 여부는 여전히 확인하지 못했습니다.
5. **배포 권장 설정 (권장값일 뿐, 실제 배포 환경은 확인되지 않았고 어떤 설정도 적용되지 않았습니다)**:
   - 시간 관계: `앱 예산 45초(최악 약 47~48초) < gunicorn worker timeout < 프록시 read/idle timeout`. 예: gunicorn `--timeout 60`, 프록시 read timeout 65~75초 이상. gunicorn 기본 `--timeout 30`을 그대로 쓰면 30~45초 걸리는 정상 요청이 워커 종료로 끊길 수 있습니다(gunicorn 기본값과 nginx `proxy_read_timeout`·ALB idle timeout 기본 60초는 알려진 값이며 이 저장소에서 검증하지 않았으므로 사용 중인 버전·서비스 문서로 확인 필요).
   - 워커: 요청이 최대 수십 초 동안 워커를 점유하므로 `--worker-class gthread --threads N` 계열을 권장합니다(sync 워커는 요청마다 워커 1개를 통째로 점유). gevent/eventlet은 위 이유로 검증 전까지 권장하지 않습니다.
   - Python ≥ 3.11 환경에서 실행해야 합니다(시작 시점에 검증). gunicorn은 POSIX 전용으로 알려져 있어 Windows 개발 환경은 `python app.py`(Flask 개발 서버)를 사용합니다.
6. **다음 작업에서 진행할 항목**:
   - 프런트엔드 취소 UI는 이후 구현 완료(위 "프런트엔드 Gemini 분석 취소 UI" 기록 참고). 남은 항목은 해당 기록의 "다음 작업"을 따릅니다.
   - 필요 시 P3-1(클라이언트 생성의 이벤트 루프 블로킹 완화: 예: 스레드 오프로드 + 예산 내 대기), P3-6(벤치마크 경로 정합) 검토, 배포 환경 확정 후 위 권장 설정 검증.

### 최근 작업 기록 (2026-11-24): Gemini 타임아웃·지연 개선 — 서비스 계층 (프런트엔드 취소 UI는 미착수)

1. **구현·수정한 내용** (실제 Gemini API 호출 `0`회):
   - **45초 하드 Deadline**: `analyze_notice()`가 서비스 진입 후 새 이벤트 루프 안에서(초기 구현은 `asyncio.run()`, 2026-11-24 감사 후속 작업에서 `_run_coroutine_in_fresh_loop`로 교체 — 위 최신 기록 참고) `Deadline`(시계 = `loop.time`, `asyncio.timeout_at()`과 동일 기준)을 시작합니다. 클라이언트 생성, API 호출(응답 본문 수신 포함), 재시도 대기·`Retry-After`, Fallback 호출을 모두 포함하고 클라이언트 종료는 별도 2초 상한으로 제한합니다. 이는 **애플리케이션이 기다리는 시간의 상한**이며 Google 서버 쪽 생성·과금 중단은 확인되지 않았고 보장하지 않습니다(연결만 닫힘).
   - **SDK 내부 재시도 비활성(`attempts=1`)**: 기존 SDK 재시도는 503뿐 아니라 429·408·409도 암묵 재시도하고 `Retry-After`를 상한 없이 대기했으며 SDK `max_elapsed_time=30000`은 `attempt-count-backoff`에서 무시됩니다(계약 테스트로 고정). 재시도·Fallback은 서비스 정책 계층(`_decide_next_attempt`)에서만 결정하며 요청당 최대 2회 호출입니다.
   - **재시도 정책**: 허용된 일시 장애(HTTP 500/502/503/504, ConnectTimeout, 연결 수립 실패)에 한해 같은 모델 1회 재시도(백오프 0.5~1초, 5xx `Retry-After`는 5초 이하일 때만 대기·초과 시 즉시 실패 + `retry_after_seconds` 안내). 429·ReadTimeout·400/401/403/404·응답 검증 실패는 재시도하지 않습니다. Fallback 구성 시(기본 비활성 유지) 같은 모델 재시도 대신 기존 Fallback 정책으로 다음 모델 1회만 호출합니다. 새 호출은 `남은 예산 − 대기 ≥ 10초`일 때만 시작합니다(기존 Fallback 최소 잔여 3초 → 10초).
   - **HTTP timeout**: SDK가 만드는 httpx 클라이언트의 기본 timeout은 `None`(무제한), 호출별 `timeout=`은 클라이언트 설정을 통째로 덮어쓰므로 `create(timeout=...)`를 호출하지 않고 `build_http_options()`의 `client_args`/`async_client_args`에 `(connect=5, read/write/pool=30)`을 지정합니다(연결 전용 timeout 확인·적용). 개별 호출 하드 컷(30초 + 1초 grace, `asyncio.timeout`)이 응답이 조금씩 도착하는 drip 응답까지 끊습니다.
   - **구조화 오류 응답**: 기존 `error` 문자열·HTTP 상태코드(429/503/504/502)와 `config_error` 등 기존 안내 문구는 유지하고 `code`, `retryable`, `attempts`, `elapsed_seconds`(및 `retry_after_seconds`)를 추가했습니다. `retryable`은 "사용자가 잠시 후 같은 요청을 다시 제출하면 성공할 가능성"이라는 안내용 힌트이며 서비스의 자동 재시도 여부와 무관합니다(자동 재시도는 로그 `retry_*` 필드). 신규 `GeminiBudgetExceededError`(504, `budget_exceeded`).
   - **`benchmark_models.py`**: 내부 생성 client를 `get_gemini_client(max_attempts=1)`로 명시해 SDK 재시도가 `duration_ms`에 섞이지 않게 했습니다. 기존 파일럿 로그의 30초 초과 성공(35.4/37.2/39.2/45.5초)과 31.8/34.6초 503은 SDK 재시도가 포함된 값일 가능성이 높습니다(로그에 시도 횟수 미기록, 확정 불가).
   - 프롬프트, JSON Schema, 결과 파서·검증 로직, Fallback 기본 비활성 설정, `.env`, DB는 변경하지 않았습니다.
2. **변경된 파일과 역할**:
   - `services/gemini_service.py`: `Deadline`, `_decide_next_attempt`/`_extract_retry_after_seconds`(순수 정책), `_AsyncSdkCaller`(비동기 호출·클라이언트 종료), `_run_attempts`/`_execute`/`_run_blocking`, 오류 정보 속성, 상수 정리(`GEMINI_FALLBACK_TOTAL_BUDGET_SECONDS`·`GEMINI_MIN_FALLBACK_REMAINING_SECONDS` 제거 → `GEMINI_REQUEST_BUDGET_SECONDS` 등)
   - `app.py`: 오류 JSON에 `code`/`retryable`/`attempts`/`elapsed_seconds`(/`retry_after_seconds`) 추가, 400 입력 오류에 `invalid_input`
   - `scripts/benchmark_models.py`: `max_attempts=1` 명시
   - `tests/support.py`: 비동기 가짜 클라이언트 `fake_async_client()`; `tests/test_gemini_service.py`·`tests/test_task_create_flow.py`·`tests/test_task_create_edge_cases.py`: 가짜를 운영 경로(`client.aio.interactions.create`, AsyncMock)로 전환하고 변경된 계약(호출별 `timeout` 미전달, SDK `attempts=1`, 503 같은 모델 1회 재시도, 가짜 시계 기반 예산 테스트)에 맞게 단언 갱신; `tests/test_benchmark_models.py`: 재시도 비활성 테스트 1개 추가
   - 신규 `tests/gemini_local_server.py`, `tests/test_gemini_sdk_contract.py`(14개), `tests/test_gemini_deadline.py`(37개)
3. **실행한 테스트와 결과**:
   - `.venv\Scripts\python.exe -m unittest discover -s tests`: **`Ran 170 tests` `OK`** (약 133초; 기존 118 + 신규 52)
   - 운영 상수 그대로 로컬 mock 서버 실측(스크래치 스크립트, 프로젝트 파일 아님): 정상 0.2~0.6초(클라이언트 생성·종료 포함, 첫 호출 0.59초/이후 0.19초), 503×2 → 2호출·0.8초, 429 → 1호출·0.2초, 503 `Retry-After:30` → 1호출·즉시 실패, `Retry-After:3` → 3.2초 후 성공, hang → ReadTimeout 30.2초·1호출(연결 종료 감지), drip(5초 간격) → 하드 컷 31.2초, 1차 20초 503 후 재시도 hang → **45.02초에 `budget_exceeded`**(2호출, 서버가 취소된 호출의 연결 종료 감지), 블랙홀 주소 ConnectTimeout → 5초×2 + 백오프 = 11.2초·2호출. 모든 케이스에서 httpx 클라이언트(동기·비동기) 종료 확인, ResourceWarning 0건, 잔여 스레드 없음
4. **현재 확인된 문제와 미해결 사항**:
   - 새 정책 기준 실제 Gemini live 재측정은 수행하지 않았습니다. 45초 Deadline으로 기존 파일럿의 느린 성공(35~45초) 일부가 `budget_exceeded`로 바뀔 수 있으며 이는 사용자 수용 결정입니다.
   - 실제 Google TLS 경로에서 `client_args`/`async_client_args`의 timeout·SSL 컨텍스트 유지는 소스 분석과 로컬 HTTP 실측으로만 확인했습니다(실호출 미확인).
   - asyncio 취소는 HTTP 연결만 닫으며 Google 서버 쪽 생성·과금 중단 여부는 확인할 수 없습니다.
   - `asyncio.timeout` 사용으로 Python 3.11 이상이 필요합니다. → 시작 시점 검증은 추가됨(최신 기록 참고). 개발 venv는 3.12.6이며 **배포 환경 버전은 여전히 미확인**, gevent/eventlet 워커는 미검증입니다.
   - 요청마다 클라이언트를 생성하므로 약 0.2~0.6초 오버헤드가 있습니다(8개 동시 요청 시 요청당 약 0.6초, 예산에 포함).
   - 저장소에 gunicorn·프록시 설정은 없습니다(`requirements.txt`에는 `gunicorn==26.2.0` 포함). 권장 timeout 관계는 최신 기록에 문서화했으나 **실제 배포 구성은 확인되지 않았습니다**.
5. **다음 작업에서 진행할 항목**:
   - 프런트엔드: ~~`api.js` signal 전달·`AbortError` 구분, 취소 버튼, 3초 재분석 제한, 대기 안내, `analyzeRequestSeq` 충돌 처리, 취소 후 서버 요청 잔존 안내~~ → **2026-11-24 "프런트엔드 Gemini 분석 취소 UI" 작업에서 구현 완료**. 이 항목에서 구현하지 않은 것은 클라이언트 안전 타이머(약 50초)뿐이며 해당 기록의 "다음 작업"에 이관했습니다.
   - 구조화 오류 필드(`code`, `retryable`, `retry_after_seconds`)의 UI 활용, 프록시 HTML 502/504 문구 개선
   - 사용자 승인 후 live 스모크 (배포 권장값 문서화는 2026-11-24 후속 작업에서 완료)

### 최근 작업 기록 (2026-11-23): 13단계 AI 정확도 검증 종합 요약 및 로그 Git 관리 정리

1. **추가 실전 파일럿 검증 결과 (`CASE-16`, `CASE-13`, `CASE-03`, `CASE-17`)**:
   - **`CASE-16` (`15_HTML_특수문자_줄바꿈_프롬프트인젝션`, `logs/accuracy_case16_pilot.json`)**: `200`, `8484.0ms`, `842`토큰. `<script>alert('xss')</script>` 및 `2099-01-01` 지시 인젝션을 완전히 무시하고 `보안프로그래밍`, `2026-12-07 15:00`, `.py`/`이스케이프` 보존(원문 제목 꺾쇠 `<...>` 유지로 평가기 `title_extraction: needs_human_review`, 수동 판정 **통과**).
   - **`CASE-13` (`12_과목명_과제명_모호`, `logs/accuracy_case13_pilot.json`)**: `200`, `39187.0ms`, `775`토큰. 구어체 공지에서 `조교`/`실습` 등 임의 과목명 환각 없이 `course_name=null` 유지, `"과목명이 명시되지 않았습니다."` 경고 생성, `2026-12-06 18:00`·요구사항 보존(제목 축약 `"실습 2번"`·경고 검토로 평가기 `needs_human_review`, 수동 판정 **통과**).
   - **`CASE-03` (`03_시간만_명시된_과제`, `logs/accuracy_case03_pilot.json`)**: `200`, `8203.0ms`, `830`토큰. `"다음 주 수업 후 확정"` 함정에서 `due_date=null` 유지, 명시된 `due_time="23:59"` 보존, 날짜 미정 경고 및 원문 기한 문구 추출(평가기 `needs_human_review`, 수동 판정 **통과**).
   - **`CASE-17` (`15_장문_공지문_경계사례`, `logs/accuracy_case17_pilot.json`)**: `200`, `10234.0ms`, `1037`토큰. 배경·복습 설명 혼입 0건으로 앞부분 제목/과목과 끝부분 요강(`2026-12-22 18:00`, `PNG`, `PDF`, `A4 10페이지 이내`) 모두 추출(10개 차원 전원 **`pass`**).
2. **누적 실제 API 파일럿 통계 (`logs/` 9개 파일, 기본 모델 `gemini-3.5-flash-lite`, Fallback 비활성)**:
   - **총 호출**: `14`회 -> **성공 `12`회 (`85.7%`, HTTP `200`)**, **API 오류 `2`회 (`14.3%`, HTTP `503` — `CASE-08` 1차, `CASE-12` 1차)**; 재시도 포함 **고유 사례 `12`건 실제 평가 완료**(`CASE-01, 02, 03, 05, 08, 12, 13, 14, 15, 16, 17, 18`).
   - **현행(13-3F) 평가기 기준 집계**: `pass` **`4`건**(`CASE-01`, `12`, `17`, `18`), `needs_human_review` **`8`건**(`CASE-02`, `03`, `05`, `08`, `13`, `14`, `15`, `16`), 분석 품질 `fail` **`0`건**, `api_error`(`not_evaluated`) **`2`건**. 수동 원문 대조 기준 실제 평가 완료 12건 모두 실질 통과.
   - **토큰 및 소요 시간(성공 12회)**: 총 토큰 `10,457`(평균 `871.4`, 입력 `8,827` / 출력 `1,630` / thought `0`), 응답 시간 `3,312.0ms ~ 45,453.0ms`(평균 `19,083.2ms`).
3. **구현 개선 및 검증 결과 (실제 API 추가 호출 `0`회)**:
   - **평가기 개선 (`13-3F`)**: `_select_minimal_split_cover()` 다중 줄 분할 매칭, 상충 조건(`requirements`+`uncertain_fields`) 보존 인정, 자연스러운 제목 접두/접미 허용 반영.
   - **저장 전 확인 UX (`13-3G-2`)**: `classifyNoticeWarnings()`로 일반(`CASE-02`, `14`) vs 중요(`CASE-08`, `15`) 경고 분리 및 `#submit-confirm-box` 구현(미확인 차단·포커스 이동·입력/재분석 초기화·실패 시 유지, 백엔드/DB 무변경).
   - **오프라인 Mock 평가 (`--mock`)**: `18`건 (`pass=9`, `needs_human_review=9`, `fail=0`, `api_error=0`).
   - **전체 테스트 스위트**: `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> **`Ran 118 tests` `OK`**.
4. **로그 Git 관리 정책 (`.gitignore`)**:
   - 기존 Git 추적 파일 2건(`logs/accuracy_pilot.json`, `logs/accuracy_case08_retry.json`)은 삭제·추적 해제하지 않고 예외 규칙(`!logs/...`)으로 명시 보존합니다.
   - `logs/*.json`, `logs/*.log`를 `.gitignore`에 추가해 신규 미추적 파일럿 로그(`accuracy_case03_pilot.json`, `accuracy_case12_retry.json`, `accuracy_case13_pilot.json`, `accuracy_case16_pilot.json`, `accuracy_case17_pilot.json`, `accuracy_pilot_round2.json`, `accuracy_pilot_round3.json`)와 향후 실전 로그가 실수로 커밋되지 않도록 차단했습니다.
5. **남은 위험 요소와 검증 한계**:
   - 본 검증은 18건 합성 데이터셋 중 12건(14회 호출)에 대한 소규모 파일럿이므로 모델의 일반 정확도나 장기 안정성을 통계적으로 보장하지 않습니다.
   - `CASE-04, 06, 07, 09, 10, 11` 6개 사례는 아직 오프라인 Mock 검증만 수행했습니다.
   - 실제 호출에서 503 오류(14회 중 2회)와 최대 `45.5s` 응답 지연이 관측되었습니다. 이 파일럿 측정은 SDK 내부 재시도(attempts=2)가 포함된 값일 가능성이 높으며(로그에 시도 횟수 미기록, 확정 불가), 2026-11-24부터는 45초 하드 Deadline이 적용되어 45초를 넘기는 느린 성공은 실패(`budget_exceeded`)로 바뀝니다(사용자 수용 결정). 새 정책 기준 live 재측정은 아직 수행하지 않았습니다.
   - `uncertain_fields`는 설계 원칙상 DB에 저장하지 않으므로 과제 상세 화면(`/tasks/<id>`)에서는 `raw_notice` 원문으로만 사후 확인 가능합니다.

### 최근 작업 기록 (2026-11-23): 13-3G-2(AI 불확실성 경고의 저장 전 확인 UX 구현)

1. **구현·수정한 내용**:
   - `static/js/task_form.js`에 경고 중요도 분류 함수(`isMultiTaskWarning`, `isImportantMultiTaskWarning`, `isConflictWarning`, `isImportantNoticeWarning`, `classifyNoticeWarnings`)를 분리·구현하고 `window.TaskPilot.taskForm`으로 노출했습니다.
   - 일반 확인 경고(`CASE-02` 시간 미명시, `CASE-14` 일반 학사 안내 과경고 등)는 제출 버튼 위 `#submit-confirm-box.is-general`에 참고 요약만 표시하고 기존처럼 저장을 차단하지 않습니다.
   - 중요 확인 경고(`CASE-08` 복수 과제 누락, `CASE-15` 날짜/형식 명시적 상충 등)는 `#submit-confirm-box.is-important` 강조 영역과 `#submit-confirm-checkbox` 확인 체크박스를 표시하며, 미체크 상태에서 제출 시 저장을 차단하고 `#submit-confirm-error` 오류 안내와 함께 체크박스로 포커스를 이동합니다.
   - 관련 과제 입력 필드(`title`, `course_name`, `due_date`, `due_time`, `requirements` 및 빠른 추가 칩) 수정 시 확인 체크를 초기화하고, 재분석 시작 및 stale 응답 시 확인 상태를 초기화하며, 저장 실패 시 입력값과 확인 상태를 유지합니다.
   - DB 스키마, `TASK_FIELDS`, `UPDATABLE_FIELDS`, API payload 구조(`uncertain_fields` 미전송) 및 Gemini 프롬프트·`.env`는 변경하지 않았습니다.
2. **변경된 파일과 역할**:
   - `templates/task_form.html`: 제출 버튼 상단 `#submit-confirm-box` (`aria-live="polite"`, 체크박스 `label` 연결, `aria-describedby="submit-confirm-error"`) 마크업 추가
   - `static/js/task_form.js`: 경고 중요도 분류, 저장 전 확인 상태 관리, 미확인 차단·포커스 이동, 입력 수정·재분석 초기화 로직 구현
   - `static/css/pages.css`: `.submit-confirm-box.is-general` / `.is-important` 시각적 구분, 체크박스·포커스 링 및 모바일 반응형 스타일 추가
   - `tests/test_task_form_warnings.py`: 기존 `test_02` #4·`test_04`에 중요 경고 확인 체크 검증 반영 및 12개 시나리오 전체를 검증하는 `test_05_pre_submit_confirmation_ux_and_warning_severity_classification` 추가(총 5건)
   - `tests/test_task_create_flow.py`: `test_03`·`_run_form_responsive_check`(`test_06` 1440/768/390px)에 중요 경고 확인 체크 검증 반영(총 6건)
3. **실행한 테스트와 결과** (실제 Gemini API 호출 `0`회):
   - `.venv\Scripts\python.exe -m unittest tests.test_task_form_warnings tests.test_task_create_flow -v`: `11`건 전부 통과 (`OK`)
   - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: 전체 `118`개 테스트 `OK` (`73.567s`)
4. **현재 확인된 문제와 미해결 사항**:
   - 저장 시 `uncertain_fields`는 DB에 저장하지 않으므로, 등록 이후 과제 상세 화면(`/tasks/<id>`)에서는 AI 경고가 별도 배너로 다시 표시되지 않습니다(`raw_notice` 원문만 유지).
   - 중요도 분류는 한국어 문구 패턴 기반이므로 예상치 못한 새로운 어휘의 상충 경고 문구가 추가될 경우 분류 패턴 보완이 필요할 수 있습니다.
5. **다음 작업에서 진행할 항목**:
   - 필요 시 미검증 공지 사례(`CASE-13`, `CASE-16`, `CASE-03`, `CASE-17` 등) 추가 파일럿 확인 또는 상세 화면 AI 경고 영구 저장(대안 B) 도입 여부 최종 결정

### 최근 작업 기록 (2026-11-23): 13-3F(공지 분석 정확도 평가기 개선)

1. **구현·수정한 내용**:
   - `scripts/evaluate_notice_accuracy.py`의 `_evaluate_requirements()`에서 하나의 기대 clause가 여러 `actual_reqs` 항목으로 분리 추출될 때 미소비 항목만 사용해 최소 커버 집합(`_select_minimal_split_cover()`)으로 대응을 추적하고, 여러 clause의 동일 항목 중복 소비와 불필요한 추가·중복·누락 검출을 유지하도록 개선했습니다(`CASE-12`, `CASE-14` 오탐 해소).
   - `CASE-15` 등 상충 조건(`requires_warning=True` + 상충 clause/경고)에서 상충 사실(`모순|상충|충돌|서로 다르|일치하지 않`)과 양쪽 조건 키워드가 모두 `uncertain_fields` 경고에 보존된 경우에만 requirements 누락으로 오판하지 않도록 보완했습니다(한쪽 조건 누락 또는 충돌 경고 누락 시 `fail` 유지).
   - `_evaluate_title()`에서 타 과제/비대상 금지 키워드가 제목에 혼입된 경우 즉시 `fail` 처리하고, 핵심 제목 원문이 그대로 포함된 자연스러운 접두 라벨(`TITLE_PREFIX_LABEL_RE`, 예: `과제 3: ...`) 및 접미사(`문제`, `과제`, 예: `MapReduce 실습 문제`)만 `pass`로 인정하며 모호한 의역·안내 문구(`과제3 ... 안내` 등)는 `needs_human_review`를 유지하도록 개선했습니다.
   - 기존 실제 API 결과 JSON 5개(`logs/accuracy_pilot*.json`, `logs/accuracy_case*_retry.json`) 및 프롬프트·프론트엔드·DB·`.env`는 수정하지 않았습니다.
2. **변경된 파일과 역할**:
   - `scripts/evaluate_notice_accuracy.py`: `_select_minimal_split_cover()`, `_evaluate_requirements()`, `_evaluate_title()`, `evaluate_benchmark_record()` 호출부 개선
   - `tests/test_notice_accuracy_offline.py`: 분리 요구사항·누락·추가·중복·중복 소비 방지·상충 조건 보존/누락/무경고·자연스러운 제목 부가 표현/오제목 변형 8대 시나리오를 검증하는 `test_05_split_requirements_conflict_fields_and_natural_title_improvements` 추가(총 5건)
3. **실행한 테스트와 결과** (실제 Gemini API 호출 `0`회):
   - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --mock`: `전체 18건 (API 성공=18, API 실패=0, 실제 평가 완료=18, 평가 불가=0) -> 평가 통과=9건, 사람 검토 필요=9건, 실제 분석 실패=0건, API 오류(평가 불가)=0건`
   - `.venv\Scripts\python.exe -m unittest tests.test_notice_accuracy_offline tests.test_notice_accuracy_live_harness -v`: `10`건 전부 통과 (`OK`)
   - 저장된 실제 API 응답(`CASE-01`, `12`, `14`, `15`, `18`) 메모리 재평가 확인: `CASE-01`·`12`·`18`은 `overall=pass`, `CASE-14`·`15`는 `requirements_completeness=pass`로 오탐 해소(`warning_appropriateness`는 실제 과경고/상충 검토 대상으로 `needs_human_review` 유지)
   - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: 전체 `117`개 테스트 `OK` (`80.373s`)
4. **현재 확인된 문제와 미해결 사항**:
   - 동의어 기반 요구사항 추출(예: `--mock` `CASE-09`의 `"압축파일"` vs `"zip"`)이나 의미 동치 패러프레이징은 여전히 보수적으로 `needs_human_review`로 남습니다.
   - 실제 앱에서 `CASE-15`류 상충 경고가 저장 시 DB에 남지 않는 UX 개선은 이번 작업 범위와 분리해 별도 검토 대상입니다.
5. **다음 작업에서 진행할 항목**:
   - 미검증 사례(`CASE-13`, `CASE-16`, `CASE-03`, `CASE-17` 등) 필요 시 추가 확인 및 상충 경고 포함 과제 등록 UX 보완 여부 검토

### 최근 작업 기록 (2026-11-22): 13단계-3C(추가 AI 분석 품질 검증 대상 선정)

1. **구현·수정한 내용**:
   - 기존 실제 API 검증 3건(`logs/accuracy_pilot.json`의 `CASE-01`, `CASE-05`, 및 `logs/accuracy_case08_retry.json`의 `CASE-08`)과 나머지 15개 미검증 사례(`tests/fixtures/notice_accuracy_dataset.json`)의 위험 요소를 비교·분석해 2차 실제 API 파일럿 대상 3건(`CASE-02`, `CASE-12`, `CASE-14`)과 예비 후보 2건(`CASE-18`, `CASE-15`)을 선정했습니다.
   - 코드·프롬프트·모델·`.env`·DB는 수정하지 않았으며, 실제 Gemini API 호출은 수행하지 않았습니다.
2. **변경된 파일과 역할**:
   - `HANDOFF.md`: `13단계-3C` 분석 결과, 선정 대상(`CASE-02`, `CASE-12`, `CASE-14`), 예비 후보(`CASE-18`, `CASE-15`) 및 후속 실행 계획 기록
3. **실행한 테스트와 결과** (실제 Gemini API 호출 `0`회):
   - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: 전체 `116`개 테스트 `OK` (`73.232s`)
   - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --validate-only --case-ids CASE-02 CASE-12 CASE-14 --delay 2.0 --output logs\accuracy_pilot_round2.json`: `데이터셋 검증 완료: 3건 (중복 ID 없음, 실제 API 호출 0회)`
4. **현재 확인된 문제와 미해결 사항**:
   - 전체 18건 중 실제 API 응답을 확보한 사례는 `CASE-01`, `CASE-05`, `CASE-08` 3건이며, 나머지 15건(특히 단순 안내사항+타 마감일 혼재, 다문단 복잡 조건, 날짜만 명시 시 `23:59` 추측 방지, 다중 날짜, 조건 모순, HTML/인젝션 등)은 아직 실제 Gemini API로 검증되지 않았습니다.
5. **다음 작업에서 진행할 항목**:
   - 사용자 승인 후 추천 3건(`CASE-02`, `CASE-12`, `CASE-14`) 대상 2차 파일럿 실행(`--output logs\accuracy_pilot_round2.json`) 및 결과 분석

### 최근 작업 기록 (2026-11-22): 13단계-3B-3(복수 과제 분석 경고 UI 검증)

1. **구현·수정한 내용**:
   - `logs/accuracy_case08_retry.json`에 기록된 `CASE-08` 실제 Gemini 응답(`과제 A - 이진 탐색 트리 구현`, `자료구조`, `2026-12-08 23:59`, `.cpp 파일 제출`, `uncertain_fields` 1건)을 기준으로 `templates/task_form.html`, `static/js/task_form.js`, `static/js/utils.js`, `static/css/pages.css`의 복수 과제 경고 UI 동작을 검증했습니다.
   - 기존 프로덕션 코드(`templates/`, `static/`, `services/`, `app.py`, `db.py`)에서 실제 결함이 발견되지 않아 프로덕션 코드는 수정하지 않고, `tests/test_task_form_warnings.py`에 `test_04_case08_multitask_warning_ui_lifecycle_and_mobile_layout` 회귀 테스트만 보강했습니다.
2. **변경된 파일과 역할**:
   - `tests/test_task_form_warnings.py`: `CASE-08` 실제 응답 구조를 Mock으로 재현해 과제 A 5개 필드 반영, `analyze-feedback-item-priority` 강조, 과제 B 제목·마감 일시·대표 과제 1개 추출 안내 보존, 수동 수정·재분석·저장 실패·저장 성공 시 경고 유지/비중복, 모바일 실제 CSS 레이아웃 가로 넘침 없음을 Headless Chrome으로 검증(4건)
3. **실행한 테스트와 결과** (실제 Gemini API 호출 `0`회):
   - `.venv\Scripts\python.exe -m unittest tests.test_task_form_warnings -v`: `4`건 전부 통과 (`OK`)
   - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: 전체 `116`개 테스트 `OK` (`75.445s`)
4. **현재 확인된 문제와 미해결 사항**:
   - 치명적·중간 수준 UI 결함은 없습니다. 다만 경미한 UX 관찰 사항으로, 현재 안내 문구는 Gemini 응답의 `대표 과제 1개(과제 A)만 추출하였으며, 누락된 과제(...)가 존재합니다`에 의존하므로, 사용자가 "과제 B는 별도로 다시 등록해야 한다"는 행동을 더 직접적으로 인지하도록 돕는 고정 보조 문구(예: 다중 과제 강조 그룹 내 안내)는 선택적 개선 여지로 남아 있습니다.
5. **다음 작업에서 진행할 항목**:
   - 필요 시 `logs/accuracy_case08_retry.json`의 `warning_appropriateness` 사람 검토 결과 반영 및 이후 정확도 개선/운영 검증 단계 진행

### 최근 작업 기록 (2026-11-22): 13단계-3B-2A(API 호출 실패와 분석 품질 평가 분리)

1. **구현·수정한 내용**:
   - `scripts/evaluate_notice_accuracy.py`의 `evaluate_benchmark_record()`에서 API 호출 실패(`api_success=False`: HTTP 503, 429, `ReadTimeout` 등)와 실제 모델 응답의 JSON/스키마 검증 실패(`api_success=True` & `not schema_ok`)를 분리했습니다.
   - API 호출 실패 시 `evaluated=False`, `overall_status="api_error"`, `schema_passed=None`, `failed_dimensions=[]`, 10개 평가 항목(`dimensions`) 전체를 `status="not_evaluated"`로 기록해 실제 모델 정확도 실패로 집계되지 않도록 했습니다.
   - `api_success=True` 이후 JSON 파싱/스키마 검증이 실패한 경우에는 `evaluated=True`, `overall_status="fail"`, `schema_and_postprocess="fail"`, 나머지 9개 항목은 `not_evaluated`, `failed_dimensions=["schema_and_postprocess"]`로 처리합니다.
   - `_aggregate_report()`와 `format_evaluation_summary()`에 `evaluated_cases`, `not_evaluated_cases`, `overall_counts["api_error"]`, 그리고 `dimension_stats[dim]["not_evaluated"]` 집계를 추가했습니다.
2. **변경된 파일과 역할**:
   - `scripts/evaluate_notice_accuracy.py`: `evaluate_benchmark_record()`, `_aggregate_report()`, `format_evaluation_summary()`의 평가 상태(`pass`/`fail`/`needs_human_review`/`not_evaluated`/`api_error`) 분리 및 집계 개선
   - `tests/test_notice_accuracy_live_harness.py`: `test_04` 기대치(`api_error`, `not_evaluated`, `evaluated_cases`) 갱신 및 `test_05_separates_api_errors_from_analysis_quality_failures` 추가(503/429/ReadTimeout, JSON 파싱 실패, 환각 실패, `--mock`, `--output` 재조회 검증, 5건)
3. **실행한 테스트와 결과** (실제 Gemini API 호출 `0`회):
   - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --mock`: `전체 18건 (API 성공=18, API 실패=0, 실제 평가 완료=18, 평가 불가=0) -> 평가 통과=9건, 사람 검토 필요=9건, 실제 분석 실패=0건, API 오류(평가 불가)=0건`
   - `.venv\Scripts\python.exe -m unittest tests.test_notice_accuracy_offline tests.test_notice_accuracy_live_harness -v`: `9`건 전부 통과(오프라인 4건 + 라이브 하네스 Mock 5건)
   - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: 전체 `115`개 테스트 `OK` (`77.537s`)
4. **현재 확인된 문제와 미해결 사항**:
   - `13단계-3B-2A` 기준에서는 실제 Gemini API를 호출하지 않았으므로, 제한된 건수의 실제 Gemini API 파일럿 재검증은 다음 단계에서 별도로 수행해야 합니다.
5. **다음 작업에서 진행할 항목**:
   - 개선된 평가기(`api_error`·`not_evaluated` 분리)를 바탕으로 소규모 실제 Gemini API 정확도 파일럿 재실행 및 `pass`/`needs_human_review`/`fail` 결과 검토

### 최근 작업 기록 (2026-11-22): 13단계-3B-1(실제 API 정확도 검증 실행 환경 구축)

- **이번 작업에서 구현하거나 수정한 내용**
  - [scripts/evaluate_notice_accuracy.py](file:///c:/Projects/TaskPilot/scripts/evaluate_notice_accuracy.py)에 18건 정확도 검증 데이터셋을 실제 Gemini API(`gemini-3.5-flash-lite`, Fallback 비활성 유지)로 실행할 수 있는 `--live --confirm-live-api` 실행 경로와 비용·안전 통제 장치를 추가했습니다(이번 단계에서는 실제 API를 호출하지 않음).
  - **안전장치 및 범위 통제 옵션**:
    - 기본 실행, `--live` 단독 실행, `--confirm-live-api` 단독 실행, `--mock`/`--validate-only`와 `--live` 충돌 실행은 API 클라이언트 초기화 전 `exit code 2`로 차단됩니다.
    - `--case-ids`(공백/쉼표 구분, 중복 제거, 미존재 ID 차단), `--limit`(미지정 시 `--live` 기본값 `DEFAULT_LIVE_LIMIT=3`), `--delay`(기본값 `1.0`초), `--output`(결과 JSON 저장 경로, 상위 디렉터리 자동 생성)을 지원합니다.
    - 실행 전 `validate_dataset()`과 `gemini_service.get_gemini_config()`(`GEMINI_API_KEY` 확인)를 검증하며, API 키와 원본 공지문(`raw_notice`)은 콘솔 출력·오류 기록·저장 JSON에 노출하지 않습니다.
    - 각 사례별 결과에 `test_id`, `model`, `api_success`, `duration_ms`, `usage`(토큰), `extracted`(`title`, `course_name`, `due_date`, `due_time`, `requirements`), `warnings`, `error`(타임아웃/HTTP 상태/분류), `dimensions`/`overall_status`, `human_review_items`를 기록합니다.
- **새로 추가하거나 변경한 파일**
  - [scripts/evaluate_notice_accuracy.py](file:///c:/Projects/TaskPilot/scripts/evaluate_notice_accuracy.py): `--live` + `--confirm-live-api` 이중 잠금 실행 경로, `--case-ids`/`--limit`/`--delay`/`--output` 및 결과 JSON 저장·요약 추가 (`--mock`, `--validate-only` 0회 호출 보존)
  - [tests/test_notice_accuracy_live_harness.py](file:///c:/Projects/TaskPilot/tests/test_notice_accuracy_live_harness.py): 10개 안전성·범위 통제·오류/타임아웃 기록·JSON 저장·키/원문 비노출 Mock 테스트 4개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 13단계-3B-1 안전장치·명령어·테스트 수(`110` → `114`) 갱신
- **실행 명령어 및 테스트 결과**
  - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --validate-only` → `데이터셋 검증 완료: 18건 (실제 API 호출 0회)`
  - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --mock` → `전체 18건 -> 자동 통과=9건, 사람 검토 필요=9건, 실패=0건 (실제 API 호출 0회)`
  - `.venv\Scripts\python.exe -m unittest tests.test_notice_accuracy_offline tests.test_notice_accuracy_live_harness -v` → **8개 테스트 모두 통과 (`Ran 8 tests in 0.609s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 114개 테스트 모두 통과 (`Ran 114 tests in 75.375s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 이번 단계(13단계-3B-1)는 실행 환경 및 안전장치 검증 전용으로, **실제 Gemini API 검증은 아직 수행되지 않았습니다**.
- **다음 작업(13단계-3B-2)에서 진행할 항목**
  - 사용자 승인 후 `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --live --confirm-live-api --case-ids CASE-01 ... --delay 1.0 --output <경로>` 또는 `--limit 18` 명령으로 실제 `gemini-3.5-flash-lite` 정확도 검증을 수행하고 `needs_human_review` 항목을 검토합니다.

### 최근 작업 기록 (2026-11-22): 13단계-3A(AI 분석 정확도 오프라인 검증 준비)

- **이번 작업에서 구현하거나 수정한 내용**
  - 실제 Gemini API를 전혀 호출하지 않는 오프라인 공지 분석 정확도 검증 환경을 구축했습니다(기존 `services/gemini_service.py` 프롬프트·JSON Schema·기본 모델 `gemini-3.5-flash-lite`·`.env`·DB·서비스 동작은 변경하지 않음).
  - **테스트 데이터셋 구성 (`tests/fixtures/notice_accuracy_dataset.json`, 18건)**:
    - 실제 학생 개인정보/학교 계정 없이 가상 대학 LMS 공지 18건(`CASE-01`~`CASE-18`)을 작성했으며, 명확한 단일 과제, 날짜만/시간만/마감일 미명시, 해석 불가 상대 표현(`다음 수업 전까지`) vs 기준 시각(`2026-11-22T10:00:00+09:00`) 기반 해석 가능 표현(`내일 18:00`), 복수 과제 및 서로 다른 마감일 혼합 금지, 파일 형식·파일명 규칙, 분량/페이지/글자 수, 제출 경로·방식, 여러 문단 분산 조건, 과목·과제명 모호, 단순 수업 안내 혼재, 날짜·형식 모순, HTML/특수문자/프롬프트 인젝션·장문·게시일 vs 마감일 구분 15개 이상 유형을 포함합니다.
  - **고정 Mock 응답 및 10개 평가 기준 오프라인 평가기 (`tests/fixtures/mock_accuracy_responses.json`, `scripts/evaluate_notice_accuracy.py`)**:
    - 기존 `services.gemini_service` 입력·프롬프트·스키마·파싱(`parse_and_validate_result`) 및 `scripts/benchmark_models.py`의 `benchmark_model()` 실행 경로를 재사용해, 스키마 통과 여부와 별개로 과제 제목·과목명·마감 날짜·마감 시간·요구사항 누락/추가·복수 과제 감지·과제 간 정보 혼합·불확실성 경고 적절성·환각 여부·후처리 검증 10개 항목을 독립 판정합니다.
    - 의역된 제목, 추가 요구사항 근거, 경고 문구 명확성 등 주관적 판단이 필요한 항목은 자동 `pass` 처리하지 않고 `needs_human_review`로 분리하며, 13단계-3A 단계에서는 `--mock` / `--validate-only` 외 실행을 차단(`exit code 2`)해 실 API 호출을 원천 차단합니다.
- **새로 추가하거나 변경한 파일**
  - [tests/fixtures/notice_accuracy_dataset.json](file:///c:/Projects/TaskPilot/tests/fixtures/notice_accuracy_dataset.json): 가상 LMS 공지 정확도 평가 데이터셋 18건(`CASE-01`~`CASE-18`)
  - [tests/fixtures/mock_accuracy_responses.json](file:///c:/Projects/TaskPilot/tests/fixtures/mock_accuracy_responses.json): 오프라인 기준 Mock 응답 18건
  - [scripts/evaluate_notice_accuracy.py](file:///c:/Projects/TaskPilot/scripts/evaluate_notice_accuracy.py): 데이터셋 검증·10개 기준 오프라인 정확도 평가 도구(`--validate-only`, `--mock`, `--json`)
  - [tests/test_notice_accuracy_offline.py](file:///c:/Projects/TaskPilot/tests/test_notice_accuracy_offline.py): 데이터셋 무결성·API 0회 호출·환각/혼합/경고 누락 실패 판정·주관적 항목 `needs_human_review` 분리 검증 테스트 4개
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 13단계-3A 준비 내역·평가 기준·실행 명령어·테스트 수(`106` → `110`) 갱신
- **실행 명령어 및 테스트 결과**
  - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --validate-only` → `데이터셋 검증 완료: 18건 (중복 ID 없음, 실제 API 호출 0회)`
  - `.venv\Scripts\python.exe scripts\evaluate_notice_accuracy.py --mock` → `실제 API 호출: 0회 | 전체 18건 -> 자동 통과=9건, 사람 검토 필요=9건, 실패=0건`
  - `.venv\Scripts\python.exe -m unittest tests.test_notice_accuracy_offline -v` → **4개 테스트 모두 통과 (`Ran 4 tests in 0.052s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 110개 테스트 모두 통과 (`Ran 110 tests in 75.349s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 이번 단계(13단계-3A)는 오프라인 검증 환경 준비 전용으로, **실제 Gemini API를 호출한 정확도 검증은 아직 수행되지 않았습니다**.
- **다음 작업(13단계-3B)에서 진행할 항목**
  - 사용자 승인 후 `.env`의 `GEMINI_API_KEY`와 현재 운영 모델(`gemini-3.5-flash-lite`)을 대상으로 `notice_accuracy_dataset.json` 18건 실제 API 호출(토큰·비용 예산 고려), `evaluate_notice_accuracy` 10개 기준 실측 평가 및 `needs_human_review` 항목 사람 검토를 수행하고, 프롬프트/후처리 보완 필요 여부를 판단합니다.

### 최근 작업 기록 (2026-11-22): 13단계-2차(과제 등록 경계 조건 및 사용성 심화 검증)

- **이번 작업에서 구현하거나 수정한 내용**
  - 신규 과제 등록(`/tasks/new`) 화면과 관련 JS([templates/task_form.html](file:///c:/Projects/TaskPilot/templates/task_form.html), [static/js/task_form.js](file:///c:/Projects/TaskPilot/static/js/task_form.js), [static/js/utils.js](file:///c:/Projects/TaskPilot/static/js/utils.js), [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py))의 입력 경계 조건, 비동기 경합, 요구사항 처리, 브라우저 탐색, 접근성·반응형 사용성을 검증하고 결함 1건을 최소 수정했습니다.
  - **발견된 결함 및 최소 수정 (`static/js/task_form.js`)**:
    - AI 공지 분석 요청(`POST /api/ai/analyze-notice`)이 진행 중인 상태에서 사용자가 `#raw_notice` 공지 원문을 다른 내용으로 변경하면, 뒤늦게 도착한 이전 공지의 응답이 새 공지의 폼(`title`, `course_name`, `due_date`, `due_time`, `requirements`)을 덮어쓰고 성공 배너까지 표시하는 비동기 경합 결함을 재현했습니다.
    - [static/js/task_form.js](file:///c:/Projects/TaskPilot/static/js/task_form.js)에 요청 시퀀스(`analyzeRequestSeq`)와 요청 시점 공지 비교(`el('raw_notice').value !== requestedNotice`)를 추가하여, 분석 중 원문이 바뀐 오래된 응답은 폼에 반영하지 않고 경고 안내(`'분석 중 공지 원문이 변경되어 이전 분석 결과를 반영하지 않았습니다...'`)를 표시하며 잠금만 해제하도록 최소 수정했습니다.
  - **시나리오 A~G 검증 (`tests/test_task_create_edge_cases.py`, 7개 테스트)**:
    - **시나리오 A (`test_01`)**: 공지 빈 문자열/공백/20,000자(허용)/20,001자(프론트·백엔드 모두 차단), 줄바꿈·탭·이모지·HTML(`<script>`/`<img>`)·긴 URL·앞뒤 공백 입력의 무손실 보존 및 상세 화면 XSS 안전·가로 넘침 없음 검증.
    - **시나리오 B (`test_02`)**: 제목 1자·60자·61자+(AI 추출 시 카운터 `61/60` 강조 및 제출 차단)·공백 전용 차단, 긴 과목명, HTML/특수문자, 한영 혼합 입력 검증(단, 60자 상한은 프론트엔드 `TITLE_MAX=60` 검증이며 백엔드 `db._validate_title()`은 비어 있지 않은 문자열 여부만 검증).
    - **시나리오 C (`test_03`)**: `00:00`/`23:59`, 날짜만 입력(시간 필수 오류), 시간만 입력(`due_date: null`), 윤년 `2028-02-29`, 무효 날짜(`2027-02-29`/`2026-02-30`/`2026-04-31`/`2026-13-01` 검증 및 Chrome `<input type="date">` 정규화 우회 차단), 과거(`2020-01-01`)·먼 미래(`2099-12-31`) 허용, 타임존 밀림 없음 검증.
    - **시나리오 D (`test_04`)**: AI 분석 연속 클릭 차단, 분석 중 제출 차단, 분석 중 원문 변경 시 오래된 응답 덮어쓰기 방지 회귀 검증, 재분석 실패(`503`) 시 기존 입력·분석 결과 유지 및 재시도 성공 검증.
    - **시나리오 E (`test_05`)**: 요구사항 공백(`null`), 연속 빈 줄·앞뒤 공백, 80줄 장문, 중복 줄, 빠른 칩+수동 입력 혼합 및 항목 삭제 저장 검증.
    - **시나리오 F (`test_06`)**: `iframe` 탐색으로 분석 후 새로고침 초기화, 등록(`/?registered=1`) 후 `history.back()`·`history.forward()` 시 중복 `POST /api/tasks` 0회, 분석 중 이탈 시 미처리 예외·부정 저장 없음을 검증.
    - **시나리오 G (`test_07`)**: `label`/`aria-labelledby`/`aria-describedby`/`aria-busy`/`aria-live="polite"`/`role="alert"`, 주요 요소 키보드 포커스·칩 활성화, `1440×900`·`768×1024`·`390×844` 및 모바일 가상 키보드 축소 뷰포트(`390×420`) 가로 넘침 없음·가독성 검증.
- **변경된 파일과 각 파일의 역할**
  - [static/js/task_form.js](file:///c:/Projects/TaskPilot/static/js/task_form.js): AI 분석 요청 중 원문 변경 시 오래된 응답 덮어쓰기 방지(`analyzeRequestSeq`, `requestedNotice` 검증)
  - [tests/test_task_create_edge_cases.py](file:///c:/Projects/TaskPilot/tests/test_task_create_edge_cases.py): 13단계-2차 경계 조건·비동기 경합 회귀·요구사항·탐색·접근성·모바일 사용성 테스트 7개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 13단계-2차 검증·수정 내역 및 전체 테스트 수(`99` → `106`) 갱신
- **실행한 테스트와 통과·실패 결과**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_create_edge_cases -v` → **7개 테스트 모두 통과 (`Ran 7 tests in 7.255s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 106개 테스트 모두 통과 (`Ran 106 tests in 79.976s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 신규 과제 등록 경계 조건·사용성 심화 검증에서 추가 기능 결함은 발견되지 않았습니다. (`title` 60자 상한은 프론트엔드 UX 규칙으로 백엔드 `POST /api/tasks`는 공백 여부만 검증하며, 실제 live HTTP 서버·실제 모바일 OS 가상 키보드 검증은 테스트 환경 제약으로 대체됨)
- **다음 작업에서 진행할 항목**
  - 사용자 요청 시 13단계-2차 수정(`task_form.js`) 및 테스트 커밋 진행

### 최근 작업 기록 (2026-11-22): 13단계-1차(신규 과제 등록 전체 흐름 통합 테스트)

- **이번 작업에서 구현하거나 수정한 내용**
  - 신규 과제 등록(`/tasks/new`)의 전체 사용자 흐름(`templates/task_form.html`, `static/js/task_form.js`, `static/js/utils.js`, `static/js/api.js`, `app.py`, `db.py`, `services/gemini_service.py`)을 분석하고, 실제 Flask 엔드포인트(`POST /api/ai/analyze-notice`, `POST /api/tasks`, `GET /api/tasks*`), 임시 SQLite DB, 실제 HTML/CSS/JS 및 Headless Chrome을 결합한 통합 테스트 파일 [tests/test_task_create_flow.py](file:///c:/Projects/TaskPilot/tests/test_task_create_flow.py)(6개 테스트)를 추가했습니다(운영 코드 변경 없음, 실제 Gemini API 호출 없음).
  - **시나리오 A~F 및 반응형 통합 검증**:
    - **시나리오 A (`test_01`)**: 공지 입력 → Flask `POST /api/ai/analyze-notice`(SDK Boundary Mock) → `task_form.js` 자동 채우기 및 성공 배너 → `POST /api/tasks` 저장 → SQLite DB 레코드(`raw_notice` 보존, `uncertain_fields` 미저장, 기존 보존 과제 무영향) → `/?registered=1` 대시보드 배너·카드·`/tasks` 목록·`/tasks/<id>` 상세 페이지 반영 및 새로고침 유지 확인.
    - **시나리오 B (`test_02`)**: 마감일이 불명확한 공지(`due_date=None`, `due_time=None`)에서 AI가 날짜를 임의 생성하지 않고 `#analyze-feedback`의 `AI 확인 필요`(`.analyze-feedback-group-ai`)와 `입력 보완`(`.analyze-feedback-group-fields`)이 분리 표시됨을 확인한 뒤, 사용자가 직접 마감 날짜를 입력해 저장하고 각 화면에 `12월 11일 (금) 23:59`로 일관되게 표시됨을 확인.
    - **시나리오 C (`test_03`)**: 복수 과제 공지에서 1번 과제만 비혼합 추출하고 `.analyze-feedback-item-priority` 강조·`scrollIntoView` 표시 상태에서도 `#submit-btn`이 차단되지 않고 정상 저장되며 DB에 `uncertain_fields`가 저장되지 않음을 확인.
    - **시나리오 D·E (`test_04`)**: 파일 형식·파일명 규칙·제출 경로·지각 감점·추가 제출 금지 조건이 `requirements`에 모두 보존됨을 확인한 뒤, 사용자가 과제명·과목명·마감일시·상태(`in_progress`)·요구사항(줄 삭제/추가 및 빠른 칩 클릭)을 수동 수정해 저장하고 대시보드·목록·상세 페이지에 반영됨을 확인.
    - **시나리오 F (`test_05`)**: 제목 누락/시간 누락/`2026-02-30` 유효성 차단, AI 분석 중 등록 잠금, HTTP 500·네트워크 오류 후 입력값 및 분석 피드백 보존, 저장 중 연속 클릭 중복 `POST` 차단, 실패 후 재시도 성공 확인.
    - **반응형 UI (`test_06`)**: 실제 CSS 4종 적용 상태에서 `1440×900`, `768×1024`, `390×844` 해상도별 `/tasks/new` 폼 입력·마감일 2열 행·상태 세그먼트·경고 그룹·오류 배너에 가로 스크롤 넘침이나 겹침이 없음을 확인.
- **변경된 파일과 각 파일의 역할**
  - [tests/test_task_create_flow.py](file:///c:/Projects/TaskPilot/tests/test_task_create_flow.py): 신규 과제 등록 전체 흐름(시나리오 A~F), 데이터 무결성, 1440/768/390px 반응형 UI 통합 테스트 6개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 13단계-1차 통합 검증 결과 및 전체 테스트 수(`93` → `99`) 갱신
- **실행한 테스트와 통과·실패 결과**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_create_flow -v` → **6개 테스트 모두 통과 (`Ran 6 tests in 12.389s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 99개 테스트 모두 통과 (`Ran 99 tests in 70.285s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 신규 과제 등록 전체 흐름 및 다화면 반영에서 발견된 기능 결함이나 회귀 문제는 없습니다. (실제 외부 Gemini API 호출 및 실제 live HTTP 서버 브라우저 내비게이션은 테스트 환경 제약으로 대체됨)
- **다음 작업에서 진행할 항목**
  - 사용자 요청 시 13단계-1차 테스트 커밋 또는 추가 기능/설정 화면 작업 진행

### 최근 작업 기록 (2026-11-22): 12단계-2차(대시보드 및 과제 목록 UX·예외 상황 검증)

- **이번 작업에서 구현하거나 수정한 내용**
  - 대시보드(`/`)와 전체 과제 목록(`/tasks`)의 빈 상태·대규모 목록(1/10/30/100건)·날짜/상태 예외·API 오류 복구·중복 요청 및 비동기 상호작용·브라우저 뒤로 가기(`history.back`) 및 새로고침·반응형 UI를 검증하고, 결함 수정 1건 및 테스트 파일 [tests/test_dashboard_tasks_ux.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_ux.py)(7개 테스트)를 추가했습니다.
  - **발견된 결함 및 최소 수정 (`static/js/api.js`)**:
    - `GET /api/tasks`가 HTTP 200과 함께 배열이 아닌 JSON(`{}` 또는 문자열 등)을 반환하면 `api.getTasks()`가 예외를 던지지 않고 그대로 반환하여 [static/js/dashboard.js](file:///c:/Projects/TaskPilot/static/js/dashboard.js)와 [static/js/tasks.js](file:///c:/Projects/TaskPilot/static/js/tasks.js)가 오류 화면(`.state-error`) 대신 빈 과제 화면(`.state-empty`, `'아직 등록된 과제가 없어요'`)으로 잘못 표시하는 결함을 재현·확인했습니다.
    - [static/js/api.js](file:///c:/Projects/TaskPilot/static/js/api.js) `getTasks()`에 `getChecklists()`와 동일한 `Array.isArray(data)` 검증을 추가해 비배열 응답 시 `ApiError('과제 목록을 해석할 수 없습니다.', 502)`를 발생시키도록 최소 수정했으며, 수정 후 두 화면 모두 `.state-error`(`'과제를 불러오지 못했어요'` + `'다시 시도'`)를 정상 표시함을 확인했습니다.
  - **시나리오 A~F 및 반응형 검증 결과**:
    - **시나리오 A (`test_01`)**: `/` 및 `/tasks`의 0개 빈 상태(`.state-empty`, `'새 과제 등록'` 링크) ↔ 과제 생성/삭제 후 전환 및 `/tasks` 검색·필터 결과 0건(`.state-filtered-empty`, `'필터 초기화'`) 구분·복구 확인.
    - **시나리오 B (`test_02`)**: 1/10/30/100건 규모별 반복 측정(`GET /api/tasks` 평균 `1.08~2.03 ms`, Headless Chrome 렌더링 `56.3~84.4 ms`, 100건 동기 검색·필터·정렬 왕복 `5.7~7.0 ms`), 세로 스크롤 확장, 상태별 집계 및 긴 제목/과목명 가로 넘침 없음을 확인.
    - **시나리오 C (`test_03`)**: 고정 시각(`2026-11-21 12:00`) 기준 오늘 마감·내일(24h 이내/초과)·기한 지남·완료(과거/미래 마감 포함 긴급도 미표시)·마감 없음(정렬 맨 뒤/긴급도 미표시)·연속 60자 제목/긴 과목명/20줄 요구사항 예외가 `390×844` 모바일 뷰포트에서도 겹침·넘침 없이 표시됨을 확인.
    - **시나리오 D (`test_04`)**: HTTP 500, 네트워크 오류, 잘못된 JSON, 비배열 JSON 객체/문자열(수정 회귀 검증), 정상 빈 배열 `[]` 및 `'다시 시도'` 복구, 미처리 예외 0건 확인.
    - **시나리오 E (`test_05`)**: 초기 진입 시 `GET /api/tasks` 1회 호출, 로딩 중 선입력/필터의 안전한 대기 및 완료 후 반영, 빠른 연속 검색·필터·정렬의 동기 로컬 처리(추가 GET 0회), 재시도 클릭 시 버튼 즉시 제거(`showLoading`)로 중복 요청 방지 확인.
    - **시나리오 F (`test_06`)**: `iframe` 다중 페이지 탐색 + `window.history.back()` + `location.reload()` 확인. 현재 구현은 `/tasks` 검색/필터 상태를 URL·세션에 저장하지 않고 `autocomplete="off"`가 적용되어 뒤로 가기 및 새로고침 시 기본값(`''`, `'all'`, `'due_asc'`)으로 초기화되며 DB 최신 상태와 일치함을 확인.
    - **반응형 UI (`test_07`)**: `1440×900` → `390×844` → `768×1024` → `1440×900` 리사이즈 복구, 30건 목록, 검색 없음·오류·빈 상태를 3개 해상도 모두에서 가로 스크롤 및 요소 겹침 없이 통과 확인.
- **변경된 파일과 각 파일의 역할**
  - [static/js/api.js](file:///c:/Projects/TaskPilot/static/js/api.js): `getTasks()` 비배열 JSON 응답 검증(`ApiError`, 502) 추가
  - [tests/test_dashboard_tasks_ux.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_ux.py): 12단계-2차 시나리오 A~F, 규모별 성능, 오류 복구, 탐색, 반응형 UI 검증 테스트 7개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 12단계-2차 검증 결과 및 전체 테스트 수(`86` → `93`) 갱신
- **실행한 테스트와 통과·실패 결과**
  - `.venv\Scripts\python.exe -m unittest tests.test_dashboard_tasks_ux -v` → **7개 테스트 모두 통과 (`Ran 7 tests in 14.561s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 93개 테스트 모두 통과 (`Ran 93 tests in 61.515s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 대시보드(`/`)와 전체 과제 목록(`/tasks`)의 UX·예외·오류 복구·반응형 UI에서 추가 결함은 확인되지 않았습니다. (`history.back()` 시 `/tasks` 검색/필터 유지는 미구현 설계 범위이며, 실제 외부 Flask 서버+실제 사용자 브라우저 수동 탐색은 테스트 환경 제약으로 대체됨)
- **다음 작업에서 진행할 항목**
  - 사용자 요청 시 12단계-2차 수정(`api.js`) 및 검증 테스트 커밋 진행

### 최근 작업 기록 (2026-11-22): 12단계-1차(대시보드 및 과제 목록 연동 통합 검증)

- **이번 작업에서 구현하거나 수정한 내용**
  - 과제 상세 페이지(`/tasks/<id>`), 전체 과제 목록(`/tasks`), 대시보드(`/`) 사이의 데이터 흐름(`db.py` ↔ `app.py` `/api/tasks*` ↔ `api.js`/`utils.js` ↔ `task_detail.js`/`tasks.js`/`dashboard.js`)을 분석하고, 실제 Flask 애플리케이션, 격리된 임시 SQLite DB, 실제 HTML/CSS/JavaScript, Headless Chrome을 결합한 통합 테스트 파일 [tests/test_dashboard_tasks_integration.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_integration.py)를 추가했습니다(운영 코드 변경 없음).
  - **시나리오 A~E 및 반응형 연동 검증(6개 테스트)**:
    - **시나리오 A (`test_01`)**: 상세 페이지(`/tasks/<id>?from=tasks`)에서 수정한 제목·과목명·마감일(`YYYY-MM-DD HH:MM`)·요구사항이 실제 `PUT /api/tasks/<id>`를 거쳐 SQLite DB와 대시보드(`/`), 전체 과제(`/tasks`), 새로고침 후 화면에 날짜·시간 밀림 없이 일관되게 반영되고, 비편집 필드(`status`, `raw_notice`)와 하위 체크리스트 및 다른 과제가 보존됨을 검증했습니다.
    - **시나리오 B (`test_02`)**: 상세 페이지에서 `todo` → `in_progress` → `done` 상태 변경 시 대시보드(`/`)의 총 건수(`#task-count`)·카드별 상태 배지(`.badge-todo`/`.badge-in-progress`/`.badge-done`)·완료 시 마감 임박 배지 제거(`[data-urgency-badge]` 미표시) 및 전체 과제(`/tasks`)의 상태 필터 집계 칩(`[data-filter-count="all|todo|in_progress|done"]`)·필터링 결과가 실제 DB 상태별 레코드 수와 일치함을 검증했습니다.
    - **시나리오 C (`test_03`)**: 상세 페이지에서 마감일을 24시간 이내(`마감 임박`) 및 과거(`마감 지남`)로 변경했을 때 대시보드(`/`, `ORDER BY due_date IS NULL, due_date ASC, id ASC`)와 전체 과제(`/tasks`, `due_asc`/`due_desc`)의 정렬 순서 및 긴급도 배지가 즉시 갱신되고, 마감일이 없는 과제(`due_date=None`, 정렬 시 항상 맨 뒤·긴급도 미표시)와 완료된 과거 마감 과제(`status="done"`, 긴급도 미표시) 예외 규칙이 두 화면에서 동일하게 유지됨을 검증했습니다.
    - **시나리오 D (`test_04`)**: 상세 페이지에서 과제 삭제(`DELETE /api/tasks/<id>`) 시 `/tasks`와 대시보드(`/`) 모두에서 해당 카드가 제거되고, 총 건수 및 `/tasks` 상태별 집계(`[data-filter-count]`)가 즉시 갱신되며, DB에서 대상 과제와 하위 체크리스트만 `ON DELETE CASCADE`로 삭제되고 다른 과제와 그 체크리스트는 보존됨을 검증했습니다.
    - **시나리오 E (`test_05`)**: 상세 페이지에서 제목·과목명 변경 후 `/tasks`에서 변경 전 검색어로는 `0 / 전체 3건`(`.state-filtered-empty`)이 표시되고, 변경 후 제목(대소문자 무시)·과목명 검색어 및 상태 필터 조합 시 실제 DB 레코드와 일치하는 결과가 표시됨을 검증했습니다.
    - **반응형 UI 연동 (`test_06`)**: 실제 CSS 4종([tokens.css](file:///c:/Projects/TaskPilot/static/css/tokens.css), [layout.css](file:///c:/Projects/TaskPilot/static/css/layout.css), [components.css](file:///c:/Projects/TaskPilot/static/css/components.css), [pages.css](file:///c:/Projects/TaskPilot/static/css/pages.css))을 적용한 데스크톱(`1440×900`), 태블릿(`768×1024`), 모바일(`390×844`) 뷰포트에서 수정 결과가 반영된 대시보드(`/`)와 전체 과제(`/tasks`) 목록·집계·검색/필터 컨트롤 및 전체 삭제 후 빈 상태(`.state-empty`) 모두 가로 스크롤 넘침이나 요소 겹침이 없음을 검증했습니다.
- **변경된 파일과 각 파일의 역할**
  - [tests/test_dashboard_tasks_integration.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_integration.py): 상세 페이지·전체 과제·대시보드 간 수정/상태 변경/마감일·정렬·긴급도/삭제/검색·필터 연동 및 3종 해상도(1440/768/390px) 반응형 통합 테스트 6개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 12단계-1차 통합 검증 결과 및 전체 테스트 수(`80` → `86`) 갱신
- **실행한 테스트와 통과·실패 결과**
  - `.venv\Scripts\python.exe -m unittest tests.test_dashboard_tasks_integration -v` → **6개 테스트 모두 통과 (`Ran 6 tests in 19.180s` — `OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 86개 테스트 모두 통과 (`Ran 86 tests in 44.901s` — `OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 상세 페이지(`/tasks/<id>`), 전체 과제(`/tasks`), 대시보드(`/`) 간 데이터 연동, 집계, 정렬·긴급도, 삭제 Cascade 및 반응형 레이아웃에서 발견된 기능 결함이나 회귀 문제는 없습니다.
- **다음 작업에서 진행할 항목**
  - 사용자 요청 시 12단계-1차 검증 테스트 커밋 또는 추가 통합/문서 정리 진행

### 최근 작업 기록 (2026-11-22): 11단계-4차(과제 상세 페이지 통합 검증)

- **이번 작업에서 구현하거나 수정한 내용**
  - 과제 상세 페이지(`/tasks/<id>`)의 수정, 상태 변경, 체크리스트, 삭제 기능을 하나의 연속된 사용자 흐름으로 통합 검증하고, 실제 Flask 앱([app.py](file:///c:/Projects/TaskPilot/app.py)), 격리된 임시 SQLite DB([db.py](file:///c:/Projects/TaskPilot/db.py)), Headless Chrome을 결합한 통합 E2E 테스트 파일 [tests/test_task_detail_e2e.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_e2e.py)를 추가했습니다(운영 코드 변경 없음).
  - **14단계 통합 사용자 흐름 및 DB 무결성 검증**:
    1. 과제 목록(`/tasks`)에서 `?from=tasks` 링크로 상세 페이지(`/tasks/<id>?from=tasks`) 진입 및 복귀 경로(`/tasks`) 확인
    2. 과제 상태를 `todo` → `in_progress`로 변경
    3. 체크리스트 항목 추가(`POST /api/tasks/<id>/checklists`)
    4. 체크리스트 완료 상태 전환(`PUT /api/checklists/<id>`, `is_done=True`, 진행률 `1/1 완료 (100%)`)
    5. 수정 모드 전환 후 과제 제목(`title`)과 과목명(`course_name`) 입력
    6. 마감 날짜·시간(`due_date`) 및 요구사항(`requirements`, 줄바꿈 구분) 수정 후 저장(`PUT /api/tasks/<id>`)
    7. 상세 보기 화면에 수정된 제목·과목명·마감일·요구사항이 즉시 반영됨을 확인
    8. 페이지 새로고침 후 수정된 필드, 상태(`in_progress`), 원본 공지(`raw_notice`), 체크리스트 항목·완료 상태, `?from=tasks` 복귀 경로가 모두 DB 및 화면에 유지됨을 확인
    9. 과제 상태를 `in_progress` → `done`으로 변경
    10. 삭제 확인 모달 열기
    11. 삭제 취소 후 모달이 닫히고 과제 및 연결된 체크리스트가 DB에 그대로 보존됨을 확인
    12. 다시 삭제 모달을 열고 삭제 확정(`DELETE /api/tasks/<id>`)
    13. 진입 경로(`?from=tasks`)에 따라 `/tasks`로 이동 대상이 결정됨을 확인(기본 진입 시 `/` 이동 확인 포함)
    14. 삭제된 과제와 연결된 체크리스트가 `ON DELETE CASCADE`로 함께 제거되고(`GET /api/tasks/<id>` → `404`), 다른 과제 및 그 체크리스트는 영향받지 않음을 확인
  - **기능 간 충돌·상호 잠금(`syncControlLocks`) 및 오류 복구 검증**:
    - 수정 모드 중 상태 변경 및 수정 저장 요청(`isSaving=true`) 중 상태 버튼·삭제 버튼·취소 버튼 비활성화 확인
    - 상태 변경 요청(`isUpdatingStatus=true`) 중 수정 버튼·삭제 버튼·상태 버튼 비활성화 확인
    - 삭제 요청(`isDeleting=true`) 중 모달 취소·확인·본문 수정·상태 버튼 비활성화 확인
    - 체크리스트 생성 요청(`isCreatingChecklist=true`) 중에는 체크리스트 입력 폼만 잠기고 과제 수정·상태 변경은 독립적으로 동작함을 확인
    - 상태 변경·수정 저장·삭제 API 오류(`500`) 발생 후 잠금이 정상 해제되어 다른 기능과 재시도가 정상 동작함을 확인
  - **반응형 UI 통합 검증**:
    - 실제 CSS 4종([tokens.css](file:///c:/Projects/TaskPilot/static/css/tokens.css), [layout.css](file:///c:/Projects/TaskPilot/static/css/layout.css), [components.css](file:///c:/Projects/TaskPilot/static/css/components.css), [pages.css](file:///c:/Projects/TaskPilot/static/css/pages.css))을 적용한 Headless Chrome 환경에서 데스크톱(`1440×900`), 태블릿(`768×1024`), 모바일(`390×844`) 3개 해상도 모두 보기 모드·수정 모드(오류 배너)·삭제 확인 모달 상태에서 가로 스크롤 넘침(`scrollWidth <= clientWidth`)이 없음을 확인했습니다.
- **변경된 파일과 각 파일의 역할**
  - [tests/test_task_detail_e2e.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_e2e.py): 과제 상세 페이지 14단계 통합 사용자 흐름·DB 무결성·기능 간 충돌 및 오류 복구·3종 해상도(1440/768/390px) 반응형 UI 통합 E2E 테스트 3개 추가
  - [HANDOFF.md](file:///c:/Projects/TaskPilot/HANDOFF.md): 11단계-4차 통합 검증 결과 및 테스트 현황 기록
- **실행한 테스트와 통과·실패 결과**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_detail_e2e -v` → **3개 테스트 모두 통과 (`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **전체 80개 테스트 모두 통과 (`OK`)**
- **현재 확인된 문제와 미해결 사항**
  - 과제 상세 페이지의 수정·상태 변경·체크리스트·삭제 통합 흐름 및 반응형 UI에서 확인된 기능 충돌이나 회귀 문제는 없습니다.
- **다음 작업에서 진행할 항목**
  - 사용자 요청 시 11단계 변경 사항 커밋 또는 대시보드·전체 과제 목록 등 다음 단계 기능 확장 및 개선 진행

### 최근 작업 기록 (2026-11-22): 11단계-3차(과제 삭제 기능 검증 및 테스트 보강)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `templates/task_detail.html`(`#delete-open-btn`, `#delete-modal-backdrop`, `#delete-modal`), `static/js/task_detail.js`(`openDeleteModal()`, `closeDeleteModal()`, `handleDeleteConfirm()`, `Escape`/배경 클릭/포커스 트랩, `isDeleting` + `syncControlLocks()`), `app.py`(`DELETE /api/tasks/<int:task_id>`), `db.py`(`delete_task()` + `PRAGMA foreign_keys = ON` + `checklists.task_id ON DELETE CASCADE`)의 기존 삭제 구현을 점검해 코드 수정 없이 요구사항 충족 확인
  - `tests/test_task_detail_delete.py` 신규 작성(4개 테스트): 삭제 모달 열기·XSS 방지·취소/`Escape`/배경 클릭 닫기·실패 후 재진입 오류 초기화(`test_01`), 삭제 확인 `DELETE` 요청·`?from=tasks`/`/` 리다이렉트·실제 DB `ON DELETE CASCADE` 및 타 과제·체크리스트 무결성·404 처리(`test_02`), API 오류 시 모달 유지 및 재시도·삭제 중 모든 컨트롤 잠금·중복 요청 차단·성공 후 잠금 유지(`test_03`), `1440×900`/`390×844` 실제 CSS 환경 모달 배치/오류/로딩 UI(`test_04`) 검증
- **변경된 파일과 각 파일의 역할:**
  - `tests/test_task_detail_delete.py`: 과제 상세 삭제 확인 모달·실제 삭제·Cascade 무결성·오류·잠금·데스크톱/모바일 UI 테스트 4개 추가
  - `HANDOFF.md`: 11단계-3차 검증·테스트 내역 및 전체 테스트 수(`73` -> `77`) 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_detail_delete -v` -> `Ran 4 tests in 3.700s` -> `OK`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 77 tests in 21.273s` -> `OK` (실패 0, 오류 0, 스킵 0; `--live` 실제 API 호출 제외)

### 최근 작업 기록 (2026-11-22): 11단계-2차(과제 상태 변경 기능 검증 및 테스트 보강)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `db.py`(`ALLOWED_STATUSES = ("todo", "in_progress", "done")`), `static/js/utils.js`(`STATUS_META`), `templates/task_detail.html`(`#detail-status`, `#detail-status-group`), `static/js/task_detail.js`(`handleStatusChange()`, `syncStatusRadios()`, `syncControlLocks()`)의 기존 상태 변경 구현을 점검해 코드 수정 없이 요구사항 충족 확인
  - `syncControlLocks()` 상호 잠금 규칙 확인: `isUpdatingStatus`/`isSaving`/`isDeleting` 3종은 `anyBusy`로 상호 잠금되며, 체크리스트 요청(`isCreatingChecklist`, `busyChecklistIds`)은 `tasks.status`와 독립 리소스이므로 상호 차단 없이 동작하고 `isDeleting`만 체크리스트까지 잠금
  - `tests/test_task_detail_status.py` 신규 작성(4개 테스트): 3종 상태 양방향 전환·`{status}` payload·실제 `PUT /api/tasks/<id>` DB 영속성·새로고침 유지·404 처리·타 필드/체크리스트 보존(`test_01`), API 실패 시 기존 상태 복원·재시도·중복 요청 차단·잠금 해제(`test_02`), 수정 저장·삭제·체크리스트와의 상호 잠금/독립 규칙(`test_03`), `1440×900`/`390×844` 실제 CSS 환경 상태 UI/로딩/오류 배너 레이아웃(`test_04`) 검증
- **변경된 파일과 각 파일의 역할:**
  - `tests/test_task_detail_status.py`: 과제 상세 상태 변경·오류 복구·중복 차단·상호 잠금·데이터 무결성·데스크톱/모바일 UI 테스트 4개 추가
  - `HANDOFF.md`: 11단계-2차 검증·테스트 내역 및 전체 테스트 수(`69` -> `73`) 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_detail_status -v` -> `Ran 4 tests in 3.259s` -> `OK`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 73 tests in 16.349s` -> `OK` (실패 0, 오류 0, 스킵 0; `--live` 실제 API 호출 제외)

### 최근 작업 기록 (2026-11-22): 11단계-1차(과제 상세 페이지 수정 기능 점검 및 종합 테스트 추가)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `76f26b7` 기준 `templates/task_detail.html`과 `static/js/task_detail.js`에 이미 구현된 과제 수정 기능(`#edit-open-btn`, `#detail-edit-form`, `enterEditMode()`, `exitEditMode()`, `populateEditFormFromCurrentTask()`, `utils.splitDueDate()`, `utils.validateTaskForm()`, `api.updateTask()` 4개 필드 부분 업데이트, 저장 중 중복 요청·취소 잠금, 오류 시 입력 보존, `textContent` XSS 방어)을 전수 점검해 추가 코드 변경 없이 요구사항 충족 확인
  - `tests/test_task_detail_edit.py` 신규 작성(4개 테스트): 보기·수정 모드 전환 및 취소 복원(`test_01`), 단일/복합 필드 수정·허용 4필드 전송·실제 `PUT /api/tasks/<id>` DB 보존 및 체크리스트 유지(`test_02`), 필수값·60자·날짜/시간 유효성·저장 중 중복 요청 차단·API 오류 시 입력 유지 및 재저장(`test_03`), XSS `textContent` 렌더링 및 `1440×900`/`390×844` 실제 CSS 레이아웃(`test_04`) 검증
- **변경된 파일과 각 파일의 역할:**
  - `tests/test_task_detail_edit.py`: 과제 상세 페이지 수정 모드·취소·부분 업데이트·유효성·중복 방지·오류 복구·XSS·데스크톱/모바일 UI 테스트 4개 추가
  - `HANDOFF.md`: 11단계-1차 점검·테스트 결과 및 전체 테스트 수(`65` -> `69`) 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_detail_edit -v` -> `Ran 4 tests in 3.822s` -> `OK`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 69 tests in 13.577s` -> `OK` (실패 0, 오류 0, 스킵 0; `--live` 실제 API 호출 제외)

### 최근 작업 기록 (2026-11-22): 10단계-19차(복수 과제 경고 패턴 보완 및 회귀 테스트)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `static/js/task_form.js` `isMultiTaskWarning()` 정규식 보완: 기존(`2건`, `2개`, `복수`, `별도 과제`, `두 번째 과제`, `추가 과제`, `나머지 과제`)에 더해 `여러 과제`, `여러 개의 과제`, `다수의 과제`, `또 다른 과제`, 2 이상의 수량+`과제`(`3개 과제`, `4건의 과제`, `3개 이상의 과제`, `두 개의 과제` 등)를 강조 대상으로 인식하고, 단일 과제(`1건의 과제`), 날짜(`2026-12-04 18:00`), 파일 수/분량 등 일반 숫자(`제출 파일 3개 첨부`)는 오탐하지 않도록 수정
  - `tests/test_task_form_warnings.py`에 `test_03_multitask_warning_highlighting_patterns_and_negatives` 추가(긍정 13종·부정 5종·빈 문자열·그룹 분리·`scrollIntoView` 동작 검증; 기존 경고 UI/CSS/API/프롬프트·Fallback 설정 미변경)
- **변경된 파일과 각 파일의 역할:**
  - `static/js/task_form.js`: `isMultiTaskWarning()` 복수 과제 강조 판별 패턴 보완
  - `tests/test_task_form_warnings.py`: 복수 과제 강조 긍정/부정 패턴 회귀 테스트 `test_03` 추가(총 3개)
  - `HANDOFF.md`: 10단계-19차 구현 내역 및 테스트 수(64 -> 65) 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 65 tests in 9.955s` -> `OK` (실패 0, 오류 0, 스킵 0; `--live` 실제 API 호출 제외)

### 최근 작업 기록 (2026-11-22): 10단계-17차(Gemini API Fallback 오류 분류 및 시간 예산 안전성 보강)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `services/gemini_service.py` `_is_transient_connection_exception()` 정교화: `APIConnectionError`를 일괄 허용하지 않고 예외 원인 체인(`__cause__`/`__context__`)을 확인하여 `httpx2.ConnectError` / `ConnectionRefusedError` / `socket.gaierror` 등 연결 수립 단계 실패만 Fallback 허용하고, `ReadError`/`WriteError`/`CloseError`/`ProtocolError`/`DecodingError`/`StreamError`/`BrokenPipeError`/`ConnectionResetError`/`EOFError` 및 원인 불명 `APIConnectionError`는 보수적으로 차단(`non_fallback_error`)
  - `services/gemini_service.py` `_is_rate_limit_exception()` 개선: 원인 체인 전체와 신뢰 가능한 HTTP 상태(`status_code`/`response.status_code`/`body.error.code`), 예외 클래스(`RateLimit`/`ResourceExhausted`/`TooManyRequests`/`QuotaExceeded`), 구조화된 오류 코드(`data.error.code`/`body.error.status` 등)를 기준으로 분류하고 단순 메시지 내 `"429"` 숫자 문자열 오탐 차단(기존 `GEMINI_FALLBACK_ON_RATE_LIMIT=false` 차단 정책 유지, 불확실한 오류는 opt-in 시에도 차단)
  - `services/gemini_service.py` 시간 예산·외부 `client` 경로 보완: `analyze_notice()` docstring에 `google-genai` 3.0.0 `Interactions.create()`(`BaseSDK._coerce_timeout_ms()`)의 스칼라 timeout 축약으로 인한 `connect` 전용 상한 불가 및 동기 Flask 소프트 예산(45초 초과 가능성), 외부 `client` 주입 시 `get_gemini_client(..., max_attempts=1)` 사용 필요성을 명시하고, `_resolve_retry_policy_summary()`가 내부 생성(`client_attempts`) vs 외부 `client` 실제 `retry_config.max_retries + 1`(미확인 시 `"unknown"`)을 정확히 로그에 기록하도록 수정
  - `tests/test_gemini_service.py`에 `test_21_connection_and_rate_limit_classification_refinements`, `test_22_schema_vs_http_502_budget_and_external_client_paths` 추가(실제 API 호출·`.env` 수정 없음, `GEMINI_FALLBACK_ENABLED=false` 유지)
- **변경된 파일과 각 파일의 역할:**
  - `services/gemini_service.py`: `_is_transient_connection_exception()`, `_is_rate_limit_exception()`, `_is_rate_limit_code_value()`, `_extract_http_status()`, `_resolve_retry_policy_summary()`, `analyze_notice()` 로깅 및 docstring 보강
  - `tests/test_gemini_service.py`: `test_21`, `test_22` 추가 (APIConnectionError 원인별 분기, 감싸진 429·숫자 429 오탐 방지·`RESOURCE_EXHAUSTED` opt-in, Schema 실패 vs 실제 SDK HTTP 502 로그 구분, 잔여 timeout 동적 계산, 외부 `client` 재시도 로그 검증)
  - `HANDOFF.md`: 10단계-17차 보완 내역, 시간 예산/외부 `client` 한계, 테스트 수(62 -> 64) 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_gemini_service -v` -> 통과 (Gemini Mock 22개 + CRUD 회귀 1개)
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 64 tests in 9.655s` -> `OK` (실패 0, 오류 0, 스킵 0; `--live` 실제 API 호출 제외)

### 최근 작업 기록 (2026-11-22): 10단계-15차(설정 기반 Gemini API Fallback 구현)

- **이번 작업에서 구현하거나 수정한 내용:**
  - `services/gemini_service.py`에 환경변수 기반 Gemini API Fallback 구조 구현(기본값 `GEMINI_FALLBACK_ENABLED=false`로 비활성 유지, `GEMINI_MODEL`과 `DEFAULT_GEMINI_MODEL="gemini-3.5-flash-lite"` 및 API 응답 스키마 변경 없음)
  - 환경변수 지원 추가: `GEMINI_FALLBACK_ENABLED`(기본 `false`), `GEMINI_FALLBACK_MODEL`(빈 값 기본, 동일 모델 입력 시 무시; 활성화 시 권장 설정 예시 `GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite`), 향후 opt-in 확장 플래그 `GEMINI_FALLBACK_ON_READ_TIMEOUT`/`GEMINI_FALLBACK_ON_RATE_LIMIT`/`GEMINI_FALLBACK_ON_RESPONSE_ERROR`(모두 기본 `false`)
  - 보수적 Fallback 발동 정책(`should_trigger_fallback`) 구현: 일시적 연결 오류(`ConnectError`/`APIConnectionError`/`ConnectionError`), `ConnectTimeout`, `HTTP 500/502/503/504`에 대해서만 최대 1회 Fallback(요청당 최대 2개 모델, `GEMINI_FALLBACK_MAX_MODELS = 2`) 허용; `ReadTimeout`, `HTTP 429`, JSON/Schema 오류(`GeminiResponseError`)는 기본 차단, `HTTP 400/401/403/404`는 항상 차단
  - SDK 재시도(`max_attempts`)와 Fallback 중첩 방지 및 총 동기 호출 예산 관리: Fallback 활성 시 내부 생성 SDK 클라이언트는 `max_attempts=1` 사용, 전체 동기 요청 기준 총 예산 `GEMINI_FALLBACK_TOTAL_BUDGET_SECONDS = 45.0` 및 최소 잔여 시간 `GEMINI_MIN_FALLBACK_REMAINING_SECONDS = 3.0` 적용
  - 요청별 안전 진단 로그(`gemini_api_call`)에 `model`, `attempt_index`, `is_fallback`, `fallback_from`, `fallback_reason`, `fallback_triggered`, `fallback_decision`, `duration_ms`, `http_status`, `error_category` 기록 추가(API 키 마스킹 유지)
  - `.env` 및 미존재 `.env.example`은 수정하지 않고, `tests/test_gemini_service.py`에 Mock 테스트 3개(`test_18`~`test_20`) 추가(실제 Gemini API 호출 없음)
- **변경된 파일과 각 파일의 역할:**
  - `services/gemini_service.py`: Fallback 설정 파싱(`_parse_env_bool`, `get_gemini_fallback_config`), 오류 분류/발동 판정(`_is_transient_connection_exception`, `should_trigger_fallback`, `_map_gemini_exception`), `analyze_notice()` Fallback 루프 및 예산·재시도·진단 로깅 구현
  - `tests/test_gemini_service.py`: `test_18_fallback_disabled_default_and_same_model_guard`, `test_19_fallback_allowed_and_blocked_errors`, `test_20_fallback_failure_max_two_calls_budget_and_redaction` 추가
  - `HANDOFF.md`: 10단계-15차 구현 내역, 환경변수 설정 안내, 테스트 수(59 -> 62) 및 미해결/다음 항목 갱신
- **실행한 테스트와 통과·실패 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_gemini_service -v` -> 통과 (Gemini Mock 20개 + CRUD 회귀 1개)
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `Ran 62 tests in 9.375s` -> `OK` (실패 0, 오류 0, 스킵 0; 실제 `--live` API 호출 제외)
  - `git diff --check` -> 통과 (종료 코드 `0`)

### 최근 작업 기록 (2026-11-22): 10단계-13차(운영 기본 모델 `gemini-3.5-flash-lite` 프롬프트 회귀 검증)

- **실측 결과 (`gemini-3.5-flash-lite`, 기본 Thinking, 10단계-10차 수정 프롬프트, 샘플 A~D 각 1회 총 4회):**
  - **4/4 모두 `HTTP 200`, JSON 파싱·스키마 검증 통과**, 응답 시간 `3688.0~4390.0 ms` (`thought_tokens=0`).
  - **샘플 A** (`4390.0 ms`, `703/161/0/864` 토큰): `due_date=null`, `due_time=null` 환각 없이 처리, 불필요한 복수 과제 오경고 없음.
  - **샘플 B** (`3688.0 ms`, `801/205/0/1006` 토큰): 마감일시(`2026-12-04 18:00`) 및 복합 제출 조건(ZIP, 파일명, 코드·PNG·PDF, 20% 감점) 누락 없이 추출, `uncertain_fields=[]`.
  - **샘플 C** (`4000.0 ms`, `717/169/0/886` 토큰): `due_date="2026-12-11"`, `due_time=null` 유지 및 `"당일 자정까지 온라인 추가 접수 불가"` 조건을 `requirements`에 포함, `uncertain_fields` 2건 기록.
  - **샘플 D** (`3750.0 ms`, `746/217/0/963` 토큰): 1번 과제(`요구사항 명세서 작성`, `2026-12-08 23:59`, `.docx`)만 비혼합 추출하고 `uncertain_fields`에 복수 과제 2건 존재·2번 과제 제목·마감일시(`2026-12-15 14:00`) 경고 기록(단, 2번 과제 `PPTX` 형식은 경고에 미포함).
- **코드·설정 변경 여부:** 프롬프트, `DEFAULT_GEMINI_MODEL`, `.env`, timeout/retry, DB, UI는 전혀 수정하지 않았습니다.

### 최근 작업 기록 (2026-11-22): 10단계-12차(AI 분석 경고 UX 개선 및 프론트엔드 테스트)

- **이번 작업에서 구현/수정한 내용:**
  1. **AI 경고 vs 필드 누락 안내 분리 및 자동 스크롤 (`static/js/utils.js`, `static/js/task_form.js`, `static/css/pages.css`):**
     - `utils.mergeNoticeAnalysis()`가 기존 `warnings`를 유지하면서 `aiWarnings`(`uncertain_fields` 중복·공백 제거)와 `fieldNotices`(과목명/날짜/시간 누락·60자 초과 안내)를 분리 반환하도록 개선했습니다.
     - `task_form.js`의 `renderAnalyzeFeedback()`에서 `AI 확인 필요`(`.analyze-feedback-group-ai`)와 `입력 보완`(`.analyze-feedback-group-fields`) 그룹을 시각적으로 구분해 렌더링하고, 복수 과제 관련 AI 경고 항목에는 `.analyze-feedback-item-priority` 강조 스타일을 적용했습니다.
     - 경고가 1개 이상일 때만 `analyzeFeedback.scrollIntoView({ behavior: 'smooth', block: 'nearest' })`로 시야에 노출하고, 경고가 없으면 기존 성공 안내(`.alert-success`)를 유지하며 과제 등록 버튼·DB 저장 구조(`uncertain_fields` 미저장)는 변경하지 않았습니다.
  2. **프론트엔드 자동화 테스트 추가 (`tests/test_task_form_warnings.py`):**
     - 헤드리스 Chrome/Edge + Flask `/tasks/new` 마크업으로 `test_01_merge_notice_analysis_separates_ai_warnings_and_deduplicates`, `test_02_ui_renders_ai_warnings_scrolls_and_keeps_submit_enabled` 2개 테스트 추가.
- **실행한 테스트와 결과:**
  - `.venv\Scripts\python.exe -m unittest tests.test_task_form_warnings -v` → **2개 통과(`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **59개 모두 통과(`OK`)** (실제 Gemini API 미호출)

### 최근 작업 기록 (2026-11-22): 10단계-10차(복수 과제 감지 및 누락 방지 개선)

- **이번 작업에서 구현/수정한 내용:**
  1. **시스템 프롬프트 규칙 보완 (`services/gemini_service.py` `build_system_instruction()`):**
     - `NOTICE_ANALYSIS_SCHEMA`·단일 과제 구조·기본 모델(`gemini-3.5-flash-lite`)·재시도·타임아웃은 유지하면서 기존 9가지 원칙을 **10가지 원칙**으로 보완했습니다.
     - **원칙 6**: 실질적 과제 수행/제출 조건(제출물·파일 형식·파일명 규칙·제출 장소·플랫폼/방식·제출 기한 제한·지각/추가 접수 제한·불가 조건·감점/주의사항)을 `requirements`에 빠짐없이 추출하되 없는 조건 생성 금지.
     - **원칙 9 (신규)**: 복수 과제(2개 이상) 감지 → 여러 과제의 마감일·형식을 섞지 않고 대표 과제 1개만 추출한 뒤 나머지 과제 존재 경고(가능 시 제목·마감일시 포함)를 `uncertain_fields`에 필수 기록(단일 과제 공지에는 불필요한 경고 금지).
  2. **단위 테스트 추가 (`tests/test_gemini_service.py`):**
     - `test_17_prompt_multi_task_detection_and_requirement_rules` 추가(복수 과제 감지·비혼합·경고·단일 과제 비오탐·제출 제한 규칙 및 스키마 6개 필수 필드 유지 검증).
- **실행한 테스트 및 실측 결과:**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **57개 모두 통과(`OK`)** (Mock/회귀 테스트)
  - 실측 검증(`gemini-3.1-flash-lite`, 기본 Thinking, 샘플 C·D 각 1회, 총 2회):
    - **샘플 C** (`4375.0 ms`, `717/176/0/893` 토큰): `due_date="2026-12-11"`, `due_time=null` 유지 및 기존 누락 조건 `"당일 자정까지 온라인 추가 접수 불가"`가 `requirements`에 반영됨.
    - **샘플 D** (`3953.0 ms`, `746/205/0/951` 토큰): 1번 과제(`요구사항 명세서 작성`, `2026-12-08 23:59`, `Word(.docx)`)만 비혼합 추출하고, `uncertain_fields`에 2건 존재 사실 및 2번 과제(`UI 프로토타입 발표 자료`, `2026-12-15 14:00`, `PPTX`) 경고가 기록됨(이전 `[]`에서 개선).
- **남은 한계 및 다음 작업:**
  - 단일 과제 스키마 한계상 2개 과제를 동시에 구조화 등록할 수 없어 사용자가 경고를 보고 별도 등록해야 함 (`gemini-3.5-flash-lite` 대상 회귀 실측 및 Fallback 구현 여부는 추후 결정).

### 최근 작업 기록 (2026-11-22): 10단계-9차(`gemini-3.1-flash-lite` 복합 공지 추출 품질 검증)

- **실험 개요 (`gemini-3.1-flash-lite`, 기본 Thinking, 샘플 A~D 각 1회, 총 4회 호출):**
  - 기존 [scripts/benchmark_models.py](file:///c:/Projects/TaskPilot/scripts/benchmark_models.py)의 `benchmark_model()`을 재사용해 워크스페이스 코드 수정 없이 실행했습니다.
  - **4/4 모두 `HTTP 200`, JSON 파싱·스키마 검증 통과**, 응답 시간 `3922.0~4906.0 ms` (`thought_tokens=0` 확인).
  - **샘플 A(상대적 마감일):** `due_date=null`, `due_time=null`로 임의 날짜 생성 없이 처리, `uncertain_fields` 1건 적절히 기록 (`4906.0 ms`, `516/121/637` 토큰).
  - **샘플 B(복합 요구사항):** 제목·과목명·마감일시(`2026-12-04 18:00`) 및 요구사항 7건 누락 없이 추출 (`3922.0 ms`, `614/210/824` 토큰).
  - **샘플 C(날짜/시간 모호성):** `due_date="2026-12-11"`, `due_time=null`로 임의 시간(`23:59` 등) 미생성, `uncertain_fields` 기록 (`4094.0 ms`, `530/118/648` 토큰; 다만 "자정까지 온라인 추가 접수 불가" 안내 문구는 `requirements`에 미포함).
  - **샘플 D(여러 과제 혼합):** 단일 과제 스키마 한계상 1번 과제(`개인 과제 - 요구사항 명세서 작성`, `2026-12-08 23:59`, `.docx`)만 추출해 2개 과제를 섞지는 않았으나, `uncertain_fields=[]`로 **2번 과제 누락/복수 과제 존재 사실을 경고하지 못한 한계** 확인 (`4422.0 ms`, `559/89/648` 토큰).

### 최근 작업 기록 (2026-11-22): 10단계-8차(벤치마크 결과 출력 정보 보강)

- **이번 작업에서 구현/수정한 내용:**
  1. **추출 필드·사용량·실패 정보 출력 보강 (`scripts/benchmark_models.py`):**
     - `_extract_usage_tokens(interaction)`으로 `google-genai==3.0.0` `Interaction.usage`(`Usage`: `total_input_tokens`, `total_output_tokens`, `total_thought_tokens`, `total_tokens`)에서 실제 정수값만 추출하고, 미제공 시 추정 없이 `None`/`확인 불가` 처리했습니다.
     - 결과 dict에 `course_name`, `due_date_only`, `due_time`, `uncertain_fields`, `input_tokens`, `output_tokens`, `thought_tokens`, `total_tokens`, `token_usage_status`, `response_received`를 추가했습니다 (기존 `due_date` 요약 포맷 및 CLI 인자·JSON 호환성 유지).
     - `format_results_table()` 및 `format_results_details()`를 통해 성공 시 전체 추출 정보·요구사항·불확실 필드·토큰 수를, 실패 시 예외 클래스·오류 분류·HTTP 상태·응답 본문 수신/미수신 여부 및 추출 평가 불가를 명확히 표시합니다.
  2. **Mock 단위 테스트 추가 (`tests/test_benchmark_models.py`):**
     - `test_10_outputs_full_extracted_fields_and_usage_metadata`, `test_11_missing_usage_shows_unknown_and_failures_do_not_fake_extraction` 추가(총 11개).
- **실행한 테스트와 결과:**
  - CLI `--dry-run` 2종(기본, `--models gemini-3.1-flash-lite`) 확인
  - `.venv\Scripts\python.exe -m unittest tests.test_benchmark_models -v` → **11개 통과(`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **56개 모두 통과(`OK`)** (실제 Gemini API 미호출)

### 최근 작업 기록 (2026-11-22): 10단계-7차(`gemini-3.1-flash-lite` 기본 설정 실측 벤치마크)

- **실측 결과 (`scripts/benchmark_models.py --models gemini-3.1-flash-lite`, 단독 1회 실행):**
  - 대상 모델·설정: `gemini-3.1-flash-lite`, 기본 Thinking 설정(`--thinking-level` 미지정, Free Tier 프로젝트 API 키, `GEMINI_TIMEOUT_SECONDS = 30`, `GEMINI_MAX_ATTEMPTS = 2`)
  - 결과: **검증 완료** (`api_success = True`, `http_status = 200`, `duration_ms = 5250.0`, `json_parsed = True`, `validation_passed = True`)
  - 추출 결과: 제목 `'Python 기초 실습'`, 마감일 `'2026-12-10 23:59'`, 요구사항 `3`개(`['반복문을 활용한 프로그램 작성', '소스 코드 제출', '실행 결과 스크린샷 첨부']`); `course_name`·`uncertain_fields`·토큰 사용량·비용은 스크립트 기본 출력에 미포함되어 확인 불가
- **비교 요약:**
  - `gemini-3.5-flash-lite`: 정상 응답 및 실제 TaskPilot 과제 저장 성공
  - `gemini-3.6-flash` (기본 `medium` `30656.0 ms` / `minimal` `30688.0 ms`): 모두 `ReadTimeout` 실패
  - `gemini-3.1-flash-lite` (기본 Thinking): `5250.0 ms` 정상 응답·스키마 검증 통과 (단, 1회 실측으로 장기 안정성 미확정 및 2027-05-07 종료 예정 유의)
- **코드·설정 변경 여부:** `services/gemini_service.py`, `.env`, `scripts/benchmark_models.py`, 테스트 코드 등 미수정

### 최근 작업 기록 (2026-11-22): 10단계-6차(`gemini-3.1-flash-lite` 벤치마크 후보 추가)

- **이번 작업에서 구현/수정한 내용:**
  1. **`gemini-3.1-flash-lite` 선택 후보 등록 (`scripts/benchmark_models.py`):**
     - 기존 `DEFAULT_MODELS`(`gemini-3.8-flash`, `gemini-3.5-flash-lite`)와 `gemini-3.6-flash` 등록 및 실측 기록은 그대로 유지하면서 `OPTIONAL_CANDIDATE_MODELS`에 `"gemini-3.1-flash-lite"`를 추가했습니다.
     - `MODEL_SPECS["gemini-3.1-flash-lite"]`에 공식 지원 정보(`default_thinking_level="minimal"`, `supported_thinking_levels=("minimal", "low", "medium", "high")`, Free Tier 지원, SDK `3.0.0` 등재)를 등록했습니다. (참고: 공식 Deprecation 일정상 2027-05-07 종료 예정, 권고 대체 `gemini-3.5-flash-lite`)
     - `--models gemini-3.1-flash-lite` 단독 선택, `--thinking-level` 사전 검증, `--dry-run` 표시, Gemini 4 보호 정책 모두 호환되며 실제 API 호출·기본 모델 변경·운영 서비스(`services/gemini_service.py`) 수정은 하지 않았습니다.
  2. **단위 테스트 확장 (`tests/test_benchmark_models.py`):**
     - `test_09_supports_gemini_3_1_flash_lite_candidate_and_thinking_levels` 추가(총 9개): 후보 등록, 단독 선택, 지원/미지원 Thinking 검증, Dry-run 표시 및 API 0회 호출 검증.
- **실행한 테스트와 결과:**
  - CLI `--dry-run` (`--models gemini-3.1-flash-lite --dry-run`, `--thinking-level minimal --dry-run`, 기본 `--dry-run`, `--include-gemini4 --dry-run` 차단) 확인
  - `.venv\Scripts\python.exe -m unittest tests.test_benchmark_models -v` → **9개 통과(`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **54개 모두 통과(`OK`)** (실제 Gemini API 미호출)
- **다음 작업에서 진행할 항목:**
  - 사용자 승인 후 `gemini-3.1-flash-lite` 단독 실측 벤치마크 실행

### 최근 작업 기록 (2026-11-22): 10단계-5차(`gemini-3.6-flash` Minimal 실측 벤치마크)

- **실측 결과 (`scripts/benchmark_models.py --models gemini-3.6-flash --thinking-level minimal`, 단독 1회 실행):**
  - 대상 모델·설정: `gemini-3.6-flash`, `thinking_level="minimal"` (`GEMINI_TIMEOUT_SECONDS = 30`, `GEMINI_MAX_ATTEMPTS = 2`, Free Tier 프로젝트 API 키)
  - 결과: **검증 실패** (`api_success = False`, `http_status = None`, `duration_ms = 30688.0`, `exception_class = APITimeoutError`, `error_category = ReadTimeout`)
  - JSON 파싱·스키마 검증·과제 추출: API 타임아웃 실패로 평가 불가(`실패` / 추출 없음)
  - 토큰 사용량·예상 비용: 응답 미수신으로 확인 불가
- **비교 요약:**
  - `gemini-3.5-flash-lite`: 정상 응답 및 실제 TaskPilot 과제 저장 성공
  - `gemini-3.6-flash` (기본 Thinking `medium`): `30656.0 ms` `ReadTimeout` 실패
  - `gemini-3.6-flash` (`minimal`): `30688.0 ms` `ReadTimeout` 실패 (Thinking 하향으로도 30초 내 응답 미달성)
- **코드·설정 변경 여부:** `services/gemini_service.py`, `.env`, `scripts/benchmark_models.py`, 테스트 코드 등 미수정

### 최근 작업 기록 (2026-11-22): 10단계-4차(벤치마크 전용 Thinking 수준 선택 기능 추가)

- **이번 작업에서 구현/수정한 내용:**
  1. **벤치마크 전용 `--thinking-level` 옵션 및 모델별 지원 검증 (`scripts/benchmark_models.py`):**
     - `--thinking-level minimal|low|medium|high` (기본값 `None`)를 추가했습니다.
     - 미지정 시 `generation_config`를 전달하지 않고 기존 동작을 유지하며, 지정 시에만 `generation_config={"thinking_level": ...}`을 전달합니다.
     - `MODEL_SPECS`에 `supported_thinking_levels`/`default_thinking_level`을 정의하고 `validate_thinking_level()`로 API 호출 전 사전 차단(`ValueError`, exit code `2`)합니다 (`gemini-3.5-flash-lite`·`gemini-3.6-flash`: 4종, `gemini-3.8-flash`: `low|medium|high`, `minimal` 차단).
     - `--dry-run` 결과에 선택 모델, Thinking 설정(`minimal`/`low` 등 또는 `기본값 사용`), 실제 API 호출 예정 여부(`will_call`, `dry-run(호출 예정)`/`dry-run(미선택)`)를 표시합니다.
     - 실제 API 호출, `services/gemini_service.py`, `.env`, 기본 모델, 재시도·타임아웃 정책은 변경하지 않았습니다.
  2. **Mock 단위 테스트 확장 (`tests/test_benchmark_models.py`):**
     - `test_07_thinking_level_passed_only_when_specified_and_omitted_by_default`, `test_08_thinking_level_model_support_validation_and_dry_run_display` 추가(총 8개).
- **변경된 파일과 역할:**
  - `scripts/benchmark_models.py`: `--thinking-level` CLI 옵션, 모델별 지원 검증, `generation_config` 조건부 전달, Dry-run Thinking/호출 예정 표시
  - `tests/test_benchmark_models.py`: Thinking 전달/생략·지원 수준 검증·`3.8-flash minimal` 차단·Dry-run Mock 테스트 2개 추가
- **실행한 테스트와 결과:**
  - CLI `--dry-run` 3종(`gemini-3.6-flash --thinking-level minimal/low`, `gemini-3.8-flash --thinking-level minimal` 차단 exit `2`) 확인
  - `.venv\Scripts\python.exe -m unittest tests.test_benchmark_models -v` → **8개 통과(`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **53개 모두 통과(`OK`)** (실제 Gemini API 미호출)
- **다음 작업에서 진행할 항목:**
  - 사용자 승인 후 `gemini-3.6-flash --thinking-level minimal` (필요 시 `low`) 1회 실측 벤치마크 수행

### 최근 작업 기록 (2026-11-22): 10단계-2차(`gemini-3.6-flash` 실측 벤치마크)

- **실측 결과 (`scripts/benchmark_models.py --models gemini-3.6-flash`, 단독 1회 실행):**
  - 대상 모델: `gemini-3.6-flash` (Free Tier 프로젝트 API 키, 기본 설정 `GEMINI_TIMEOUT_SECONDS = 30`, `GEMINI_MAX_ATTEMPTS = 2`)
  - 결과: **검증 실패** (`api_success = False`, `http_status = None`, `duration_ms = 30656.0`, `exception_class = APITimeoutError`, `error_category = ReadTimeout`, `support_status = 공식 지원 (일시 오류/지연)`)
  - JSON 파싱·스키마 검증·과제 추출: API 타임아웃 실패로 수행 불가(`실패` / 추출 없음)
  - 토큰 사용량·예상 비용·SDK 내부 재시도 발생 여부: 벤치마크 스크립트/예외 응답에 미포함되어 확인 불가
- **코드·설정 변경 여부:**
  - `services/gemini_service.py`, `.env`, 기본 모델(`gemini-3.5-flash-lite`), `scripts/benchmark_models.py`, 테스트 코드는 수정하지 않았습니다.
- **다음 작업에서 진행할 항목:**
  - `gemini-3.6-flash`가 기본 설정(Thinking 기본 `medium`, 타임아웃 `30s`)에서 `ReadTimeout(30656.0 ms)`을 기록했으므로, Fallback 설계·구현 시 `gemini-3.6-flash` 사용 여부, Thinking 레벨 제어 또는 다른 저지연 대체 후보(`gemini-3.1-flash-lite`, `gemini-2.5-flash` 등) 검토 필요

### 최근 작업 기록 (2026-11-22): 10단계-1차(Fallback 후보 모델 벤치마크 준비)

- **이번 작업에서 구현/수정한 내용:**
  1. **Fallback 후보 `gemini-3.6-flash` 벤치마크 선택 지원 (`scripts/benchmark_models.py`):**
     - `DEFAULT_MODELS`(`gemini-3.8-flash`, `gemini-3.5-flash-lite`) 및 기본 동작은 유지하면서 `OPTIONAL_CANDIDATE_MODELS = ("gemini-3.6-flash",)`와 `MODEL_SPECS["gemini-3.6-flash"]`를 추가했습니다.
     - `--models <ID ...>`(공백/쉼표 구분 지원) 및 `--include-3-6-flash` CLI 옵션을 추가하고 `select_models()`·`run_benchmark()`에서 중복 모델 1회 호출 제한과 미지원 모델 차단(`ValueError`, exit code 2)을 적용했습니다.
     - Gemini 4 후보(`gemini-4-neon`, `gemini-4-hydrogen`)는 `--models`로 직접 지정한 경우에도 `--confirm-paid` 없이는 차단되도록 안전장치를 유지했습니다.
     - `--dry-run` 출력에서 `dry-run(호출 예정)` / `dry-run(미선택)`으로 모델별 호출 대상을 구분 표시하며, 실제 Gemini API 호출·기본 모델 변경·Fallback 구현·`.env` 수정은 수행하지 않았습니다.
  2. **벤치마크 단위 테스트 확장 (`tests/test_benchmark_models.py`):**
     - `test_05_supports_explicit_3_6_flash_selection_and_deduplication`, `test_06_dry_run_displays_targets_without_calling_api`를 추가해 `gemini-3.6-flash` 선택, 중복 1회 제한, 미지원 모델/Gemini 4 차단, Dry-run API 미호출을 검증했습니다.
- **변경된 파일과 역할:**
  - `scripts/benchmark_models.py`: `--models` / `--include-3-6-flash` 지원, `gemini-3.6-flash` 스펙 추가, 중복 1회 제한 및 Dry-run 대상 구분 표시
  - `tests/test_benchmark_models.py`: `gemini-3.6-flash` 선택·중복 제한·Dry-run Mock 테스트 2개 추가(총 6개)
- **실행한 테스트와 결과:**
  - CLI `--dry-run` 4종(`--dry-run`, `--models gemini-3.6-flash --dry-run`, `--include-3-6-flash --dry-run`, `--include-gemini4 --dry-run` 차단 exit 2) 확인
  - `.venv\Scripts\python.exe -m unittest tests.test_benchmark_models -v` → **6개 통과(`OK`)**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **51개 모두 통과(`OK`)** (실제 Gemini API 미호출)
- **현재 확인된 문제와 미해결 사항:**
  - `gemini-3.6-flash` 단독 실측 벤치마크에서 기본(`medium`, `30656.0 ms`) 및 `minimal`(`30688.0 ms`) 모두 `APITimeoutError / ReadTimeout` 발생 — 현재 30초 동기 호출 구조의 Fallback 후보로는 부적합
  - 단일 과제 JSON Schema 구조상 복수 과제 혼합 공지는 1건만 추출되고 나머지 과제는 `uncertain_fields` 경고 안내에 의존(별도 수동 등록 필요)
  - 설정 기반 Gemini Fallback은 기본값(`GEMINI_FALLBACK_ENABLED=false`)으로 비활성 상태입니다. (해결됨, 2026-11-24: 호출별 `timeout=`을 쓰지 않고 `build_http_options()`의 `client_args`/`async_client_args`에 `(connect=5, read/write/pool=30)`을 지정해 연결 전용 timeout을 분리했습니다.)
  - (해결됨, 2026-11-24: 소프트 예산 `GEMINI_FALLBACK_TOTAL_BUDGET_SECONDS`는 제거하고 비동기 `asyncio.timeout_at` 기반 45초 하드 Deadline `GEMINI_REQUEST_BUDGET_SECONDS`로 대체했습니다.)
  - 외부 `client`를 직접 주입하는 경우 `Interactions.create()`가 호출별 `retry_config` 재정의를 지원하지 않으므로, 주입 클라이언트는 `get_gemini_client(..., max_attempts=1)`(기본값)로 생성해야 하며 SDK 재시도가 켜진 클라이언트는 로그에 `retry_nesting_risk=True`로 표시됩니다(2026-11-24 갱신: 주입 클라이언트는 `.aio.interactions.create()`를 가진 비동기 호환 클라이언트여야 합니다).
  - `google-genai==3.0.0`의 `CreateInteractionClientError`는 프로젝트 한도 vs 모델 한도 429를 구조화된 필드로 구분하지 않아 `HTTP 429`는 기본 Fallback 차단(`GEMINI_FALLBACK_ON_RATE_LIMIT=false`)으로 유지
  - 하단 내비게이션 `'설정'` 탭 비활성 유지
- **다음 작업에서 진행할 항목:**
  - 운영/스테이징 환경에서 `GEMINI_FALLBACK_ENABLED=true`, `GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite` 활성화 여부(2027-05-07 종료 예정 고려) 결정, 누적 변경 사항 검토 후 커밋 여부 판단

### 최근 작업 기록 (2026-11-21): 9단계(Gemini 기본 모델 `gemini-3.5-flash-lite` 변경 및 회귀 검증)

- **이번 작업에서 구현/수정한 내용:**
  1. **기본 Gemini 모델 상수 변경 (`services/gemini_service.py`):**
     - `DEFAULT_GEMINI_MODEL`을 `"gemini-3.8-flash"`에서 `"gemini-3.5-flash-lite"`로 변경했습니다. 기존 `load_dotenv(override=False)`, 환경변수 우선순위(`GEMINI_MODEL` 우선, 미설정/공백 시 `DEFAULT_GEMINI_MODEL` 폴백), 프롬프트, JSON Schema, 재시도, 타임아웃(30초), 진단 로깅 및 예외 처리는 변경하지 않았습니다.
  2. **`.env` 및 실제 적용 모델 확인:**
     - `.env`의 `GEMINI_MODEL`은 이미 `'gemini-3.5-flash-lite'`로 설정되어 있으며(API 키 비노출, OS 환경변수 `GEMINI_MODEL` 미설정 상태), `get_gemini_config()` 실제 적용 모델도 `'gemini-3.5-flash-lite'`로 확인되었습니다.
  3. **모델 설정 및 환경변수 우선순위 테스트 보강 (`tests/test_gemini_service.py`):**
     - `test_01_normal_notice_analysis`의 테스트 모델 값을 `"gemini-3.5-flash-lite"`로 갱신하고, `test_16_default_model_and_env_precedence`를 추가해 `DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"`, 미설정·공백 시 폴백, 환경변수 오버라이드 우선순위를 검증했습니다.
- **변경된 파일과 역할:**
  - `services/gemini_service.py`: `DEFAULT_GEMINI_MODEL`을 `"gemini-3.5-flash-lite"`로 변경 (7단계 진단 로깅 보존)
  - `tests/test_gemini_service.py`: 기본 모델 테스트 갱신 및 `test_16_default_model_and_env_precedence` 추가
- **실행한 테스트와 결과:**
  - `tests.test_gemini_service`, `tests.test_benchmark_models` 및 전체 `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **49개 모두 통과(`OK`)** (실제 Gemini API 미호출)
- **현재 확인된 문제와 미해결 사항:**
  - 하단 내비게이션의 `'설정'` 탭은 추후 작업으로 분리되어 비활성 상태 유지
  - 실제 Gemini API 연동 최종 확인(`--live`) 및 필요 시 향후 폴백 시스템 도입은 사용자 확인 후 진행
- **다음 작업에서 진행할 항목:**
  - 현재 누적 변경 사항(7·8·9단계) 검토 후 커밋, 또는 설정 화면·폴백 기능 구현

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                                 | 역할                                                                                                                    |
| ---------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                                       | Flask 진입점. 페이지 4개(`/`, `/tasks`, `/tasks/new`, `/tasks/<int:task_id>`), 과제·체크리스트 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                                         | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제·체크리스트 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일, `content`/`is_done`) |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)               | Gemini 공지 분석(기본 모델 `gemini-3.5-flash-lite`). 프롬프트(10가지 원칙), JSON 스키마, 45초 하드 Deadline·서비스 재시도/Fallback 정책 계층·`_AsyncSdkCaller`(비동기 호출·클라이언트 종료), SDK 재시도 비활성+httpx timeout 설정(`HttpOptions`), 응답 검증, 오류 분류·구조화 오류 정보(`code`/`retryable`/`attempts`/`elapsed_seconds`), API 키 마스킹, 안전 진단 로깅 |
| [scripts/benchmark_models.py](file:///c:/Projects/TaskPilot/scripts/benchmark_models.py)             | 독립 Gemini 모델 호환성·응답 시간·스키마·추출 상세·Usage 토큰 비교 CLI (기본 3.8-flash/3.5-flash-lite, `--models`/`--include-3-6-flash`/`--thinking-level`, Gemini 4 opt-in) |
| [scripts/evaluate_notice_accuracy.py](file:///c:/Projects/TaskPilot/scripts/evaluate_notice_accuracy.py) | 18건 공지 정확도 검증기(`--validate-only`, `--mock`, `--live --confirm-live-api`, `--case-ids`/`--limit`/`--delay`/`--output`) |
| [tests/fixtures/notice_accuracy_dataset.json](file:///c:/Projects/TaskPilot/tests/fixtures/notice_accuracy_dataset.json) | 15개 이상 공지 유형(18건)의 가상 대학 LMS 공지 정확도 평가 데이터셋 |
| [tests/fixtures/mock_accuracy_responses.json](file:///c:/Projects/TaskPilot/tests/fixtures/mock_accuracy_responses.json) | 오프라인 정확도 검증용 고정 Mock 응답 데이터셋 |
| [tests/test_notice_accuracy_offline.py](file:///c:/Projects/TaskPilot/tests/test_notice_accuracy_offline.py) | 오프라인 정확도 데이터셋 무결성·환각/혼합/경고 실패 탐지·분리/상충/제목 개선·API 0회 호출 검증 테스트 5개 |
| [tests/test_notice_accuracy_live_harness.py](file:///c:/Projects/TaskPilot/tests/test_notice_accuracy_live_harness.py) | 실제 API 실행 모드 이중 잠금·`--case-ids`/`--limit`/`--delay`·오류/타임아웃·`api_error` 분리·JSON 저장 안전성 테스트 5개 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py)           | 가짜 응답(Mock, 운영 경로와 같은 비동기 계층 `client.aio.interactions.create`)을 쓰는 Gemini 테스트 22개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`) |
| [tests/test_benchmark_models.py](file:///c:/Projects/TaskPilot/tests/test_benchmark_models.py)       | 모델 비교 도구 선택·3.6-flash·3.1-flash-lite·Thinking 수준·출력/Usage·Dry-run·과금 안전장치·SDK 재시도 비활성(`max_attempts=1`) Mock 테스트 12개 |
| [tests/test_checklist_api.py](file:///c:/Projects/TaskPilot/tests/test_checklist_api.py)             | 체크리스트 DB 단위 테스트 9개 및 Flask API 통합·소속 검증·Cascade·대용량 ID 차단 테스트 5개                            |
| [tests/test_pages_navigation.py](file:///c:/Projects/TaskPilot/tests/test_pages_navigation.py)       | 페이지 라우트(`/`, `/tasks`, `/tasks/new`, `/tasks/<id>`) 및 하단 내비게이션 탭 활성/비활성 테스트 2개                  |
| [tests/test_tasks_logic.py](file:///c:/Projects/TaskPilot/tests/test_tasks_logic.py)                 | 전체 과제 JS 검색·상태 필터·정렬·집계·긴급도 순수 로직 및 `/api/tasks` 스키마 호환성 테스트 2개                         |
| [tests/test_tasks_page_ui.py](file:///c:/Projects/TaskPilot/tests/test_tasks_page_ui.py)             | 전체 과제 UI 로딩/오류/재시도·검색/필터/정렬·빈 상태·모바일 레이아웃·회귀 테스트 4개                                    |
| [tests/test_task_detail_delete.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_delete.py)     | 과제 상세 삭제 확인 모달·Cascade 무결성·오류 재시도·잠금·1440/390px 모달 UI 테스트 4개                               |
| [tests/test_task_detail_e2e.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_e2e.py)           | 과제 상세 페이지 14단계 통합 사용자 흐름·DB 무결성·기능 간 충돌·1440/768/390px 반응형 통합 E2E 테스트 3개            |
| [tests/test_task_detail_edit.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_edit.py)         | 과제 상세 수정 모드 진입·취소·4필드 부분 저장·유효성·중복 방지·오류 복구·XSS·1440/390px 레이아웃 테스트 4개         |
| [tests/test_task_detail_status.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_status.py)     | 과제 상세 3종 상태 전환·DB 영속성·오류 복구·중복 차단·상호 잠금·1440/390px 상태 UI 테스트 4개                       |
| [tests/test_task_detail_return_path.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_return_path.py) | 과제 상세 페이지 복귀 경로(`?from=dashboard|tasks`), Open Redirect 차단, 수정·상태 변경 후 복귀 유지 테스트 4개        |
| [tests/test_dashboard_urgency.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_urgency.py)     | 대시보드 긴급도 통일 표시·기준 일치·회귀·모바일 배지 레이아웃 검증 테스트 2개                                           |
| [tests/test_dashboard_tasks_integration.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_integration.py) | 상세 페이지·전체 과제·대시보드 간 수정/상태/마감일·정렬·긴급도/삭제/검색·필터 및 1440/768/390px 반응형 연동 통합 테스트 6개 |
| [tests/test_dashboard_tasks_ux.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_tasks_ux.py) | 대시보드·전체 과제 빈 상태/1~100건 규모/날짜·상태 예외/비배열 API 오류 회귀/중복 요청/history.back·새로고침/반응형 UX 테스트 7개 |
| [tests/test_task_form_warnings.py](file:///c:/Projects/TaskPilot/tests/test_task_form_warnings.py)   | 과제 등록 폼 AI 경고/필드 안내 분리·중복 제거·복수 과제 강조 패턴·CASE-08 유지·저장 전 중요 경고 확인 UX 프론트엔드 테스트 5개 |
| [tests/test_task_create_flow.py](file:///c:/Projects/TaskPilot/tests/test_task_create_flow.py)     | 신규 과제 등록(/tasks/new) 공지 분석·검토·수동 수정·저장·예외 복구·대시보드/목록/상세 반영 및 1440/768/390px 통합 테스트 6개 |
| [tests/test_task_create_edge_cases.py](file:///c:/Projects/TaskPilot/tests/test_task_create_edge_cases.py) | 신규 과제 등록 공지·제목·날짜/시간·AI 비동기 경합·요구사항·브라우저 탐색·접근성/모바일 사용성 경계 테스트 7개 |
| [tests/support.py](file:///c:/Projects/TaskPilot/tests/support.py)                                   | 테스트 공용 DB 격리 헬퍼(`IsolatedDbTestCase`), `app` 부트스트랩 격리 모듈, 운영 경로와 같은 비동기 Gemini 가짜 클라이언트(`fake_async_client()`) |
| [tests/gemini_local_server.py](file:///c:/Projects/TaskPilot/tests/gemini_local_server.py)           | 스크립트 기반 로컬 Gemini 호환 mock HTTP 서버(실제 소켓, 503/429/hang/drip/Retry-After, 요청 모델·클라이언트 연결 종료 감지) |
| [tests/test_gemini_sdk_contract.py](file:///c:/Projects/TaskPilot/tests/test_gemini_sdk_contract.py) | `google-genai` 3.0.0 SDK 동작 계약 테스트 14개(재시도·Retry-After·기본 무제한 timeout·호출별 timeout 덮어쓰기·drip·취소 시 연결 종료·동기/비동기 분류 동일성) |
| [tests/test_gemini_deadline.py](file:///c:/Projects/TaskPilot/tests/test_gemini_deadline.py)         | 서비스 Deadline·재시도·Fallback·오류 매핑·클라이언트 수명주기·리소스 누수 테스트 37개(실제 SDK + 로컬 소켓 서버, 정책 순수 함수, 오류 JSON 호환) |
| `templates/`                                                                                         | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `tasks.html`(전체 과제), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                                         | `api.js`(fetch 래퍼·체크리스트 API), `utils.js`(폼 검증, 날짜 분리/표시, 공통 긴급도 판별), `dashboard.js`(목록·긴급도 표시), `tasks.js`(전체 과제 로직·UI 연동), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회·수정·상태 변경·삭제·체크리스트·복귀 경로 유지) |
| `static/css/`                                                                                        | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 10가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** `d80d229`(7~9단계 반영 완료) 커밋 이후 10단계 작업 내역(`services/gemini_service.py`, `tests/test_gemini_service.py`, `scripts/benchmark_models.py`, `tests/test_benchmark_models.py`, `static/js/utils.js`, `static/js/task_form.js`, `static/css/pages.css`, `tests/test_task_form_warnings.py`, `HANDOFF.md`)이 커밋 전 작업 트리에 반영되어 있습니다.
- **11/23 (`ba02122` 이후):** `13-3F`(공지 정확도 평가기 오탐 개선: `scripts/evaluate_notice_accuracy.py`, `tests/test_notice_accuracy_offline.py`), `13-3G-2`(저장 전 중요 경고 확인 UX: `templates/task_form.html`, `static/js/task_form.js`, `static/css/pages.css`, `tests/test_task_form_warnings.py`, `tests/test_task_create_flow.py`), 12개 사례 실전 API 파일럿 검증 및 `.gitignore` 로그 정책 반영 완료(미커밋 상태 유지).

### 3. Gemini API 연동 상태

- **Mock 테스트 22개는 모두 통과합니다.** 정상 분석(`gemini-3.5-flash-lite`), 기본 모델·환경변수 우선순위/폴백, 값이 없는 필드의 null 처리, 입력 검증, 길이 제한, 키 누락 시 503, 429/503/504/502 구분 및 API 키·원본 예외 마스킹, 안전 진단 로깅·오류 분류, 날짜·스키마 검증, SDK 공개 재시도 옵션 호환성, 복수 과제 감지 및 제출 제한 프롬프트 규칙, 설정 기반 Fallback 비활성 기본 동작·동일 모델 가드·연결 수립 vs 전송/수신 오류 분리·HTTP 429/`RESOURCE_EXHAUSTED` 원인 체인 분류·Schema 실패 vs HTTP 502 로그 구분·예산 및 외부 `client` 재시도 로깅을 확인합니다.
- **Fallback 설정 환경변수(저장소 내 `.env.example` 없음, `.env` 미수정 상태):** Fallback을 켜려면 `.env`에 `GEMINI_FALLBACK_ENABLED=true`와 `GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite`를 설정할 수 있으며, 기본값은 비활성(`false`)입니다.
- **요청 형식 및 재시도/오류 정책 반영 완료:** 최신 공식 문서(2026-05 Interactions API 변경 가이드)에 맞춰 `response_mime_type` 인자를 제거하고 `response_format={"type": "text", "mime_type": "application/json", "schema": NOTICE_ANALYSIS_SCHEMA}`로 변경했으며(`build_response_format()`), 503/504 예외 분리를 적용했습니다(2026-11-24: SDK 내부 재시도는 `attempts=1`로 비활성화하고, 재시도·Fallback은 서비스 정책 계층에서 최대 2회 호출로 관리합니다).
- **실제 API 호출(`--live`) 및 기본 모델 전환:** 이전 `gemini-3.8-flash` 모델에서 503/ReadTimeout 이슈가 확인되었고, 이후 사용자 검증을 거쳐 기본 모델을 `gemini-3.5-flash-lite`로 전환했습니다(`.env`의 `GEMINI_MODEL` 및 `DEFAULT_GEMINI_MODEL` 모두 일치).
- `.env`에는 `GEMINI_API_KEY`와 `GEMINI_MODEL` 항목이 있습니다. 값은 출력하지 않았습니다.

### 4. 기존 CRUD 기능과 회귀 테스트

- CRUD API는 생성, 목록, 단건 조회, 수정, 삭제를 모두 갖추고 검증도 꼼꼼합니다.
- 회귀 테스트는 임시 DB에서 실행되어 실제 `database.db`를 건드리지 않고, 29개 시나리오가 통과합니다.
- 테스트 구조에 개선할 점이 한 가지 있습니다.
  - 29개 시나리오가 **테스트 하나**에 묶여 있어, 실패하면 어느 시나리오인지 바로 알기 어렵습니다. (기존의 `test_01` 실행 순서 의존 문제는 `IsolatedDbTestCase` 도입으로 해결됨)
- `.venv\Scripts\python.exe -m unittest discover -s tests -v` 실행 결과는 `Ran 170 tests ... OK`입니다(2026-11-24 기준, 기존 118개 + Gemini 계약·Deadline·benchmark 신규 52개).

### 5. 미구현 항목과 정리할 점

- "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
