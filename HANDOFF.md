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

프로젝트 코드는 수정하지 않았습니다. 확인한 결과, 테스트 13개는 모두 통과합니다. 다만 **실제 Gemini API 호출은 현재 코드 형식으로는 실패할 가능성이 높습니다.** 아래 3번에 근거를 정리했습니다.

### 1. 프로젝트 구조와 각 파일의 역할

| 파일                                                                                       | 역할                                                                                                                    |
| ------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [app.py](file:///c:/Projects/TaskPilot/app.py)                                             | Flask 진입점. 페이지 2개(`/`, `/tasks/new`), 과제 CRUD API(`/api/tasks*`), 공지 분석 API(`POST /api/ai/analyze-notice`) |
| [db.py](file:///c:/Projects/TaskPilot/db.py)                                               | SQLite 연결, 테이블 생성(`tasks`, `checklists`), 과제 CRUD와 입력 검증(제목, 상태, `YYYY-MM-DD HH:MM` 마감일)           |
| [services/gemini_service.py](file:///c:/Projects/TaskPilot/services/gemini_service.py)     | Gemini 공지 분석. 프롬프트 생성, JSON 스키마, 응답 검증, 오류 분류(400/429/502/503), API 키 마스킹                      |
| [tests/test_gemini_service.py](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py) | 가짜 응답(Mock)을 쓰는 Gemini 테스트 12개, CRUD 회귀 테스트 1개, 실제 호출 테스트(`--live`)                             |
| `templates/`                                                                               | `base.html`(공통 레이아웃, 하단 탭), `index.html`(대시보드), `task_form.html`(과제 등록)                                |
| `static/js/`                                                                               | `api.js`(fetch 래퍼), `utils.js`(폼 검증, 날짜 표시), `dashboard.js`(목록 표시), `task_form.js`(등록 처리)              |
| `static/css/`                                                                              | `tokens.css`(디자인 토큰), `layout.css`, `components.css`, `pages.css`                                                  |

### 2. 최근 변경 내역

커밋은 9개이고, 단계별로 진행되었습니다.

- **11/10~11/11:** Flask 초기 구성, SQLite 모듈, 과제 CRUD 함수와 REST API
- **11/17:** 디자인 시스템과 기본 레이아웃(`20a8a35`), 과제 등록 화면과 대시보드 연동(`855784b`)
- **11/20, 최신(`a3075a3`):** Gemini 공지 분석 API 연동. `gemini_service.py`(410줄), 테스트(462줄), `app.py`에 엔드포인트를 추가했습니다.
  - 응답 필드는 `title`, `course_name`, `due_date`(YYYY-MM-DD), `due_time`(HH:MM), `requirements[]`, `uncertain_fields[]` 6개입니다.
  - 공지 원문은 `<raw_notice>` 태그로 감싸 프롬프트 인젝션을 막고, 시스템 프롬프트에 서울 시각과 9가지 분석 원칙을 넣었습니다.
  - 입력은 최대 20,000자이고, 분석 결과는 DB에 자동 저장하지 않습니다.

Git 작업 트리는 깨끗하고 `origin/main`과 같은 상태입니다.

### 3. Gemini API 연동 상태

- **Mock 테스트 12개는 모두 통과합니다.** 정상 분석, 값이 없는 필드의 null 처리, 입력 검증, 길이 제한, 키 누락 시 503, 429/502 구분, API 키 마스킹, 날짜·스키마 검증을 확인합니다.
- **실제 API 호출 테스트는 실행하지 않았습니다.** 네트워크 접근과 API 사용량이 필요하기 때문입니다.
- **⚠️ 요청 형식이 최신 문서와 맞지 않습니다.**
  - [gemini_service.py#L390-L397](file:///c:/Projects/TaskPilot/services/gemini_service.py#L390-L397)은 `response_format=<스키마>`와 `response_mime_type="application/json"`을 넘깁니다.
  - 2026년 5월 Interactions API 변경 가이드에 따르면 `response_mime_type`은 **제거되었습니다.** 대신 `response_format={"type": "text", "mime_type": "application/json", "schema": {...}}` 형태를 써야 합니다.
  - SDK 3.0.0 자체는 두 형식을 모두 거절하지 않고 그대로 전송합니다. 오프라인으로 확인했고, 이때 쓴 스크립트는 프로젝트 밖 scratch 폴더에 있습니다. 따라서 실패한다면 서버에서 오류가 날 가능성이 큽니다.
  - Mock 테스트는 [test_gemini_service.py#L86-L90](file:///c:/Projects/TaskPilot/tests/test_gemini_service.py#L86-L90)에서 이 옛 형식을 그대로 기대하고 있어 문제를 잡지 못합니다.
- `.env`에는 `GEMINI_API_KEY`와 `GEMINI_MODEL` 항목이 있습니다. 값은 출력하지 않았습니다.

### 4. 기존 CRUD 기능과 회귀 테스트

- CRUD API는 생성, 목록, 단건 조회, 수정, 삭제를 모두 갖추고 검증도 꼼꼼합니다.
- 회귀 테스트는 임시 DB에서 실행되어 실제 `database.db`를 건드리지 않고, 29개 시나리오가 통과합니다.
- 테스트 구조에 개선할 점이 두 가지 있습니다.
  - 29개 시나리오가 **테스트 하나**에 묶여 있어, 실패하면 어느 시나리오인지 바로 알기 어렵습니다.
  - `test_01`의 "DB가 비어 있다"는 확인은 테스트 실행 순서에 의존합니다.
- PowerShell에서 실행하면 종료 코드가 1로 나오지만, unittest가 결과를 stderr로 출력해서 생기는 현상입니다. 결과는 `Ran 13 tests ... OK`입니다.

### 5. 미구현 항목과 정리할 점

- **프론트엔드 AI 연동이 없습니다.** `api.js`에 분석 함수가 없고, 등록 화면에도 분석 버튼이 없습니다.
- **분석 결과와 DB 형식이 다릅니다.** AI는 날짜와 시간을 따로 주지만 DB는 `"YYYY-MM-DD HH:MM"` 한 문자열입니다. 요구사항도 AI는 배열, DB는 텍스트입니다. 프론트엔드에서 변환이 필요합니다.
- 과제 상세, 수정, 삭제, 상태 변경 화면이 없습니다. API만 있습니다.
- `checklists` 테이블은 만들어져 있지만 API와 화면이 없습니다([db.py#L25-L33](file:///c:/Projects/TaskPilot/db.py#L25-L33)).
- "전체 과제"와 "설정" 탭은 비활성 상태입니다([base.html#L15-L20](file:///c:/Projects/TaskPilot/templates/base.html#L15-L20)).
- 기타 정리할 점:
  - `requirements.txt`가 UTF-16으로 저장되어 Git이 바이너리로 취급하고 diff가 보이지 않습니다.
  - `.env.example`과 README가 없습니다.

## 다음 작업 제안 (우선순위순)

1. **Gemini 요청 형식 수정과 실제 호출 확인**
   - `response_format`을 최신 형식으로 바꾸고 `response_mime_type`을 제거합니다.
   - 테스트의 기대값도 함께 수정한 뒤 `python tests/test_gemini_service.py --live`로 실제 호출을 확인합니다. 이 단계는 네트워크 허용이 필요합니다.
2. **등록 화면에 AI 분석 연결**
   - 공지 원문 아래에 "AI로 분석" 버튼을 두고, 결과로 폼을 자동으로 채웁니다(시간이 없으면 23:59 기본값, 요구사항 배열은 줄바꿈으로 합치기).
   - `uncertain_fields`는 경고로 표시합니다.
   - 저장은 지금처럼 사용자가 확인한 뒤 직접 하도록 유지합니다.
3. **과제 상세·수정·삭제·상태 변경 화면** 추가
4. **체크리스트 기능**: AI가 뽑은 요구사항으로 체크리스트를 만드는 API와 화면
5. **정리 작업**: `requirements.txt`를 UTF-8로 변환, `.env.example`과 README 추가, CRUD 테스트를 별도 파일로 쪼개기

1번은 기존 구현을 고치는 작업이고 실제 API 호출(네트워크, 사용량)이 필요합니다. 진행해도 될지, 아니면 다른 순서로 할지 알려 주세요.
