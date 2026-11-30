# TaskPilot 3회차 AI 협업 검증 기록

> 작성 기준일: 2026-11-29  
> 조사 기준 저장소: `TaskPilot` (`main` 브랜치, 커밋 `b62d95a` ~ `40082e5`, 총 46개 커밋)  
> 작성 원칙: 저장소의 소스 코드, Git 이력, 테스트 코드, `HANDOFF.md`, 파일럿 로그에서 직접 확인된 사실만 확정 사실로 기록하였으며, 저장소만으로 확인할 수 없는 항목은 `[추가 확인 필요]`로 구분하여 표기하였다.

---

## 1. 프로젝트 개요

**TaskPilot**은 대학 LMS 강의 공지사항에서 과제 정보를 자동으로 추출하고, 과제와 하위 체크리스트를 관리할 수 있도록 구현한 Flask 기반 웹 애플리케이션이다.

- **개발 기간 및 이력 규모**: 2026-11-10(`b62d95a`) ~ 2026-11-24(`40082e5`), 총 46개 커밋
- **주요 기술 스택** (`requirements.txt` 및 소스 코드 기준):
  - 백엔드: Python 3.11+ (개발 가상환경 Python 3.12.6, `services/gemini_service.py` 시작 시점 버전 검증), `Flask==3.1.3`, `gunicorn==26.2.0`, `python-dotenv==1.2.4`
  - 데이터베이스: SQLite (`db.py`, `tasks`·`checklists` 테이블, `PRAGMA foreign_keys = ON`, `ON DELETE CASCADE`)
  - AI 연동: Google 공식 SDK `google-genai==3.0.0` (Interactions API, Structured Output JSON Schema, 기본 모델 `gemini-3.5-flash-lite`)
  - 프런트엔드: Jinja2 템플릿(`templates/`), 바닐라 JavaScript(`static/js/`), 모듈화된 CSS(`static/css/` 4종)
- **핵심 기능**:
  1. 과제 CRUD 및 마감일 긴급도·검색·상태 필터·정렬(`/`, `/tasks`, `/tasks/new`, `/tasks/<id>`, `/api/tasks*`)
  2. 과제별 하위 체크리스트 CRUD 및 진행률 관리(`/api/tasks/<id>/checklists*`)
  3. Gemini Interactions API 기반 공지 원문 분석(`POST /api/ai/analyze-notice`) — 과제명·과목명·마감 날짜·마감 시간·요구사항·불확실 항목(`uncertain_fields`)을 구조화해 추출하되 DB에 자동 저장하지 않고 사용자 검토·확인 후 등록
  4. Railway 배포 환경을 고려한 `DATABASE_PATH` 환경변수 지원, 45초 요청 예산(Deadline), 클라이언트 분석 취소 UI, SSE 스트리밍(`stream=True`) 응답 처리
- **현재 미구현/정리 항목** (`HANDOFF.md` 기준): 하단 내비게이션 `'설정'` 탭 비활성 상태, `requirements.txt` UTF-16 인코딩, `.env.example` 및 `README.md` 미작성.

---

## 2. 활용한 AI 도구 및 역할

### 2.1 저장소에서 확인된 AI 협업 구조 및 통제 규칙

저장소의 `AGENTS.md`, `HANDOFF.md`, Git 커밋 이력에서 확인되는 AI 협업 운영 방식은 다음과 같다.

| 구분 | 저장소에서 확인된 역할 및 통제 원칙 | 근거 파일 |
|---|---|---|
| 개발 협업 에이전트 (구현·테스트·문서화) | 코드 초안 작성, 단위·통합·계약·브라우저 테스트 작성, 오프라인 정확도 평가 도구 구축, 작업 종료 시 `HANDOFF.md` 갱신 | `AGENTS.md`, `HANDOFF.md` |
| 독립 감사 및 후속 점검 역할 | 서비스 계층 타임아웃·재시도·Deadline 구현에 대해 별도 감사(조건부 승인) 수행 및 P2/P3 결함 도출(`asyncio.run()` DNS 종료 지연, Python 버전 가드, `Retry-After` 비정상 값, `attempts` 의미 불일치) | `HANDOFF.md` (2026-11-24 감사 후속 기록) |
| 개발자 (`jaemin`)의 통제·승인 역할 | `AGENTS.md` 규칙상 Git commit·push는 개발자의 명시적 요청 시에만 수행. 실제 Gemini API 호출(`--live`, 파일럿 평가), 기본 모델 전환(`gemini-3.5-flash-lite`), 45초 하드 Deadline 수용 여부, 배포 환경 실행 및 외부 로그 대조는 개발자가 직접 승인·판단 | `AGENTS.md`, `HANDOFF.md`, Git 커밋 이력(전 커밋 작성자 `jaemin`) |
| 서비스 런타임 AI API | 사용자 공지 원문에서 구조화된 과제 정보를 추출하는 런타임 추론 엔진 (`google-genai` Interactions API, 기본 모델 `gemini-3.5-flash-lite`) | `services/gemini_service.py` |

### 2.2 AI 도구별 역할 구분에 대한 한계 및 보완 필요 사항

- 저장소 내 `HANDOFF.md`, `AGENTS.md`, Git 커밋 메시지에는 **특정 AI 도구명(ChatGPT, Antigravity, Claude Code 등)이 어느 개발 단계를 담당했는지 기록되어 있지 않다.**
- 따라서 본 문서에서는 확인되지 않은 도구명을 임의로 배정하지 않았으며, 제출 전 개발자가 실제 사용한 도구 분담을 아래와 같이 직접 보완해야 한다.
  - `[추가 확인 필요]` 기획·설계·트러블슈팅 논의에 활용한 AI 도구(예: ChatGPT 등)의 구체적 역할
  - `[추가 확인 필요]` 코드 구현·테스트 작성·독립 감사에 각각 어떤 코딩 에이전트(예: Antigravity, Claude Code 등)를 사용했는지 여부

---

## 3. 개발 단계별 AI 협업 및 검증 내역

아래 표는 46개 Git 커밋과 `HANDOFF.md` 작업 기록을 기준으로, 개발 단계별 AI 제안/생성 내역, 개발자의 검토·수정·판단, 검증 방법 및 결과를 정리한 것이다. 각 커밋 내부에서 AI가 작성한 코드와 개발자가 직접 수정한 코드의 미세한 경계는 Git 이력만으로 분리할 수 없으므로, 확인된 검토·수정·승인 사항 중심으로 기술하고 미확인 부분은 `[추가 확인 필요]`로 표시하였다.

