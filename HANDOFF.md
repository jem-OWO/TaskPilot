# TaskPilot 개발 인수인계 문서

> 마지막 갱신: 2026-11-20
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

### 최근 작업 기록 (2026-11-20): 프론트엔드 AI 공지 분석 연동 및 Gemini 오류/재시도 정책 개선

- **이번 작업에서 구현/수정한 내용:**
  1. **백엔드 Gemini 요청 형식 및 오류/재시도 정책 개선:**
     - 최신 Interactions API 형식(`build_response_format()`) 적용 및 `response_mime_type` 제거
     - SDK 공개 API(`types.HttpOptions`, `types.HttpRetryOptions(attempts=2)`) 기반 자동 재시도 최대 2회(`max_retries=1`) 제한
     - 외부 API 오류를 429(`GeminiRateLimitError`), 503(`GeminiServiceUnavailableError`), 504(`GeminiTimeoutError`), 502(`GeminiAPIError`)로 세분화
  2. **프론트엔드 AI 공지 분석 기능 연동 (`/tasks/new`, 미커밋):**
     - `static/js/api.js`에 `analyzeNotice(rawNotice)` 추가 (`POST /api/ai/analyze-notice` 호출 후 `body.success === true` 및 `body.data`가 배열이 아닌 일반 객체인지 검증한 뒤 `body.data` 반환, 형식 불일치 시 `ApiError(502)` 발생)
     - `templates/task_form.html`에서 공지 원문(`#raw_notice`) 섹션을 과제 입력 필드 상단으로 이동하고 AI 분석 버튼(`#analyze-btn`) 및 안내 영역(`#analyze-feedback`, `aria-live="polite"`, 초기 숨김) 추가
     - `static/js/utils.js`에 `NOTICE_MAX = 20000`, `validateNoticeInput()`, `mergeNoticeAnalysis()` 추가
     - `static/js/task_form.js`에 AI 분석 클릭 핸들러, `isAnalyzing` 로딩/잠금(`finally` 복구, 저장 버튼과 상호 잠금), 분석 결과 자동 채우기(`null`/빈 배열 시 기존 입력 보존, `due_date`만 있고 `due_time=null`이면 시간 비움, `requirements` 줄바꿈 결합, `#title-counter` 갱신 및 60자 초과 비절단 경고, 해결된 필드 오류 정리), `textContent` 기반 XSS 안전 경고/성공/오류 렌더링 구현
     - `static/css/pages.css`에 `.alert-warning`, `.notice-analyze-actions`, `.analyze-btn`, `.analyze-feedback-*`, 모바일 반응형 스타일 추가
- **변경된 파일과 역할:**
  - `services/gemini_service.py`: Gemini Interactions API 요청 포맷, 재시도 제한(`attempts=2`), 429/503/504/502 예외 세분화
  - `tests/test_gemini_service.py`: 백엔드 Gemini Mock 테스트(13개) 및 CRUD 회귀 테스트(1개, 29개 시나리오)
  - `static/js/api.js`: `analyzeNotice(rawNotice)` API 클라이언트 함수 추가
  - `static/js/utils.js`: 공지 입력 검증(`validateNoticeInput`) 및 AI 분석 결과 병합(`mergeNoticeAnalysis`) 순수 함수 추가
  - `static/js/task_form.js`: 과제 등록 화면 AI 공지 분석 이벤트, 상태 잠금, DOM 반영 및 불확실성/오류 안내 렌더링
  - `templates/task_form.html`: 공지 원문 상단 배치, `#analyze-btn`, `#analyze-feedback` 마크업 추가
  - `static/css/pages.css`: AI 분석 버튼, `.alert-warning`, 불확실 항목 목록 및 모바일 레이아웃 스타일 추가
