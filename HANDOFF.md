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

### 최근 작업 기록 (2026-11-21): 과제 상세 조회 화면 및 대시보드 카드 링크 연결 (`/tasks/<id>`)

- **이번 작업에서 구현/수정한 내용:**
  1. **Flask 상세 페이지 라우트 추가 (`app.py`):**
     - `GET /tasks/<int:task_id>` 라우트를 추가하여 `templates/task_detail.html`에 `task_id`를 전달해 렌더링합니다.
  2. **날짜 분리 유틸리티 추가 (`static/js/utils.js`):**
     - `splitDueDate(due)` 함수를 추가하여 `"YYYY-MM-DD HH:MM"`을 `{ due_date, due_time }`으로 분리하고, `null`·빈 문자열·잘못된 형식은 `{ due_date: "", due_time: "23:59" }`로 안전하게 처리합니다.
  3. **과제 상세 조회 템플릿·스크립트·스타일 구현 (`templates/task_detail.html`, `static/js/task_detail.js`, `static/css/pages.css`):**
     - 페이지 로드 시 `api.getTask(taskId)`를 호출해 과제명, 과목명, 상태 배지(`utils.statusMeta`), 마감 일시(`utils.formatDue`), 등록 일시, 제출 요구사항(줄바꿈 유지), 강의 공지 원문(없으면 섹션 숨김), 대시보드 복귀 링크를 렌더링합니다.
     - 로딩 상태 표시, 404(존재하지 않는 과제) 안내 및 대시보드 복귀 링크, 일반 API 오류 안내 및 다시 시도 버튼을 구현하고 모든 사용자 데이터는 `textContent`로만 삽입해 XSS를 방어합니다.
  4. **대시보드 과제 카드 → 상세 페이지 링크 연결 (`static/js/dashboard.js`, `static/css/pages.css`):**
     - `dashboard.js`의 `renderCard(task)`에서 각 `<li>` 내부를 시맨틱 `<a class="task-item card card-interactive" href="/tasks/<task_id>">`로 구성해 클릭 및 키보드(`Tab` / `Enter`)로 상세 페이지로 이동할 수 있게 했습니다.
     - `pages.css`의 `.task-item`에 `color: inherit; text-decoration: none;` 및 `:focus-visible { outline: none; box-shadow: var(--focus-ring); }`를 추가해 기존 카드 레이아웃·타이포그래피·색상을 그대로 유지했습니다.
- **변경된 파일과 역할:**
  - `app.py`: `GET /tasks/<int:task_id>` 페이지 라우트 추가
  - `static/js/utils.js`: `splitDueDate(due)` 유틸리티 함수 추가
  - `static/js/dashboard.js`: 대시보드 과제 카드를 `/tasks/<task_id>` 시맨틱 링크(`<a>`)로 연결
  - `templates/task_detail.html` *(신규)*: 과제 상세 조회 화면 템플릿
  - `static/js/task_detail.js` *(신규)*: 과제 상세 데이터 로드, 상태별 화면(로딩/정상/404/오류) 렌더링
  - `static/css/pages.css`: 대시보드 카드 링크 스타일(`.task-item`), 상세 카드(`.detail-card`), 메타 정보(`.detail-meta`), 줄바꿈 텍스트(`.detail-pre`), 공지 원문 박스(`.detail-notice-box`) 스타일 추가
- **실행한 테스트와 결과:**
  - 프론트엔드 Headless Chrome DOM 통합 테스트: JS 문법 검사(5개 파일), 대시보드 카드 링크(`href="/tasks/<id>"`), 키보드 포커스(`Tab`/`Enter`), hover/focus-visible 스타일 및 기존 카드 타이포그래피·색상 유지, `splitDueDate()`, 상세 화면 렌더링·404/500 오류 처리·XSS 방어 모두 통과(`ALL_DASHBOARD_LINK_TESTS_PASSED`, `ALL_DETAIL_TESTS_PASSED`)
  - 백엔드/회귀 테스트: `python tests/test_gemini_service.py` → 14개 테스트 모두 통과(`OK`)
- **현재 확인된 문제와 미해결 사항:**
  - 상세 화면 내 과제 상태 변경, 과제 정보 수정, 삭제 및 삭제 확인 모달 기능은 다음 단계에서 구현 예정
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
- **다음 작업에서 진행할 항목:**
  - 과제 상세 화면(`/tasks/<id>`) 내 상태 변경, 정보 수정, 삭제 및 삭제 확인 모달 구현

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 3개(`/`, `/tasks/new`, `/tasks/<int:task_id>`), 과제 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일)           |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                               | `api.js`(fetch 래퍼), `utils.js`(폼 검증, 날짜 분리/표시), `dashboard.js`(목록 표시), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회) |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** 대시보드 과제 카드 → 상세 페이지 링크 연결 변경 사항(`static/js/dashboard.js`, `static/css/pages.css`, `HANDOFF.md`)은 **아직 커밋되지 않은 상태(uncommitted changes in working tree)**입니다.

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

- 과제 상세 조회 화면(`/tasks/<id>`) 및 대시보드 카드 클릭 이동은 구현되었으나, 상세 화면 내 과제 수정·삭제·상태 변경 UI는 아직 없습니다.
- `checklists` 테이블은 만들어져 있지만 API와 화면이 없습니다([db.py#L25-L33](file:///c:/Projects/TaskPilot/db.py#L25-L33)).
- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
