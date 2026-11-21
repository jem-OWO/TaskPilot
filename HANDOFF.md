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
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)               | Gemini 공지 분석(기본 모델 `gemini-3.5-flash-lite`). 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류, API 키 마스킹, 안전 진단 로깅 |
| [scripts/benchmark_models.py](file:///c:/Projects/TaskPilot/scripts/benchmark_models.py)             | 독립 Gemini 모델 호환성·응답 시간·스키마 검증 비교 CLI (기본 3.8-flash/3.5-flash-lite, Gemini 4 opt-in)                |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py)           | 가짜 응답(Mock)을 쓰는 Gemini 테스트 16개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| [tests/test_benchmark_models.py](file:///c:/Projects/TaskPilot/tests/test_benchmark_models.py)       | 모델 비교 도구 선택·과금 안전장치·오류 분류·민감정보 비노출 Mock 테스트 4개                                             |
| [tests/test_checklist_api.py](file:///c:/Projects/TaskPilot/tests/test_checklist_api.py)             | 체크리스트 DB 단위 테스트 9개 및 Flask API 통합·소속 검증·Cascade·대용량 ID 차단 테스트 5개                            |
| [tests/test_pages_navigation.py](file:///c:/Projects/TaskPilot/tests/test_pages_navigation.py)       | 페이지 라우트(`/`, `/tasks`, `/tasks/new`, `/tasks/<id>`) 및 하단 내비게이션 탭 활성/비활성 테스트 2개                  |
| [tests/test_tasks_logic.py](file:///c:/Projects/TaskPilot/tests/test_tasks_logic.py)                 | 전체 과제 JS 검색·상태 필터·정렬·집계·긴급도 순수 로직 및 `/api/tasks` 스키마 호환성 테스트 2개                         |
| [tests/test_tasks_page_ui.py](file:///c:/Projects/TaskPilot/tests/test_tasks_page_ui.py)             | 전체 과제 UI 로딩/오류/재시도·검색/필터/정렬·빈 상태·모바일 레이아웃·회귀 테스트 4개                                    |
| [tests/test_task_detail_return_path.py](file:///c:/Projects/TaskPilot/tests/test_task_detail_return_path.py) | 과제 상세 페이지 복귀 경로(`?from=dashboard|tasks`), Open Redirect 차단, 수정·상태 변경 후 복귀 유지 테스트 4개        |
| [tests/test_dashboard_urgency.py](file:///c:/Projects/TaskPilot/tests/test_dashboard_urgency.py)     | 대시보드 긴급도 통일 표시·기준 일치·회귀·모바일 배지 레이아웃 검증 테스트 2개                                           |
| [tests/support.py](file:///c:/Projects/TaskPilot/tests/support.py)                                   | 테스트 공용 DB 격리 헬퍼(`IsolatedDbTestCase`) 및 `app` 부트스트랩 격리 모듈                                            |
| `templates/`                                                                                         | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `tasks.html`(전체 과제), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                                         | `api.js`(fetch 래퍼·체크리스트 API), `utils.js`(폼 검증, 날짜 분리/표시, 공통 긴급도 판별), `dashboard.js`(목록·긴급도 표시), `tasks.js`(전체 과제 로직·UI 연동), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회·수정·상태 변경·삭제·체크리스트·복귀 경로 유지) |
| `static/css/`                                                                                        | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** 7단계(진단 로깅)·8단계(벤치마크 도구)·9단계(기본 모델 `gemini-3.5-flash-lite` 변경) 작업 내역(`services/gemini_service.py`, `tests/test_gemini_service.py`, `scripts/benchmark_models.py`, `tests/test_benchmark_models.py`, `HANDOFF.md`)이 커밋 전 작업 트리에 반영되어 있습니다.

### 3. Gemini API 연동 상태

- **Mock 테스트 16개는 모두 통과합니다.** 정상 분석(`gemini-3.5-flash-lite`), 기본 모델·환경변수 우선순위/폴백, 값이 없는 필드의 null 처리, 입력 검증, 길이 제한, 키 누락 시 503, 429/503/504/502 구분 및 API 키·원본 예외 마스킹, 안전 진단 로깅·오류 분류, 날짜·스키마 검증, SDK 공개 재시도 옵션 호환성을 확인합니다.
- **요청 형식 및 재시도/오류 정책 반영 완료:** 최신 공식 문서(2026-05 Interactions API 변경 가이드)에 맞춰 `response_mime_type` 인자를 제거하고 `response_format={"type": "text", "mime_type": "application/json", "schema": NOTICE_ANALYSIS_SCHEMA}`로 변경했으며(`build_response_format()`), `attempts=2` 재시도 제한 및 503/504 예외 분리를 적용했습니다.
- **실제 API 호출(`--live`) 및 기본 모델 전환:** 이전 `gemini-3.8-flash` 모델에서 503/ReadTimeout 이슈가 확인되었고, 이후 사용자 검증을 거쳐 기본 모델을 `gemini-3.5-flash-lite`로 전환했습니다(`.env`의 `GEMINI_MODEL` 및 `DEFAULT_GEMINI_MODEL` 모두 일치).
- `.env`에는 `GEMINI_API_KEY`와 `GEMINI_MODEL` 항목이 있습니다. 값은 출력하지 않았습니다.

### 4. 기존 CRUD 기능과 회귀 테스트

- CRUD API는 생성, 목록, 단건 조회, 수정, 삭제를 모두 갖추고 검증도 꼼꼼합니다.
- 회귀 테스트는 임시 DB에서 실행되어 실제 `database.db`를 건드리지 않고, 29개 시나리오가 통과합니다.
- 테스트 구조에 개선할 점이 한 가지 있습니다.
  - 29개 시나리오가 **테스트 하나**에 묶여 있어, 실패하면 어느 시나리오인지 바로 알기 어렵습니다. (기존의 `test_01` 실행 순서 의존 문제는 `IsolatedDbTestCase` 도입으로 해결됨)
- `.venv\Scripts\python.exe -m unittest discover -s tests -v` 실행 결과는 `Ran 49 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
