"""과제 상세 페이지(/tasks/<id>) 복귀 경로(?from=dashboard|tasks) 유지 및 Open Redirect 방지 테스트."""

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
TASK_DETAIL_JS_PATH = PROJECT_ROOT / "static" / "js" / "task_detail.js"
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
        raise AssertionError("렌더링된 상세 HTML에서 <main> 영역을 찾지 못했습니다.")
    return m.group(0)


def _run_detail_browser_test(
    main_html: str,
    url_query: str,
    test_script: str,
    extra_data: dict | None = None,
) -> dict:
    """실제 Flask가 렌더링한 task_detail <main> HTML과 task_detail.js를 브라우저에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    detail_src = TASK_DETAIL_JS_PATH.read_text(encoding="utf-8")
    extra_json = json.dumps(extra_data or {}, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="detail-test-result"></pre>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [] }};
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
  async function runCase(name, fn) {{
    try {{
      await fn();
      out.passed.push(name);
    }} catch (err) {{
      out.failed.push({{ name: name, error: err && err.message ? err.message : String(err) }});
    }}
  }}
  function bootDetailScript() {{
    {detail_src}
  }}
  (async function () {{
    try {{
      {test_script}
    }} catch (fatal) {{
      out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
    }}
    document.getElementById('detail-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_ret_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "detail_runner.html"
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
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")

        m = re.search(r'<pre id="detail-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"상세 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskDetailReturnPathTest(IsolatedDbTestCase):
    """과제 상세 페이지 진입 경로 기반 복귀 링크 및 보안·회귀 테스트."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.task_id = db.create_task(
            title="운영체제 과제",
            course_name="OS101",
            due_date="2026-11-28 23:59",
            requirements="PDF 제출",
            status="todo",
        )
        self.task = db.get_task(self.task_id)

    def test_01_ssr_return_links_and_open_redirect_prevention(self) -> None:
        """SSR HTML에서 from=tasks/dashboard/누락/오류/외부 URL에 따른 복귀 링크 및 탭 활성 검증."""
        cases = [
            ("?from=tasks", "/tasks", "전체 과제로 돌아가기", "tasks"),
            ("?from=dashboard", "/", "대시보드로 돌아가기", "dashboard"),
            ("", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=invalid", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=TASKS", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=https://evil.example/phish", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=//evil.example", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=javascript:alert(1)", "/", "대시보드로 돌아가기", "dashboard"),
            ("?from=/tasks/999", "/", "대시보드로 돌아가기", "dashboard"),
        ]

        for query, expected_href, expected_label, expected_tab in cases:
            with self.subTest(query=query):
                res = self.client.get(f"/tasks/{self.task_id}{query}")
                self.assertEqual(res.status_code, 200)
                body = res.get_data(as_text=True)

                self.assertIn(
                    f'id="detail-back-top" data-back-link href="{expected_href}" aria-label="{expected_label}"',
                    body,
                )
                self.assertIn(
                    f'id="detail-back-bottom" data-back-link href="{expected_href}">{expected_label}</a>',
                    body,
                )
                if expected_tab == "tasks":
                    self.assertRegex(
                        body,
                        r'href="/tasks"\s+aria-current="page"',
                    )
                else:
                    self.assertRegex(
                        body,
                        r'href="/"\s+aria-current="page"',
                    )

    def test_02_js_resolver_edit_and_status_change_preserve_tasks_return_path(self) -> None:
        """from=tasks 진입 시 수정·상태 변경 후에도 /tasks 복귀 경로가 유지되는지 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}?from=tasks").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var checklistItems = [{ id: 10, task_id: currentTask.id, content: '초안 작성', is_done: false }];

        function jsonResp(status, body) {
          return {
            ok: status >= 200 && status < 300,
            status: status,
            headers: { get: function () { return 'application/json'; } },
            json: async function () { return body; }
          };
        }

        window.fetch = async function (url, opts) {
          var method = (opts && opts.method) || 'GET';
          if (method === 'GET' && url === '/api/tasks/' + currentTask.id) {
            return jsonResp(200, currentTask);
          }
          if (method === 'GET' && url === '/api/tasks/' + currentTask.id + '/checklists') {
            return jsonResp(200, checklistItems);
          }
          if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
            var patch = JSON.parse(opts.body);
            currentTask = Object.assign({}, currentTask, patch);
            return jsonResp(200, currentTask);
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('resolver_allowlist_and_open_redirect_guard', function () {
          var resolver = window.TaskPilot.taskDetail.resolveReturnTarget;
          assertEq(resolver('?from=tasks').url, '/tasks', 'from=tasks -> /tasks');
          assertEq(resolver('?from=dashboard').url, '/', 'from=dashboard -> /');
          assertEq(resolver('').url, '/', '누락 -> /');
          assertEq(resolver('?from=unknown').url, '/', '잘못된 값 -> /');
          assertEq(resolver('?from=__proto__').url, '/', '__proto__ 방어 -> /');
          assertEq(resolver('?from=https://evil.com').url, '/', '외부 URL 차단 -> /');
          assertEq(resolver('?from=//evil.com').url, '/', '프로토콜 상대 외부 URL 차단 -> /');
          assertEq(resolver('?from=javascript:alert(1)').url, '/', 'javascript: URL 차단 -> /');
        });

        await runCase('initial_links_and_checklist_regression', function () {
          var topLink = document.getElementById('detail-back-top');
          var bottomLink = document.getElementById('detail-back-bottom');
          assertEq(topLink.getAttribute('href'), '/tasks', '상단 뒤로 가기 /tasks');
          assertEq(topLink.getAttribute('aria-label'), '전체 과제로 돌아가기', '상단 aria-label');
          assertEq(bottomLink.getAttribute('href'), '/tasks', '하단 뒤로 가기 /tasks');
          assertEq(bottomLink.textContent, '전체 과제로 돌아가기', '하단 문구');
          assertEq(document.querySelectorAll('[data-checklist-item]').length, 1, '체크리스트 기존 동작 유지');
        });

        await runCase('status_change_preserves_return_path', async function () {
          var inProgressRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
          inProgressRadio.checked = true;
          inProgressRadio.dispatchEvent(new Event('change'));
          await tick();
          await tick();

          assertEq(document.getElementById('detail-status').textContent, '진행 중', '상태 변경 반영');
          assertEq(document.getElementById('detail-back-top').getAttribute('href'), '/tasks', '상태 변경 후 상단 링크 유지');
          assertEq(document.getElementById('detail-back-bottom').getAttribute('href'), '/tasks', '상태 변경 후 하단 링크 유지');
          assertEq(document.getElementById('detail-back-bottom').textContent, '전체 과제로 돌아가기', '상태 변경 후 문구 유지');
        });

        await runCase('edit_submit_preserves_return_path', async function () {
          document.getElementById('edit-open-btn').click();
          document.getElementById('edit-title').value = '수정된 운영체제 과제';
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          await tick();

          assertEq(document.getElementById('detail-title').textContent, '수정된 운영체제 과제', '과제 수정 반영');
          assertEq(document.getElementById('detail-back-top').getAttribute('href'), '/tasks', '수정 후 상단 링크 유지');
          assertEq(document.getElementById('detail-back-bottom').getAttribute('href'), '/tasks', '수정 후 하단 링크 유지');
          assertEq(document.getElementById('detail-back-bottom').textContent, '전체 과제로 돌아가기', '수정 후 문구 유지');
        });
        """
        result = _run_detail_browser_test(
            main_html,
            "?from=tasks",
            test_script,
            extra_data={"task": self.task},
        )
        self.assertEqual(result["failed"], [], f"상세 복귀 경로 테스트 실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 4)

    def test_03_invalid_from_in_js_falls_back_to_dashboard_even_on_not_found(self) -> None:
        """잘못된/외부 URL from 파라미터와 404 상태에서도 / 로만 복귀하는지 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}?from=https://evil.com").get_data(as_text=True)
        )
        test_script = """
        window.fetch = async function () {
          return {
            ok: false,
            status: 404,
            headers: { get: function () { return 'application/json'; } },
            json: async function () { return { error: '과제를 찾을 수 없습니다.' }; }
          };
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('not_found_with_external_from_falls_back_to_root', function () {
          var stateLink = document.querySelector('#detail-state a.btn');
          assert(stateLink, '404 상태 복귀 버튼 존재');
          assertEq(stateLink.getAttribute('href'), '/', '외부 URL 무시하고 / 로 복귀');
          assertEq(stateLink.textContent, '대시보드로 돌아가기', '대시보드 복귀 문구');
          assertEq(document.getElementById('detail-back-top').getAttribute('href'), '/', '상단 링크 / 유지');
        });
        """
        result = _run_detail_browser_test(
            main_html,
            "?from=https://evil.com",
            test_script,
        )
        self.assertEqual(result["failed"], [], f"외부 URL 폴백 테스트 실패: {result['failed']}")
        self.assertEqual(result["passed"], ["not_found_with_external_from_falls_back_to_root"])

    def test_04_all_tasks_page_links_keep_from_tasks_query(self) -> None:
        """전체 과제 화면 JS가 상세 페이지 링크 생성 시 ?from=tasks를 유지하는지 확인."""
        tasks_js = TASKS_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("'?from=tasks'", tasks_js)


if __name__ == "__main__":
    unittest.main()
