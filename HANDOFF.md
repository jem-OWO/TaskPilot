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

### 최근 작업 기록 (2026-11-21): M1 대용량 정수 ID `OverflowError` 방지 구현

- **이번 작업에서 구현/수정한 내용:**
  1. **SQLite 64비트 양의 정수 ID 검증 함수 추가 (`db.py`):**
     - `SQLITE_MIN_INT = -(2**63)`, `SQLITE_MAX_INT = 2**63 - 1` 상수와 `is_valid_id(value)`(`isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= SQLITE_MAX_INT`)를 추가했습니다.
     - `get_task`, `update_task`, `delete_task`, `get_checklists`, `get_checklist`, `create_checklist`, `update_checklist`, `delete_checklist` 모두 범위 밖 ID 입력 시 SQLite 쿼리를 실행하지 않고 즉시 안전하게 반환(`None`/`False`/`[]`/`LookupError`)하도록 방어했습니다.
  2. **API 경계 ID 검증 적용 (`app.py`):**
     - 과제(`GET`/`PUT`/`DELETE /api/tasks/<task_id>`) 및 체크리스트(`GET`/`POST /api/tasks/<task_id>/checklists`, `PUT`/`DELETE /api/tasks/<task_id>/checklists/<checklist_id>`) 라우트에서 SQLite 호출 전 `is_valid_id()`를 검사해 범위 밖 ID에 대해 HTTP 500 대신 기존 계약과 동일한 HTTP 404 JSON(`{"error": ...}`)을 반환합니다.
  3. **대용량 및 비양수 ID 테스트 추가 (`tests/test_checklist_api.py`):**
     - `ChecklistDbTest.test_09_out_of_range_ids_skip_sqlite_queries` 및 `ChecklistApiTest.test_05_large_and_zero_ids_return_404_without_overflow`를 추가해 `9223372036854775808`(2^63), `0`, `-1`, 경계값 `9223372036854775807`에서 `OverflowError` 없이 SQLite 미호출 및 404 반환을 검증했습니다.
- **변경된 파일과 역할:**
  - `db.py`: `SQLITE_MIN_INT`, `SQLITE_MAX_INT`, `is_valid_id()` 추가 및 모든 ID 기반 함수 방어 적용
  - `app.py`: 과제·체크리스트 API 라우트 경계에서 `is_valid_id()` 검증 및 일관된 404 반환
  - `tests/test_checklist_api.py`: 대용량·비양수 ID 차단 및 SQLite 미호출 검증 테스트 2개 추가
- **실행한 테스트와 결과:**
  - 전체 테스트: `python -m unittest discover -s tests -v` → **28개 모두 통과(`OK`)**
- **현재 확인된 문제와 미해결 사항:**
  - M1(대용량 정수 ID `OverflowError` → 500) 해결 완료
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
  - 상단/하단 내비게이션의 "전체 과제"와 "설정" 탭은 아직 미구현(비활성 상태)
- **다음 작업에서 진행할 항목:**
  - 전체 과제 필터/검색 뷰 또는 설정 페이지 구현, 혹은 현재까지 변경 사항 커밋 정리

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 3개(`/`, `/tasks/new`, `/tasks/<int:task_id>`), 과제·체크리스트 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제·체크리스트 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일, `content`/`is_done`) |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| [tests/test_checklist_api.py](file:///c:/Projects/TaskPilot/tests/test_checklist_api.py)   | 체크리스트 DB 단위 테스트 9개 및 Flask API 통합·소속 검증·Cascade·대용량 ID 차단 테스트 5개                            |
| [tests/support.py](file:///c:/Projects/TaskPilot/tests/support.py)                         | 테스트 공용 DB 격리 헬퍼(`IsolatedDbTestCase`) 및 `app` 부트스트랩 격리 모듈                                            |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                               | `api.js`(fetch 래퍼·체크리스트 API), `utils.js`(폼 검증, 날짜 분리/표시), `dashboard.js`(목록 표시), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회·수정·상태 변경·삭제·체크리스트) |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** M1 대용량 정수 ID 방어(`db.py`, `app.py`, `tests/test_checklist_api.py`, `HANDOFF.md`) 및 이전 작업 변경 사항은 **아직 커밋되지 않은 상태(uncommitted changes in working tree)**입니다.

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
- `python -m unittest discover -s tests -v` 실행 결과는 `Ran 28 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