- **실행한 테스트와 결과:**
  - 백엔드/회귀 테스트: `python tests/test_gemini_service.py` → 14개 테스트 모두 통과(`OK`)
  - 프론트엔드 V8/DOM 통합 테스트(외부 scratch Headless Chrome 실행): JS 문법 검사, `api.analyzeNotice()` 요청/응답 구조, 폼 자동 채우기, `null` 보존, `due_time=null` 처리, `requirements` 줄바꿈 변환, 제목 카운터/60자 초과 경고, XSS 방어(`textContent`), `isAnalyzing` 중복 요청·제출 차단 및 `finally` 복구, 400/429/502/503/504 오류 표시까지 10개 항목 모두 통과(`ALL_FRONTEND_TESTS_PASSED`)
- **현재 확인된 문제와 미해결 사항:**
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
  - 대시보드에서 과제 상세 조회·수정·삭제·상태 변경 UI 및 `checklists` 연동은 아직 구현되지 않음
- **다음 작업에서 진행할 항목:**
  - 과제 상세 조회 / 수정 / 삭제 / 상태 변경 UI 구현 또는 체크리스트(`checklists`) 기능 구현
  - 서버 혼잡 완화 시 `python tests/test_gemini_service.py --live` 확인

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 2개(`/`, `/tasks/new`), 과제 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일)           |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `task_form.html`(과제 등록)                                |
| `static/js/`                                                                               | `api.js`(fetch 래퍼), `utils.js`(폼 검증, 날짜 표시), `dashboard.js`(목록 표시), `task_form.js`(등록 처리)              |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** 프론트엔드 AI 공지 분석 연동 변경 사항(`static/js/api.js`, `static/js/utils.js`, `static/js/task_form.js`, `static/css/pages.css`, `templates/task_form.html`, `HANDOFF.md`)은 **아직 커밋되지 않은 상태(uncommitted changes in working tree)**입니다.

### 3. Gemini API 연동 상태

- **Mock 테스트 13개는 모두 통과합니다.** 정상 분석, 값이 없는 필드의 null 처리, 입력 검증, 길이 제한, 키 누락 시 503, 429/503/504/502 구분 및 API 키·원본 예외 마스킹, 날짜·스키마 검증, SDK 공개 재시도 옵션(`HttpOptions`/`HttpRetryOptions`) 호환성을 확인합니다.
- **요청 형식 및 재시도/오류 정책 반영 완료:** 최신 공식 문서(2026-05 Interactions API 변경 가이드)에 맞춰 `response_mime_type` 인자를 제거하고 `response_format={"type": "text", "mime_type": "application/json", "schema": NOTICE_ANALYSIS_SCHEMA}`로 변경했으며(`build_response_format()`), `attempts=2` 재시도 제한 및 503/504 예외 분리를 적용했습니다.
- **실제 API 호출(`--live`):** 이전 진단 호출에서 Google 서버 측 `gemini-3.8-flash` 모델의 일시적 수요 급증(HTTP 503 `high demand`)이 확인되었으며, 서버 혼잡 완화 시 `python tests/test_gemini_service.py --live`로 최종 확인할 예정입니다.
- `.env`에는 `GEMINI_API_KEY`와 `GEMINI_MODEL` 항목이 있습니다. 값은 출력하지 않았습니다.

### 4. 기존 CRUD 기능과 회귀 테스트

- CRUD API는 생성, 목록, 단건 조회, 수정, 삭제를 모두 갖추고 검증도 꼼꼼합니다.
- 회귀 테스트는 임시 DB에서 실행되어 실제 `database.db`를 건드리지 않고, 29개 시나리오가 통과합니다.
- 테스트 구조에 개선할 점이 두 가지 있습니다.
  - 29개 시나리오가 **테스트 하나**에 묶여 있어, 실패하면 어느 시나리오인지 바로 알기 어렵습니다.
  - `test_01`의 "DB가 비어 있다"는 확인은 테스트 실행 순서에 의존합니다.
- `python tests/test_gemini_service.py` 실행 결과는 `Ran 14 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- 과제 상세, 수정, 삭제, 상태 변경 화면이 없습니다. API만 있습니다.
- `checklists` 테이블은 만들어져 있지만 API와 화면이 없습니다([db.py#L25-L33](file:///c:/Projects/TaskPilot/db.py#L25-L33)).
- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