| 개발 단계 | AI가 제안하거나 생성한 내용 | 개발자의 검토 및 수정 | 검증 방법 | 검증 결과 |
|---|---|---|---|---|
| **1단계: 기본 서비스 골격 및 과제 CRUD** (`b62d95a`~`855784b`, 11/10~11/17) | Flask 앱 초기 구성(`app.py`), SQLite `tasks`/`checklists` 스키마 및 CRUD(`db.py`), REST API(`/api/tasks*`), 디자인 시스템(`tokens`/`layout`/`components`/`pages.css`), 대시보드·과제 등록 화면 초안 생성 | `app.py` 시작 시 `init_db()` 자동 연결(`2fd5361`), 필드 화이트리스트(`TASK_FIELDS`, `UPDATABLE_FIELDS`)·`due_date` 형식(`YYYY-MM-DD HH:MM`) 검증 구조 확인 및 커밋. `[추가 확인 필요: 초기 UI/API 초안 중 개발자가 직접 수정한 세부 항목]` | 이후 `TaskCrudRegressionTest`(29개 시나리오) 및 페이지 라우트 테스트로 회귀 검증 | 과제 CRUD 29개 시나리오 회귀 테스트 통과(`HANDOFF.md` 기록) |
| **2단계: Gemini API 초기 연동 및 형식 수정** (`a3075a3`, `14772b3`, `2a99754`, 11/20) | `services/gemini_service.py` 초안 생성(Interactions API, 6필드 JSON Schema, `<raw_notice>` 태그, 9가지 원칙, 20,000자 제한, Mock 테스트 12개). 등록 화면 AI 분석 연동(`2a99754`) | 초안(`a3075a3`)이 2026-05 Interactions API에서 제거된 최상위 `response_mime_type`을 사용함을 사전 검토로 발견(`7b85ad9` `HANDOFF.md`). `build_response_format()` 구조로 수정하고 HTTP 503/504 예외 분리·API 키 마스킹을 반영(`14772b3`) | `tests/test_gemini_service.py` Mock 단위·통합 테스트 및 `test_01` 호출 인자(`response_mime_type` 미전달) 계약 검증 | 수정 후 Mock 테스트 및 CRUD 회귀 테스트 통과(`HANDOFF.md` 기록) |
| **3단계: 상세·수정·상태·삭제·체크리스트·전체 과제** (`1e7e08d`~`035cfad`, 11/21) | 과제 상세(`/tasks/<id>`), 인라인 수정, 상태 전환, 삭제 확인 모달, 체크리스트 백엔드·프런트엔드 CRUD, 전체 과제 검색·필터·정렬, 복귀 경로(`?from=`), 긴급도 표시 통일 구현 | 테스트 실행 순서 의존 및 실제 `database.db` 오염 방지를 위해 `tests/support.py` `IsolatedDbTestCase` 도입(`f5448f2`). 64비트 정수 초과 ID 요청 시 SQLite `OverflowError`(500) 가능성을 발견해 `db.is_valid_id()` 사전 차단 추가(`51b0fe6`). Open Redirect 방지 및 긴급도 기준 통일 확인 | `test_checklist_api`, `test_pages_navigation`, `test_tasks_logic`, `test_tasks_page_ui`, `test_task_detail_return_path`, `test_dashboard_urgency` 실행 | 체크리스트·오버플로우 차단·내비게이션·전체 과제·긴급도 테스트 전부 통과(`HANDOFF.md` 기록; 이번 세션에서도 `test_checklist_api` 20건 직접 통과 확인) |
| **4단계: 모델 벤치마크·기본 모델 전환·Fallback·경고 UX** (`d80d229`, `76f26b7`, 11/21~11/22) | `scripts/benchmark_models.py` 작성, 복수 과제 감지 원칙(원칙 9) 및 제출 제한 추출(원칙 6) 보완, 설정 기반 Fallback 구조 구현, AI 경고·필드 누락 분리 UX(`task_form.js`) 구현 | `gemini-3.8-flash`(503/ReadTimeout) 및 `gemini-3.6-flash`(기본 `30656ms`, `minimal` `30688ms` 모두 ReadTimeout) 실측 실패 확인 후 기본 모델을 `gemini-3.5-flash-lite`로 전환(`d80d229`). `gemini-3.1-flash-lite`(2027-05-07 종료 예정)는 기본 모델로 채택하지 않고 `GEMINI_FALLBACK_ENABLED=false` 기본 비활성 후보로만 유지. 429·원인 불명 연결 오류·ReadTimeout 자동 Fallback 차단 | 모델별 단독 실측 벤치마크, `test_benchmark_models`(11건), `test_gemini_service`(22건), `test_task_form_warnings`(3건) | `gemini-3.5-flash-lite` 복합 샘플 4/4 HTTP 200(`3.69~4.39s`) 통과, Mock 전체 65건 통과(`HANDOFF.md` 기록) |
| **5단계: 통합·E2E·경계 조건 테스트 및 결함 수정** (`b9754f5`~`daaca9f`, 11/22) | 상세 수정/상태/삭제/14단계 E2E, 대시보드-목록 연동·UX, 과제 등록 흐름·경계 조건 테스트(Headless Chrome 포함) 작성 | 테스트 중 발견된 실제 결함 2건 수정: ① `GET /api/tasks` 비배열 JSON(200) 반환 시 빈 화면 오표시 → `api.js`에 `Array.isArray()` 검증 추가(`4d50be7`), ② AI 분석 중 공지 원문 변경 시 지연된 이전 응답이 새 폼 덮어쓰기 → `analyzeRequestSeq`·원문 대조 가드 추가(`daaca9f`) | Headless Chrome(1440/768/390px) 결합 통합 테스트 및 전체 테스트 스위트 실행 | 결함 2건 회귀 테스트 포함 전체 106건 통과(`HANDOFF.md` 기록) |
| **6단계: AI 분석 정확도 평가 및 중요 경고 확인 UX** (`5646e1f`~`39ab22b`, 11/22~11/23) | 가상 대학 공지 18건 데이터셋, 10개 차원 오프라인/라이브 평가기(`--live --confirm-live-api` 이중 잠금), 중요 경고 저장 전 확인 체크박스 UX(`88a4b97`) 구현 | 1차 파일럿(`CASE-08` HTTP 503)에서 API 오류가 모델 품질 실패로 집계되는 문제를 발견해 `api_error`/`not_evaluated`로 분리(`13-3B-2A`). 분리 요구사항·상충 조건 오탐을 평가기 개선(`538b0e7`)으로 해소. 신규 파일럿 로그 커밋 방지를 위해 `.gitignore` 정책 수립(`39ab22b`) | 오프라인 `--mock` 18건 + 개발자 승인 기반 실제 API 파일럿 14회 호출(고유 12건) + 수동 원문 대조 + 전체 단위/UI 테스트 | 실제 평가 완료 12건 중 `pass` 4건, `needs_human_review` 8건, 품질 `fail` 0건(수동 대조 기준 12건 실질 통과). 전체 118건 통과(`HANDOFF.md` 기록) |
| **7단계: 45초 Deadline·취소 UI·독립 감사 후속** (`749120b`, 11/24 02:39) | `google-genai` 3.0.0 SDK 계약 테스트(`test_gemini_sdk_contract.py`), 로컬 소켓 서버(`gemini_local_server.py`), 45초 하드 Deadline, 서비스 재시도/Fallback 정책 계층, 프런트엔드 취소 UI(`AbortController`, 3초 제한, 3단계 진행 안내) 생성 | 독립 감사(조건부 승인) 지적 사항 반영: DNS 멈춤 시 `asyncio.run()` 300초 대기 문제를 `_run_coroutine_in_fresh_loop()`로 교체(16.3초→2.6초 실증), Python 3.11+ 시작 가드 추가, `Retry-After` NaN/Infinity/음수 차단, `attempts` 정의 정합화. 프런트엔드 테스트 변이 검사(7건) 수행. 45초 초과 느린 성공의 실패 전환을 개발자가 수용 결정 | SDK 계약·Deadline·로컬 소켓 실측·프런트엔드 취소 테스트 및 변이 검사 | 전체 196건 통과(`HANDOFF.md` 기록; 기준선 `DeadlineClockTest.test_01` 1회 시계 오차 후 재실행 통과) |
| **8단계: SQLite 영구 저장 경로(`DATABASE_PATH`)** (`ee1f05b`, 11/24 21:22) | `db.py` 환경변수 `DATABASE_PATH` 해석, 4단계 우선순위(`get_database_path()`), 연결 시 상위 디렉터리 자동 생성(`_ensure_parent_directory()`), `DatabasePathConfigTest` 6건 구현 | 기존 로컬 실행(`BASE_DIR / "database.db"`) 및 `IsolatedDbTestCase` 테스트 격리와 충돌하지 않도록 `tests/support.py`에 `os.environ["DATABASE_PATH"]` 격리·복원 추가. `import db`만으로 디렉터리·DB가 생성되지 않도록 검증 | `test_checklist_api`(20건) 및 전체 스위트 실행 | 이전 확보 기준 전체 202건 통과(`HANDOFF.md` 기록). 이번 세션에서 `test_checklist_api` 20건 직접 재확인 통과. Railway Volume 실제 영속성은 `[추가 확인 필요]` |
| **9단계: Read Timeout 대응(40초 상향 → SSE 스트리밍 전환)** (`71b60cd`, `40082e5`, 11/24 22:14~23:44) | 1차: `GEMINI_TIMEOUT_SECONDS` `30→40` 상향(`71b60cd`). 2차: `stream=True` SSE 소비기(`_consume_interaction_stream()`), 이벤트 순서·완료 검증, `_StreamErrorEventException`, `_close_stream_safely()`, 로컬 SSE mock 서버 및 테스트 추가(`40082e5`) | Railway 실운영 로그(`30.3초 ReadTimeout`)와 AI Studio Logs(`HTTP 200 OK`) 대조 결과에 따라 1차 상향 후에도 비스트리밍 대기 한계와 지연 위험이 남는다고 판단하여 스트리밍으로 구조 전환. `thought` 델타 제외, `requires_continuation` 중간 hop 구분, 미완료·불완전 JSON 차단, 45초 예산·기존 재시도/Fallback 정책 무변경 유지 검증 | 로컬 소켓 SSE 서버 + SDK 스트리밍 계약 테스트 + 전체 단위·통합 테스트 | 이전 확보 기준: 40초 상향 시 204건 통과, 스트리밍 전환 후 **210건 통과**(`HANDOFF.md` 기록). Railway 재배포 후 실제 AI 분석 성공 여부는 `[추가 확인 필요]` |

