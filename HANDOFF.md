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

### 최근 작업 기록 (2026-11-21): 체크리스트 프론트엔드 JavaScript 기능 구현 및 전체 연동 완료

- **이번 작업에서 구현/수정한 내용:**
  1. **체크리스트 상태 관리 및 조회 (`static/js/task_detail.js`):**
     - `checklistItems`, `isLoadingChecklists`, `isCreatingChecklist`, `editingChecklistId`, `editingChecklistDraft`, `busyChecklistIds`, `checklistLoadSeq` 상태를 도입해 기존 과제 상태(`currentTask`, `isSaving`, `isUpdatingStatus`, `isDeleting`)와 충돌 없이 동작하도록 구성했습니다.
     - `load()`에서 `api.getTask(taskId)` 성공 후에만 `loadChecklists()`를 호출하며(404 과제 시 미호출), 조회 중 `#checklist-loading` 표시, 빈 목록 시 `#checklist-empty` 표시, 조회 실패 시 `#checklist-error`만 표시해 과제 상세 화면 전체가 깨지지 않도록 처리했습니다.
  2. **렌더링 및 CRUD 이벤트 (`static/js/task_detail.js`, `static/css/pages.css`):**
     - `#checklist-item-template` 복제 및 `textContent` 전용 렌더링으로 XSS를 차단하고, `#checklist-list`에 이벤트 위임(`change` / `input` / `keydown` / `click`)을 적용했습니다.
     - 항목 추가(`#checklist-add-form` submit): 공백 차단, 중복 제출 방지, 실패 시 입력값 보존, 성공 시 입력창 초기화 및 목록·진행률 갱신.
     - 완료 토글(`[data-checklist-toggle]`): `api.updateChecklist(..., { is_done })` 호출, `.is-done` 토글, 항목별 중복 요청 방지, 실패 시 체크 상태 롤백.
     - 인라인 수정(`[data-checklist-edit]`): 다른 항목 편집 중 전환 시 상태 초기화, 미변경·공백 저장 시 API 미호출, `Enter` 저장/`Escape` 취소, 실패 시 입력값(`editingChecklistDraft`) 보존, `.checklist-edit-form`/`.checklist-edit-input` 스타일 추가.
     - 항목 삭제(`[data-checklist-delete]`): `window.confirm()` 확인 후 `api.deleteChecklist()` 호출, 실패 시 목록 유지, 성공 시 제거 및 진행률 갱신.
  3. **진행률 갱신 및 과제 삭제 중 잠금 (`static/js/task_detail.js`):**
     - `updateChecklistProgress()`로 `#checklist-done-count`, `#checklist-total-count`, `#checklist-percent`, `#checklist-progress-bar`(`width` 및 100% 시 `.is-complete`), `#checklist-progress`(`aria-valuenow`)를 0% 포함 실시간 갱신합니다.
     - `syncControlLocks()`에서 `isDeleting === true`일 때 `#checklist-new-input`, `#checklist-add-btn`, 항목별 체크박스·수정·삭제 버튼을 모두 비활성화하고 삭제 실패 시 복구합니다.
- **변경된 파일과 역할:**
  - `static/js/task_detail.js`: 체크리스트 상태 관리, 조회·렌더링·추가·완료 토글·인라인 수정·삭제, 진행률 계산 및 삭제 중 잠금 연동 구현
  - `static/css/pages.css`: 인라인 수정 폼(`.checklist-edit-form`, `.checklist-edit-input`) 및 모바일 반응형 스타일 추가
- **실행한 테스트와 결과:**
  - 프론트엔드 Headless Chrome DOM 통합 테스트: 1~14번 항목(목록/빈 목록/조회 실패/과제 404 시 미요청, 추가 성공·실패·공백 차단·중복 방지, 토글 성공·실패 롤백, 인라인 수정 전환·취소·실패 보존·성공, 삭제 확인/실패/성공, 0%·33%·100% 진행률, 과제 삭제 중 잠금 및 실패 후 복구, XSS 방어, 기존 과제 수정·상태 변경 회귀) 모두 통과(`ALL_CHECKLIST_JS_TESTS_PASSED`)
  - 백엔드 전체 테스트: `python -m unittest discover -s tests -v` → 26개 모두 통과(`OK`)
- **현재 확인된 문제와 미해결 사항:**
  - 과제 및 체크리스트 백엔드·프론트엔드 전체 CRUD 연동 완료
  - M1(매우 큰 정수 ID 입력 시 `OverflowError` → 500)은 별도 작업으로 처리 예정
  - 실제 Gemini API 호출(`--live`)은 Google 서버 측 `gemini-3.8-flash` 과부하 완화 시점에 확인 필요
  - 상단/하단 내비게이션의 "전체 과제"와 "설정" 탭은 아직 미구현(비활성 상태)
- **다음 작업에서 진행할 항목:**
  - 전체 과제 필터/검색 뷰 또는 설정 페이지 구현, 또는 M1(`OverflowError` 404 처리) 보완 및 커밋 정리

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 3개(`/`, `/tasks/new`, `/tasks/<int:task_id>`), 과제·체크리스트 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제·체크리스트 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일, `content`/`is_done`) |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 재시도 설정(`HttpOptions`), 응답 검증, 오류 분류(400/429/502/503/504), API 키 마스킹 |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 13개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| [tests/test_checklist_api.py](file:///c:/Projects/TaskPilot/tests/test_checklist_api.py)   | 체크리스트 DB 단위 테스트 8개 및 Flask API 통합·소속 검증·Cascade 삭제 테스트 4개                                        |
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
- **현재 Git 작업 트리 상태:** 체크리스트 프론트엔드 JavaScript 기능 구현(`static/js/task_detail.js`, `static/css/pages.css`, `HANDOFF.md`) 및 이전 작업 변경 사항(`db.py`, `app.py`, `static/js/api.js`, `templates/task_detail.html`, `tests/*`)은 **아직 커밋되지 않은 상태(uncommitted changes in working tree)**입니다.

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
- `python -m unittest discover -s tests -v` 실행 결과는 `Ran 26 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.
