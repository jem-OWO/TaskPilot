"""대시보드(/) 마감 긴급도 통일 표시, 기준 일치, 회귀 및 모바일 레이아웃 검증 테스트."""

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


class DashboardUrgencyTest(IsolatedDbTestCase):
    """대시보드와 전체 과제 화면의 마감 긴급도 통일 및 모바일 레이아웃 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_01_dashboard_urgency_badges_parity_and_regression(self) -> None:
        """지연/임박/24h초과/완료/마감없음·잘못된 날짜, 기존 카드 동작 및 tasks.js 일치 검증."""
        browser = _find_headless_browser()
        t_overdue = db.create_task(
            title="지연된 과제",
            course_name="OS101",
            due_date="2026-11-21 11:59",
            status="todo",
        )
        t_soon = db.create_task(
            title="임박한 과제",
            course_name="CS201",
            due_date="2026-11-22 12:00",
            status="in_progress",
        )
        t_later = db.create_task(
            title="여유 있는 과제",
            course_name="ENG101",
            due_date="2026-11-22 12:01",
            status="todo",
        )
        t_done = db.create_task(
            title="완료된 과거 과제",
            course_name="DB101",
            due_date="2026-11-20 10:00",
            status="done",
        )
        t_nodue = db.create_task(
            title="마감 없는 과제",
            course_name=None,
            due_date=None,
            status="todo",
        )

        # GET /api/tasks 정렬 결과 + 잘못된 마감일 예외 케이스 포함 payload
        api_tasks = self.client.get("/api/tasks").get_json()
        api_tasks.append(
            {
                "id": 999,
                "title": "잘못된 날짜 과제",
                "course_name": "TEST",
                "due_date": "2026-02-30 12:00",
                "status": "todo",
            }
        )

        main_html = _extract_main_html(self.client.get("/").get_data(as_text=True))
        utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
        api_src = API_JS_PATH.read_text(encoding="utf-8")
        dashboard_src = DASHBOARD_JS_PATH.read_text(encoding="utf-8")
        tasks_src = TASKS_JS_PATH.read_text(encoding="utf-8")
        tasks_json = json.dumps(api_tasks, ensure_ascii=False).replace("</", "<\\/")

        html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="dash-test-result"></pre>
<script>
var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
Date.now = function () {{ return FIXED_NOW; }};
var testTasks = {tasks_json};
window.fetch = function (url) {{
  return Promise.resolve({{
    ok: true,
    status: 200,
    headers: {{ get: function () {{ return 'application/json'; }} }},
    json: async function () {{ return testTasks; }}
  }});
}};
</script>
<script>{utils_src}</script>
<script>{api_src}</script>
<script>{tasks_src}</script>
<script>{dashboard_src}</script>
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
  setTimeout(function () {{
    try {{
      var cards = Array.prototype.slice.call(document.querySelectorAll('#task-list .task-item'));
      assertEq(cards.length, 6, '전체 6건 렌더링');
      assertEq(document.getElementById('task-count').textContent, '총 6건', '총 건수 표시 유지');

      var byHref = {{}};
      cards.forEach(function (card) {{
        byHref[card.getAttribute('href')] = card;
      }});

      var overdueCard = byHref['/tasks/{t_overdue}'];
      var soonCard = byHref['/tasks/{t_soon}'];
      var laterCard = byHref['/tasks/{t_later}'];
      var doneCard = byHref['/tasks/{t_done}'];
      var nodueCard = byHref['/tasks/{t_nodue}'];
      var invalidCard = byHref['/tasks/999'];

      assert(overdueCard && soonCard && laterCard && doneCard && nodueCard && invalidCard,
        '대시보드 카드 링크는 ?from=tasks 없이 /tasks/<id> 유지');

      // 1) 마감 지남
      assertEq(overdueCard.querySelector('[data-urgency-badge="overdue"]').textContent, '마감 지남');
      assert(overdueCard.querySelector('[data-urgency-badge="overdue"]').classList.contains('badge-urgent'));
      assert(overdueCard.classList.contains('is-overdue'));

      // 2) 24시간 이내 마감 임박
      assertEq(soonCard.querySelector('[data-urgency-badge="soon"]').textContent, '마감 임박');
      assert(soonCard.querySelector('[data-urgency-badge="soon"]').classList.contains('badge-warning'));

      // 3) 24시간 초과 -> 긴급도 배지 없음
      assertEq(laterCard.querySelector('[data-urgency-badge]'), null);

      // 4) 완료 과제 -> 마감이 지나도 긴급도 배지 없음
      assertEq(doneCard.querySelector('[data-urgency-badge]'), null);

      // 5) 마감일 없음 / 잘못된 날짜 -> 긴급도 배지 없음 + 안전 렌더링
      assertEq(nodueCard.querySelector('[data-urgency-badge]'), null);
      assertEq(nodueCard.querySelector('.task-course').textContent, '과목 미지정');
      assertEq(invalidCard.querySelector('[data-urgency-badge]'), null);

      // 6) 기존 상태 배지 유지 확인
      assertEq(soonCard.querySelectorAll('.task-badges .badge').length, 2, '긴급도+상태 배지 공존');
      assertEq(soonCard.querySelector('.badge-in-progress').textContent, '진행 중');
      assertEq(doneCard.querySelector('.badge-done').textContent, '완료');

      // 7) utils.getDueUrgency와 tasks.getDueUrgency 동일 기준 검증
      testTasks.forEach(function (task) {{
        assertEq(
          window.TaskPilot.utils.getDueUrgency(task, FIXED_NOW),
          window.TaskPilot.tasks.getDueUrgency(task, FIXED_NOW),
          '대시보드와 전체 과제 긴급도 기준 일치: ' + task.title
        );
      }});

      out.passed.push('dashboard_urgency_and_parity');
    }} catch (err) {{
      out.failed.push({{ name: 'dashboard_urgency_and_parity', error: err && err.message ? err.message : String(err) }});
    }}
    document.getElementById('dash-test-result').textContent = JSON.stringify(out);
  }}, 50);
}})();
</script>
</body>
</html>
"""
        with tempfile.TemporaryDirectory(prefix="taskpilot_dash_urg_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            html_file = tmp_path / "dash.html"
            profile_dir = tmp_path / "profile"
            html_file.write_text(html_doc, encoding="utf-8")

            proc = subprocess.run(
                [
                    str(browser),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    f"--user-data-dir={profile_dir}",
                    "--virtual-time-budget=3000",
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
            m = re.search(r'<pre id="dash-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m)
            result = json.loads(html.unescape(m.group(1)))
            self.assertEqual(result["failed"], [], f"대시보드 긴급도 테스트 실패: {result['failed']}")
            self.assertEqual(result["passed"], ["dashboard_urgency_and_parity"])

    def test_02_mobile_layout_badges_do_not_overlap_or_overflow(self) -> None:
        """모바일 폭(360px)에서 긴 과목명 + 긴급도/상태 배지가 겹치거나 카드 너비를 넘지 않는지 검증."""
        browser = _find_headless_browser()
        main_html = _extract_main_html(self.client.get("/").get_data(as_text=True))
        css_bundle = "\n".join(
            (PROJECT_ROOT / "static" / "css" / name).read_text(encoding="utf-8")
            for name in ("tokens.css", "layout.css", "components.css", "pages.css")
        )
        utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
        api_src = API_JS_PATH.read_text(encoding="utf-8")
        dashboard_src = DASHBOARD_JS_PATH.read_text(encoding="utf-8")
        sample_json = json.dumps(
            [
                {
                    "id": 1,
                    "title": "모바일 긴급도 배지 레이아웃 회귀 확인 과제",
                    "course_name": "Computer Architecture & Operating Systems Lab",
                    "due_date": "2026-11-22 10:00",
                    "status": "in_progress",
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
<pre id="mobile-layout-result"></pre>
<script>
var FIXED_NOW = new Date(2026, 10, 21, 12, 0, 0, 0).getTime();
Date.now = function () {{ return FIXED_NOW; }};
window.fetch = function () {{
  return Promise.resolve({{
    ok: true,
    status: 200,
    headers: {{ get: function () {{ return 'application/json'; }} }},
    json: async function () {{ return {sample_json}; }}
  }});
}};
</script>
<script>{utils_src}</script>
<script>{api_src}</script>
<script>{dashboard_src}</script>
<script>
setTimeout(function () {{
  var frame = document.getElementById('mobile-frame');
  var card = document.querySelector('#task-list .task-item');
  var urgBadge = card.querySelector('[data-urgency-badge="soon"]');
  var statusBadge = card.querySelector('.badge-in-progress');
  var cardRect = card.getBoundingClientRect();
  var urgRect = urgBadge.getBoundingClientRect();
  var statusRect = statusBadge.getBoundingClientRect();

  var badgesSeparated = (urgRect.right <= statusRect.left + 1) || (urgRect.bottom <= statusRect.top + 1);
  document.getElementById('mobile-layout-result').textContent = JSON.stringify({{
    frameScrollWidth: frame.scrollWidth,
    frameClientWidth: frame.clientWidth,
    cardScrollWidth: card.scrollWidth,
    cardClientWidth: card.clientWidth,
    urgWithinCard: urgRect.right <= cardRect.right + 1,
    statusWithinCard: statusRect.right <= cardRect.right + 1,
    badgesSeparated: badgesSeparated
  }});
}}, 50);
</script>
</body>
</html>
"""
        with tempfile.TemporaryDirectory(prefix="taskpilot_dash_mob_") as tmp_dir:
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
            m = re.search(r'<pre id="mobile-layout-result">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m)
            metrics = json.loads(html.unescape(m.group(1)))
            self.assertLessEqual(metrics["frameScrollWidth"], metrics["frameClientWidth"])
            self.assertLessEqual(metrics["cardScrollWidth"], metrics["cardClientWidth"])
            self.assertTrue(metrics["urgWithinCard"])
            self.assertTrue(metrics["statusWithinCard"])
            self.assertTrue(metrics["badgesSeparated"])


if __name__ == "__main__":
    unittest.main()