---

## 4. 주요 문제 해결 및 검증 사례

### 사례 A. 기본 서비스 구현 과정에서 발견된 경계·비동기 결함 수정

#### 1) SQLite 64비트 정수 범위 초과 ID로 인한 서버 오류(500) 방지 (`51b0fe6`)
- **문제 발생**: Flask의 `<int:task_id>`·`<int:checklist_id>` 경로 변환기는 Python의 임의 정밀도 양의 정수를 허용하므로, SQLite 64비트 부호 있는 정수 최댓값(`2^63 - 1 = 9223372036854775807`)을 초과하는 ID(`9223372036854775808` 등)나 `0`이 그대로 `sqlite3` 쿼리에 전달되면 `OverflowError`로 HTTP 500이 발생할 위험이 있었다.
- **AI 분석 및 제안**: 체크리스트 API 구현 직후 경계값 점검 과정에서 `SQLITE_MAX_INT` 범위 검사와 SQLite 쿼리 실행 전 조기 차단이 제안되었다.
- **개발자의 판단**: 잘못된 대용량 ID가 DB 계층까지 내려가지 않고 일관된 `404` JSON 오류를 반환해야 한다고 판단해, `db.py`와 `app.py` 양쪽에 방어 검사를 적용하기로 결정하였다.
- **실제 수정**: `db.py`에 `is_valid_id()`(`1 <= value <= 2**63 - 1`, `bool` 제외)를 추가하고 `get_task`, `update_task`, `delete_task`, 체크리스트 CRUD 전 함수에 적용하였으며, `app.py`의 각 엔드포인트에서도 `is_valid_id()` 미충족 시 DB 조회 없이 즉시 `404`를 반환하도록 수정하였다.
- **검증 결과**: `tests/test_checklist_api.py`에 `test_09_out_of_range_ids_skip_sqlite_queries`, `test_05_large_and_zero_ids_return_404_without_overflow`를 추가해 `db.get_db_context`가 전혀 호출되지 않으면서 `404`를 반환함을 검증하였다(이번 세션에서도 `tests.test_checklist_api` 20건 통과 직접 확인).

#### 2) 비배열 JSON 응답 오표시(`4d50be7`) 및 AI 분석 중 원문 변경 경합(`daaca9f`)
- **문제 발생**: 12·13단계 UX·경계 조건 통합 검증 중 두 가지 프런트엔드 결함이 재현되었다.
  1. `GET /api/tasks`가 HTTP 200과 함께 배열이 아닌 JSON(`{}` 또는 문자열)을 반환할 때 대시보드(`/`)와 전체 과제(`/tasks`)가 오류 상태가 아닌 빈 과제 화면(`.state-empty`, `"아직 등록된 과제가 없어요"`)을 표시하였다.
  2. `/tasks/new`에서 AI 분석 요청이 진행 중일 때 사용자가 공지 원문(`#raw_notice`)을 다른 내용으로 수정하면, 뒤늦게 도착한 이전 요청의 응답이 새 공지 폼을 덮어쓰고 성공 배너까지 표시하였다.
