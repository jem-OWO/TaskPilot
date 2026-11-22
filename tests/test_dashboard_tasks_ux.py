"""12단계-2차: 대시보드(/) 및 전체 과제 목록(/tasks) UX·빈 상태·대규모 데이터·예외·오류 복구·탐색·반응형 검증."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

import db
from tests.support import IsolatedDbTestCase, app_module

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UTILS_JS_PATH = PROJECT_ROOT / "static" / "js" / "utils.js"
API_JS_PATH = PROJECT_ROOT / "static" / "js" / "api.js"
DASHBOARD_JS_PATH = PROJECT_ROOT / "static" / "js" / "dashboard.js"
TASKS_JS_PATH = PROJECT_ROOT / "static" / "js" / "tasks.js"
CSS_FILES = (
    PROJECT_ROOT / "static" / "css" / "tokens.css",
    PROJECT_ROOT / "static" / "css" / "layout.css",
    PROJECT_ROOT / "static" / "css" / "components.css",
    PROJECT_ROOT / "static" / "css" / "pages.css",
)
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
        raise AssertionError("렌더링된 HTML에서 <main> 영역을 찾지 못했습니다.")
    return m.group(0)


def _run_ux_browser_script(
    main_html: str,
    page_kind: str,
    test_script: str,
    *,
    extra_data: dict | None = None,
    with_css: bool = False,
    timeout_sec: int = 30,
) -> dict:
    """실제 Flask 마크업과 utils/api/page JS(선택 시 CSS 4종 포함)를 Headless Chrome에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    if page_kind == "dashboard":
        page_src = DASHBOARD_JS_PATH.read_text(encoding="utf-8")
    elif page_kind == "tasks":
        page_src = TASKS_JS_PATH.read_text(encoding="utf-8")
    else:
        raise ValueError(f"지원하지 않는 page_kind: {page_kind}")

    css_tag = ""
    if with_css:
        css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)
        css_tag = f"<style>\n{css_bundle}\n</style>"

    extra_json = json.dumps(extra_data or {}, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
{css_tag}
</head>
<body>
<div class="container">{main_html}</div>
<pre id="ux-test-result" hidden></pre>
<script>
window.__windowErrors = [];
window.__unhandledRejections = [];
window.addEventListener('error', function (e) {{
  window.__windowErrors.push(e && e.message ? e.message : String(e));
}});
window.addEventListener('unhandledrejection', function (e) {{
  window.__unhandledRejections.push(e && e.reason ? String(e.reason) : 'unhandledrejection');
}});
</script>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [], metrics: {{}}, windowErrors: window.__windowErrors, unhandledRejections: window.__unhandledRejections }};
  var data = {extra_json};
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
  function tick(ms) {{
    return new Promise(function (resolve) {{ setTimeout(resolve, ms || 0); }});
  }}
  async function runStep(name, fn) {{
    try {{
      await fn();
      out.passed.push(name);
    }} catch (err) {{
      out.failed.push({{ name: name, error: err && err.message ? err.message : String(err) }});
    }}
  }}
  function bootPageScript() {{
    {page_src}
  }}
  (async function () {{
    try {{
      {test_script}
    }} catch (fatal) {{
      out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
    }}
    document.getElementById('ux-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_ux_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "ux_runner.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_doc, encoding="utf-8")

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--window-size=1600,1200",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=8000",
                "--dump-dom",
                html_file.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")

        m = re.search(r'<pre id="ux-test-result"[^>]*>(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"UX 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _build_inlined_page_doc(full_html: str, before_js: str, after_js: str) -> str:
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)
    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    first_script_pos = doc.find("<script")
    if first_script_pos != -1:
        doc = doc[:first_script_pos] + f"<script>\n{before_js}\n</script>\n" + doc[first_script_pos:]

    def _inline_script(match: re.Match) -> str:
        rel_path = match.group(1).lstrip("/")
        js_code = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
        return f"<script>\n{js_code}\n</script>"

    doc = re.sub(r'<script\s+src="(/static/js/[^"]+)"></script>', _inline_script, doc)
    return doc.replace("</body>", after_js + "\n</body>", 1)


def _run_iframe_script(inner_doc: str, width: int, height: int, timeout_sec: int = 25) -> dict:
    browser = _find_headless_browser()
    escaped = html.escape(inner_doc, quote=True)
    outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-vp-ux-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('vp-ux-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-vp-ux-report').textContent = pre.textContent;
      return;
    }}
  }} catch (e) {{}}
  setTimeout(poll, 20);
}})();
</script>
</body></html>"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_ux_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        outer_file.write_text(outer_doc, encoding="utf-8")

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--window-size=1600,1200",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=8000",
                "--dump-dom",
                outer_file.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_sec,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")
        m = re.search(r'<pre id="outer-vp-ux-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"뷰포트 UX 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class DashboardTasksUxTest(IsolatedDbTestCase):
    """대시보드 및 전체 과제 목록 UX·예외·대규모 데이터·오류 복구·탐색·반응형 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def _get_main_html(self, path: str) -> str:
        res = self.client.get(path)
        self.assertEqual(res.status_code, 200)
        return _extract_main_html(res.get_data(as_text=True))

    def test_01_scenario_a_empty_states_and_filtered_empty_transitions(self) -> None:
        """시나리오 A: 대시보드·전체 과제 빈 상태, 과제 생성/삭제 후 상태 전환, 검색/필터 결과 없음 및 초기화 복구 검증."""
        dash_main = self._get_main_html("/")
        tasks_main = self._get_main_html("/tasks")

        # 1) 과제가 0개인 상태 -> 생성 후 -> 전체 삭제 후 대시보드 전환
        empty_api = self.client.get("/api/tasks").get_json()
        self.assertEqual(empty_api, [])

        created_id = db.create_task(
            title="빈 상태 전환 확인 과제",
            course_name="CS101",
            due_date="2026-11-28 18:00",
            status="todo",
        )
        one_task_api = self.client.get("/api/tasks").get_json()
        db.delete_task(created_id)
        after_delete_empty_api = self.client.get("/api/tasks").get_json()
        self.assertEqual(after_delete_empty_api, [])

        dash_res = _run_ux_browser_script(
            dash_main,
            "dashboard",
            """
            var snapshots = [data.empty, data.oneTask, data.afterDeleteEmpty];
            var callIdx = 0;
            window.fetch = async function () {
              var payload = snapshots[Math.min(callIdx, snapshots.length - 1)];
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return payload; }
              };
            };

            bootPageScript();
            await tick();
            await tick();

            await runStep('dash_initial_empty_state', function () {
              var emptyBox = document.querySelector('#task-state .state-empty');
              assert(emptyBox !== null, '초기 0건 빈 상태 박스 표시');
              assertEq(emptyBox.querySelector('.state-title').textContent, '아직 등록된 과제가 없어요');
              assertEq(emptyBox.querySelector('.state-desc').textContent, '첫 과제를 등록하고 마감일을 관리해 보세요.');
              var createLink = emptyBox.querySelector('a[href="/tasks/new"]');
              assert(createLink && createLink.textContent === '새 과제 등록', '과제 생성 버튼(/tasks/new) 표시');
              assertEq(document.getElementById('task-count').textContent, '');
              assertEq(document.querySelectorAll('#task-list .task-item').length, 0);
            });

            // 과제 생성 후 새로고침(재진입 시뮬레이션)
            callIdx = 1;
            bootPageScript();
            await tick();
            await tick();

            await runStep('dash_after_create_hides_empty_and_shows_card', function () {
              assertEq(document.querySelector('#task-state .state-empty'), null);
              assertEq(document.getElementById('task-count').textContent, '총 1건');
              var cards = document.querySelectorAll('#task-list .task-item');
              assertEq(cards.length, 1);
              assertEq(cards[0].querySelector('.task-title').textContent, '빈 상태 전환 확인 과제');
            });

            // 모든 과제 삭제 후 새로고침(재진입 시뮬레이션)
            callIdx = 2;
            bootPageScript();
            await tick();
            await tick();

            await runStep('dash_after_delete_returns_to_empty', function () {
              var emptyBox = document.querySelector('#task-state .state-empty');
              assert(emptyBox !== null, '삭제 후 다시 빈 상태로 전환');
              assertEq(document.getElementById('task-count').textContent, '');
              assertEq(document.querySelectorAll('#task-list .task-item').length, 0);
            });
            """,
            extra_data={
                "empty": empty_api,
                "oneTask": one_task_api,
                "afterDeleteEmpty": after_delete_empty_api,
            },
        )
        self.assertEqual(dash_res["failed"], [], dash_res["failed"])
        self.assertEqual(dash_res["windowErrors"], [])

        # 2) 전체 과제 목록(/tasks): 0개 빈 상태 vs 검색·필터 결과 없음 구분 및 초기화 복구
        db.create_task(title="자료구조 힙 구현", course_name="CS201", due_date="2026-11-26 18:00", status="todo")
        db.create_task(title="컴퓨터네트워크 패킷 실습", course_name="NET301", due_date="2026-11-28 18:00", status="in_progress")
        two_tasks_api = self.client.get("/api/tasks").get_json()

        tasks_res = _run_ux_browser_script(
            tasks_main,
            "tasks",
            """
            var phase = 'empty';
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return phase === 'empty' ? [] : data.twoTasks; }
              };
            };

            bootPageScript();
            await tick();
            await tick();

            await runStep('tasks_no_tasks_empty_distinct_from_filtered_empty', function () {
              var emptyBox = document.querySelector('#tasks-state .state-empty');
              assert(emptyBox !== null, '0개 빈 상태 표시');
              assertEq(emptyBox.classList.contains('state-filtered-empty'), false, '필터 없음 상태와 클래스 구분');
              assertEq(emptyBox.querySelector('.state-title').textContent, '아직 등록된 과제가 없어요');
              assert(emptyBox.querySelector('a[href="/tasks/new"]') !== null);
              assertEq(document.getElementById('tasks-count').textContent, '');
            });

            phase = 'populated';
            bootPageScript();
            await tick();
            await tick();

            await runStep('tasks_nonexistent_search_shows_filtered_empty_and_clear_recovers', function () {
              var searchInput = document.getElementById('tasks-search');
              searchInput.value = '존재하지않는과제XYZ';
              searchInput.dispatchEvent(new Event('input'));

              var filteredBox = document.querySelector('#tasks-state .state-filtered-empty');
              assert(filteredBox !== null, '검색 결과 없음 전용 박스(.state-filtered-empty) 표시');
              assertEq(filteredBox.querySelector('.state-title').textContent, '조건에 맞는 과제가 없어요');
              assertEq(document.getElementById('tasks-count').textContent, '0 / 전체 2건');
              assertEq(filteredBox.querySelector('a[href="/tasks/new"]'), null, '검색 없음에서는 과제 생성 버튼 대신 필터 초기화 제공');
              assert(document.getElementById('tasks-reset-btn') !== null);

              document.getElementById('tasks-search-clear').click();
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 2);
              assertEq(document.querySelector('#tasks-state .state-filtered-empty'), null);
            });

            await runStep('tasks_zero_status_filter_and_combined_reset_recovers', function () {
              document.querySelector('[data-status-filter="done"]').click();
              var filteredBox = document.querySelector('#tasks-state .state-filtered-empty');
              assert(filteredBox !== null, 'done 0건 필터 결과 없음 안내 표시');
              assertEq(document.getElementById('tasks-count').textContent, '0 / 전체 2건');

              var searchInput = document.getElementById('tasks-search');
              searchInput.value = '자료구조';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 0);

              document.getElementById('tasks-reset-btn').click();
              assertEq(searchInput.value, '');
              assertEq(document.querySelector('[data-status-filter="all"]').getAttribute('aria-pressed'), 'true');
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 2);
              assertEq(document.getElementById('tasks-count').textContent, '총 2건');
            });
            """,
            extra_data={"twoTasks": two_tasks_api},
        )
        self.assertEqual(tasks_res["failed"], [], tasks_res["failed"])
        self.assertEqual(tasks_res["windowErrors"], [])

    def test_02_scenario_b_scale_and_performance_1_10_30_100(self) -> None:
        """시나리오 B: 1/10/30/100개 데이터 규모별 카드 렌더링, 스크롤, 검색/필터/정렬, 긴 제목/과목명, 반복 성능 측정 검증."""
        dash_main = self._get_main_html("/")
        tasks_main = self._get_main_html("/tasks")
        scale_summary = []

        for scale in (1, 10, 30, 100):
            # 각 scale마다 깨끗한 임시 DB 상태로 초기화
            with db.get_db_context() as conn:
                conn.execute("DELETE FROM tasks")

            statuses = ("todo", "in_progress", "done")
            expected_counts = {"all": scale, "todo": 0, "in_progress": 0, "done": 0}
            for i in range(scale):
                st = statuses[i % 3]
                expected_counts[st] += 1
                day = 1 + (i % 28)
                hour = 9 + (i % 12)
                due = None if (scale >= 10 and i % 11 == 10) else f"2026-11-{day:02d} {hour:02d}:00"
                title = (
                    f"[ScaleTarget-{i:03d}] 매우 긴 과제 제목 레이아웃 검증용 테스트 케이스 #{i} 프로젝트"
                    if i == 0
                    else f"대규모 과제 #{i:03d} - 웹·데이터베이스 통합 검증 작업"
                )
                course = (
                    "VERY_LONG_COURSE_CODE_CS404_ADVANCED_SYSTEMS_PROGRAMMING"
                    if i % 5 == 0
                    else f"COURSE-{i % 7}"
                )
                db.create_task(title=title, course_name=course, due_date=due, status=st)

            # 동일 환경 Flask GET /api/tasks 3회 반복 측정
            api_durations_ms = []
            api_tasks = []
            for _ in range(3):
                t0 = time.perf_counter()
                resp = self.client.get("/api/tasks")
                api_durations_ms.append((time.perf_counter() - t0) * 1000.0)
                self.assertEqual(resp.status_code, 200)
                api_tasks = resp.get_json()
            self.assertEqual(len(api_tasks), scale)

            # 대시보드 렌더링 & 레이아웃 검증
            dash_res = _run_ux_browser_script(
                dash_main,
                "dashboard",
                """
                window.fetch = async function () {
                  return {
                    ok: true, status: 200,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return data.tasks; }
                  };
                };
                var t0 = performance.now();
                bootPageScript();
                await tick();
                await tick();
                var renderMs = performance.now() - t0;

                out.metrics.renderMs = renderMs;
                out.metrics.scrollHeight = document.documentElement.scrollHeight;
                out.metrics.clientHeight = document.documentElement.clientHeight;

                await runStep('dash_scale_' + data.scale, function () {
                  assertEq(document.querySelectorAll('#task-list .task-item').length, data.scale);
                  assertEq(document.getElementById('task-count').textContent, '총 ' + data.scale + '건');
                  assert(document.documentElement.scrollWidth <= document.documentElement.clientWidth, '대시보드 가로 넘침 없음');
                });
                """,
                extra_data={"tasks": api_tasks, "scale": scale},
                with_css=True,
            )
            self.assertEqual(dash_res["failed"], [], dash_res["failed"])

            # 전체 과제 목록 렌더링, 검색/필터/정렬 & 클라이언트 실행 시간 측정
            tasks_res = _run_ux_browser_script(
                tasks_main,
                "tasks",
                """
                window.fetch = async function () {
                  return {
                    ok: true, status: 200,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return data.tasks; }
                  };
                };
                var t0 = performance.now();
                bootPageScript();
                await tick();
                await tick();
                var renderMs = performance.now() - t0;

                var tFilter0 = performance.now();
                var searchInput = document.getElementById('tasks-search');
                searchInput.value = 'ScaleTarget-000';
                searchInput.dispatchEvent(new Event('input'));
                var afterSearchCount = document.querySelectorAll('#tasks-list .task-item').length;
                searchInput.value = '';
                searchInput.dispatchEvent(new Event('input'));
                document.querySelector('[data-status-filter="in_progress"]').click();
                var inProgCount = document.querySelectorAll('#tasks-list .task-item').length;
                document.querySelector('[data-status-filter="all"]').click();
                var sortSelect = document.getElementById('tasks-sort');
                sortSelect.value = 'due_desc';
                sortSelect.dispatchEvent(new Event('change'));
                sortSelect.value = 'due_asc';
                sortSelect.dispatchEvent(new Event('change'));
                var filterSortMs = performance.now() - tFilter0;

                out.metrics.renderMs = renderMs;
                out.metrics.filterSortMs = filterSortMs;
                out.metrics.scrollHeight = document.documentElement.scrollHeight;
                out.metrics.clientHeight = document.documentElement.clientHeight;

                await runStep('tasks_scale_' + data.scale, function () {
                  function chip(k) { return Number(document.querySelector('[data-filter-count="' + k + '"]').textContent); }
                  assertEq(chip('all'), data.expected.all);
                  assertEq(chip('todo'), data.expected.todo);
                  assertEq(chip('in_progress'), data.expected.in_progress);
                  assertEq(chip('done'), data.expected.done);
                  assertEq(document.querySelectorAll('#tasks-list .task-item').length, data.scale);
                  assertEq(document.getElementById('tasks-count').textContent, '총 ' + data.scale + '건');
                  assertEq(afterSearchCount, 1, '특정 키워드 검색 정확');
                  assertEq(inProgCount, data.expected.in_progress, '상태 필터 정확');
                  assert(document.documentElement.scrollWidth <= document.documentElement.clientWidth, '목록 가로 넘침 없음');
                  if (data.scale === 100) {
                    assert(document.documentElement.scrollHeight > 1200, '100건 렌더링 시 자연스러운 세로 확장');
                  }
                });
                """,
                extra_data={"tasks": api_tasks, "scale": scale, "expected": expected_counts},
                with_css=True,
            )
            self.assertEqual(tasks_res["failed"], [], tasks_res["failed"])

            scale_summary.append(
                {
                    "scale": scale,
                    "api_avg_ms": round(sum(api_durations_ms) / len(api_durations_ms), 2),
                    "dash_render_ms": round(dash_res["metrics"]["renderMs"], 2),
                    "tasks_render_ms": round(tasks_res["metrics"]["renderMs"], 2),
                    "tasks_filter_sort_ms": round(tasks_res["metrics"]["filterSortMs"], 2),
                }
            )
        print(f"\n[SCALE_METRICS] {json.dumps(scale_summary, ensure_ascii=False)}")

    def test_03_scenario_c_date_and_status_edge_cases(self) -> None:
        """시나리오 C: 마감 없음/오늘/내일/지남/완료+지남/긴 제목·과목명·긴 요구사항 예외 표시 및 390px 레이아웃 검증."""
        # FIXED_NOW = 2026-11-21 12:00:00
        ids = {
            "overdue_todo": db.create_task(
                title="기한 지난 미완료 과제",
                course_name="OS101",
                due_date="2026-11-20 18:00",
                status="todo",
            ),
            "done_past": db.create_task(
                title="완료 상태 과거 마감 과제",
                course_name="DB101",
                due_date="2026-11-18 10:00",
                status="done",
            ),
            "due_today": db.create_task(
                title="오늘 마감 과제",
                course_name="AI201",
                due_date="2026-11-21 23:59",
                status="in_progress",
            ),
            "due_tomorrow_soon": db.create_task(
                title="내일 마감(24h 이내) 과제",
                course_name="NET202",
                due_date="2026-11-22 11:59",
                status="todo",
            ),
            "due_tomorrow_later": db.create_task(
                title="내일 마감(24h 초과) 과제",
                course_name="SEC203",
                due_date="2026-11-22 18:00",
                status="todo",
            ),
            "done_future": db.create_task(
                title="미리 완료된 미래 과제",
                course_name="PL301",
                due_date="2026-11-25 18:00",
                status="done",
            ),
            "long_text": db.create_task(
                title="W" * 60,
                course_name="DepartmentOfComputerScienceAndEngineering2026FallSemesterLab",
                due_date="2026-11-22 09:00",
                requirements="\n".join(f"세부 요구사항 항목 {idx}: PDF 및 소스코드 제출 확인" for idx in range(1, 21)),
                status="in_progress",
            ),
            "no_due": db.create_task(
                title="마감일 없는 과제",
                course_name=None,
                due_date=None,
                status="todo",
            ),
        }
        api_tasks = self.client.get("/api/tasks").get_json()
        self.assertEqual(len(api_tasks), 8)
        # DB get_tasks()도 due_date IS NULL을 마지막에 배치하는지 확인
        self.assertEqual(api_tasks[-1]["id"], ids["no_due"])

        for page_kind, path in (("dashboard", "/"), ("tasks", "/tasks")):
            full_html = self.client.get(path).get_data(as_text=True)
            tasks_json = json.dumps(api_tasks, ensure_ascii=False).replace("</", "<\\/")
            ids_json = json.dumps(ids)
            before_js = f"""
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () {{ return FIXED_NOW; }};
            window.fetch = async function () {{
              return {{
                ok: true, status: 200,
                headers: {{ get: function () {{ return 'application/json'; }} }},
                json: async function () {{ return {tasks_json}; }}
              }};
            }};
            """
            list_selector = "#task-list" if page_kind == "dashboard" else "#tasks-list"
            href_suffix = "" if page_kind == "dashboard" else "?from=tasks"
            after_js = f"""
            <pre id="vp-ux-report" hidden></pre>
            <script>
            window.addEventListener('load', function () {{
              setTimeout(function () {{
                var ids = {ids_json};
                var listSel = {json.dumps(list_selector)};
                var suffix = {json.dumps(href_suffix)};
                var docEl = document.documentElement;
                function card(key) {{
                  return document.querySelector(listSel + ' a.task-item[href="/tasks/' + ids[key] + suffix + '"]');
                }}
                var checks = {{
                  docScrollWidth: docEl.scrollWidth,
                  docClientWidth: docEl.clientWidth,
                  overdueBadge: card('overdue_todo').querySelector('[data-urgency-badge="overdue"]').textContent,
                  donePastUrgency: card('done_past').querySelector('[data-urgency-badge]'),
                  doneFutureUrgency: card('done_future').querySelector('[data-urgency-badge]'),
                  noDueUrgency: card('no_due').querySelector('[data-urgency-badge]'),
                  noDueText: card('no_due').querySelector('.task-due').textContent,
                  todayBadge: card('due_today').querySelector('[data-urgency-badge="soon"]').textContent,
                  tomorrowSoonBadge: card('due_tomorrow_soon').querySelector('[data-urgency-badge="soon"]').textContent,
                  tomorrowLaterUrgency: card('due_tomorrow_later').querySelector('[data-urgency-badge]'),
                  orderedLastId: document.querySelectorAll(listSel + ' a.task-item')[7].getAttribute('href')
                }};
                var longCard = card('long_text');
                var lr = longCard.getBoundingClientRect();
                var titleR = longCard.querySelector('.task-title').getBoundingClientRect();
                var courseR = longCard.querySelector('.task-course').getBoundingClientRect();
                var badgesR = longCard.querySelector('.task-badges').getBoundingClientRect();
                var dueR = longCard.querySelector('.task-due').getBoundingClientRect();
                checks.longCardFits = (
                  longCard.scrollWidth <= longCard.clientWidth + 1 &&
                  titleR.right <= lr.right + 1.5 &&
                  badgesR.right <= lr.right + 1.5 &&
                  courseR.right <= badgesR.left + 1.5 &&
                  dueR.width > 40 && dueR.right <= lr.right + 1.5
                );
                document.getElementById('vp-ux-report').textContent = JSON.stringify(checks);
              }}, 60);
            }});
            </script>
            """
            doc = _build_inlined_page_doc(full_html, before_js, after_js)
            metrics = _run_iframe_script(doc, 390, 844)
            self.assertLessEqual(metrics["docScrollWidth"], metrics["docClientWidth"], (page_kind, metrics))
            self.assertEqual(metrics["overdueBadge"], "마감 지남")
            self.assertIsNone(metrics["donePastUrgency"], "완료+과거마감 과제에 긴급도 배지 미표시")
            self.assertIsNone(metrics["doneFutureUrgency"], "완료+미래마감 과제에 긴급도 배지 미표시")
            self.assertIsNone(metrics["noDueUrgency"], "마감 없는 과제에 긴급도 배지 미표시")
            self.assertEqual(metrics["noDueText"], "마감 마감 없음")
            self.assertEqual(metrics["todayBadge"], "마감 임박")
            self.assertEqual(metrics["tomorrowSoonBadge"], "마감 임박")
            self.assertIsNone(metrics["tomorrowLaterUrgency"], "24시간 초과 내일 마감 과제는 긴급도 미표시")
            self.assertEqual(metrics["orderedLastId"], f"/tasks/{ids['no_due']}{href_suffix}")
            self.assertTrue(metrics["longCardFits"], (page_kind, metrics))

    def test_04_scenario_d_api_errors_malformed_responses_and_recovery(self) -> None:
        """시나리오 D: HTTP 500, 네트워크 오류, 잘못된 JSON, 비배열 JSON(결함 수정 회귀), 빈 배열, 재시도 복구 검증."""
        db.create_task(title="정상 복구 확인 과제", course_name="CS301", due_date="2026-11-29 18:00", status="todo")
        valid_tasks_api = self.client.get("/api/tasks").get_json()

        for page_kind, path in (("dashboard", "/"), ("tasks", "/tasks")):
            main_html = self._get_main_html(path)
            state_sel = "#task-state" if page_kind == "dashboard" else "#tasks-state"
            list_sel = "#task-list" if page_kind == "dashboard" else "#tasks-list"

            res = _run_ux_browser_script(
                main_html,
                page_kind,
                f"""
                var stateSel = {json.dumps(state_sel)};
                var listSel = {json.dumps(list_sel)};
                var mode = 'http500';

                window.fetch = async function () {{
                  if (mode === 'http500') {{
                    return {{
                      ok: false, status: 500,
                      headers: {{ get: function () {{ return 'application/json'; }} }},
                      json: async function () {{ return {{ error: '데이터베이스 일시 오류' }}; }}
                    }};
                  }}
                  if (mode === 'network') {{
                    throw new TypeError('Failed to fetch');
                  }}
                  if (mode === 'bad_json') {{
                    return {{
                      ok: true, status: 200,
                      headers: {{ get: function () {{ return 'application/json'; }} }},
                      json: async function () {{ throw new SyntaxError('Unexpected token'); }}
                    }};
                  }}
                  if (mode === 'non_array_object') {{
                    return {{
                      ok: true, status: 200,
                      headers: {{ get: function () {{ return 'application/json'; }} }},
                      json: async function () {{ return {{ unexpected: true, items: [] }}; }}
                    }};
                  }}
                  if (mode === 'non_array_string') {{
                    return {{
                      ok: true, status: 200,
                      headers: {{ get: function () {{ return 'application/json'; }} }},
                      json: async function () {{ return 'unexpected-string'; }}
                    }};
                  }}
                  if (mode === 'empty_array') {{
                    return {{
                      ok: true, status: 200,
                      headers: {{ get: function () {{ return 'application/json'; }} }},
                      json: async function () {{ return []; }}
                    }};
                  }}
                  return {{
                    ok: true, status: 200,
                    headers: {{ get: function () {{ return 'application/json'; }} }},
                    json: async function () {{ return data.validTasks; }}
                  }};
                }};

                function assertErrorDisplayed(expectedSubstr, label) {{
                  var errBox = document.querySelector(stateSel + ' .state-error');
                  assert(errBox !== null, label + ': .state-error 표시');
                  assertEq(errBox.getAttribute('role'), 'alert', label + ': role=alert');
                  assertEq(document.querySelector(stateSel + ' .state-empty'), null, label + ': 빈 과제 화면으로 오처리되지 않음');
                  assertEq(document.querySelector(stateSel + ' [role="status"]'), null, label + ': 로딩 상태가 무한 유지되지 않음');
                  assert(errBox.textContent.indexOf('과제를 불러오지 못했어요') !== -1, label + ': 오류 제목');
                  assert(errBox.textContent.indexOf(expectedSubstr) !== -1, label + ': 오류 상세 포함');
                  var retryBtn = errBox.querySelector('button');
                  assert(retryBtn && retryBtn.textContent === '다시 시도', label + ': 다시 시도 버튼 존재');
                  return retryBtn;
                }}

                bootPageScript();
                await tick();
                await tick();

                await runStep('1_http_500_shows_error_not_empty', async function () {{
                  var retryBtn = assertErrorDisplayed('데이터베이스 일시 오류', 'HTTP 500');
                  mode = 'network';
                  retryBtn.click();
                  await tick();
                  await tick();
                }});

                await runStep('2_network_error_shows_error_and_recovers_with_retry', async function () {{
                  var retryBtn = assertErrorDisplayed('네트워크 상태를 확인', 'Network Error');
                  mode = 'bad_json';
                  retryBtn.click();
                  await tick();
                  await tick();
                }});

                await runStep('3_invalid_json_shows_error', async function () {{
                  var retryBtn = assertErrorDisplayed('서버 응답을 해석할 수 없습니다.', 'Bad JSON');
                  mode = 'non_array_object';
                  retryBtn.click();
                  await tick();
                  await tick();
                }});

                await runStep('4a_non_array_object_shows_error_not_empty', async function () {{
                  var retryBtn = assertErrorDisplayed('과제 목록을 해석할 수 없습니다.', 'Non-array object');
                  mode = 'non_array_string';
                  retryBtn.click();
                  await tick();
                  await tick();
                }});

                await runStep('4b_non_array_string_shows_error_then_retry_recovers', async function () {{
                  var retryBtn = assertErrorDisplayed('과제 목록을 해석할 수 없습니다.', 'Non-array string');
                  mode = 'valid';
                  retryBtn.click();
                  await tick();
                  await tick();
                  assertEq(document.querySelector(stateSel + ' .state-error'), null, '재시도 성공 후 오류 제거');
                  assertEq(document.querySelectorAll(listSel + ' .task-item').length, 1, '재시도 성공 후 과제 카드 복구');
                }});

                await runStep('5_valid_empty_array_shows_empty_state_not_error', async function () {{
                  mode = 'empty_array';
                  bootPageScript();
                  await tick();
                  await tick();
                  assert(document.querySelector(stateSel + ' .state-empty') !== null, '빈 배열 정상 반환 시 빈 상태 표시');
                  assertEq(document.querySelector(stateSel + ' .state-error'), null, '빈 배열은 오류로 처리하지 않음');
                }});
                """,
                extra_data={"validTasks": valid_tasks_api},
            )
            self.assertEqual(res["failed"], [], (page_kind, res["failed"]))
            self.assertEqual(res["windowErrors"], [], (page_kind, res["windowErrors"]))
            self.assertEqual(res["unhandledRejections"], [], (page_kind, res["unhandledRejections"]))

    def test_05_scenario_e_duplicate_requests_and_async_interactions(self) -> None:
        """시나리오 E: 진입 시 중복 GET 방지, 로딩 중 조작 안전성, 빠른 연속 입력/클릭 동기 일관성, 재시도 중복 클릭 방지 검증."""
        db.create_task(title="알고리즘 설계", course_name="CS201", due_date="2026-11-24 18:00", status="todo")
        db.create_task(title="운영체제 실습", course_name="OS202", due_date="2026-11-25 18:00", status="in_progress")
        api_tasks = self.client.get("/api/tasks").get_json()

        # 1) 대시보드: 단일 GET 호출 및 오류 후 재시도 버튼 제거로 중복 클릭 차단
        dash_main = self._get_main_html("/")
        dash_res = _run_ux_browser_script(
            dash_main,
            "dashboard",
            """
            var calls = 0;
            var failFirst = true;
            var pendingResolve = null;
            window.fetch = function () {
              calls += 1;
              if (failFirst) {
                failFirst = false;
                return Promise.resolve({
                  ok: false, status: 500,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return { error: '일시 오류' }; }
                });
              }
              return new Promise(function (resolve) {
                pendingResolve = resolve;
              });
            };

            bootPageScript();
            await tick();
            await tick();

            await runStep('dash_single_fetch_and_retry_removes_button_synchronously', async function () {
              assertEq(calls, 1, '초기 진입 시 GET /api/tasks 1회만 호출');
              var retryBtn = document.querySelector('#task-state button');
              assert(retryBtn !== null);
              retryBtn.click();
              // showLoading()이 stateBox를 비우므로 두 번째 클릭 대상이 DOM에 남지 않음
              assertEq(document.querySelector('#task-state button'), null, '로딩 중 재시도 버튼 제거로 중복 요청 차단');
              assert(document.querySelector('#task-state [role="status"]') !== null, '로딩 인디케이터 표시');
              assertEq(calls, 2, '재시도 시 1회만 추가 호출');

              pendingResolve({
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              });
              await tick();
              await tick();
              assertEq(document.querySelectorAll('#task-list .task-item').length, 2);
            });
            """,
            extra_data={"tasks": api_tasks},
        )
        self.assertEqual(dash_res["failed"], [], dash_res["failed"])
        self.assertEqual(dash_res["windowErrors"], [])

        # 2) 전체 과제 목록: 로딩 중 입력/정렬/필터 조작 및 빠른 연속 입력/정렬/필터 클릭 검증
        tasks_main = self._get_main_html("/tasks")
        tasks_res = _run_ux_browser_script(
            tasks_main,
            "tasks",
            """
            var calls = 0;
            var releaseFirst = null;
            window.fetch = function () {
              calls += 1;
              return new Promise(function (resolve) {
                releaseFirst = resolve;
              });
            };

            bootPageScript();

            await runStep('loading_state_allows_safe_pre_interaction_without_breaking_loading', function () {
              assertEq(calls, 1, '진입 시 GET /api/tasks 1회만 호출');
              assert(document.querySelector('#tasks-state [role="status"]') !== null, '초기 로딩 상태 표시');

              // 로딩 중 사용자가 미리 검색어/필터/정렬을 빠르게 조작해도 예외가 없고 로딩이 깨지지 않음
              var searchInput = document.getElementById('tasks-search');
              searchInput.value = '운영체제';
              searchInput.dispatchEvent(new Event('input'));
              document.querySelector('[data-status-filter="in_progress"]').click();
              document.getElementById('tasks-sort').value = 'due_desc';
              document.getElementById('tasks-sort').dispatchEvent(new Event('change'));

              assert(document.querySelector('#tasks-state [role="status"]') !== null, '로딩 완료 전까지 로딩 UI 유지');
            });

            releaseFirst({
              ok: true, status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return data.tasks; }
            });
            await tick();
            await tick();

            await runStep('resolved_load_applies_queued_filter_and_rapid_local_updates_stay_consistent', function () {
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 1, '로딩 중 입력한 검색/필터 상태 반영');
              assertEq(document.querySelector('#tasks-list .task-title').textContent, '운영체제 실습');

              // 빠른 연속 입력/정렬/필터 변경 (모두 동기 로컬 필터링)
              var searchInput = document.getElementById('tasks-search');
              ['알', '알고', '알고리즘', ''].forEach(function (q) {
                searchInput.value = q;
                searchInput.dispatchEvent(new Event('input'));
              });
              ['todo', 'done', 'in_progress', 'all'].forEach(function (st) {
                document.querySelector('[data-status-filter="' + st + '"]').click();
              });
              var sortSelect = document.getElementById('tasks-sort');
              ['due_desc', 'created_desc', 'due_asc'].forEach(function (s) {
                sortSelect.value = s;
                sortSelect.dispatchEvent(new Event('change'));
              });

              assertEq(calls, 1, '검색·필터·정렬 연속 변경 중 추가 GET 요청 없음');
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 2);
              assertEq(document.getElementById('tasks-count').textContent, '총 2건');
              var titles = Array.prototype.slice.call(document.querySelectorAll('#tasks-list .task-title'))
                .map(function (el) { return el.textContent; });
              assertEq(titles, ['알고리즘 설계', '운영체제 실습']);
            });
            """,
            extra_data={"tasks": api_tasks},
        )
        self.assertEqual(tasks_res["failed"], [], tasks_res["failed"])
        self.assertEqual(tasks_res["windowErrors"], [])

    def test_06_scenario_f_refresh_and_browser_navigation(self) -> None:
        """시나리오 F: 대시보드·전체 과제 -> 상세 진입 -> 브라우저 뒤로 가기(history.back) 및 새로고침 시 상태/DB 일치 확인."""
        browser = _find_headless_browser()
        t1 = db.create_task(title="Alpha 초기 과제", course_name="CS101", due_date="2026-11-25 18:00", status="todo")
        t2 = db.create_task(title="Beta 진행 과제", course_name="CS102", due_date="2026-11-26 18:00", status="in_progress")
        initial_tasks = self.client.get("/api/tasks").get_json()

        db.update_task(t1, title="Alpha 수정 완료 과제")
        updated_tasks = self.client.get("/api/tasks").get_json()

        dash_doc = _build_inlined_page_doc(
            self.client.get("/").get_data(as_text=True),
            """
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return (top.__currentTasks || []).slice(); }
              };
            };
            """,
            "",
        )
        tasks_doc = _build_inlined_page_doc(
            self.client.get("/tasks").get_data(as_text=True),
            """
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return (top.__currentTasks || []).slice(); }
              };
            };
            """,
            "",
        )
        detail_doc = "<!DOCTYPE html><html lang='ko'><head><meta charset='UTF-8'></head><body><h1 id='detail-stub'>상세</h1></body></html>"

        with tempfile.TemporaryDirectory(prefix="taskpilot_nav_") as tmp_dir:
            p = Path(tmp_dir)
            dash_file = p / "dash.html"
            tasks_file = p / "tasks.html"
            detail_file = p / "detail.html"
            outer_file = p / "outer.html"
            prof_dir = p / "profile"

            dash_file.write_text(dash_doc, encoding="utf-8")
            tasks_file.write_text(tasks_doc, encoding="utf-8")
            detail_file.write_text(detail_doc, encoding="utf-8")

            outer_html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"></head>
<body>
<iframe id="nav-frame" src="{dash_file.as_uri()}" style="width:1024px;height:768px;border:0;"></iframe>
<pre id="nav-report"></pre>
<script>
window.__initialTasks = {json.dumps(initial_tasks, ensure_ascii=False)};
window.__updatedTasks = {json.dumps(updated_tasks, ensure_ascii=False)};
window.__currentTasks = window.__initialTasks;

function waitMs(ms) {{ return new Promise(function (r) {{ setTimeout(r, ms); }}); }}
function waitFrameLoad(frame) {{
  return new Promise(function (resolve) {{
    frame.addEventListener('load', function onLoad() {{
      frame.removeEventListener('load', onLoad);
      setTimeout(resolve, 60);
    }});
  }});
}}

(async function () {{
  var frame = document.getElementById('nav-frame');
  var report = {{}};

  // 1~4) 대시보드 -> 상세 -> history.back() -> 새로고침
  await waitMs(120);
  report.dashInitialCount = frame.contentDocument.querySelectorAll('#task-list .task-item').length;
  report.dashInitialTitle = frame.contentDocument.querySelector('#task-list .task-title').textContent;

  var p1 = waitFrameLoad(frame);
  frame.contentWindow.location.href = {detail_file.as_uri()!r};
  await p1;
  report.onDetailFromDash = frame.contentDocument.getElementById('detail-stub').textContent;

  // 상세 페이지에서 DB가 수정되었다고 가정하고 뒤로 가기 실행
  window.__currentTasks = window.__updatedTasks;
  var p2 = waitFrameLoad(frame);
  frame.contentWindow.history.back();
  await p2;
  report.dashAfterBackCards = frame.contentDocument.querySelectorAll('#task-list .task-item').length;
  report.dashAfterBackFirstTitle = frame.contentDocument.querySelector('#task-list .task-title').textContent;

  // 5~8) /tasks 진입 -> 검색어+필터 적용 -> 상세 -> history.back() -> 새로고침
  var p3 = waitFrameLoad(frame);
  frame.contentWindow.location.href = {tasks_file.as_uri()!r};
  await p3;
  var tDoc = frame.contentDocument;
  var inp = tDoc.getElementById('tasks-search');
  inp.value = 'Beta';
  inp.dispatchEvent(new Event('input'));
  tDoc.querySelector('[data-status-filter="in_progress"]').click();
  report.tasksBeforeNav = {{
    cards: tDoc.querySelectorAll('#tasks-list .task-item').length,
    searchVal: inp.value,
    activeFilter: tDoc.querySelector('.tasks-filter-chip.is-active').getAttribute('data-status-filter')
  }};

  var p4 = waitFrameLoad(frame);
  frame.contentWindow.location.href = {detail_file.as_uri()!r};
  await p4;

  var p5 = waitFrameLoad(frame);
  frame.contentWindow.history.back();
  await p5;
  var tBackDoc = frame.contentDocument;
  report.tasksAfterBack = {{
    cards: tBackDoc.querySelectorAll('#tasks-list .task-item').length,
    searchVal: tBackDoc.getElementById('tasks-search').value,
    activeFilter: tBackDoc.querySelector('.tasks-filter-chip.is-active').getAttribute('data-status-filter'),
    countText: tBackDoc.getElementById('tasks-count').textContent,
    firstTitle: tBackDoc.querySelector('#tasks-list .task-title').textContent
  }};

  // 새로고침(location.reload) 후 DB 최신 데이터 일치 확인
  var p6 = waitFrameLoad(frame);
  frame.contentWindow.location.reload();
  await p6;
  var tReloadDoc = frame.contentDocument;
  report.tasksAfterReload = {{
    cards: tReloadDoc.querySelectorAll('#tasks-list .task-item').length,
    firstTitle: tReloadDoc.querySelector('#tasks-list .task-title').textContent,
    countText: tReloadDoc.getElementById('tasks-count').textContent
  }};

  document.getElementById('nav-report').textContent = JSON.stringify(report);
}})();
</script>
</body></html>"""
            outer_file.write_text(outer_html, encoding="utf-8")

            proc = subprocess.run(
                [
                    str(browser),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--allow-file-access-from-files",
                    f"--user-data-dir={prof_dir}",
                    "--virtual-time-budget=8000",
                    "--dump-dom",
                    outer_file.as_uri(),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=25,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            m = re.search(r'<pre id="nav-report">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m, proc.stdout)
            report = json.loads(html.unescape(m.group(1)))

            self.assertEqual(report["dashInitialCount"], 2)
            self.assertEqual(report["dashInitialTitle"], "Alpha 초기 과제")
            self.assertEqual(report["onDetailFromDash"], "상세")
            self.assertEqual(report["dashAfterBackCards"], 2)
            self.assertEqual(report["dashAfterBackFirstTitle"], "Alpha 수정 완료 과제")

            self.assertEqual(report["tasksBeforeNav"], {"cards": 1, "searchVal": "Beta", "activeFilter": "in_progress"})
            # 현재 구현은 검색·필터 상태를 URL/세션에 저장하지 않고 autocomplete="off"가 적용되어 뒤로 가기 시 기본값('', 'all')으로 초기화됨
            self.assertEqual(
                report["tasksAfterBack"],
                {
                    "cards": 2,
                    "searchVal": "",
                    "activeFilter": "all",
                    "countText": "총 2건",
                    "firstTitle": "Alpha 수정 완료 과제",
                },
            )
            self.assertEqual(
                report["tasksAfterReload"],
                {
                    "cards": 2,
                    "firstTitle": "Alpha 수정 완료 과제",
                    "countText": "총 2건",
                },
            )

    def test_07_responsive_viewports_1440_768_390_and_resize_recovery(self) -> None:
        """반응형 UI 검증: 1440x900, 768x1024, 390x844 및 창 크기 전환 후 빈 상태·검색 없음·오류·다량 목록·긴 텍스트 레이아웃 검증."""
        browser = _find_headless_browser()
        for idx in range(30):
            db.create_task(
                title=("W" * 58) if idx == 0 else f"반응형 대량 과제 {idx:02d} 긴 제목 테스트",
                course_name="VeryLongCourseNameWithoutSpaces_CS999" if idx % 4 == 0 else f"CS{100 + idx}",
                due_date="2026-11-20 18:00" if idx == 0 else ("2026-11-22 09:00" if idx == 1 else "2026-11-28 18:00"),
                status=("todo", "in_progress", "done")[idx % 3],
            )
        many_tasks = self.client.get("/api/tasks").get_json()
        dash_full = self.client.get("/").get_data(as_text=True)
        tasks_full = self.client.get("/tasks").get_data(as_text=True)

        for page_kind, full_html in (("dashboard", dash_full), ("tasks", tasks_full)):
            # 1) 다량 과제(30개) + 긴 제목/과목명 + 배지 + 컨트롤 + 리사이즈 복구 검증
            many_json = json.dumps(many_tasks, ensure_ascii=False).replace("</", "<\\/")
            before_js = f"""
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () {{ return FIXED_NOW; }};
            window.fetch = async function () {{
              if (top.__fetchMode === 'error') {{
                return {{
                  ok: false, status: 500,
                  headers: {{ get: function () {{ return 'application/json'; }} }},
                  json: async function () {{ return {{ error: '반응형 오류 상태 확인' }}; }}
                }};
              }}
              if (top.__fetchMode === 'empty') {{
                return {{
                  ok: true, status: 200,
                  headers: {{ get: function () {{ return 'application/json'; }} }},
                  json: async function () {{ return []; }}
                }};
              }}
              return {{
                ok: true, status: 200,
                headers: {{ get: function () {{ return 'application/json'; }} }},
                json: async function () {{ return {many_json}; }}
              }};
            }};
            """
            doc = _build_inlined_page_doc(full_html, before_js, "")

            with tempfile.TemporaryDirectory(prefix="taskpilot_ux_resize_") as td:
                p = Path(td)
                inner_file = p / f"inner_{page_kind}.html"
                outer_file = p / f"resize_{page_kind}.html"
                prof_dir = p / "prof"
                inner_file.write_text(doc, encoding="utf-8")
                outer_html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" src="{inner_file.as_uri()}" style="width:1440px;height:900px;border:0;display:block;"></iframe>
<pre id="resize-report"></pre>
<script>
window.__fetchMode = 'many';
function tick(ms) {{ return new Promise(function (r) {{ setTimeout(r, ms || 40); }}); }}
function waitFrameLoad(f) {{
  return new Promise(function (resolve) {{
    f.addEventListener('load', function onLoad() {{
      f.removeEventListener('load', onLoad);
      setTimeout(resolve, 60);
    }});
  }});
}}
function measure(doc, pageKind) {{
  var de = doc.documentElement;
  var overflow = de.scrollWidth > de.clientWidth;
  var listSel = pageKind === 'dashboard' ? '#task-list' : '#tasks-list';
  var cards = Array.prototype.slice.call(doc.querySelectorAll(listSel + ' .task-item'));
  var cardsOk = cards.slice(0, 5).every(function (c) {{
    var cr = c.getBoundingClientRect();
    var br = c.querySelector('.task-badges').getBoundingClientRect();
    var courseR = c.querySelector('.task-course').getBoundingClientRect();
    return cr.left >= -1 && cr.right <= de.clientWidth + 1.5 && br.right <= cr.right + 1.5 && courseR.right <= br.left + 1.5;
  }});
  var controlsOk = true;
  if (pageKind === 'tasks') {{
    var sr = doc.getElementById('tasks-search').getBoundingClientRect();
    var selR = doc.getElementById('tasks-sort').getBoundingClientRect();
    controlsOk = sr.right <= de.clientWidth + 1.5 && selR.right <= de.clientWidth + 1.5;
  }}
  return {{ width: de.clientWidth, scrollWidth: de.scrollWidth, overflow: overflow, cardsCount: cards.length, cardsOk: cardsOk, controlsOk: controlsOk }};
}}

window.addEventListener('load', async function () {{
  await tick(120);
  var f = document.getElementById('vp');
  var doc = f.contentDocument;
  var pk = {json.dumps(page_kind)};
  var results = [];

  for (var i = 0; i < 4; i++) {{
    var sizes = [[1440, 900], [390, 844], [768, 1024], [1440, 900]];
    f.style.width = sizes[i][0] + 'px';
    f.style.height = sizes[i][1] + 'px';
    await tick(45);
    results.push({{ step: 'many_' + sizes[i][0], m: measure(doc, pk) }});
  }}

  // 검색 결과 없음 상태 (1440, 768, 390)
  if (pk === 'tasks') {{
    var inp = doc.getElementById('tasks-search');
    inp.value = 'NO_MATCH_999';
    inp.dispatchEvent(new Event('input'));
    for (var sIdx = 0; sIdx < 3; sIdx++) {{
      var w = [1440, 768, 390][sIdx];
      var h = [900, 1024, 844][sIdx];
      f.style.width = w + 'px';
      f.style.height = h + 'px';
      await tick(35);
      var fe = doc.querySelector('#tasks-state .state-filtered-empty').getBoundingClientRect();
      results.push({{
        step: 'filtered_empty_' + w,
        overflow: doc.documentElement.scrollWidth > doc.documentElement.clientWidth,
        fits: fe.width > 100 && fe.right <= w + 1.5
      }});
    }}
    doc.getElementById('tasks-reset-btn').click();
    await tick(20);
  }}

  // 오류 상태 (1440, 768, 390)
  var stateSel = pk === 'dashboard' ? '#task-state' : '#tasks-state';
  window.__fetchMode = 'error';
  var pReload = waitFrameLoad(f);
  f.contentWindow.location.reload();
  await pReload;
  doc = f.contentDocument;
  for (var eIdx = 0; eIdx < 3; eIdx++) {{
    var ew = [1440, 768, 390][eIdx];
    var eh = [900, 1024, 844][eIdx];
    f.style.width = ew + 'px';
    f.style.height = eh + 'px';
    await tick(35);
    results.push({{
      step: 'error_' + ew,
      hasError: doc.querySelector(stateSel + ' .state-error') !== null,
      overflow: doc.documentElement.scrollWidth > doc.documentElement.clientWidth
    }});
  }}

  // 빈 상태 (1440, 768, 390)
  window.__fetchMode = 'empty';
  doc.querySelector(stateSel + ' button').click();
  await tick(80);
  for (var zIdx = 0; zIdx < 3; zIdx++) {{
    var zw = [1440, 768, 390][zIdx];
    var zh = [900, 1024, 844][zIdx];
    f.style.width = zw + 'px';
    f.style.height = zh + 'px';
    await tick(35);
    results.push({{
      step: 'empty_' + zw,
      hasEmpty: doc.querySelector(stateSel + ' .state-empty') !== null,
      overflow: doc.documentElement.scrollWidth > doc.documentElement.clientWidth
    }});
  }}

  document.getElementById('resize-report').textContent = JSON.stringify(results);
}});
</script>
</body></html>"""
                outer_file.write_text(outer_html, encoding="utf-8")
                proc = subprocess.run(
                    [
                        str(browser),
                        "--headless=new",
                        "--disable-gpu",
                        "--no-sandbox",
                        "--allow-file-access-from-files",
                        "--window-size=1600,1200",
                        f"--user-data-dir={prof_dir}",
                        "--virtual-time-budget=8000",
                        "--dump-dom",
                        outer_file.as_uri(),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=25,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="resize-report">(.*?)</pre>', proc.stdout, re.DOTALL)
                self.assertIsNotNone(m, proc.stdout)
                steps = json.loads(html.unescape(m.group(1)))

                for item in steps:
                    if item["step"].startswith("many_"):
                        met = item["m"]
                        self.assertFalse(met["overflow"], (page_kind, item))
                        self.assertEqual(met["cardsCount"], 30, (page_kind, item))
                        self.assertTrue(met["cardsOk"], (page_kind, item))
                        self.assertTrue(met["controlsOk"], (page_kind, item))
                    elif item["step"].startswith("filtered_empty_"):
                        self.assertFalse(item["overflow"], (page_kind, item))
                        self.assertTrue(item["fits"], (page_kind, item))
                    elif item["step"].startswith("error_"):
                        self.assertTrue(item["hasError"], (page_kind, item))
                        self.assertFalse(item["overflow"], (page_kind, item))
                    elif item["step"].startswith("empty_"):
                        self.assertTrue(item["hasEmpty"], (page_kind, item))
                        self.assertFalse(item["overflow"], (page_kind, item))


if __name__ == "__main__":
    unittest.main()
