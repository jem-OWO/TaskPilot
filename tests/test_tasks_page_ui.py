"""전체 과제 화면(/tasks) UI·데이터 연동·접근성·회귀 통합 테스트."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import db
from tests.support import IsolatedDbTestCase, app_module

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UTILS_JS_PATH = PROJECT_ROOT / "static" / "js" / "utils.js"
API_JS_PATH = PROJECT_ROOT / "static" / "js" / "api.js"
TASKS_JS_PATH = PROJECT_ROOT / "static" / "js" / "tasks.js"

BROWSER_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
)


def _find_headless_browser() -> Path:
    for candidate in BROWSER_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise RuntimeError("헤드리스 브라우저(Chrome 또는 Edge)를 찾지 못했습니다.")


def _extract_main_html(rendered_page_html: str) -> str:
    m = re.search(r"<main\b[^>]*>(.*?)</main>", rendered_page_html, re.DOTALL)
    if not m:
        raise AssertionError("렌더링된 /tasks HTML에서 <main> 영역을 찾지 못했습니다.")
    return m.group(0)


def _run_tasks_ui_scenario(main_html: str, scenarios_js: str) -> dict:
    """실제 Flask가 렌더링한 /tasks <main> 마크업과 utils/api/tasks.js를 브라우저에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    tasks_src = TASKS_JS_PATH.read_text(encoding="utf-8")

    # tasks.html의 script 로드 전에 fetch/Date.now 제어 훅을 설치할 수 있게 구성
    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="ui-test-result"></pre>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [] }};
  function assert(cond, msg) {{
    if (!cond) throw new Error(msg || 'Assertion failed');
  }}
  function assertEq(actual, expected, msg) {{
    var a = JSON.stringify(actual);
    var e = JSON.stringify(expected);
    if (a !== e) {{
      throw new Error((msg || 'Mismatch') + ': actual=' + a + ', expected=' + e);
    }}
  }}
  function tick() {{
    return new Promise(function (resolve) {{ setTimeout(resolve, 0); }});
  }}
  async function runScenario(name, fn) {{
    try {{
      await fn();
      out.passed.push(name);
    }} catch (err) {{
      out.failed.push({{ name: name, error: err && err.message ? err.message : String(err) }});
    }}
  }}
  function bootTasksScript() {{
    {tasks_src}
  }}
  (async function () {{
    try {{
      {scenarios_js}
    }} catch (fatal) {{
      out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
    }}
    document.getElementById('ui-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_tasks_ui_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "ui_runner.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_doc, encoding="utf-8")

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=5000",
                "--dump-dom",
                html_file.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")

        m = re.search(r'<pre id="ui-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"UI 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TasksPageUiTest(IsolatedDbTestCase):
    """/tasks UI 렌더링, 검색·필터·정렬 상호작용, 오류/빈 상태, 회귀 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_01_loading_error_retry_filters_search_sort_urgency_and_card_links(self) -> None:
        """로딩/오류/재시도, 목록 표시, 검색, 필터·개수, 정렬, 긴급도, 카드 링크 검증."""
        # 실제 백엔드에 샘플 과제를 저장하고 GET /api/tasks 응답 스키마 그대로 사용
        t_overdue = db.create_task(
            title="운영체제 랩 <img src=x onerror=alert(1)>",
            course_name="OS101",
            due_date="2026-11-20 18:00",
            status="todo",
        )
        t_soon = db.create_task(
            title="알고리즘 과제",
            course_name="CS201",
            due_date="2026-11-22 09:00",
            status="in_progress",
        )
        t_done_past = db.create_task(
            title="완료된 과거 과제",
            course_name="DB101",
            due_date="2026-11-10 23:59",
            status="done",
        )
        t_nodue = db.create_task(
            title="기말 발표 준비",
            course_name=None,
            due_date=None,
            status="todo",
        )
        api_tasks = self.client.get("/api/tasks").get_json()
        main_html = _extract_main_html(self.client.get("/tasks").get_data(as_text=True))

        tasks_json = json.dumps(api_tasks, ensure_ascii=False).replace("</", "<\\/")
        scenarios_js = f"""
        var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
        Date.now = function () {{ return FIXED_NOW; }};

        var realTasks = {tasks_json};
        var taskById = {{
          overdue: {t_overdue},
          soon: {t_soon},
          donePast: {t_done_past},
          nodue: {t_nodue}
        }};

        function makeJsonResponse(status, body) {{
          return {{
            ok: status >= 200 && status < 300,
            status: status,
            headers: {{ get: function () {{ return 'application/json'; }} }},
            json: async function () {{ return body; }}
          }};
        }}

        var fetchMode = 'pending';
        var fetchCalls = 0;
        var releasePending = null;
        window.fetch = function (url) {{
          fetchCalls += 1;
          assertEq(url, '/api/tasks', 'api.getTasks 호출 경로 확인');
          if (fetchMode === 'pending') {{
            return new Promise(function (resolve) {{ releasePending = resolve; }});
          }}
          if (fetchMode === 'error') {{
            return Promise.resolve(makeJsonResponse(500, {{ error: '임시 서버 오류' }}));
          }}
          if (fetchMode === 'empty') {{
            return Promise.resolve(makeJsonResponse(200, []));
          }}
          return Promise.resolve(makeJsonResponse(200, realTasks));
        }};

        await runScenario('loading_then_error_then_retry_success', async function () {{
          bootTasksScript();
          // 1) 로딩 상태 확인
          var loadingBox = document.querySelector('#tasks-state [role="status"]');
          assert(loadingBox && loadingBox.textContent.indexOf('불러오는 중') !== -1, '로딩 상태 표시');

          // 2) 오류 응답 처리
          releasePending(makeJsonResponse(500, {{ error: '임시 서버 오류' }}));
          await tick();
          await tick();
          var errBox = document.querySelector('#tasks-state [role="alert"]');
          assert(errBox && errBox.textContent.indexOf('임시 서버 오류') !== -1, '오류 메시지 표시');
          var retryBtn = document.querySelector('#tasks-state button');
          assert(retryBtn && retryBtn.textContent === '다시 시도', '재시도 버튼 표시');

          // 3) 재시도 성공
          fetchMode = 'success';
          retryBtn.click();
          await tick();
          await tick();
          assertEq(fetchCalls, 2, '다시 시도 클릭 시 getTasks 재호출');
          var cards = document.querySelectorAll('#tasks-list .task-item');
          assertEq(cards.length, 4, '성공 시 전체 과제 4개 렌더링');
        }});

        await runScenario('card_fields_urgency_done_exception_xss_and_detail_link', async function () {{
          var cards = Array.prototype.slice.call(document.querySelectorAll('#tasks-list .task-item'));
          var cardMap = {{}};
          cards.forEach(function (card) {{
            var href = card.getAttribute('href') || '';
            cardMap[href] = card;
          }});

          var overdueCard = cardMap['/tasks/' + taskById.overdue + '?from=tasks'];
          var soonCard = cardMap['/tasks/' + taskById.soon + '?from=tasks'];
          var doneCard = cardMap['/tasks/' + taskById.donePast + '?from=tasks'];
          var nodueCard = cardMap['/tasks/' + taskById.nodue + '?from=tasks'];

          assert(overdueCard, '지연 과제 카드 링크에 ?from=tasks 포함');
          assert(soonCard, '임박 과제 카드 링크에 ?from=tasks 포함');
          assert(doneCard, '완료 과제 카드 링크에 ?from=tasks 포함');
          assert(nodueCard, '마감 없는 과제 카드 링크에 ?from=tasks 포함');

          // XSS 안전성(HTML/이벤트 미해석, textContent로 원문 표시)
          assertEq(
            overdueCard.querySelector('.task-title').textContent,
            '운영체제 랩 <img src=x onerror=alert(1)>',
            '제목 textContent 안전 렌더링'
          );
          assertEq(overdueCard.querySelector('img'), null, 'img 태그가 DOM으로 해석되지 않음');

          // 지연·임박·완료 예외·마감 없음 표시 검증
          assertEq(
            overdueCard.querySelector('[data-urgency-badge="overdue"]').textContent,
            '마감 지남',
            '마감 지난 미완료 과제 지연 배지'
          );
          assertEq(
            soonCard.querySelector('[data-urgency-badge="soon"]').textContent,
            '마감 임박',
            '24시간 이내 미완료 과제 임박 배지'
          );
          assertEq(
            doneCard.querySelector('[data-urgency-badge]'),
            null,
            '완료 과제는 과거 마감일이어도 지연/임박 미표시'
          );
          assertEq(
            nodueCard.querySelector('[data-urgency-badge]'),
            null,
            '마감일 없는 과제는 지연/임박 미표시'
          );
          assertEq(
            nodueCard.querySelector('.task-course').textContent,
            '과목 미지정',
            '강의명 null 대체 텍스트'
          );
        }});

        await runScenario('search_status_filter_counts_sort_and_filtered_empty_reset', async function () {{
          var searchInput = document.getElementById('tasks-search');
          var clearBtn = document.getElementById('tasks-search-clear');
          var sortSelect = document.getElementById('tasks-sort');
          var countEl = document.getElementById('tasks-count');

          function chipCount(key) {{
            return document.querySelector('[data-filter-count="' + key + '"]').textContent;
          }}
          function renderedTitles() {{
            return Array.prototype.slice.call(
              document.querySelectorAll('#tasks-list .task-title')
            ).map(function (el) {{ return el.textContent; }});
          }}

          assertEq(
            [chipCount('all'), chipCount('todo'), chipCount('in_progress'), chipCount('done')],
            ['4', '2', '1', '1'],
            '초기 상태별 개수 표시'
          );

          // 정렬 변경: 마감 늦은 순 (마감 없음은 마지막)
          sortSelect.value = 'due_desc';
          sortSelect.dispatchEvent(new Event('change'));
          assertEq(
            renderedTitles(),
            ['알고리즘 과제', '운영체제 랩 <img src=x onerror=alert(1)>', '완료된 과거 과제', '기말 발표 준비'],
            'due_desc 정렬 결과'
          );

          // 정렬 변경: 최신 등록순
          sortSelect.value = 'created_desc';
          sortSelect.dispatchEvent(new Event('change'));
          assertEq(
            renderedTitles()[0],
            '기말 발표 준비',
            'created_desc 정렬 시 가장 최근 등록 과제가 첫 번째'
          );

          // 상태 필터 변경: 완료(done)
          var doneBtn = document.querySelector('[data-status-filter="done"]');
          var allBtn = document.querySelector('[data-status-filter="all"]');
          doneBtn.click();
          assertEq(doneBtn.getAttribute('aria-pressed'), 'true', '선택 필터 aria-pressed=true');
          assertEq(allBtn.getAttribute('aria-pressed'), 'false', '비선택 필터 aria-pressed=false');
          assertEq(renderedTitles(), ['완료된 과거 과제'], 'done 필터 적용 결과');
          assertEq(chipCount('todo'), '2', '필터 선택 후에도 상태별 개수 유지');

          // 검색 입력: 결과 없음 상태 확인
          searchInput.value = 'cs201';
          searchInput.dispatchEvent(new Event('input'));
          assertEq(clearBtn.hidden, false, '검색어 입력 시 지우기 버튼 노출');
          assertEq(
            [chipCount('all'), chipCount('todo'), chipCount('in_progress'), chipCount('done')],
            ['1', '0', '1', '0'],
            '검색어 기준 상태별 개수 갱신'
          );
          var filteredEmpty = document.querySelector('#tasks-state .state-filtered-empty');
          assert(filteredEmpty, '검색+필터 결과 없을 때 전용 empty state 표시');
          assertEq(countEl.textContent, '0 / 전체 4건', '검색 결과 0건 카운트 표시');

          // 필터 초기화 버튼 동작
          document.getElementById('tasks-reset-btn').click();
          assertEq(searchInput.value, '', '초기화 시 검색어 비움');
          assertEq(allBtn.getAttribute('aria-pressed'), 'true', '초기화 시 전체 필터 복귀');
          assertEq(document.querySelectorAll('#tasks-list .task-item').length, 4, '초기화 후 전체 과제 복원');
        }});
        """

        result = _run_tasks_ui_scenario(main_html, scenarios_js)
        self.assertEqual(result["failed"], [], f"UI 시나리오 실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 3)

    def test_02_no_tasks_empty_state_is_distinct_from_filtered_empty(self) -> None:
        """등록된 과제가 아예 없는 경우의 빈 목록 UI가 필터 결과 없음과 구분되는지 검증."""
        main_html = _extract_main_html(self.client.get("/tasks").get_data(as_text=True))
        scenarios_js = """
        window.fetch = function () {
          return Promise.resolve({
            ok: true,
            status: 200,
            headers: { get: function () { return 'application/json'; } },
            json: async function () { return []; }
          });
        };

        await runScenario('no_tasks_empty_state', async function () {
          var scriptFn = (function () {
            // bootTasksScript wrapper in test runner
          });
          // Runner executes bootTasksScript defined in outer closure
          bootTasksScript();
          await tick();
          await tick();

          var emptyTitle = document.querySelector('#tasks-state .state-title');
          var createLink = document.querySelector('#tasks-state a[href="/tasks/new"]');
          assert(emptyTitle && emptyTitle.textContent === '아직 등록된 과제가 없어요', '과제 없음 제목 표시');
          assert(createLink, '새 과제 등록 링크 제공');
          assertEq(document.querySelector('#tasks-state .state-filtered-empty'), null, '필터 결과 없음과 구분');
        });
        """
        result = _run_tasks_ui_scenario(main_html, scenarios_js)
        self.assertEqual(result["failed"], [], f"빈 목록 테스트 실패: {result['failed']}")
        self.assertEqual(result["passed"], ["no_tasks_empty_state"])

    def test_03_card_target_detail_route_and_dashboard_have_no_regression(self) -> None:
        """?from=tasks 상세 페이지 라우트와 대시보드(/) 기존 동작 회귀 없음을 검증."""
        task_id = db.create_task(title="전체 과제에서 클릭한 과제", status="todo")

        dash_res = self.client.get("/")
        self.assertEqual(dash_res.status_code, 200)
        dash_html = dash_res.get_data(as_text=True)
        self.assertIn("js/dashboard.js", dash_html)
        self.assertIn('<h1 class="page-title">내 과제</h1>', dash_html)

        detail_res = self.client.get(f"/tasks/{task_id}?from=tasks")
        self.assertEqual(detail_res.status_code, 200)
        detail_html = detail_res.get_data(as_text=True)
        self.assertIn(f'data-task-id="{task_id}"', detail_html)
        self.assertIn("js/task_detail.js", detail_html)

        tasks_res = self.client.get("/tasks")
        self.assertEqual(tasks_res.status_code, 200)
        tasks_html = tasks_res.get_data(as_text=True)
        self.assertIn("js/utils.js", tasks_html)
        self.assertIn("js/api.js", tasks_html)
        self.assertIn("js/tasks.js", tasks_html)

    def test_04_mobile_viewport_layout_has_no_horizontal_overflow(self) -> None:
        """모바일 폭(390px)에서 CSS 포함 /tasks 레이아웃 가로 넘침이 없는지 검증."""
        browser = _find_headless_browser()
        page_html = self.client.get("/tasks").get_data(as_text=True)
        main_html = _extract_main_html(page_html)
        css_bundle = "\n".join(
            (PROJECT_ROOT / "static" / "css" / name).read_text(encoding="utf-8")
            for name in ("tokens.css", "layout.css", "components.css", "pages.css")
        )
        utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
        api_src = API_JS_PATH.read_text(encoding="utf-8")
        tasks_src = TASKS_JS_PATH.read_text(encoding="utf-8")
        sample_json = json.dumps(
            [
                {
                    "id": 1,
                    "title": "모바일 반응형 카드 너비 테스트용 매우 긴 과제 제목입니다",
                    "course_name": "Computer Architecture & Operating Systems",
                    "due_date": "2026-11-20 18:00",
                    "status": "in_progress",
                    "created_at": "2026-11-20 10:00:00",
                }
            ],
            ensure_ascii=False,
        )

        html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<style>{css_bundle}</style>
</head>
<body>
<div id="mobile-frame" style="width: 360px; max-width: 100%; overflow: visible;">
  <div class="container">{main_html}</div>
</div>
<pre id="layout-check"></pre>
<script>
window.fetch = function () {{
  return Promise.resolve({{
    ok: true,
    status: 200,
    headers: {{ get: function () {{ return 'application/json'; }} }},
    json: async function () {{ return {sample_json}; }}
  }});
}};
{utils_src}
{api_src}
{tasks_src}
setTimeout(function () {{
  var doc = document.documentElement;
  var frame = document.getElementById('mobile-frame');
  var controls = document.getElementById('tasks-controls');
  var listEl = document.getElementById('tasks-list');
  document.getElementById('layout-check').textContent = JSON.stringify({{
    docScrollWidth: doc.scrollWidth,
    docClientWidth: doc.clientWidth,
    frameScrollWidth: frame.scrollWidth,
    frameClientWidth: frame.clientWidth,
    controlsScrollWidth: controls.scrollWidth,
    controlsClientWidth: controls.clientWidth,
    listScrollWidth: listEl.scrollWidth,
    listClientWidth: listEl.clientWidth,
    cardCount: document.querySelectorAll('#tasks-list .task-item').length
  }});
}}, 50);
</script>
</body>
</html>
"""
        with tempfile.TemporaryDirectory(prefix="taskpilot_mobile_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            html_file = tmp_path / "mobile.html"
            profile_dir = tmp_path / "profile"
            html_file.write_text(html_doc, encoding="utf-8")

            proc = subprocess.run(
                [
                    str(browser),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--window-size=390,844",
                    f"--user-data-dir={profile_dir}",
                    "--virtual-time-budget=2000",
                    "--dump-dom",
                    html_file.as_uri(),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            m = re.search(r'<pre id="layout-check">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m)
            metrics = json.loads(html.unescape(m.group(1)))
            self.assertEqual(metrics["cardCount"], 1)
            self.assertLessEqual(metrics["docScrollWidth"], metrics["docClientWidth"])
            self.assertLessEqual(metrics["frameScrollWidth"], metrics["frameClientWidth"])
            self.assertLessEqual(metrics["controlsScrollWidth"], metrics["controlsClientWidth"])
            self.assertLessEqual(metrics["listScrollWidth"], metrics["listClientWidth"])
            self.assertIn("@media (max-width: 480px)", css_bundle)


if __name__ == "__main__":
    unittest.main()