- **AI 분석 및 제안**: `api.getChecklists()`와 동일하게 `api.getTasks()`에도 `Array.isArray(data)` 검증을 추가하고, `task_form.js`에 요청 시퀀스 번호와 요청 당시 원문 스냅샷 비교를 도입하는 최소 수정안이 제시되었다.
- **개발자의 판단**: 사용자에게 잘못된 빈 상태나 타 공지의 과제 정보가 노출되면 데이터 오등록으로 직결되므로, 백엔드 계약은 유지한 채 프런트엔드 방어 로직만 최소 범위로 수정하기로 결정하였다.
- **실제 수정**: `static/js/api.js`의 `getTasks()`에서 비배열 응답 시 `ApiError('과제 목록을 해석할 수 없습니다.', 502)`를 발생시키도록 수정(`4d50be7`)하고, `static/js/task_form.js`에 `analyzeRequestSeq`와 `requestedNotice` 비교를 추가해 오래된 응답을 폐기하고 경고 안내를 띄우도록 수정(`daaca9f`, 이후 `749120b`에서 `activeAnalysis` 소유권 객체로 발전).
- **검증 결과**: `tests/test_dashboard_tasks_ux.py`(7건)와 `tests/test_task_create_edge_cases.py`(7건)에 회귀 테스트를 추가해 Headless Chrome 환경에서 통과를 확인하였다(`HANDOFF.md` 기록).

---

### 사례 B. Railway 배포 대비 SQLite 데이터베이스 영구 저장 경로 지원 (`ee1f05b`)

- **문제 발생**: 기존 `db.py`는 데이터베이스 경로를 `DATABASE_PATH = BASE_DIR / "database.db"`로 고정하고 있었다. Railway와 같은 컨테이너 배포 환경에서는 재배포 시 앱 디렉터리가 초기화되므로, SQLite 파일을 영구 볼륨(Persistent Volume, 예: `/app/data/database.db`)에 저장하려면 환경변수로 경로를 주입할 수 있어야 했다.
- **AI 분석 및 제안**: `DATABASE_PATH` 환경변수를 읽되, 기존 로컬 실행과 테스트 격리(`IsolatedDbTestCase`가 `db.DATABASE_PATH`를 임시 경로로 교체하는 방식)를 깨뜨리지 않도록 우선순위 함수와 상위 디렉터리 자동 생성 로직을 도입하는 방안이 제안되었다.
- **개발자의 판단**: `app.py`, `.env`, 기존 `database.db`를 건드리지 않으면서 로컬·테스트·배포 세 환경 모두 호환되어야 하며, 특히 `import db`만 했을 때 불필요한 디렉터리나 빈 DB 파일이 생성되어서는 안 된다고 판단하였다.
- **실제 수정**:
  - `db.py`: `DEFAULT_DATABASE_PATH`, `_read_env_database_path()`, `get_database_path()`, `_ensure_parent_directory()` 추가. 경로 우선순위를 `(1) 명시적 db_path 인자 → (2) 비어 있지 않은 DATABASE_PATH 환경변수 → (3) 테스트 격리용 재지정 db.DATABASE_PATH → (4) BASE_DIR / "database.db"`로 정리하고, `get_db_connection()`에서 `sqlite3.connect()` 직전에만 상위 디렉터리를 생성하도록 구현하였다.
  - `tests/support.py`: `app` 부트스트랩 및 `IsolatedDbTestCase` 실행 시 외부 `DATABASE_PATH` 환경변수까지 격리·복원하도록 보강하였다.
- **검증 결과**: `tests/test_checklist_api.py`에 `DatabasePathConfigTest` 6건을 추가해 기본 경로, 환경변수 경로 CRUD, 빈/공백 환경변수 폴백, `import` 시 미생성 및 연결 시 디렉터리 자동 생성, 명시적 인자 우선, 테스트 간 무오염을 검증하였다. `HANDOFF.md` 기록상 전체 202건이 통과하였으며, 이번 세션에서도 `tests.test_checklist_api` 20건 통과를 직접 확인하였다. 단, 실제 Railway Persistent Volume 마운트 및 재배포 후 데이터 유지 여부는 저장소 기록상 미확인 상태이다(`[추가 확인 필요]`).

---

### 사례 C. Gemini Interactions API 연동, 형식 불일치 수정 및 모델·정확도 검증

#### 1) 구식 API 요청 형식(`response_mime_type`) 사전 발견 및 수정 (`a3075a3` → `14772b3`)
- **문제 발생**: 초기 연동 커밋(`a3075a3`)은 `client.interactions.create(..., response_format=NOTICE_ANALYSIS_SCHEMA, response_mime_type="application/json")` 형식으로 작성되어 Mock 테스트 12건을 통과했으나, 실제 호출 시 최신 API 스펙과 충돌할 가능성이 있었다.
- **AI 분석 및 제안**: 인수인계 분석 시점(`7b85ad9` `HANDOFF.md`)에서 2026년 5월 Interactions API 변경 가이드와 대조한 결과, 최상위 `response_mime_type` 인자가 제거되고 `response_format` 내부에 `type`/`mime_type`/`schema`를 포함하는 다형성 구조로 변경되었음이 확인되었다. 아울러 HTTP 503(과부하)과 504/Timeout을 일반 502와 분리하는 오류 처리 보강이 제안되었다.
- **개발자의 판단**: Mock 테스트 통과만으로 실제 API 호환을 보장할 수 없음을 확인하고, 프런트엔드 연동 전에 요청 형식 수정과 예외 세분화를 최우선으로 적용하기로 결정하였다.
- **실제 수정**: `14772b3`에서 `build_response_format()`을 도입해 최상위 `response_mime_type`을 제거하고 `GeminiServiceUnavailableError`(503)·`GeminiTimeoutError`(504)를 분리하였다. `tests/test_gemini_service.py`에서 `self.assertNotIn("response_mime_type", kwargs)`로 계약을 고정하였다.
- **검증 결과**: 이후 실제 API 호출에서 정상 응답(HTTP 200)과 JSON Schema 검증 통과를 확인하였다.

