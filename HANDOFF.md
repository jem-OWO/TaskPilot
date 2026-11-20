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

### 최근 작업 기록 (2026-11-21): 과제 상세 페이지 상태 변경 기능 구현 (`/tasks/<id>`)

- **이번 작업에서 구현/수정한 내용:**
  1. **상세 화면 내 상태 변경 UI 추가 (`templates/task_detail.html`, `static/css/pages.css`):**
     - 요약 카드(`.detail-card`) 내부 `.detail-meta` 아래에 `.segmented` 라디오 컨트롤(`name="detail-status"`, `todo`: `시작 전`, `in_progress`: `진행 중`, `done`: `완료`)을 추가했습니다.
  2. **상태 변경 API 연동 및 비동기 충돌 방지 (`static/js/task_detail.js`):**
     - `renderTask(task)`에서 `currentTask`, 상단 상태 배지(`#detail-status`), 세그먼트 라디오 버튼(`syncStatusRadios()`)을 함께 동기화합니다.
     - 라디오 `change` 이벤트 발생 시 `api.updateTask(taskId, { status: nextStatus })`로 `status` 단일 필드만 전송하고, 요청 중에는 `isUpdatingStatus` 플래그로 3개 라디오 버튼과 `과제 수정` 버튼(`#edit-open-btn`)을 모두 잠그며 수정 모드 진입(`enterEditMode()`) 및 `isSaving`과의 동시 실행을 차단합니다.
     - 저장 성공 시 추가 `GET` 요청 없이 응답 객체로 `renderTask(updatedTask)`를 호출하고 `"과제 상태가 '<상태라벨>'(으)로 변경되었습니다."` 알림을 표시합니다.
     - 저장 실패 시 라디오 선택을 기존 `currentTask.status`로 즉시 롤백하고 기존 배지를 유지한 채 오류 메시지를 `textContent`로 안전하게 표시합니다.
- **변경된 파일과 역할:**
  - `templates/task_detail.html`: `.detail-card` 내부에 3단 상태 변경 세그먼트 라디오 컨트롤(`#detail-status-group`) 추가
  - `static/js/task_detail.js`: `syncStatusRadios()`, `setUpdatingStatus()`, `handleStatusChange()` 및 `isUpdatingStatus`/`isSaving` 상호 잠금 구현
  - `static/css/pages.css`: `.detail-status-field` 상단 구분선·여백 및 비활성화 커서/투명도 스타일 추가
- **실행한 테스트와 결과:**
  - 프론트엔드 Headless Chrome DOM 통합 테스트: 1~12번 항목(초기 라디오 선택, 각 상태별 PUT 호출, `{ status }` 단일 키 페이로드, 배지·라디오·`currentTask` 갱신, 상태 라벨별 성공 알림, 중복 상태 변경 차단, 상태 변경 중 수정 모드 진입 차단, 수정 저장 중 상태 변경 차단, API 실패 시 기존 상태 롤백 및 `textContent` 오류 표시, 상태 변경 후 과제 정보 수정 시 변경 상태 보존, 404 회귀) 모두 통과(`ALL_STATUS_CHANGE_TESTS_PASSED`)
  - 백엔드/회귀 테스트: `python tests/test_gemini_service.py` → 14개 테스트 모두 통과(`OK`)
- **현재 확인된 문제와 미해결 사항:**
  - 상세 화면 내 과제 삭제(삭제 확인 모달 포함) 기능은 다음 단계에서 구현 예정
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
- **다음 작업에서 진행할 항목:**
  - 과제 상세 화면(`/tasks/<id>`) 내 과제 삭제 및 삭제 확인 모달 구현

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 3개(`/`, `/tasks/new`, `/tasks/<int:task_id>`), 과제 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일)           |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `task_form.html`(과제 등록), `task_detail.html`(과제 상세) |
| `static/js/`                                                                               | `api.js`(fetch 래퍼), `utils.js`(폼 검증, 날짜 분리/표시), `dashboard.js`(목록 표시), `task_form.js`(등록·AI 분석), `task_detail.js`(상세 조회·수정·상태 변경) |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20 (`a3075a3` ~ 최신 커밋):** Gemini 공지 분석 API 연동(`gemini_service.py`, `tests/test_gemini_service.py`, `app.py`), 프로젝트 인수인계 문서 추가(`f824b74`), Gemini 요청 형식 및 429/503/504/502 오류·재시도 정책(`attempts=2`) 개선.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.
- **현재 Git 작업 트리 상태:** 과제 상세 페이지 상태 변경 기능 구현 변경 사항(`templates/task_detail.html`, `static/js/task_detail.js`, `static/css/pages.css`, `HANDOFF.md`)은 **아직 커밋되지 않은 상태(uncommitted changes in working tree)**입니다.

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

- 과제 상세 조회·수정·상태 변경 화면(`/tasks/<id>`)은 구현되었으나, 상세 화면 내 과제 삭제(삭제 확인 모달) UI는 아직 없습니다.
- `checklists` 테이블은 만들어져 있지만 API와 화면이 없습니다([db.py#L25-L33](file:///c:/Projects/TaskPilot/db.py#L25-L33)).
- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
