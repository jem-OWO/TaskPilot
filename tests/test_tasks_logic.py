"""전체 과제 화면 JS 검색·상태 필터·정렬·집계 순수 로직 테스트 스위트."""

from __future__ import annotations

import html
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from tests.support import IsolatedDbTestCase, app_module

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UTILS_JS_PATH = PROJECT_ROOT / "static" / "js" / "utils.js"
TASKS_JS_PATH = PROJECT_ROOT / "static" / "js" / "tasks.js"

BROWSER_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
)


def _find_headless_browser() -> Path:
    for candidate in BROWSER_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise RuntimeError("헤드리스 JS 테스트를 실행할 Chrome 또는 Edge 브라우저를 찾지 못했습니다.")


def _run_js_suite(tasks_js_source: str, test_script: str, extra_json: str = "null") -> dict:
    """임시 HTML 파일에서 utils.js + tasks.js와 검증 스크립트를 실행하고 JSON 결과를 반환합니다."""
    browser = _find_headless_browser()
    utils_js_source = UTILS_JS_PATH.read_text(encoding="utf-8")
    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
<pre id="result"></pre>
<script>
{utils_js_source}
</script>
<script>
{tasks_js_source}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [] }};
  var payload = {extra_json};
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
  function runCase(name, fn) {{
    try {{
      fn();
      out.passed.push(name);
    }} catch (err) {{
      out.failed.push({{ name: name, error: err && err.message ? err.message : String(err) }});
    }}
  }}
  try {{
    {test_script}
  }} catch (fatal) {{
    out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
  }}
  document.getElementById('result').textContent = JSON.stringify(out);
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_js_test_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "runner.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_doc, encoding="utf-8")

        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--user-data-dir={profile_dir}",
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

        m = re.search(r'<pre id="result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m:
            raise AssertionError(f"테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TasksLogicJsTest(IsolatedDbTestCase):
    """static/js/tasks.js 검색·필터·정렬·집계 로직 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.tasks_source = TASKS_JS_PATH.read_text(encoding="utf-8")

    def test_01_all_pure_logic_cases_in_js_runtime(self) -> None:
        """검색, 상태 필터, 3종 정렬, 날짜 예외, 불변성, 빈 배열, 개수 집계 검증."""
        test_script = r"""
        var mod = window.TaskPilot && window.TaskPilot.tasks;
        assert(mod, 'TaskPilot.tasks 모듈이 노출되어야 합니다.');

        var sample = [
          {
            id: 1,
            title: 'Algorithm Report',
            course_name: 'CS101 Data Structures',
            due_date: '2026-11-28 18:00',
            status: 'todo',
            created_at: '2026-11-18 09:00:00'
          },
          {
            id: 2,
            title: '운영체제 중간 과제',
            course_name: 'Operating Systems',
            due_date: '2026-11-22 23:59',
            status: 'in_progress',
            created_at: '2026-11-20 10:00:00'
          },
          {
            id: 3,
            title: '데이터베이스 ERD 설계',
            course_name: null,
            due_date: null,
            status: 'done',
            created_at: '2026-11-21 08:30:00'
          },
          {
            id: 4,
            title: '네트워크 소켓 실습',
            course_name: 'CS202 Network',
            due_date: '',
            status: 'todo',
            created_at: '2026-11-21 08:30:00'
          },
          {
            id: 5,
            title: '알고리즘 퀴즈 오답정리',
            course_name: 'Algorithm Lab',
            due_date: '2026-02-30 12:00',
            status: 'unexpected_status',
            created_at: 'invalid-created'
          },
          {
            id: 6,
            title: '소프트웨어공학 발표',
            course_name: 'SE301',
            due_date: 'not-a-date',
            status: 'in_progress',
            created_at: null
          }
        ];
        var snapshotIds = sample.map(function (t) { return t.id; });
        var snapshotStatuses = sample.map(function (t) { return t.status; });

        runCase('search_title_and_course_case_whitespace', function () {
          assertEq(
            mod.searchTasks(sample, '  aLgOrItHm  ').map(function (t) { return t.id; }),
            [1, 5],
            '제목과 강의명 대소문자 무시·공백 트림 검색'
          );
          assertEq(
            mod.searchTasks(sample, 'cs101').map(function (t) { return t.id; }),
            [1],
            '강의명 단독 일치 검색'
          );
          assertEq(
            mod.searchTasks(sample, '운영체제').map(function (t) { return t.id; }),
            [2],
            '한글 제목 검색'
          );
          assertEq(
            mod.searchTasks(sample, '존재하지않는검색어'),
            [],
            '불일치 검색 시 빈 배열 반환'
          );
          assertEq(
            mod.searchTasks(sample, '   ').map(function (t) { return t.id; }),
            [1, 2, 3, 4, 5, 6],
            '빈 공백 검색어는 전체 반환'
          );
        });

        runCase('status_filter_and_unknown_status_preservation', function () {
          assertEq(
            mod.filterTasksByStatus(sample, 'all').map(function (t) { return t.id; }),
            [1, 2, 3, 4, 5, 6],
            'all 필터'
          );
          assertEq(
            mod.filterTasksByStatus(sample, 'todo').map(function (t) { return t.id; }),
            [1, 4],
            'todo 필터'
          );
          assertEq(
            mod.filterTasksByStatus(sample, 'in_progress').map(function (t) { return t.id; }),
            [2, 6],
            'in_progress 필터'
          );
          assertEq(
            mod.filterTasksByStatus(sample, 'done').map(function (t) { return t.id; }),
            [3],
            'done 필터'
          );
          assertEq(sample[4].status, 'unexpected_status', '알 수 없는 status는 변환하지 않음');
        });

        runCase('sort_three_modes_and_invalid_due_dates_last', function () {
          assertEq(
            mod.sortTasks(sample, 'due_asc').map(function (t) { return t.id; }),
            [2, 1, 3, 4, 5, 6],
            '마감 임박순(유효 마감일 오름차순 후 null/빈문자열/잘못된 날짜)'
          );
          assertEq(
            mod.sortTasks(sample, 'due_desc').map(function (t) { return t.id; }),
            [1, 2, 3, 4, 5, 6],
            '마감 늦은 순(유효 마감일 내림차순 후 마감일 없음/오류는 마지막)'
          );
          assertEq(
            mod.sortTasks(sample, 'created_desc').map(function (t) { return t.id; }),
            [4, 3, 2, 1, 5, 6],
            '최신 등록순(동일 초 created_at은 id 내림차순, invalid/null은 마지막)'
          );
        });

        runCase('counts_ignore_status_filter_but_respect_query', function () {
          assertEq(
            mod.countTasksByStatus(sample, ''),
            { all: 6, todo: 2, in_progress: 2, done: 1 },
            '전체 기준 상태별 개수 (알 수 없는 status는 all에만 포함)'
          );
          assertEq(
            mod.countTasksByStatus(sample, '  cs  '),
            { all: 2, todo: 2, in_progress: 0, done: 0 },
            '검색어 기준 상태별 개수'
          );
          var combined = mod.queryTasks(sample, {
            query: '  cs  ',
            status: 'in_progress',
            sortBy: 'due_asc'
          });
          assertEq(combined.items, [], '필터 일치 항목 없으면 items 빈 배열');
          assertEq(
            combined.counts,
            { all: 2, todo: 2, in_progress: 0, done: 0 },
            '상태 필터가 in_progress여도 counts는 검색어(cs) 전체 기준 유지'
          );
        });

        runCase('empty_array_and_non_array_safety', function () {
          assertEq(mod.searchTasks([], 'algo'), [], '빈 배열 검색');
          assertEq(mod.filterTasksByStatus([], 'todo'), [], '빈 배열 필터');
          assertEq(mod.sortTasks([], 'due_desc'), [], '빈 배열 정렬');
          assertEq(
            mod.countTasksByStatus([], 'algo'),
            { all: 0, todo: 0, in_progress: 0, done: 0 },
            '빈 배열 개수'
          );
          assertEq(
            mod.queryTasks(null, { query: 'x', status: 'todo', sortBy: 'created_desc' }),
            { items: [], counts: { all: 0, todo: 0, in_progress: 0, done: 0 } },
            'null 입력 안전 처리'
          );
        });

        runCase('original_array_immutability', function () {
          assertEq(
            sample.map(function (t) { return t.id; }),
            snapshotIds,
            '모든 연산 후 원본 배열 순서 불변'
          );
          assertEq(
            sample.map(function (t) { return t.status; }),
            snapshotStatuses,
            '모든 연산 후 원본 객체 status 불변'
          );
        });
        runCase('due_urgency_classification', function () {
          var now = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
          assertEq(
            mod.getDueUrgency({ status: 'todo', due_date: '2026-11-21 11:59' }, now),
            { kind: 'overdue', label: '마감 지남', badgeClass: 'badge-urgent' },
            '미완료 과제 마감 지남 판별'
          );
          assertEq(
            mod.getDueUrgency({ status: 'in_progress', due_date: '2026-11-22 12:00' }, now),
            { kind: 'soon', label: '마감 임박', badgeClass: 'badge-warning' },
            '24시간 이내 미완료 과제 마감 임박 판별'
          );
          assertEq(
            mod.getDueUrgency({ status: 'todo', due_date: '2026-11-22 12:01' }, now),
            null,
            '24시간 초과 미완료 과제는 일반 상태(null)'
          );
          assertEq(
            mod.getDueUrgency({ status: 'done', due_date: '2026-11-20 12:00' }, now),
            null,
            '완료 과제는 마감이 지나도 지연/임박 미표시'
          );
          assertEq(
            mod.getDueUrgency({ status: 'todo', due_date: null }, now),
            null,
            '마감일 없는 과제는 일반 상태(null)'
          );
        });
        """
        result = _run_js_suite(self.tasks_source, test_script)
        self.assertEqual(result["failed"], [], f"JS 테스트 실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 7)

    def test_02_works_with_real_api_get_tasks_payload_and_avoids_inner_html(self) -> None:
        """실제 GET /api/tasks 응답 데이터 호환성 및 XSS 안전(innerHTML 미사용) 검증."""
        self.assertNotIn("innerHTML", self.tasks_source)

        r1 = self.client.post(
            "/api/tasks",
            json={
                "title": "네트워크 과제",
                "course_name": "Computer Network",
                "due_date": "2026-12-05 18:00",
                "status": "todo",
            },
        )
        r2 = self.client.post(
            "/api/tasks",
            json={
                "title": "AI 논문 요약",
                "course_name": "Machine Learning",
                "due_date": "2026-12-01 23:59",
                "status": "in_progress",
            },
        )
        r3 = self.client.post(
            "/api/tasks",
            json={
                "title": "기말 프로젝트 회고",
                "course_name": None,
                "due_date": None,
                "status": "done",
            },
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r3.status_code, 201)

        api_tasks = self.client.get("/api/tasks").get_json()
        self.assertEqual(len(api_tasks), 3)

        test_script = r"""
        var mod = window.TaskPilot.tasks;
        runCase('real_api_payload_pipeline', function () {
          var resAll = mod.queryTasks(payload, { query: '', status: 'all', sortBy: 'due_desc' });
          assertEq(
            resAll.items.map(function (t) { return t.title; }),
            ['네트워크 과제', 'AI 논문 요약', '기말 프로젝트 회고'],
            '실제 API 응답에 대한 due_desc 정렬(마감 없음 마지막)'
          );
          assertEq(
            resAll.counts,
            { all: 3, todo: 1, in_progress: 1, done: 1 },
            '실제 API 응답에 대한 상태별 개수'
          );

          var resSearch = mod.queryTasks(payload, { query: '  learning ', status: 'todo', sortBy: 'due_asc' });
          assertEq(resSearch.items, [], 'todo 필터 결과 비어 있음');
          assertEq(
            resSearch.counts,
            { all: 1, todo: 0, in_progress: 1, done: 0 },
            '검색어(learning) 기준 상태별 개수 유지'
          );
        });
        """
        result = _run_js_suite(
            self.tasks_source,
            test_script,
            extra_json=json.dumps(api_tasks, ensure_ascii=False),
        )
        self.assertEqual(result["failed"], [], f"API payload JS 테스트 실패: {result['failed']}")
        self.assertEqual(result["passed"], ["real_api_payload_pipeline"])


if __name__ == "__main__":
    unittest.main()