#### 2) 모델 실측 비교, 기본 모델 전환 및 12건 실전 파일럿 검증 (`d80d229`~`39ab22b`)
- **문제 발생**: 초기 기본 모델 `gemini-3.8-flash`에서 503/ReadTimeout 이슈가 확인되었고, 대체 후보로 검토한 `gemini-3.6-flash` 역시 벤치마크 실측에서 기본 Thinking(`30656.0ms`)과 `minimal`(`30688.0ms`) 모두 `APITimeoutError(ReadTimeout)`으로 실패하였다. 또한 복수 과제가 섞인 공지(샘플 D)에서 단일 과제만 추출하면서 누락된 2번 과제에 대한 경고(`uncertain_fields`)가 빈 배열(`[]`)로 반환되는 한계가 발견되었다.
- **AI 분석 및 제안**: 모델 비교 CLI(`scripts/benchmark_models.py`), 18건 합성 공지 평가 프레임워크(`scripts/evaluate_notice_accuracy.py`), 시스템 프롬프트 10원칙 보완(원칙 6·9), 중요 경고 저장 전 확인 체크박스 UX(`88a4b97`)가 제안·구현되었다.
- **개발자의 판단**:
  - 실측 근거에 따라 기본 모델을 `gemini-3.5-flash-lite`로 전환(`d80d229`)하고, `gemini-3.1-flash-lite`(2027-05-07 종료 예정)는 기본 모델이 아닌 비활성 선택 Fallback 후보(`GEMINI_FALLBACK_ENABLED=false`)로만 유지하였다.
  - 1차 파일럿(`logs/accuracy_pilot.json`)에서 `CASE-08`의 HTTP 503 장애가 모델 분석 실패(`fail`)로 합산되는 평가기 결함을 인지해 `api_error`/`not_evaluated` 분리를 적용하고, 개발자 승인 하에 14회 제한 파일럿(고유 12건)만 수행해 비용을 통제하였다.
- **실제 수정**: 프롬프트 10원칙 보완(`76f26b7`), `evaluate_notice_accuracy.py` 오류 분리 및 오탐 해소(`5646e1f`, `538b0e7`), `task_form.js` 일반 vs 중요 경고 분리 및 확인 체크박스 차단(`88a4b97`), `.gitignore` 파일럿 로그 차단(`39ab22b`).
- **검증 결과**: 실제 API 파일럿 14회 호출 중 12회 성공(85.7%, HTTP 200), 2회 HTTP 503(14.3%, 재시도로 12개 고유 사례 모두 평가 완료). 현행 평가기 기준 `pass` 4건, `needs_human_review` 8건, 분석 품질 `fail` 0건이며 원문 수동 대조 기준 12건 모두 실질 통과하였다. 다만 성공 12회의 응답 시간이 `3,312.0ms ~ 45,453.0ms`(평균 `19,083.2ms`)로 편차가 크다는 운영 위험이 드러났으며, 이는 이후 사례 D의 45초 Deadline 및 스트리밍 전환 논의의 직접적 배경이 되었다.

---

### 사례 D. API 응답 시간 문제(Read Timeout)와 스트리밍(`stream=True`) 전환

본 사례는 로컬 Mock·SDK 계약 분석, Railway 실운영 로그 대조, 1차 파라미터 조정의 한계 확인, 2차 구조적 해결(스트리밍 전환)로 이어진 핵심 검증 과정이다.

#### 1) 사전 SDK 계약 분석 및 45초 하드 Deadline 도입 (`749120b`, 2026-11-24 02:39)
- **문제 발생**: 파일럿에서 최대 `45.5초` 지연과 간헐적 HTTP 503이 관측되었고, 동기 호출 구조에서는 응답이 끝날 때까지 워커가 무기한 점유되거나 SDK 내부 재시도가 429·`Retry-After`를 무제한 대기할 위험이 있었다.
- **AI 분석 및 제안**: 로컬 소켓 서버(`tests/gemini_local_server.py`)로 `google-genai==3.0.0` SDK 내부 동작을 실측 검증한 결과 다음 5가지 사실이 확인되었다(`tests/test_gemini_sdk_contract.py`).
  1. SDK 기본 재시도(`attempts=5`)는 503뿐 아니라 429도 암묵 재시도하고 `Retry-After`를 상한 없이 대기한다.
  2. SDK가 생성하는 `httpx` 클라이언트의 기본 timeout은 `None`(무제한)이다.
  3. `interactions.create(timeout=...)` 호출별 timeout 인자는 클라이언트의 단계별(`connect`/`read`) 설정을 통째로 덮어쓴다.
  4. 스칼라 timeout은 데이터가 조금씩 도착하는(drip) 응답의 전체 소요 시간을 제한하지 못한다.
  5. 비동기 호출(`client.aio`) 취소 시 실제 소켓 연결이 닫힘을 서버 측에서 감지할 수 있다.
- **개발자의 판단**: SDK 내부 재시도를 `attempts=1`로 끄고, 서비스 정책 계층에서 `45초` 전체 `Deadline`·`connect 5초`/`read 30초`·최대 2회 호출을 직접 통제하기로 결정하였다. 또한 독립 감사(조건부 승인)에서 지적된 DNS 조회 중단 시 `asyncio.run()` 300초 종료 지연(P2-1)을 수용해 `_run_coroutine_in_fresh_loop()`로 교체하였다.
- **실제 수정 및 검증**: `services/gemini_service.py` 비동기 경로 전환 및 `app.py` 구조화 오류 응답 추가, 프런트엔드 취소 UI(`AbortController`, 3초 재분석 제한, 3단계 진행 안내) 구현. 로컬 실측으로 DNS 블로킹 반환 시간이 `16.3초 → 2.6초`로 단축됨을 확인하였고, 전체 196건 테스트 통과(`HANDOFF.md` 기록).

#### 2) Railway 실운영 Read Timeout 발생 및 1차 대응(`30초 → 40초`, `71b60cd`, 2026-11-24 22:14)
- **문제 발생**: Railway 배포 환경(`gthread`, workers 1, threads 4, Gunicorn `--timeout 60`)에서 `gemini-3.5-flash-lite`로 공지 분석을 호출했을 때, 약 `30.3초` 시점에 `APITimeoutError`(`cause_exception=ReadTimeout`, `attempt_limit_s=31.0`, `retry_decision=read_timeout_blocked`)로 요청이 실패하였다. 그러나 **같은 시각 Google AI Studio Logs에는 해당 요청이 `completed, HTTP 200 OK`로 정상 완료**된 것으로 기록되어 있었다(`HANDOFF.md` L55).
- **AI 분석 및 제안**: 과거 파일럿에서도 `35~45초`대 정상 응답이 관측된 점과 AI Studio Logs의 `200 OK` 기록을 종합할 때, Google 서버가 응답을 생성해 완료하기 직전에 애플리케이션의 `httpx` `read` timeout(`30초`)이 연결을 먼저 끊는 것으로 진단하였다. 이에 전체 예산(`45초`)·`connect`(`5초`)·`ReadTimeout` 재시도 차단 정책은 유지한 채 `GEMINI_TIMEOUT_SECONDS`만 `30 → 40`으로 상향하는 최소 변경안을 제안하였다.
- **개발자의 판단**: 전체 예산 `45초`와 Gunicorn `--timeout 60` 범위 내에서 개별 호출 상한을 `40초`(하드 컷 `41초`)로 올리면 31~40초 구간 응답을 살릴 수 있다고 판단해 1차 대응으로 적용하였다. 다만 `HANDOFF.md` L67~69에 기록된 바와 같이, 1차 시도가 35초 이상 걸려 실패하면 잔여 예산 10초 미달로 재시도/Fallback이 불가능하고, 40초/45초 초과 지연 시에는 여전히 실패한다는 한계를 함께 인지하였다.
- **실제 수정**: `71b60cd`에서 `GEMINI_TIMEOUT_SECONDS = 40`으로 변경하고, `test_gemini_sdk_contract.py`에 `(5.0, 40.0, 40.0, 40.0)` 계약 테스트(`test_07`) 및 `test_gemini_deadline.py`에 40초/41초 경계 테스트를 추가하였다.
- **검증 결과**: 로컬 테스트 `204`건이 통과하였다(`HANDOFF.md` L65). 그러나 `71b60cd` 커밋 약 1시간 30분 뒤인 `23:44`에 스트리밍 전환(`40082e5`)으로 이어졌으며, **40초 상향 후 Railway 배포 환경에서 Read Timeout이 재발했는지 여부와 구체적인 실패 로그·경과 시간은 저장소에 기록되어 있지 않다(`[추가 확인 필요]`).**

