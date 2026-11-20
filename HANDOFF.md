# TaskPilot 개발 인수인계 문서

> 마지막 갱신: 2026-11-21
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

### 최근 작업 기록 (2026-11-21): 전체 과제 화면 3단계(UI 및 데이터 연동 구현)

- **이번 작업에서 구현/수정한 내용:**
  1. **전체 과제 템플릿 UI 컨트롤 및 스크립트 연결 (`templates/tasks.html`):**
     - 검색 입력창(`#tasks-search`)·지우기 버튼(`#tasks-search-clear`), 정렬 셀렉트(`#tasks-sort`: 마감 임박순/마감 늦은 순/최신 등록순), 상태별 개수 배지가 포함된 4개 필터 칩(`전체`/`할 일`/`진행 중`/`완료`, `aria-pressed`)을 배치하고 `utils.js`, `api.js`, `tasks.js`를 연결했습니다.
  2. **데이터 연동, 긴급도 시각화 및 상태 분기 (`static/js/tasks.js`):**
     - 페이지 진입 시 `api.getTasks()`로 과제를 불러와 2단계 `queryTasks()`와 결합해 실시간 검색·필터·정렬·상태별 개수 갱신을 처리합니다.
     - `getDueUrgency(task, now)`를 추가해 미완료 과제의 마감 지남(`마감 지남`, `.badge-urgent`)과 24시간 이내(`마감 임박`, `.badge-warning`)를 표시하고 완료(`done`)·마감 없음 과제는 일반 표시합니다.
     - 로딩, 오류+`다시 시도`, 등록 과제 0건(새 과제 등록 링크) vs 검색/필터 결과 0건(`필터 초기화` 버튼)을 구분하며, 카드 링크를 `/tasks/<id>?from=tasks`로 연결하고 `textContent`만 사용해 XSS를 방지했습니다.
  3. **반응형 스타일 추가 (`static/css/pages.css`):**
     - 기존 `tokens.css` 변수를 재사용해 `.badge-warning`, `.tasks-controls`, `.tasks-toolbar-row`, `.tasks-filter-chip`, `.task-badges`, `.is-overdue` 및 `480px` 이하 모바일 스택 레이아웃을 추가했습니다.
  4. **UI·레이아웃·회귀 테스트 추가 (`tests/test_tasks_logic.py`, `tests/test_tasks_page_ui.py`):**
     - `getDueUrgency` 단위 테스트와 함께 로딩/오류/재시도, 검색·필터·정렬, 개수 표시, 빈 상태 분기, 지연·임박·완료 예외, `/tasks/<id>?from=tasks`·`/` 회귀, 모바일 폭(`360px` 프레임/`390px` 뷰포트) 가로 넘침 없음 검증 테스트 4건을 추가했습니다.
- **변경된 파일과 역할:**
  - `templates/tasks.html`: 검색·정렬·상태 필터 UI 및 스크립트 연결
  - `static/js/tasks.js`: `getDueUrgency()` 및 `/tasks` UI 컨트롤러(`initTasksPage`) 추가
  - `static/css/pages.css`: 전체 과제 툴바·필터 칩·경고 배지·지연 카드·모바일 반응형 스타일 추가
  - `tests/test_tasks_logic.py`: `getDueUrgency` 테스트 추가 및 3단계 호환 정적 검증 보완
  - `tests/test_tasks_page_ui.py` (신규): `/tasks` UI 상호작용, 빈/오류 상태, 모바일 레이아웃, 회귀 통합 테스트 4건
