"""12단계-1차: 대시보드(/), 전체 과제 목록(/tasks), 과제 상세(/tasks/<id>) 데이터 연동 통합 테스트."""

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
DASHBOARD_JS_PATH = PROJECT_ROOT / "static" / "js" / "dashboard.js"
TASKS_JS_PATH = PROJECT_ROOT / "static" / "js" / "tasks.js"
TASK_DETAIL_JS_PATH = PROJECT_ROOT / "static" / "js" / "task_detail.js"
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


def _run_browser_page_script(
    main_html: str,
    page_kind: str,
    test_script: str,
    *,
    url_query: str = "",
    extra_data: dict | None = None,
) -> dict:
    """실제 Flask가 렌더링한 페이지(<main>)와 해당 페이지의 JS를 Headless Chrome에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")

    if page_kind == "dashboard":
        page_src = DASHBOARD_JS_PATH.read_text(encoding="utf-8")
    elif page_kind == "tasks":
        page_src = TASKS_JS_PATH.read_text(encoding="utf-8")
    elif page_kind == "detail":
        page_src = TASK_DETAIL_JS_PATH.read_text(encoding="utf-8").replace(
            "window.location.assign(",
            "(window.__testLocationAssign || window.location.assign.bind(window.location))(",
        )
    else:
        raise ValueError(f"지원하지 않는 page_kind: {page_kind}")

    extra_json = json.dumps(extra_data or {}, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="integration-test-result"></pre>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [], mutations: [], payload: {{}} }};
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
  function tick() {{
    return new Promise(function (resolve) {{ setTimeout(resolve, 0); }});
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
    document.getElementById('integration-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_dash_tasks_int_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "runner.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_doc, encoding="utf-8")
        target_uri = html_file.as_uri() + url_query

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=5000",
                "--dump-dom",
                target_uri,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")

        m = re.search(r'<pre id="integration-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"통합 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_responsive_page_check(
    rendered_full_html: str,
    page_kind: str,
    tasks_data: list,
    width: int,
    height: int,
) -> dict:
    """실제 CSS 4종과 페이지 전체 HTML을 지정된 뷰포트(1440/768/390px)에서 렌더링하고 레이아웃을 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    tasks_json = json.dumps(tasks_data, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
    Date.now = function () {{ return FIXED_NOW; }};
    var CURRENT_TASKS = {tasks_json};
    window.fetch = async function (url, opts) {{
      var method = (opts && opts.method) || 'GET';
      if (method === 'GET' && url === '/api/tasks') {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return CURRENT_TASKS.slice(); }}
        }};
      }}
      throw new Error('Unexpected fetch: ' + method + ' ' + url);
    }};
    """
    first_script_pos = doc.find("<script")
    if first_script_pos != -1:
        doc = doc[:first_script_pos] + f"<script>\n{before_js}\n</script>\n" + doc[first_script_pos:]

    def _inline_script(match: re.Match) -> str:
        rel_path = match.group(1).lstrip("/")
        js_code = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
        return f"<script>\n{js_code}\n</script>"

    doc = re.sub(r'<script\s+src="(/static/js/[^"]+)"></script>', _inline_script, doc)

    after_js = f"""
    <pre id="vp-sync-report" hidden></pre>
    <script>
    (function () {{
      function tick(ms) {{ return new Promise(function (r) {{ setTimeout(r, ms || 35); }}); }}
      function rectOk(rect, containerWidth) {{
        return rect.width > 0 && rect.left >= -1 && rect.right <= containerWidth + 1.5;
      }}
      function noOverlap(r1, r2) {{
        return (
          r1.right <= r2.left + 1.5 ||
          r2.right <= r1.left + 1.5 ||
          r1.bottom <= r2.top + 1.5 ||
          r2.bottom <= r1.top + 1.5
        );
      }}
      window.addEventListener('load', async function () {{
        await tick(50);
        var docEl = document.documentElement;
        var pageKind = {json.dumps(page_kind)};
        var report = {{
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          noHorizontalOverflow: docEl.scrollWidth <= docEl.clientWidth
        }};

        if (pageKind === 'dashboard') {{
          var countEl = document.getElementById('task-count');
          var cards = Array.prototype.slice.call(document.querySelectorAll('#task-list .task-item'));
          report.cardCount = cards.length;
          report.countText = countEl ? countEl.textContent : '';
          if (cards.length > 0) {{
            report.cardsFit = cards.every(function (c) {{
              var r = c.getBoundingClientRect();
              var titleR = c.querySelector('.task-title').getBoundingClientRect();
              var badgesR = c.querySelector('.task-badges').getBoundingClientRect();
              var courseR = c.querySelector('.task-course').getBoundingClientRect();
              return (
                rectOk(r, docEl.clientWidth) &&
                titleR.right <= r.right + 1.5 &&
                badgesR.right <= r.right + 1.5 &&
                noOverlap(courseR, badgesR)
              );
            }});
          }} else {{
            var emptyBox = document.querySelector('#task-state .state-empty');
            report.emptyStateOk = Boolean(emptyBox && rectOk(emptyBox.getBoundingClientRect(), docEl.clientWidth));
          }}
        }} else if (pageKind === 'tasks') {{
          var tasksCountEl = document.getElementById('tasks-count');
          var searchInput = document.getElementById('tasks-search');
          var sortSelect = document.getElementById('tasks-sort');
          var filterChips = Array.prototype.slice.call(document.querySelectorAll('[data-status-filter]'));
          var taskCards = Array.prototype.slice.call(document.querySelectorAll('#tasks-list .task-item'));

          report.cardCount = taskCards.length;
          report.countText = tasksCountEl ? tasksCountEl.textContent : '';
          var sRect = searchInput.getBoundingClientRect();
          var sortRect = sortSelect.getBoundingClientRect();
          report.controlsFit = (
            rectOk(sRect, docEl.clientWidth) &&
            rectOk(sortRect, docEl.clientWidth) &&
            noOverlap(sRect, sortRect) &&
            filterChips.every(function (chip) {{ return rectOk(chip.getBoundingClientRect(), docEl.clientWidth); }})
          );

          if (taskCards.length > 0) {{
            report.cardsFit = taskCards.every(function (c) {{
              var r = c.getBoundingClientRect();
              var titleR = c.querySelector('.task-title').getBoundingClientRect();
              var badgesR = c.querySelector('.task-badges').getBoundingClientRect();
              var courseR = c.querySelector('.task-course').getBoundingClientRect();
              return (
                rectOk(r, docEl.clientWidth) &&
                titleR.right <= r.right + 1.5 &&
                badgesR.right <= r.right + 1.5 &&
                noOverlap(courseR, badgesR)
              );
            }});

            // 검색 및 상태 필터 상호작용 후에도 레이아웃 넘침이 없는지 확인
            searchInput.value = '데이터베이스';
            searchInput.dispatchEvent(new Event('input'));
            await tick(20);
            report.searchFilteredCount = document.querySelectorAll('#tasks-list .task-item').length;
            report.afterSearchNoOverflow = docEl.scrollWidth <= docEl.clientWidth;

            searchInput.value = '';
            searchInput.dispatchEvent(new Event('input'));
            await tick(20);
          }} else {{
            var emptyTasksBox = document.querySelector('#tasks-state .state-empty');
            report.emptyStateOk = Boolean(emptyTasksBox && rectOk(emptyTasksBox.getBoundingClientRect(), docEl.clientWidth));
          }}
        }}

        document.getElementById('vp-sync-report').textContent = JSON.stringify(report);
      }});
    }})();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_sync_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{page_kind}_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{page_kind}_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-vp-sync-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('vp-sync-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-vp-sync-report').textContent = pre.textContent;
      return;
    }}
  }} catch (e) {{}}
  setTimeout(poll, 20);
}})();
</script>
</body></html>"""
        outer_file.write_text(outer_doc, encoding="utf-8")

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--window-size=1600,1200",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=5000",
                "--dump-dom",
                outer_file.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")
        m = re.search(r'<pre id="outer-vp-sync-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"반응형 뷰포트 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class DashboardTasksIntegrationTest(IsolatedDbTestCase):
    """과제 상세(/tasks/<id>), 전체 과제(/tasks), 대시보드(/) 간 데이터 연동 및 일관성 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def _get_main_html(self, path: str) -> str:
        res = self.client.get(path)
        self.assertEqual(res.status_code, 200)
        return _extract_main_html(res.get_data(as_text=True))

    def test_01_scenario_a_task_edit_propagation_across_detail_dashboard_and_tasks(self) -> None:
        """시나리오 A: 상세 페이지 수정 결과가 DB, 대시보드(/), 전체 과제(/tasks) 및 새로고침 후에도 일관되게 반영되는지 검증."""
        # 1. 임시 DB에 대상 과제와 보존 확인용 다른 과제를 생성
        target_id = db.create_task(
            title="소프트웨어공학 초기 계획서",
            course_name="SE101",
            due_date="2026-11-28 23:59",
            requirements="초기 요구사항 정의서 제출",
            raw_notice="[SE101] 원본 공지 텍스트 보존 확인",
            status="in_progress",
        )
        cl_id = db.create_checklist(target_id, "팀원 역할 분담표 작성")
        db.update_checklist(cl_id, is_done=True)

        other_id = db.create_task(
            title="컴퓨터구조 파이프라인 과제",
            course_name="CA202",
            due_date="2026-12-05 18:00",
            requirements="Verilog 시뮬레이션 캡처",
            status="todo",
        )

        # 2. /tasks에서 초기 과제 확인
        tasks_main = self._get_main_html("/tasks")
        initial_tasks_api = self.client.get("/api/tasks").get_json()
        step2_res = _run_browser_page_script(
            tasks_main,
            "tasks",
            """
            window.fetch = async function (url) {
              assertEq(url, '/api/tasks');
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('check_initial_task_on_tasks_page', function () {
              var card = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.targetId + '?from=tasks"]');
              assert(card !== null, '/tasks에 대상 과제 카드 존재');
              assertEq(card.querySelector('.task-title').textContent, '소프트웨어공학 초기 계획서');
              assertEq(card.querySelector('.task-course').textContent, 'SE101');
              assertEq(card.querySelector('.task-due').textContent, '마감 11월 28일 (토) 23:59');
            });
            """,
            extra_data={"tasks": initial_tasks_api, "targetId": target_id},
        )
        self.assertEqual(step2_res["failed"], [], step2_res["failed"])

        # 3 & 4. 과제 상세 페이지(/tasks/<id>?from=tasks)로 진입하여 제목, 과목명, 마감일, 요구사항 수정
        detail_main = self._get_main_html(f"/tasks/{target_id}?from=tasks")
        initial_detail_api = self.client.get(f"/api/tasks/{target_id}").get_json()
        initial_cl_api = self.client.get(f"/api/tasks/{target_id}/checklists").get_json()

        step3_4_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var currentTask = Object.assign({}, data.task);
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.checklists.slice(); }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                out.mutations.push({ method: method, url: url, body: body });
                currentTask = Object.assign({}, currentTask, body);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };

            bootPageScript();
            await tick();
            await tick();

            await runStep('edit_task_in_detail_page', async function () {
              document.getElementById('edit-open-btn').click();
              document.getElementById('edit-title').value = '소프트웨어공학 아키텍처 최종 설계서';
              document.getElementById('edit-course_name').value = '소프트웨어공학특론';
              document.getElementById('edit-due_date').value = '2026-11-25';
              document.getElementById('edit-due_time').value = '18:30';
              document.getElementById('edit-requirements').value = '1. 시퀀스 다이어그램 포함\\n2. PDF 변환 제출';

              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();

              assertEq(document.getElementById('detail-title').textContent, '소프트웨어공학 아키텍처 최종 설계서');
              assertEq(document.getElementById('detail-course').textContent, '소프트웨어공학특론');
              assertEq(document.getElementById('detail-due').textContent, '11월 25일 (수) 18:30');
              assertEq(document.getElementById('detail-requirements').textContent, '1. 시퀀스 다이어그램 포함\\n2. PDF 변환 제출');
            });
            """,
            url_query="?from=tasks",
            extra_data={"task": initial_detail_api, "checklists": initial_cl_api},
        )
        self.assertEqual(step3_4_res["failed"], [], step3_4_res["failed"])
        self.assertEqual(len(step3_4_res["mutations"]), 1)

        # 프론트엔드(task_detail.js)가 생성한 실제 PUT payload를 백엔드 Flask API에 그대로 반영
        emitted_put = step3_4_res["mutations"][0]
        self.assertEqual(emitted_put["url"], f"/api/tasks/{target_id}")
        put_res = self.client.put(emitted_put["url"], json=emitted_put["body"])
        self.assertEqual(put_res.status_code, 200)

        # DB 무결성 검증: 수정한 4개 필드는 정확히 변경되고, status/raw_notice/하위 체크리스트/타 과제는 보존
        db_target = db.get_task(target_id)
        self.assertEqual(db_target["title"], "소프트웨어공학 아키텍처 최종 설계서")
        self.assertEqual(db_target["course_name"], "소프트웨어공학특론")
        self.assertEqual(db_target["due_date"], "2026-11-25 18:30")
        self.assertEqual(db_target["requirements"], "1. 시퀀스 다이어그램 포함\n2. PDF 변환 제출")
        self.assertEqual(db_target["status"], "in_progress")
        self.assertEqual(db_target["raw_notice"], "[SE101] 원본 공지 텍스트 보존 확인")
        self.assertEqual(db.get_checklists(target_id), [{"id": cl_id, "task_id": target_id, "content": "팀원 역할 분담표 작성", "is_done": True}])
        self.assertEqual(db.get_task(other_id)["title"], "컴퓨터구조 파이프라인 과제")

        # 5 & 6. 저장 후 대시보드(/)로 이동하여 수정된 제목, 과목명, 마감일(날짜·시간 밀림 없음) 반영 확인
        dash_main = self._get_main_html("/")
        updated_tasks_api = self.client.get("/api/tasks").get_json()
        step5_6_res = _run_browser_page_script(
            dash_main,
            "dashboard",
            """
            window.fetch = async function (url) {
              assertEq(url, '/api/tasks');
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('verify_edited_task_on_dashboard', function () {
              assertEq(document.getElementById('task-count').textContent, '총 2건');
              var card = document.querySelector('#task-list a.task-item[href="/tasks/' + data.targetId + '"]');
              assert(card !== null, '대시보드에 수정된 과제 카드 존재');
              assertEq(card.querySelector('.task-title').textContent, '소프트웨어공학 아키텍처 최종 설계서');
              assertEq(card.querySelector('.task-course').textContent, '소프트웨어공학특론');
              assertEq(card.querySelector('.task-due').textContent, '마감 11월 25일 (수) 18:30');
              assertEq(card.querySelector('.badge-in-progress').textContent, '진행 중');
            });
            """,
            extra_data={"tasks": updated_tasks_api, "targetId": target_id},
        )
        self.assertEqual(step5_6_res["failed"], [], step5_6_res["failed"])

        # 7 & 8. /tasks에서도 수정된 정보가 반영되고, 새로고침(재조회) 후에도 동일 정보가 유지되는지 확인
        reloaded_tasks_api = self.client.get("/api/tasks").get_json()
        step7_8_res = _run_browser_page_script(
            tasks_main,
            "tasks",
            """
            window.fetch = async function (url) {
              assertEq(url, '/api/tasks');
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('verify_edited_task_on_tasks_page_and_after_reload', function () {
              assertEq(document.getElementById('tasks-count').textContent, '총 2건');
              var card = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.targetId + '?from=tasks"]');
              assert(card !== null, '/tasks에 수정된 과제 카드 존재');
              assertEq(card.querySelector('.task-title').textContent, '소프트웨어공학 아키텍처 최종 설계서');
              assertEq(card.querySelector('.task-course').textContent, '소프트웨어공학특론');
              assertEq(card.querySelector('.task-due').textContent, '마감 11월 25일 (수) 18:30');
              assertEq(card.querySelector('.badge-in-progress').textContent, '진행 중');
            });
            """,
            extra_data={"tasks": reloaded_tasks_api, "targetId": target_id},
        )
        self.assertEqual(step7_8_res["failed"], [], step7_8_res["failed"])

    def test_02_scenario_b_status_change_and_aggregation_sync(self) -> None:
        """시나리오 B: 상세 페이지 상태 변경(todo -> in_progress -> done)과 대시보드(/), 전체 과제(/tasks) 집계·상태 표시 연동 검증."""
        # 1. todo 상태의 대상 과제(24시간 이내 마감 임박 조건 포함) 및 기준 과제 준비
        target_id = db.create_task(
            title="인공지능 신경망 실습",
            course_name="AI301",
            due_date="2026-11-22 09:00",  # FIXED_NOW(2026-11-21 12:00) 기준 21시간 남음 -> 마감 임박
            requirements="PyTorch 노트북 제출",
            status="todo",
        )
        db.create_task(
            title="데이터통신 퀴즈 준비",
            course_name="NET101",
            due_date="2026-11-26 15:00",
            status="todo",
        )
        db.create_task(
            title="운영체제 커널 컴파일",
            course_name="OS201",
            due_date="2026-11-29 18:00",
            status="in_progress",
        )

        dash_main = self._get_main_html("/")
        tasks_main = self._get_main_html("/tasks")
        detail_main = self._get_main_html(f"/tasks/{target_id}")

        # 2. 상세 페이지에서 todo -> in_progress로 변경
        init_detail_task = self.client.get(f"/api/tasks/{target_id}").get_json()
        to_in_prog_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var currentTask = Object.assign({}, data.task);
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return []; }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                out.mutations.push({ method: method, url: url, body: body });
                currentTask = Object.assign({}, currentTask, body);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('change_todo_to_in_progress', async function () {
              var radio = document.querySelector('input[name="detail-status"][value="in_progress"]');
              radio.checked = true;
              radio.dispatchEvent(new Event('change'));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-status').textContent, '진행 중');
            });
            """,
            extra_data={"task": init_detail_task},
        )
        self.assertEqual(to_in_prog_res["failed"], [], to_in_prog_res["failed"])
        self.assertEqual(to_in_prog_res["mutations"][0]["body"], {"status": "in_progress"})
        self.assertEqual(
            self.client.put(f"/api/tasks/{target_id}", json=to_in_prog_res["mutations"][0]["body"]).status_code,
            200,
        )
        self.assertEqual(db.get_task(target_id)["status"], "in_progress")

        # 3 & 4. 대시보드(/)와 전체 과제(/tasks)에서 in_progress 상태 및 집계 반영 확인
        tasks_after_in_prog = self.client.get("/api/tasks").get_json()
        dash_in_prog_res = _run_browser_page_script(
            dash_main,
            "dashboard",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('dashboard_reflects_in_progress_status_and_counts', function () {
              assertEq(document.getElementById('task-count').textContent, '총 3건');
              var targetCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.targetId + '"]');
              assert(targetCard !== null);
              assertEq(targetCard.querySelector('.badge-in-progress').textContent, '진행 중');
              assertEq(targetCard.querySelector('[data-urgency-badge="soon"]').textContent, '마감 임박');
              assertEq(document.querySelectorAll('#task-list .badge-todo').length, 1);
              assertEq(document.querySelectorAll('#task-list .badge-in-progress').length, 2);
              assertEq(document.querySelectorAll('#task-list .badge-done').length, 0);
            });
            """,
            extra_data={"tasks": tasks_after_in_prog, "targetId": target_id},
        )
        self.assertEqual(dash_in_prog_res["failed"], [], dash_in_prog_res["failed"])

        list_in_prog_res = _run_browser_page_script(
            tasks_main,
            "tasks",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('tasks_page_reflects_in_progress_counts_and_filter', function () {
              function chip(k) { return document.querySelector('[data-filter-count="' + k + '"]').textContent; }
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['3', '1', '2', '0']);
              assertEq(document.getElementById('tasks-count').textContent, '총 3건');

              var targetCard = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.targetId + '?from=tasks"]');
              assert(targetCard !== null);
              assertEq(targetCard.querySelector('.badge-in-progress').textContent, '진행 중');

              document.querySelector('[data-status-filter="in_progress"]').click();
              assertEq(document.getElementById('tasks-count').textContent, '2 / 전체 3건');
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 2);
            });
            """,
            extra_data={"tasks": tasks_after_in_prog, "targetId": target_id},
        )
        self.assertEqual(list_in_prog_res["failed"], [], list_in_prog_res["failed"])

        # 5. 상세 페이지에서 in_progress -> done으로 변경
        detail_task_in_prog = self.client.get(f"/api/tasks/{target_id}").get_json()
        to_done_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var currentTask = Object.assign({}, data.task);
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return []; }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                out.mutations.push({ method: method, url: url, body: body });
                currentTask = Object.assign({}, currentTask, body);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('change_in_progress_to_done', async function () {
              var radio = document.querySelector('input[name="detail-status"][value="done"]');
              radio.checked = true;
              radio.dispatchEvent(new Event('change'));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-status').textContent, '완료');
            });
            """,
            extra_data={"task": detail_task_in_prog},
        )
        self.assertEqual(to_done_res["failed"], [], to_done_res["failed"])
        self.assertEqual(to_done_res["mutations"][0]["body"], {"status": "done"})
        self.assertEqual(
            self.client.put(f"/api/tasks/{target_id}", json=to_done_res["mutations"][0]["body"]).status_code,
            200,
        )

        # 실제 DB 상태별 레코드 수와 일치 확인
        all_db_tasks = db.get_tasks()
        db_status_counts = {
            "all": len(all_db_tasks),
            "todo": sum(1 for t in all_db_tasks if t["status"] == "todo"),
            "in_progress": sum(1 for t in all_db_tasks if t["status"] == "in_progress"),
            "done": sum(1 for t in all_db_tasks if t["status"] == "done"),
        }
        self.assertEqual(db_status_counts, {"all": 3, "todo": 1, "in_progress": 1, "done": 1})

        # 6, 7, 8. 대시보드와 전체 과제 목록에서 완료 상태·긴급도 제거·상태별 집계가 DB와 정확히 일치하고 새로고침 후 유지됨을 확인
        tasks_after_done = self.client.get("/api/tasks").get_json()
        dash_done_res = _run_browser_page_script(
            dash_main,
            "dashboard",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('dashboard_reflects_done_status_and_removes_urgency', function () {
              assertEq(document.getElementById('task-count').textContent, '총 3건');
              var targetCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.targetId + '"]');
              assert(targetCard !== null);
              assertEq(targetCard.querySelector('.badge-done').textContent, '완료');
              assertEq(targetCard.querySelector('[data-urgency-badge]'), null, '완료 과제는 임박 배지 제거');
              assert(!targetCard.classList.contains('is-due-soon'));
              assertEq(document.querySelectorAll('#task-list .badge-todo').length, 1);
              assertEq(document.querySelectorAll('#task-list .badge-in-progress').length, 1);
              assertEq(document.querySelectorAll('#task-list .badge-done').length, 1);
            });
            """,
            extra_data={"tasks": tasks_after_done, "targetId": target_id},
        )
        self.assertEqual(dash_done_res["failed"], [], dash_done_res["failed"])

        list_done_res = _run_browser_page_script(
            tasks_main,
            "tasks",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('tasks_page_reflects_done_counts_ matching_db', function () {
              function chip(k) { return document.querySelector('[data-filter-count="' + k + '"]').textContent; }
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['3', '1', '1', '1']);
              var targetCard = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.targetId + '?from=tasks"]');
              assert(targetCard !== null);
              assertEq(targetCard.querySelector('.badge-done').textContent, '완료');
              assertEq(targetCard.querySelector('[data-urgency-badge]'), null);

              document.querySelector('[data-status-filter="done"]').click();
              assertEq(document.getElementById('tasks-count').textContent, '1 / 전체 3건');
              assertEq(document.querySelectorAll('#tasks-list .task-item').length, 1);
              assertEq(document.querySelector('#tasks-list .task-title').textContent, '인공지능 신경망 실습');
            });
            """,
            extra_data={"tasks": tasks_after_done, "targetId": target_id},
        )
        self.assertEqual(list_done_res["failed"], [], list_done_res["failed"])

    def test_03_scenario_c_due_date_change_sorting_and_urgency_sync(self) -> None:
        """시나리오 C: 마감일 변경과 대시보드·전체 과제 정렬, 긴급도(임박/지남), 예외 조건(마감 없음/완료 과제) 연동 검증."""
        # 기준 시각 FIXED_NOW = 2026-11-21 12:00:00
        # 1. 서로 다른 마감일 및 예외 조건을 가진 과제 4개 생성
        t_movable = db.create_task(
            title="컴파일러 어휘분석기 구현",
            course_name="PL301",
            due_date="2026-11-30 18:00",  # 초기에는 가장 늦은 마감일(여유 있음)
            status="todo",
        )
        t_mid = db.create_task(
            title="데이터베이스 인덱스 튜닝",
            course_name="DB202",
            due_date="2026-11-25 14:00",  # 중간 마감일(여유 있음)
            status="in_progress",
        )
        t_done_past = db.create_task(
            title="이산수학 증명 과제",
            course_name="MATH101",
            due_date="2026-11-19 10:00",  # 마감일이 지났으나 완료(done) 상태 -> 긴급도 미표시 예외
            status="done",
        )
        t_no_due = db.create_task(
            title="졸업작품 아이디어 스케치",
            course_name="CAP401",
            due_date=None,  # 마감일 없음 -> 정렬 시 항상 마지막, 긴급도 미표시 예외
            status="todo",
        )

        dash_main = self._get_main_html("/")
        tasks_main = self._get_main_html("/tasks")
        detail_main = self._get_main_html(f"/tasks/{t_movable}")

        # 2. 상세 페이지에서 t_movable의 마감일을 24시간 이내('2026-11-22 09:00')로 변경
        init_movable = self.client.get(f"/api/tasks/{t_movable}").get_json()
        edit_soon_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var currentTask = Object.assign({}, data.task);
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return []; }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                out.mutations.push({ method: method, url: url, body: body });
                currentTask = Object.assign({}, currentTask, body);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('change_due_date_to_due_soon', async function () {
              document.getElementById('edit-open-btn').click();
              document.getElementById('edit-due_date').value = '2026-11-22';
              document.getElementById('edit-due_time').value = '09:00';
              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-due').textContent, '11월 22일 (일) 09:00');
            });
            """,
            extra_data={"task": init_movable},
        )
        self.assertEqual(edit_soon_res["failed"], [], edit_soon_res["failed"])
        self.assertEqual(
            self.client.put(f"/api/tasks/{t_movable}", json=edit_soon_res["mutations"][0]["body"]).status_code,
            200,
        )

        # 3. 대시보드에서 마감 임박 배지 표시 및 마감일 오름차순 재배치 확인
        tasks_soon_api = self.client.get("/api/tasks").get_json()
        dash_soon_res = _run_browser_page_script(
            dash_main,
            "dashboard",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('dashboard_shows_due_soon_and_resorts', function () {
              var titles = Array.prototype.slice.call(document.querySelectorAll('#task-list .task-title'))
                .map(function (el) { return el.textContent; });
              assertEq(
                titles,
                ['이산수학 증명 과제', '컴파일러 어휘분석기 구현', '데이터베이스 인덱스 튜닝', '졸업작품 아이디어 스케치'],
                'DB ORDER BY due_date IS NULL, due_date ASC 순서 반영'
              );
              var movableCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.movableId + '"]');
              assert(movableCard.classList.contains('is-due-soon'));
              assertEq(movableCard.querySelector('[data-urgency-badge="soon"]').textContent, '마감 임박');

              // 완료 과제와 마감일 없는 과제는 긴급도 미표시
              var doneCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.donePastId + '"]');
              assertEq(doneCard.querySelector('[data-urgency-badge]'), null);
              var noDueCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.noDueId + '"]');
              assertEq(noDueCard.querySelector('[data-urgency-badge]'), null);
              assertEq(noDueCard.querySelector('.task-due').textContent, '마감 마감 없음');
            });
            """,
            extra_data={
                "tasks": tasks_soon_api,
                "movableId": t_movable,
                "donePastId": t_done_past,
                "noDueId": t_no_due,
            },
        )
        self.assertEqual(dash_soon_res["failed"], [], dash_soon_res["failed"])

        # 이제 상세 페이지에서 t_movable의 마감일을 과거('2026-11-18 18:00')로 한번 더 변경하여 최상단 이동 및 '마감 지남' 전환 검증
        self.assertEqual(
            self.client.put(
                f"/api/tasks/{t_movable}",
                json={
                    "title": "컴파일러 어휘분석기 구현",
                    "course_name": "PL301",
                    "due_date": "2026-11-18 18:00",
                    "requirements": None,
                },
            ).status_code,
            200,
        )
        tasks_overdue_api = self.client.get("/api/tasks").get_json()

        # 4, 5, 6. 대시보드와 과제 목록에서 마감 지남 표시, due_asc/due_desc 정렬, 필터/검색 연동 및 예외 조건 확인
        dash_overdue_res = _run_browser_page_script(
            dash_main,
            "dashboard",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('dashboard_shows_overdue_at_top', function () {
              var titles = Array.prototype.slice.call(document.querySelectorAll('#task-list .task-title'))
                .map(function (el) { return el.textContent; });
              assertEq(
                titles,
                ['컴파일러 어휘분석기 구현', '이산수학 증명 과제', '데이터베이스 인덱스 튜닝', '졸업작품 아이디어 스케치']
              );
              var movableCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.movableId + '"]');
              assert(movableCard.classList.contains('is-overdue'));
              assertEq(movableCard.querySelector('[data-urgency-badge="overdue"]').textContent, '마감 지남');
              assert(movableCard.querySelector('.task-due').classList.contains('is-overdue'));
            });
            """,
            extra_data={"tasks": tasks_overdue_api, "movableId": t_movable},
        )
        self.assertEqual(dash_overdue_res["failed"], [], dash_overdue_res["failed"])

        tasks_sort_res = _run_browser_page_script(
            tasks_main,
            "tasks",
            """
            var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
            Date.now = function () { return FIXED_NOW; };
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootPageScript();
            await tick();
            await tick();

            function renderedTitles() {
              return Array.prototype.slice.call(document.querySelectorAll('#tasks-list .task-title'))
                .map(function (el) { return el.textContent; });
            }

            await runStep('verify_due_asc_and_due_desc_sorting_with_exceptions', function () {
              // 기본 due_asc (마감 임박순, 마감일 없는 과제는 맨 뒤)
              assertEq(
                renderedTitles(),
                ['컴파일러 어휘분석기 구현', '이산수학 증명 과제', '데이터베이스 인덱스 튜닝', '졸업작품 아이디어 스케치']
              );
              var movableCard = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.movableId + '?from=tasks"]');
              assertEq(movableCard.querySelector('[data-urgency-badge="overdue"]').textContent, '마감 지남');

              // due_desc (마감 늦은 순, 마감일 없는 과제는 여전히 맨 뒤)
              var sortSelect = document.getElementById('tasks-sort');
              sortSelect.value = 'due_desc';
              sortSelect.dispatchEvent(new Event('change'));
              assertEq(
                renderedTitles(),
                ['데이터베이스 인덱스 튜닝', '이산수학 증명 과제', '컴파일러 어휘분석기 구현', '졸업작품 아이디어 스케치']
              );

              // 상태 필터(todo) 적용 시 due_desc 정렬 유지 + 마감일 없는 과제는 맨 뒤
              document.querySelector('[data-status-filter="todo"]').click();
              assertEq(
                renderedTitles(),
                ['컴파일러 어휘분석기 구현', '졸업작품 아이디어 스케치']
              );

              // 검색어('컴파일러') 결합
              var searchInput = document.getElementById('tasks-search');
              searchInput.value = '컴파일러';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(renderedTitles(), ['컴파일러 어휘분석기 구현']);
              assertEq(document.getElementById('tasks-count').textContent, '1 / 전체 4건');
            });
            """,
            extra_data={"tasks": tasks_overdue_api, "movableId": t_movable},
        )
        self.assertEqual(tasks_sort_res["failed"], [], tasks_sort_res["failed"])

    def test_04_scenario_d_task_deletion_propagation_and_cascade_isolation(self) -> None:
        """시나리오 D: 상세 페이지에서 과제 삭제 후 /tasks, 대시보드(/), 상태 집계, 새로고침 및 타 과제·체크리스트 무결성 검증."""
        # 1. 목록과 대시보드에 표시되는 과제 2개 및 각각의 체크리스트 준비
        del_id = db.create_task(
            title="삭제할 클라우드 배포 실습",
            course_name="CLOUD101",
            due_date="2026-11-24 18:00",
            requirements="Dockerfile 제출",
            status="in_progress",
        )
        del_cl_1 = db.create_checklist(del_id, "컨테이너 이미지 빌드")
        del_cl_2 = db.create_checklist(del_id, "헬스체크 확인")

        keep_id = db.create_task(
            title="보존할 정보보안 암호학 과제",
            course_name="SEC202",
            due_date="2026-11-27 23:59",
            requirements="RSA 구현 코드",
            status="todo",
        )
        keep_cl = db.create_checklist(keep_id, "소수 판별 테스트 통과")

        dash_main = self._get_main_html("/")
        tasks_main = self._get_main_html("/tasks")
        detail_main = self._get_main_html(f"/tasks/{del_id}?from=tasks")

        # 2. 상세 페이지에서 del_id 과제를 삭제
        del_task_data = self.client.get(f"/api/tasks/{del_id}").get_json()
        del_cl_data = self.client.get(f"/api/tasks/{del_id}/checklists").get_json()
        detail_del_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var redirects = [];
            window.__testLocationAssign = function (url) { redirects.push(url); };
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + data.task.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.task; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + data.task.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.checklists.slice(); }
                };
              }
              if (method === 'DELETE' && url === '/api/tasks/' + data.task.id) {
                out.mutations.push({ method: method, url: url });
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return { message: '과제가 삭제되었습니다.' }; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('confirm_delete_on_detail_page', async function () {
              document.getElementById('delete-open-btn').click();
              assertEq(document.getElementById('delete-modal-task-title').textContent, '삭제할 클라우드 배포 실습');
              document.getElementById('delete-confirm-btn').click();
              await tick();
              await tick();
              assertEq(redirects, ['/tasks']);
            });
            """,
            url_query="?from=tasks",
            extra_data={"task": del_task_data, "checklists": del_cl_data},
        )
        self.assertEqual(detail_del_res["failed"], [], detail_del_res["failed"])
        self.assertEqual(len(detail_del_res["mutations"]), 1)
        self.assertEqual(self.client.delete(detail_del_res["mutations"][0]["url"]).status_code, 200)

        # 3, 5, 6. /tasks에서 삭제된 과제가 사라지고 상태별 집계와 통계가 갱신되며 새로고침 후에도 유지되는지 확인
        remaining_tasks_api = self.client.get("/api/tasks").get_json()
        tasks_after_del_res = _run_browser_page_script(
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
            bootPageScript();
            await tick();
            await tick();

            await runStep('verify_deleted_task_removed_from_tasks_page_and_counts_updated', function () {
              function chip(k) { return document.querySelector('[data-filter-count="' + k + '"]').textContent; }
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['1', '1', '0', '0']);
              assertEq(document.getElementById('tasks-count').textContent, '총 1건');
              assertEq(
                document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.delId + '?from=tasks"]'),
                null,
                '삭제된 과제 카드 미존재'
              );
              var keepCard = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.keepId + '?from=tasks"]');
              assert(keepCard !== null, '보존 대상 과제 카드 존재');
              assertEq(keepCard.querySelector('.task-title').textContent, '보존할 정보보안 암호학 과제');

              // 삭제된 과제가 속해 있던 in_progress 필터 선택 시 0건(state-filtered-empty) 표시
              document.querySelector('[data-status-filter="in_progress"]').click();
              assertEq(document.getElementById('tasks-count').textContent, '0 / 전체 1건');
              assert(document.querySelector('#tasks-state .state-filtered-empty') !== null);
            });
            """,
            extra_data={"tasks": remaining_tasks_api, "delId": del_id, "keepId": keep_id},
        )
        self.assertEqual(tasks_after_del_res["failed"], [], tasks_after_del_res["failed"])

        # 4 & 6. 대시보드에서도 삭제된 과제가 사라지고 집계가 '총 1건'으로 변경되는지 확인
        dash_after_del_res = _run_browser_page_script(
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
            bootPageScript();
            await tick();
            await tick();

            await runStep('verify_deleted_task_removed_from_dashboard', function () {
              assertEq(document.getElementById('task-count').textContent, '총 1건');
              assertEq(
                document.querySelector('#task-list a.task-item[href="/tasks/' + data.delId + '"]'),
                null
              );
              var keepCard = document.querySelector('#task-list a.task-item[href="/tasks/' + data.keepId + '"]');
              assert(keepCard !== null);
              assertEq(keepCard.querySelector('.task-title').textContent, '보존할 정보보안 암호학 과제');
            });
            """,
            extra_data={"tasks": remaining_tasks_api, "delId": del_id, "keepId": keep_id},
        )
        self.assertEqual(dash_after_del_res["failed"], [], dash_after_del_res["failed"])

        # 7. DB 무결성: 삭제된 과제와 그 체크리스트는 Cascade 삭제되고, 다른 과제와 그 체크리스트는 영향 없음
        self.assertIsNone(db.get_task(del_id))
        self.assertEqual(db.get_checklists(del_id), [])
        self.assertIsNone(db.get_checklist(del_cl_1))
        self.assertIsNone(db.get_checklist(del_cl_2))
        self.assertEqual(self.client.get(f"/api/tasks/{del_id}").status_code, 404)

        kept_task = db.get_task(keep_id)
        self.assertIsNotNone(kept_task)
        self.assertEqual(kept_task["title"], "보존할 정보보안 암호학 과제")
        self.assertEqual(kept_task["requirements"], "RSA 구현 코드")
        kept_checklists = db.get_checklists(keep_id)
        self.assertEqual(len(kept_checklists), 1)
        self.assertEqual(kept_checklists[0]["id"], keep_cl)
        self.assertEqual(kept_checklists[0]["content"], "소수 판별 테스트 통과")

    def test_05_scenario_e_search_and_filter_consistency_after_edit(self) -> None:
        """시나리오 E: 상세 페이지에서 제목·과목명 수정 후 /tasks 검색(변경 전/변경 후), 상태 필터 조합 및 DB 레코드 일치 검증."""
        # 1. 제목과 과목명이 서로 다른 과제 3개 생성
        t1 = db.create_task(
            title="알고리즘 그래프 탐색",
            course_name="자료구조론",
            due_date="2026-11-26 18:00",
            status="todo",
        )
        t2 = db.create_task(
            title="네트워크 소켓 프로그래밍",
            course_name="컴퓨터네트워크",
            due_date="2026-11-27 18:00",
            status="in_progress",
        )
        t3 = db.create_task(
            title="운영체제 메모리 관리",
            course_name="시스템프로그래밍",
            due_date="2026-11-28 18:00",
            status="in_progress",
        )

        detail_main = self._get_main_html(f"/tasks/{t1}?from=tasks")
        tasks_main = self._get_main_html("/tasks")

        # 2. 상세 페이지에서 t1의 제목과 과목명을 변경
        t1_init = self.client.get(f"/api/tasks/{t1}").get_json()
        edit_res = _run_browser_page_script(
            detail_main,
            "detail",
            """
            var currentTask = Object.assign({}, data.task);
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return []; }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                out.mutations.push({ method: method, url: url, body: body });
                currentTask = Object.assign({}, currentTask, body);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('edit_title_and_course_name_on_detail', async function () {
              document.getElementById('edit-open-btn').click();
              document.getElementById('edit-title').value = '딥러닝 CNN 모델 구현';
              document.getElementById('edit-course_name').value = '인공지능개론';
              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-title').textContent, '딥러닝 CNN 모델 구현');
              assertEq(document.getElementById('detail-course').textContent, '인공지능개론');
            });
            """,
            url_query="?from=tasks",
            extra_data={"task": t1_init},
        )
        self.assertEqual(edit_res["failed"], [], edit_res["failed"])
        self.assertEqual(
            self.client.put(f"/api/tasks/{t1}", json=edit_res["mutations"][0]["body"]).status_code,
            200,
        )

        # 3, 4, 5, 6. 과제 목록(/tasks)에서 변경 전 검색어, 변경 후 검색어, 상태 필터 결합 및 DB 일치 검증
        updated_tasks_api = self.client.get("/api/tasks").get_json()
        search_res = _run_browser_page_script(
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
            bootPageScript();
            await tick();
            await tick();

            var searchInput = document.getElementById('tasks-search');
            var countEl = document.getElementById('tasks-count');
            function chip(k) { return document.querySelector('[data-filter-count="' + k + '"]').textContent; }
            function renderedIds() {
              return Array.prototype.slice.call(document.querySelectorAll('#tasks-list a.task-item'))
                .map(function (a) { return a.getAttribute('href'); });
            }

            await runStep('step3_old_title_and_old_course_search_returns_filtered_empty', function () {
              searchInput.value = '알고리즘';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(renderedIds(), []);
              assertEq(countEl.textContent, '0 / 전체 3건');
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['0', '0', '0', '0']);
              assert(document.querySelector('#tasks-state .state-filtered-empty') !== null);

              searchInput.value = '자료구조론';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(renderedIds(), []);
              assertEq(countEl.textContent, '0 / 전체 3건');
              assert(document.querySelector('#tasks-state .state-filtered-empty') !== null);
            });

            await runStep('step4_new_title_and_new_course_search_finds_updated_task', function () {
              // 대소문자 무시 검색('cnn')
              searchInput.value = 'cnn';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(renderedIds(), ['/tasks/' + data.t1 + '?from=tasks']);
              assertEq(countEl.textContent, '1 / 전체 3건');
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['1', '1', '0', '0']);

              // 변경된 과목명 검색('인공지능개론')
              searchInput.value = '인공지능개론';
              searchInput.dispatchEvent(new Event('input'));
              assertEq(renderedIds(), ['/tasks/' + data.t1 + '?from=tasks']);
              assertEq(countEl.textContent, '1 / 전체 3건');
            });

            await runStep('step5_combined_status_filter_and_search', function () {
              // '인공지능개론' 검색 상태에서 todo 필터 -> 1건 일치
              document.querySelector('[data-status-filter="todo"]').click();
              assertEq(renderedIds(), ['/tasks/' + data.t1 + '?from=tasks']);
              assertEq(countEl.textContent, '1 / 전체 3건');

              // '인공지능개론' 검색 상태에서 in_progress 필터 -> 0건 (칩 개수는 검색어 기준 유지)
              document.querySelector('[data-status-filter="in_progress"]').click();
              assertEq(renderedIds(), []);
              assertEq(countEl.textContent, '0 / 전체 3건');
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['1', '1', '0', '0']);

              // 검색어 지우기 클릭 시 in_progress 필터 기준 t2, t3 2건 노출
              document.getElementById('tasks-search-clear').click();
              assertEq(
                renderedIds(),
                ['/tasks/' + data.t2 + '?from=tasks', '/tasks/' + data.t3 + '?from=tasks']
              );
              assertEq(countEl.textContent, '2 / 전체 3건');
              assertEq([chip('all'), chip('todo'), chip('in_progress'), chip('done')], ['3', '1', '2', '0']);
            });
            """,
            extra_data={"tasks": updated_tasks_api, "t1": t1, "t2": t2, "t3": t3},
        )
        self.assertEqual(search_res["failed"], [], search_res["failed"])

        # 6. 실제 DB 레코드와 검색·필터 기준 비교 검증
        db_records = db.get_tasks()
        self.assertEqual(len(db_records), 3)
        self.assertEqual([r["id"] for r in db_records if "알고리즘" in r["title"] or "자료구조론" in (r["course_name"] or "")], [])
        self.assertEqual([r["id"] for r in db_records if "CNN" in r["title"] and r["course_name"] == "인공지능개론"], [t1])
        self.assertEqual([r["id"] for r in db_records if r["status"] == "in_progress"], [t2, t3])

    def test_06_responsive_viewports_1440_768_390_dashboard_and_tasks_sync(self) -> None:
        """반응형 UI 검증: 데스크톱(1440x900), 태블릿(768x1024), 모바일(390x844)에서 대시보드와 과제 목록 연동 레이아웃 검증."""
        t1 = db.create_task(
            title="데이터베이스 분산 트랜잭션 및 동시성 제어 심화 보고서",
            course_name="고급데이터베이스시스템",
            due_date="2026-11-20 18:00",  # FIXED_NOW 기준 마감 지남
            status="in_progress",
        )
        db.create_task(
            title="네트워크 보안 패킷 분석 실습",
            course_name="정보보안개론",
            due_date="2026-11-22 09:00",  # FIXED_NOW 기준 마감 임박
            status="todo",
        )
        db.create_task(
            title="소프트웨어 테스팅 커버리지 측정",
            course_name="SW공학",
            due_date="2026-11-15 23:59",
            status="done",
        )

        # 상세 페이지 수정 API를 통해 t1 정보를 업데이트한 뒤의 실제 목록 데이터
        self.assertEqual(
            self.client.put(
                f"/api/tasks/{t1}",
                json={
                    "title": "데이터베이스 분산 트랜잭션 2PC 프로토콜 분석 최종본",
                    "course_name": "분산데이터베이스",
                    "due_date": "2026-11-20 18:00",
                    "requirements": "PDF 보고서 제출",
                },
            ).status_code,
            200,
        )
        live_tasks = self.client.get("/api/tasks").get_json()
        dash_full_html = self.client.get("/").get_data(as_text=True)
        tasks_full_html = self.client.get("/tasks").get_data(as_text=True)

        for width, height in ((1440, 900), (768, 1024), (390, 844)):
            with self.subTest(page="dashboard", viewport=f"{width}x{height}"):
                dash_metrics = _run_responsive_page_check(
                    dash_full_html,
                    "dashboard",
                    live_tasks,
                    width,
                    height,
                )
                self.assertEqual(dash_metrics["innerWidth"], width, dash_metrics)
                self.assertTrue(dash_metrics["noHorizontalOverflow"], dash_metrics)
                self.assertEqual(dash_metrics["cardCount"], 3, dash_metrics)
                self.assertEqual(dash_metrics["countText"], "총 3건", dash_metrics)
                self.assertTrue(dash_metrics["cardsFit"], dash_metrics)

            with self.subTest(page="tasks", viewport=f"{width}x{height}"):
                tasks_metrics = _run_responsive_page_check(
                    tasks_full_html,
                    "tasks",
                    live_tasks,
                    width,
                    height,
                )
                self.assertEqual(tasks_metrics["innerWidth"], width, tasks_metrics)
                self.assertTrue(tasks_metrics["noHorizontalOverflow"], tasks_metrics)
                self.assertEqual(tasks_metrics["cardCount"], 3, tasks_metrics)
                self.assertEqual(tasks_metrics["countText"], "총 3건", tasks_metrics)
                self.assertTrue(tasks_metrics["controlsFit"], tasks_metrics)
                self.assertTrue(tasks_metrics["cardsFit"], tasks_metrics)
                self.assertEqual(tasks_metrics["searchFilteredCount"], 1, tasks_metrics)
                self.assertTrue(tasks_metrics["afterSearchNoOverflow"], tasks_metrics)

        # 과제 전체 삭제 후 빈 상태(empty state) 반응형 레이아웃도 3개 해상도에서 검증
        for width, height in ((1440, 900), (768, 1024), (390, 844)):
            with self.subTest(page="empty_after_delete", viewport=f"{width}x{height}"):
                dash_empty = _run_responsive_page_check(dash_full_html, "dashboard", [], width, height)
                self.assertTrue(dash_empty["noHorizontalOverflow"], dash_empty)
                self.assertEqual(dash_empty["cardCount"], 0, dash_empty)
                self.assertTrue(dash_empty["emptyStateOk"], dash_empty)

                tasks_empty = _run_responsive_page_check(tasks_full_html, "tasks", [], width, height)
                self.assertTrue(tasks_empty["noHorizontalOverflow"], tasks_empty)
                self.assertEqual(tasks_empty["cardCount"], 0, tasks_empty)
                self.assertTrue(tasks_empty["controlsFit"], tasks_empty)
                self.assertTrue(tasks_empty["emptyStateOk"], tasks_empty)


if __name__ == "__main__":
    unittest.main()