#### 3) 2차 구조적 해결: Gemini Interactions API 스트리밍(`stream=True`) 전환 (`40082e5`, 2026-11-24 23:44)
- **문제 발생**: 비스트리밍(`stream=False`) 방식에서는 모델이 전체 응답 JSON을 완성해 반환할 때까지 클라이언트가 첫 바이트를 받지 못한 채 `read` 대기 상태에 머무르므로, 응답 생성 지연이 길어질수록 `ReadTimeout`에 취약하고 서버가 실제로 진행 중인지(첫 이벤트 도달 여부) 로그로 구분할 수 없었다.
- **AI 분석 및 제안**: Interactions API의 SSE 스트리밍(`client.aio.interactions.create(..., stream=True)`)으로 전환해 이벤트를 점진적으로 수신하되, 기존 JSON Schema·프롬프트·45초 예산·재시도/Fallback 정책·프런트엔드 API 계약(`{"success": true, "data": ...}`)은 그대로 유지하는 구조가 제안되었다.
- **개발자의 판단**: 스트리밍 전환 시 가장 큰 위험은 ① 모델의 내부 사고(`thought`/`thought_summary`) 텍스트가 JSON 출력에 섞이는 문제, ② 중간 끊김으로 잘린(불완전한) JSON이나 실패 상태의 스트림이 정상 결과로 오인되는 문제, ③ 타임아웃·취소 시 스트림 연결이 닫히지 않아 리소스가 누수되는 문제이다. 따라서 "중간 응답과 최종 완료 응답의 엄격한 분리" 및 "완료 확인 후 기존 스키마 파서 검증"을 필수 조건으로 구현·검증하기로 판단하였다.
- **실제 수정** (`40082e5`, 9개 파일, +900/-64줄):
  1. **스트리밍 호출 (`services/gemini_service.py`)**: `_AsyncSdkCaller.call()`에서 `stream=True`를 전달하고 `_consume_interaction_stream()`으로 SSE 이벤트를 소비하도록 변경.
  2. **중간 응답·사고(`thought`)·최종 완료 구분**: `step.start`/`step.delta`/`step.stop`의 `index`와 `step.type`을 추적하여 **`model_output` step의 `delta.type == "text"`만 순서대로 누적**(`thought`, `thought_summary`, 기타 step 제외). `interaction.completed` 수신 시 `status == "requires_continuation"`은 SDK 자동 이어받기 중간 hop으로 처리해 다음 hop 이벤트를 계속 누적하고, 최종 `status == "completed"`가 확인된 경우에만 `parse_and_validate_result()`로 JSON 파싱 및 6필드 스키마 검증을 수행.
  3. **불완전·실패 응답 차단**: 완료 이벤트 누락, `failed`/`incomplete`/`cancelled` 완료 상태, step이 열려 있는 상태에서 완료 수신, 완료 이후 추가 이벤트, `step.start` 없는 `step.delta`/`step.stop`, 빈 텍스트 델타, 잘린 JSON은 모두 `GeminiResponseError`로 차단.
  4. **SSE `error` 이벤트 매핑 및 자원 정리**: `_StreamErrorEventException`으로 SSE `error` 코드(`resource_exhausted`→429, `unavailable`→503, `gateway_timeout`→504, `invalid_argument`→400 등)를 기존 예외 분류·재시도/Fallback 정책에 연결. `try/finally`의 `_close_stream_safely()`로 타임아웃·예산 초과 취소 시에도 `await stream.close()`를 보장하며 종료 오류가 원래 예외를 덮어쓰지 않도록 방어.
  5. **진단 로그 보강**: 민감 정보(API 키·원문·결과 본문) 없이 `stream_used`, `first_event_ms`, `stream_completed_ms`, `text_delta_count`, `completed_event_received` 메타데이터를 `gemini_api_call` 로그에 추가.
- **검증 결과**:
  - `tests/gemini_local_server.py`에 실제 소켓 기반 `text/event-stream` SSE 시나리오(`sse_thought`, `sse_error`, `sse_incomplete`, `sse_no_completed`, `drip` 등)를 추가하고, `tests/test_gemini_sdk_contract.py`(`SdkStreamingContractTest` 2건), `tests/test_gemini_service.py`(`test_23`), `tests/test_gemini_deadline.py`(`test_20`, `test_21`, `ClientLifecycleTest.test_05`)를 추가하였다.
  - 이전 작업(`40082e5`) 시점 `HANDOFF.md` 기록에 따르면 전체 **210개 테스트가 통과**하였다(`Ran 210 tests in 145.600s OK`; 단, 첫 실행에서 Windows 시계 해상도 의존성 테스트 `DeadlineClockTest.test_01` 1건이 `0.009s` 오차로 실패 후 재실행 통과).
  - **Railway 배포 후 실서비스 AI 분석 성공 여부**: 마지막 커밋(`40082e5`) 시점의 `HANDOFF.md`에는 실제 Gemini API 호출 및 Railway 재배포 검증을 아직 수행하지 않았음이 명시되어 있다. 따라서 **스트리밍 전환 후 Railway 실서비스에서 실제 공지사항 분석이 성공했는지 여부와 `gemini_api_call` 실측 로그(`first_event_ms`, `stream_completed_ms`, `text_delta_count`)는 개발자가 직접 확인해 보완해야 한다(`[추가 확인 필요]`).**

---

### 사례 E. 실제 배포 및 운영 검증