- **실행한 테스트와 결과:**
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` → **36개 모두 통과(`OK`)**
- **현재 확인된 문제와 미해결 사항:**
  - 하단 내비게이션의 `'설정'` 탭은 추후 작업으로 분리되어 비활성 상태 유지
  - 현재 상세 페이지(`templates/task_detail.html`, `static/js/task_detail.js`)의 뒤로 가기 링크는 `/`로 고정되어 있어 추후 `?from=tasks` 복귀 경로 반영 검토 가능
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
- **다음 작업에서 진행할 항목:**
  - 설정 화면 구현, 상세 페이지 `?from=tasks` 복귀 및 대시보드 긴급도 연동 검토, 또는 현재 변경 사항 커밋 정리

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 4개(`/`, `/tasks`, `/tasks/new`, `/tasks/<int:task_id>`), 과제·체크리스트 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제·체크리스트 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일, `content`/`is_done`) |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| [tests/test_checklist_api.py](file:///c:/Projects/TaskPilot/tests/test_checklist_api.py)   | 체크리스트 DB 단위 테스트 9개 및 Flask API 통합·소속 검증·Cascade·대용량 ID 차단 테스트 5개                            |
| [tests/test_pages_navigation.py](file:///c:/Projects/TaskPilot/tests/test_pages_navigation.py) | 페이지 라우트(`/`, `/tasks`, `/tasks/new`, `/tasks/<id>`) 및 하단 내비게이션 탭 활성/비활성 테스트 2개                  |
| [tests/test_tasks_logic.py](file:///c:/Projects/TaskPilot/tests/test_tasks_logic.py)       | 전체 과제 JS 검색·상태 필터·정렬·집계·긴급도 순수 로직 및 `/api/tasks` 스키마 호환성 테스트 2개                         |
| [tests/test_tasks_page_ui.py](file:///c:/Projects/TaskPilot/tests/test_tasks_page_ui.py)   | 전체 과제 UI 로딩/오류/재시도·검색/필터/정렬·빈 상태·모바일 레이아웃·회귀 테스트 4개                                    |
| [tests/support.py](file:///c:/Projects/TaskPilot/tests/support.py)                         | 테스트 공용 DB 격리 헬퍼(`IsolatedDbTestCase`) 및 `app` 부트스트랩 격리 모듈                                            |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `tasks.html`(전체 과제), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                               | `api.js`(fetch 래퍼·체크리스트 API), `utils.js`(폼 검증, 날짜 분리/표시), `dashboard.js`(목록 표시), `tasks.js`(전체 과제 로직·UI 연동), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회·수정·상태 변경·삭제·체크리스트) |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** 전체 과제 화면 3단계(`templates/tasks.html`, `static/js/tasks.js`, `static/css/pages.css`, `tests/test_tasks_logic.py`, `tests/test_tasks_page_ui.py`, `HANDOFF.md`) 변경 사항이 커밋 전 작업 트리에 반영되어 있습니다.

### 3. Gemini API 연동 상태

- **Mock 테스트 13개는 모두 통과합니다.** 정상 분석, 값이 없는 필드의 null 처리, 입력 검증, 길이 제한, 키 누락 시 503, 429/503/504/502 구분 및 API 키·원본 예외 마스킹, 날짜·스키마 검증, SDK 공개 재시도 옵션(`HttpOptions`/`HttpRetryOptions`) 호환성을 확인합니다.
- **요청 형식 및 재시도/오류 정책 반영 완료:** 최신 공식 문서(2026-05 Interactions API 변경 가이드)에 맞춰 `response_mime_type` 인자를 제거하고 `response_format={"type": "text", "mime_type": "application/json", "schema": NOTICE_ANALYSIS_SCHEMA}`로 변경했으며(`build_response_format()`), `attempts=2` 재시도 제한 및 503/504 예외 분리를 적용했습니다.
- **실제 API 호출(`--live`):** 이전 진단 호출에서 Google 서버 측 `gemini-3.8-flash` 모델의 일시적 수요 급증(HTTP 503 `high demand`)이 확인되었으며, 서버 혼잡 완화 시 `python tests/test_gemini_service.py --live`로 최종 확인할 예정입니다.
- `.env`에는 `GEMINI_API_KEY`와 `GEMINI_MODEL` 항목이 있습니다. 값은 출력하지 않았습니다.

### 4. 기존 CRUD 기능과 회귀 테스트

- CRUD API는 생성, 목록, 단건 조회, 수정, 삭제를 모두 갖추고 검증도 꼼꼼합니다.
- 회귀 테스트는 임시 DB에서 실행되어 실제 `database.db`를 건드리지 않고, 29개 시나리오가 통과합니다.
- 테스트 구조에 개선할 점이 한 가지 있습니다.
  - 29개 시나리오가 **테스트 하나**에 묶여 있어, 실패하면 어느 시나리오인지 바로 알기 어렵습니다. (기존의 `test_01` 실행 순서 의존 문제는 `IsolatedDbTestCase` 도입으로 해결됨)
- `.venv\Scripts\python.exe -m unittest discover -s tests -v` 실행 결과는 `Ran 36 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