- **문제 발생**: 로컬 Flask 개발 서버(`app.run(debug=True)`)와 달리, 클라우드 운영 환경(Railway)에서는 WSGI 서버(Gunicorn) 타임아웃·워커 구성, SQLite 파일 영속성, 외부 API 응답 지연이 복합적으로 작용한다.
- **AI 분석 및 제안**: `HANDOFF.md` L155~158에 배포 권장 기준(`앱 예산 45초(최악 47~48초) < gunicorn worker timeout(예: 60초) < 프록시 read/idle timeout`, `--worker-class gthread --threads N`, Python 3.11+)을 문서화하고, `db.py`의 `DATABASE_PATH` 환경변수 지원(`ee1f05b`) 및 스트리밍 전환(`40082e5`)을 준비하였다.
- **개발자의 판단**: 저장소 `requirements.txt`에는 초기 커밋(`b62d95a`)부터 `gunicorn==26.2.0`이 포함되어 있었으며, `HANDOFF.md` L55 기록을 통해 개발자가 실제로 Railway에서 `gthread`, workers 1, threads 4, Gunicorn `--timeout 60` 구성으로 배포·테스트했음이 확인된다.
- **실제 수정 (저장소 기준)**: `db.py` `DATABASE_PATH` 지원(`ee1f05b`), `services/gemini_service.py` Python 3.11+ 가드·45초 Deadline(`749120b`), `read` timeout 40초(`71b60cd`), SSE 스트리밍 전환(`40082e5`). 저장소 내에 별도의 `Procfile`, `railway.toml`, `Dockerfile`은 추가되지 않았다(Railway 대시보드 설정으로 관리된 것으로 보이나 저장소만으로는 미확정).
- **검증 결과**:
  - 저장소에서 확인된 운영 관찰 사실: Railway 환경(`gthread`, workers 1, threads 4, `--timeout 60`)에서 `30.3초 ReadTimeout` 현상 및 AI Studio Logs `200 OK` 대조 확인(`HANDOFF.md` L55).
  - 저장소에서 확인되지 않은 운영 검증 항목(`[추가 확인 필요]`):
    1. Railway 대시보드에 설정된 실제 Start Command(Gunicorn 명령어) 및 환경변수 목록(`DATABASE_PATH`, `GEMINI_MODEL`, `GEMINI_API_KEY` 설정 여부 — 키 값은 미기재)
    2. Railway Persistent Volume 마운트 경로(`/app/data/database.db` 등) 및 재배포/재시작 이후 과제·체크리스트 데이터 유지 확인 결과
    3. 배포된 외부 URL 접속 후 과제·체크리스트 CRUD 동작 확인 결과
    4. 스트리밍 전환(`40082e5`) 재배포 이후 실제 대학 공지사항을 입력해 AI 분석이 성공한 실행 결과 및 로그(`stream_used=True`, `first_event_ms`, `stream_completed_ms`, `text_delta_count`)

---

## 5. 테스트 및 배포 검증 결과

### 5.1 자동화 테스트 스위트 구성 및 단계별 확장 이력

저장소의 `tests/` 디렉터리는 총 21개 테스트 파일(헬퍼 `support.py`, 로컬 소켓 서버 `gemini_local_server.py` 포함, `unittest` 탐색 기준 **210개 테스트**)로 구성되어 있으며, 기본 실행 시 외부 Gemini API를 전혀 호출하지 않는다(`--live` 분리).

| 테스트 파일 | 주요 검증 범위 | 비고 |
|---|---|---|
| `test_checklist_api.py` | 체크리스트 DB·API CRUD(14건), 64비트 ID 오버플로우 차단, `DATABASE_PATH` 환경변수 설정(6건) | **총 20건 (이번 세션 직접 실행 통과 확인)** |
| `test_gemini_service.py` | 공지 분석 Mock, 입력/스키마 검증, 오류 분류·키 마스킹, Fallback, SSE 스트리밍 엣지 케이스(`test_23`), 과제 CRUD 29개 회귀 | 24건(Mock·회귀; `--live` 별도) |
| `test_gemini_sdk_contract.py` | `google-genai==3.0.0` 재시도·timeout·취소·동기/비동기 일치·SSE 스트리밍 계약 | 로컬 소켓 서버 기반 |
| `test_gemini_deadline.py` | 45초 Deadline, 재시도/Fallback 정책, DNS 종료 지연 방지, Flask 오류 JSON, 클라이언트·스트림 자원 정리 | 로컬 소켓 서버 + 가짜 시계 |
| `test_task_form_analyze_cancel.py`, `test_task_form_warnings.py` | 분석 진행 3단계, 취소(`AbortController`), 3초 제한, 경쟁 상태, 중요 경고 저장 전 확인 체크박스 | Headless Chrome + 변이 검사 이력 |
| `test_task_create_flow.py`, `test_task_create_edge_cases.py`, `test_dashboard_tasks_integration.py`, `test_dashboard_tasks_ux.py`, `test_task_detail_*.py`, `test_tasks_*.py`, `test_pages_navigation.py`, `test_dashboard_urgency.py` | 대시보드·전체 과제·신규 등록·상세(수정/상태/삭제/14단계 E2E)·복귀 경로·반응형(1440/768/390px)·경계 조건 | 임시 SQLite DB + Headless Chrome |
| `test_benchmark_models.py`, `test_notice_accuracy_offline.py`, `test_notice_accuracy_live_harness.py` | 모델 비교 CLI 안전장치, 18건 정확도 평가기 오프라인/라이브 이중 잠금, `api_error` 분리 | API 호출 0회 |

### 5.2 확인된 테스트 결과 구분 (이전 확보 기록 vs 이번 작업 직접 확인)

검증 기록의 정확성을 위해 **이전 개발 작업에서 확보된 기록**과 **이번 문서 작성 과정에서 직접 확인한 결과**를 명확히 구분한다.

1. **이전 개발 작업에서 확보된 전체 테스트 기록 (`HANDOFF.md`, 커밋 `40082e5` 기준, 2026-11-24)**:
   - 실행 명령: `.venv\Scripts\python.exe -m unittest discover -s tests` (Windows 샌드박스 외부 실행)
   - 기록된 결과: **`Ran 210 tests in 145.600s` — `OK`** (실패 0건, 건너뜀 0건; 첫 실행 시 기존 기준선의 Windows 시계 해상도 의존성 테스트 `DeadlineClockTest.test_01` 1건이 `0.009s` 오차로 실패했으나 재실행에서 210건 전원 통과)
   - `git diff --check`: 오류 없음(종료 코드 `0`)
   - ※ 위 210건 전체 통과 결과는 이번 문서 작성 작업에서 새롭게 재실행한 결과가 아니라, 마지막 코드 변경 커밋(`40082e5`) 직후 확보되어 `HANDOFF.md`에 기록된 결과이다.
2. **이번 문서 작성 작업에서 직접 확인한 사항 (2026-11-29)**:
   - `unittest.defaultTestLoader.discover('tests').countTestCases()` 실행 결과 **210개 테스트 탐색 확인**
   - `tests.test_checklist_api` **20개 테스트 전부 통과(`ok`) 직접 확인** (`ChecklistDbTest` 9건, `ChecklistApiTest` 5건, `DatabasePathConfigTest` 6건)
   - `tests.test_gemini_service` 첫 테스트 진입 시 Windows 샌드박스 내 루프백 소켓 제약(Python `asyncio` 이벤트 루프 초기화 대기, `HANDOFF.md` L89에 동일 현상 기록)으로 대기하여 중단하였으며, 사용자 지시에 따라 추가 테스트 재실행 없이 기존 근거 기반으로 문서를 작성하였다.
3. **실제 Gemini API 파일럿 검증 기록 (`HANDOFF.md` 및 `logs/` 기준, 2026-11-22 ~ 2026-11-23)**:
   - `gemini-3.5-flash-lite` (Fallback 비활성) 기준 총 14회 호출 → HTTP 200 성공 12회(85.7%), HTTP 503 2회(14.3%).
   - 고유 12건 평가 결과: `pass` 4건(`CASE-01`, `12`, `17`, `18`), `needs_human_review` 8건(`CASE-02`, `03`, `05`, `08`, `13`, `14`, `15`, `16`), 분석 품질 `fail` 0건(수동 원문 대조 기준 12건 모두 실질 통과).
   - 성공 12회 합계 토큰 `10,457`(평균 `871.4`), 응답 시간 `3,312.0ms ~ 45,453.0ms`(평균 `19,083.2ms`).

### 5.3 배포 검증 상태 요약

| 검증 항목 | 저장소 확인 상태 | 비고 |
|---|---|---|
| Gunicorn 패키지 준비 (`requirements.txt`) | 확인됨 (`gunicorn==26.2.0`) | 초기 커밋(`b62d95a`)부터 포함 |
| Railway 실행 구성 및 Read Timeout 관측 | 확인됨 (`HANDOFF.md` L55) | `gthread`, workers 1, threads 4, `--timeout 60`, `30.3초 ReadTimeout` vs AI Studio `200 OK` |
| `DATABASE_PATH` 환경변수 코드·단위 테스트 | 확인됨 (`ee1f05b`, 이번 세션 20건 통과) | 로컬·테스트 격리 호환 확인 |
| Railway Persistent Volume 실제 데이터 영속성 | **미확인 (`[추가 확인 필요]`)** | `HANDOFF.md` L91에 배포 환경 미확인 기록 |
| 외부 접속 및 CRUD 실서비스 동작 확인 | **미확인 (`[추가 확인 필요]`)** | 저장소 내 실행 로그/캡처 없음 |
| 스트리밍 전환(`40082e5`) 후 Railway 실서비스 AI 분석 성공 | **미확인 (`[추가 확인 필요]`)** | `HANDOFF.md` L44, L48에 재배포 후 확인 예정으로 기록 |

---

## 6. 최종 검토 및 결론

### 6.1 AI 협업 과정에서 확인된 핵심 검증 교훈

1. **Mock 통과는 외부 API 호환을 보장하지 않는다**: 초기 Gemini 연동(`a3075a3`)은 Mock 테스트 12건을 통과했지만 최신 Interactions API에서 제거된 `response_mime_type`을 사용하고 있었다. 공식 변경 가이드 대조(`14772b3`)와 SDK 동작 계약 테스트(`test_gemini_sdk_contract.py`)를 통해 "가짜 객체 기반 테스트"와 "실제 SDK·소켓 계층 계약 검증"을 분리해야 함을 확인하였다.
2. **외부 모델·타임아웃 판단은 추측이 아니라 실측과 로그 대조에 근거해야 한다**: `gemini-3.6-flash`는 Thinking을 `minimal`로 낮춰도 `30.7초 ReadTimeout`이 발생해 Fallback 후보에서 제외했고, Railway의 `30.3초 ReadTimeout` 역시 Google AI Studio Logs의 `200 OK`와 대조함으로써 "서버 장애"가 아닌 "비스트리밍 클라이언트 대기 한계"임을 규명할 수 있었다.
3. **1차 수치 조정으로 해결되지 않는 구조적 한계는 통신 방식을 전환해야 한다**: `read` timeout을 `30초 → 40초`로 늘리는 1차 대응(`71b60cd`)만으로는 비스트리밍 대기 구간의 불확실성과 잔여 예산 소진 문제를 근본적으로 없애지 못했다. 결국 SSE 스트리밍(`40082e5`)으로 전환하고 `model_output` 필터링·완료 상태 검증·자원 정리를 결합함으로써 구조적 안정성을 확보하였다.
4. **AI가 생성한 코드도 독립 감사와 경계·경합 테스트로 재검증해야 한다**: `51b0fe6`(64비트 ID 오버플로우), `4d50be7`(비배열 JSON 오표시), `daaca9f`(비동기 원문 변경 경합), `749120b` 감사 후속(`asyncio.run()` DNS 종료 지연·`Retry-After` NaN/Infinity 차단) 모두 1차 구현 이후 경계 조건 테스트와 코드 감사를 거쳐 발견·보완된 결함이다.
5. **AI 출력의 불확실성을 숨기지 않고 사용자 확인 절차로 연결해야 한다**: 단일 과제 스키마의 구조적 한계(복수 과제 혼합 공지)와 상충 조건 공지를 무리하게 자동 저장하지 않고, `uncertain_fields`와 저장 전 중요 경고 확인 체크박스(`88a4b97`)로 사용자가 최종 판단하도록 설계하였다.

### 6.2 결론 및 제출 전 보완 과제

TaskPilot 프로젝트는 46개 커밋과 210개 자동화 테스트, 12건 실전 파일럿 로그, `HANDOFF.md`의 누적 기록을 통해 AI가 생성한 초안을 그대로 수용하지 않고 문서 대조·SDK 계약 테스트·경계/E2E 테스트·독립 감사·운영 로그 분석을 거쳐 단계적으로 수정·검증한 개발 이력을 명확히 보여준다.

다만 본 문서는 저장소에 기록된 객관적 근거만으로 작성되었으므로, 최종 제출 전 개발자가 다음 항목을 실제 기록(대화 이력, Railway 배포 대시보드, 운영 로그, AI Studio Logs)과 대조해 직접 보완할 필요가 있다.

- `[추가 확인 필요]` 활용한 AI 도구별(ChatGPT, Antigravity, Claude Code 등) 구체적 역할 분담
- `[추가 확인 필요]` `71b60cd`(40초 상향) 배포 이후 Railway에서 Read Timeout이 해결되지 않았던 실제 경위와 로그
- `[추가 확인 필요]` `40082e5`(스트리밍 전환) 재배포 이후 Railway 실서비스에서 실제 공지사항 AI 분석이 성공한 로그(`stream_used=True`, `first_event_ms`, `stream_completed_ms`, `text_delta_count`) 및 AI Studio Logs 대조 결과
- `[추가 확인 필요]` Railway 배포 설정(Gunicorn 시작 명령, 환경변수, Persistent Volume 마운트) 및 외부 접속·CRUD·재배포 후 DB 영속성 실측 결과
