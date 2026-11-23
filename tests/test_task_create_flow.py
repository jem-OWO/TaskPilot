"""13단계-1차: 신규 과제 등록(/tasks/new) 공지 입력 -> AI 분석 -> 검토·수정 -> 저장 -> 대시보드/목록/상세 반영 전체 흐름 통합 테스트."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import db
from tests.support import IsolatedDbTestCase, app_module, fake_async_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UTILS_JS_PATH = PROJECT_ROOT / "static" / "js" / "utils.js"
API_JS_PATH = PROJECT_ROOT / "static" / "js" / "api.js"
TASK_FORM_JS_PATH = PROJECT_ROOT / "static" / "js" / "task_form.js"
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


def _make_fake_interaction(payload_dict: dict) -> SimpleNamespace:
    text = json.dumps(payload_dict, ensure_ascii=False)
    return SimpleNamespace(
        output_text=text,
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
    )


def _run_page_script(
    main_html: str,
    page_kind: str,
    test_script: str,
    *,
    url_query: str = "",
    extra_data: dict | None = None,
) -> dict:
    """실제 Flask 마크업과 utils/api/페이지 JS를 Headless Chrome에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")

    if page_kind == "task_form":
        page_src = TASK_FORM_JS_PATH.read_text(encoding="utf-8").replace(
            "window.location.assign(",
            "(window.__testLocationAssign || window.location.assign.bind(window.location))(",
        )
    elif page_kind == "dashboard":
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
<pre id="create-flow-result" hidden></pre>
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
  var out = {{
    passed: [],
    failed: [],
    apiCalls: [],
    redirects: [],
    windowErrors: window.__windowErrors,
    unhandledRejections: window.__unhandledRejections
  }};
  var data = {extra_json};
  window.__testLocationAssign = function (url) {{ out.redirects.push(url); }};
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
    document.getElementById('create-flow-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_create_flow_") as tmp_dir:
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
                "--virtual-time-budget=6000",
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

        m = re.search(r'<pre id="create-flow-result"[^>]*>(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"통합 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_form_responsive_check(rendered_full_html: str, analysis_payload: dict, width: int, height: int) -> dict:
    """실제 CSS 4종을 적용한 /tasks/new 전체 HTML을 지정 해상도에서 렌더링해 레이아웃을 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    analysis_json = json.dumps(analysis_payload, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    window.fetch = async function (url, opts) {{
      var method = (opts && opts.method) || 'GET';
      if (method === 'POST' && url === '/api/ai/analyze-notice') {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return {{ success: true, data: {analysis_json} }}; }}
        }};
      }}
      if (method === 'POST' && url === '/api/tasks') {{
        return {{
          ok: false, status: 500,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return {{ error: '반응형 오류 배너 확인용 메시지입니다.' }}; }}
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

    after_js = r"""
    <pre id="vp-form-report" hidden></pre>
    <script>
    (function () {
      function tick(ms) { return new Promise(function (r) { setTimeout(r, ms || 40); }); }
      window.addEventListener('load', async function () {
        await tick(40);
        var docEl = document.documentElement;
        var rawEl = document.getElementById('raw_notice');
        rawEl.value = '[컴퓨터네트워크] 소켓 프로그래밍 과제 공지입니다. 마감일 확인 바랍니다.';
        document.getElementById('analyze-btn').click();
        await tick(50);

        // 오류 배너 레이아웃까지 함께 검증하기 위해 저장 실패 유도
        document.getElementById('due_date').value = '2026-12-10';
        document.getElementById('due_time').value = '23:59';
        var confirmWrap = document.getElementById('submit-confirm-check-wrap');
        if (confirmWrap && !confirmWrap.hidden) {
          document.getElementById('submit-confirm-checkbox').click();
        }
        document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
        await tick(50);

        var cardRect = document.querySelector('.form-card').getBoundingClientRect();
        var ids = ['raw_notice', 'title', 'course_name', 'due_date', 'due_time', 'requirements', 'analyze-btn', 'submit-btn'];
        var controlsFit = ids.every(function (id) {
          var r = document.getElementById(id).getBoundingClientRect();
          return r.width > 40 && r.left >= -1 && r.right <= docEl.clientWidth + 1.5;
        });
        var dueDateR = document.getElementById('due_date').getBoundingClientRect();
        var dueTimeR = document.getElementById('due_time').getBoundingClientRect();
        var fbR = document.getElementById('analyze-feedback').getBoundingClientRect();
        var confirmR = document.getElementById('submit-confirm-box').getBoundingClientRect();
        var errBannerR = document.getElementById('form-error').getBoundingClientRect();
        var segRect = document.getElementById('status-group').getBoundingClientRect();
        var priorityItem = document.querySelector('.analyze-feedback-item-priority');

        document.getElementById('vp-form-report').textContent = JSON.stringify({
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          noHorizontalOverflow: docEl.scrollWidth <= docEl.clientWidth,
          controlsFit: controlsFit,
          dueRowSeparated: dueDateR.right <= dueTimeR.left + 1.5,
          feedbackFits: fbR.height > 40 && fbR.right <= cardRect.right + 1.5,
          confirmBoxFits: confirmR.height > 30 && confirmR.left >= -1 && confirmR.right <= docEl.clientWidth + 1.5,
          errorBannerFits: errBannerR.height > 20 && errBannerR.right <= docEl.clientWidth + 1.5,
          statusFits: segRect.right <= cardRect.right + 1.5,
          hasPriorityHighlight: priorityItem !== null
        });
      });
    })();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_form_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-vp-form-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('vp-form-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-vp-form-report').textContent = pre.textContent;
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
                "--virtual-time-budget=6000",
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
        m = re.search(r'<pre id="outer-vp-form-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"등록 폼 뷰포트 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskCreateFlowIntegrationTest(IsolatedDbTestCase):
    """신규 과제 등록(/tasks/new) 공지 분석·검토·수정·저장·예외·다화면 반영 통합 테스트."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.baseline_id = db.create_task(
            title="기존 보존 과제 (영향 없음 확인)",
            course_name="BASE101",
            due_date="2026-12-20 18:00",
            requirements="기존 요구사항 유지",
            raw_notice="기존 공지 원문",
            status="in_progress",
        )

    def _get_main_html(self, path: str) -> str:
        res = self.client.get(path)
        self.assertEqual(res.status_code, 200)
        return _extract_main_html(res.get_data(as_text=True))

    def _analyze_via_real_flask(self, raw_notice: str, fake_gemini_payload: dict) -> dict:
        """외부 Gemini API 호출 없이 실제 Flask /api/ai/analyze-notice 및 gemini_service 파이프라인을 실행합니다."""
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.return_value = _make_fake_interaction(fake_gemini_payload)

        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_dummy_api_key_not_real", "GEMINI_MODEL": "gemini-3.5-flash-lite"},
        ), patch("services.gemini_service.get_gemini_client", return_value=mock_genai):
            resp = self.client.post("/api/ai/analyze-notice", json={"raw_notice": raw_notice})

        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        mock_genai.aio.interactions.create.assert_called_once()
        body = resp.get_json()
        self.assertTrue(body["success"])
        return body

    def _verify_saved_task_across_all_views(
        self,
        created_task: dict,
        *,
        expected_due_display: str,
        expected_total_count: int = 2,
    ) -> None:
        """저장된 과제가 DB, 대시보드(/), 전체 과제(/tasks), 상세(/tasks/<id>) 및 새로고침 후에도 일관되게 표시되는지 확인합니다."""
        task_id = created_task["id"]

        # 1. 실제 SQLite DB 레코드 & 기존 보존 과제 확인
        db_saved = db.get_task(task_id)
        self.assertIsNotNone(db_saved)
        self.assertEqual(db_saved, created_task)
        self.assertNotIn("uncertain_fields", db_saved)

        db_baseline = db.get_task(self.baseline_id)
        self.assertEqual(db_baseline["title"], "기존 보존 과제 (영향 없음 확인)")
        self.assertEqual(db_baseline["status"], "in_progress")

        all_tasks_api = self.client.get("/api/tasks").get_json()
        self.assertEqual(len(all_tasks_api), expected_total_count)

        # 2. 대시보드(/?registered=1) 등록 직후 안내 배너, URL 정리, 카드 반영 및 새로고침 유지 확인
        dash_main = self._get_main_html("/")
        dash_res = _run_page_script(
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

            await runStep('dashboard_shows_registered_banner_and_saved_task', function () {
              assertEq(document.getElementById('notice').hidden, false, '등록 성공 안내 표시');
              assertEq(document.getElementById('task-count').textContent, '총 ' + data.expectedTotal + '건');
              var card = document.querySelector('#task-list a.task-item[href="/tasks/' + data.saved.id + '"]');
              assert(card !== null, '대시보드에 신규 과제 카드 존재');
              assertEq(card.querySelector('.task-title').textContent, data.saved.title);
              assertEq(card.querySelector('.task-course').textContent, data.saved.course_name || '과목 미지정');
              assertEq(card.querySelector('.task-due').textContent, '마감 ' + data.expectedDueDisplay);
            });
            """,
            url_query="?registered=1",
            extra_data={
                "tasks": all_tasks_api,
                "saved": created_task,
                "expectedDueDisplay": expected_due_display,
                "expectedTotal": expected_total_count,
            },
        )
        self.assertEqual(dash_res["failed"], [], dash_res["failed"])

        # 3. 전체 과제 목록(/tasks) 반영 확인
        tasks_main = self._get_main_html("/tasks")
        tasks_res = _run_page_script(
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

            await runStep('tasks_page_shows_saved_task', function () {
              assertEq(document.getElementById('tasks-count').textContent, '총 ' + data.expectedTotal + '건');
              var card = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.saved.id + '?from=tasks"]');
              assert(card !== null, '/tasks에 신규 과제 카드 존재');
              assertEq(card.querySelector('.task-title').textContent, data.saved.title);
              assertEq(card.querySelector('.task-course').textContent, data.saved.course_name || '과목 미지정');
              assertEq(card.querySelector('.task-due').textContent, '마감 ' + data.expectedDueDisplay);
            });
            """,
            extra_data={
                "tasks": all_tasks_api,
                "saved": created_task,
                "expectedDueDisplay": expected_due_display,
                "expectedTotal": expected_total_count,
            },
        )
        self.assertEqual(tasks_res["failed"], [], tasks_res["failed"])

        # 4. 상세 페이지(/tasks/<id>) 및 새로고침 후 동일 데이터(raw_notice 포함) 유지 확인
        detail_main = self._get_main_html(f"/tasks/{task_id}")
        detail_api = self.client.get(f"/api/tasks/{task_id}").get_json()
        detail_res = _run_page_script(
            detail_main,
            "detail",
            """
            window.fetch = async function (url) {
              if (url === '/api/tasks/' + data.saved.id) {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.saved; }
                };
              }
              if (url === '/api/tasks/' + data.saved.id + '/checklists') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return []; }
                };
              }
              throw new Error('Unexpected fetch: ' + url);
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('detail_page_shows_all_saved_fields_including_raw_notice', function () {
              assertEq(document.getElementById('detail-title').textContent, data.saved.title);
              assertEq(document.getElementById('detail-course').textContent, data.saved.course_name || '미지정');
              assertEq(document.getElementById('detail-due').textContent, data.expectedDueDisplay);
              assertEq(document.getElementById('detail-requirements').textContent, data.saved.requirements || '등록된 요구사항이 없습니다.');
              assertEq(document.getElementById('detail-raw-notice').textContent, data.saved.raw_notice);
            });
            """,
            extra_data={"saved": detail_api, "expectedDueDisplay": expected_due_display},
        )
        self.assertEqual(detail_res["failed"], [], detail_res["failed"])

    def test_01_scenario_a_normal_single_task_registration_full_flow(self) -> None:
        """시나리오 A: 단일 과제 공지 입력 -> AI 분석 -> 검토 -> 저장 -> DB·대시보드·목록·상세·새로고침 반영 검증."""
        raw_notice = (
            "[데이터베이스설계] 기말 ER 모델링 보고서 안내\n"
            "2026년 12월 4일 18:00까지 LMS에 PDF 파일로 제출하세요. 팀원 학번을 표지에 기재하세요."
        )
        analyze_api_body = self._analyze_via_real_flask(
            raw_notice,
            {
                "title": "기말 ER 모델링 보고서",
                "course_name": "데이터베이스설계",
                "due_date": "2026-12-04",
                "due_time": "18:00",
                "requirements": ["LMS 제출", "PDF 파일 형식", "표지에 팀원 학번 기재"],
                "uncertain_fields": [],
            },
        )

        form_main = self._get_main_html("/tasks/new")
        form_res = _run_page_script(
            form_main,
            "task_form",
            """
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              var parsed = opts && opts.body ? JSON.parse(opts.body) : null;
              out.apiCalls.push({ method: method, url: url, body: parsed });
              if (method === 'POST' && url === '/api/ai/analyze-notice') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.analyzeBody; }
                };
              }
              if (method === 'POST' && url === '/api/tasks') {
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return Object.assign({ id: 999 }, parsed); }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            bootPageScript();

            await runStep('analyze_and_submit_single_task', async function () {
              document.getElementById('raw_notice').value = data.rawNotice;
              document.getElementById('analyze-btn').click();
              await tick();
              await tick();

              var fb = document.getElementById('analyze-feedback');
              assert(!fb.hidden && fb.classList.contains('alert-success'), '성공 피드백 표시');
              assertEq(document.getElementById('title').value, '기말 ER 모델링 보고서');
              assertEq(document.getElementById('course_name').value, '데이터베이스설계');
              assertEq(document.getElementById('due_date').value, '2026-12-04');
              assertEq(document.getElementById('due_time').value, '18:00');
              assertEq(document.getElementById('requirements').value, 'LMS 제출\\nPDF 파일 형식\\n표지에 팀원 학번 기재');

              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(out.redirects, ['/?registered=1'], '저장 성공 후 대시보드(?registered=1) 이동');
            });
            """,
            extra_data={"rawNotice": raw_notice, "analyzeBody": analyze_api_body},
        )
        self.assertEqual(form_res["failed"], [], form_res["failed"])
        self.assertEqual(form_res["windowErrors"], [])

        create_calls = [c for c in form_res["apiCalls"] if c["url"] == "/api/tasks"]
        self.assertEqual(len(create_calls), 1)
        payload = create_calls[0]["body"]
        self.assertNotIn("uncertain_fields", payload)
        self.assertEqual(payload["raw_notice"], raw_notice)

        # 실제 Flask POST /api/tasks 로 저장
        post_res = self.client.post("/api/tasks", json=payload)
        self.assertEqual(post_res.status_code, 201)
        created = post_res.get_json()
        self.assertEqual(created["title"], "기말 ER 모델링 보고서")
        self.assertEqual(created["course_name"], "데이터베이스설계")
        self.assertEqual(created["due_date"], "2026-12-04 18:00")
        self.assertEqual(created["status"], "todo")

        self._verify_saved_task_across_all_views(created, expected_due_display="12월 4일 (금) 18:00")

    def test_02_scenario_b_ambiguous_due_date_warnings_and_manual_date_entry(self) -> None:
        """시나리오 B: 마감일 불명확 공지 -> 임의 날짜 미생성 -> AI 경고/입력 안내 분리 -> 직접 날짜 입력 후 저장·표시 검증."""
        raw_notice = "중간 프로젝트 제안서 안내: 다음 주 금요일까지 보고서를 제출하세요."
        analyze_api_body = self._analyze_via_real_flask(
            raw_notice,
            {
                "title": "중간 프로젝트 제안서",
                "course_name": None,
                "due_date": None,
                "due_time": None,
                "requirements": ["보고서 제출"],
                "uncertain_fields": ["정확한 마감 날짜가 명시되지 않았습니다('다음 주 금요일')."],
            },
        )
        self.assertIsNone(analyze_api_body["data"]["due_date"])
        self.assertIsNone(analyze_api_body["data"]["due_time"])

        form_main = self._get_main_html("/tasks/new")
        form_res = _run_page_script(
            form_main,
            "task_form",
            """
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              var parsed = opts && opts.body ? JSON.parse(opts.body) : null;
              out.apiCalls.push({ method: method, url: url, body: parsed });
              if (method === 'POST' && url === '/api/ai/analyze-notice') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.analyzeBody; }
                };
              }
              if (method === 'POST' && url === '/api/tasks') {
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return Object.assign({ id: 1000 }, parsed); }
                };
              }
              throw new Error('Unexpected fetch');
            };
            bootPageScript();

            await runStep('ambiguous_date_separates_warnings_and_allows_manual_date_save', async function () {
              document.getElementById('raw_notice').value = data.rawNotice;
              document.getElementById('analyze-btn').click();
              await tick();
              await tick();

              // 날짜가 임의로 채워지지 않음
              assertEq(document.getElementById('due_date').value, '');
              assertEq(document.getElementById('due_time').value, '23:59');

              // AI 확인 필요 vs 입력 보완 그룹 구분 표시 확인
              var fb = document.getElementById('analyze-feedback');
              assert(fb.classList.contains('alert-warning'));
              var aiGroup = fb.querySelector('.analyze-feedback-group-ai');
              var fieldGroup = fb.querySelector('.analyze-feedback-group-fields');
              assert(aiGroup !== null, 'AI 확인 필요 그룹 표시');
              assert(fieldGroup !== null, '입력 보완 그룹 표시');
              assert(aiGroup.textContent.indexOf('다음 주 금요일') !== -1);
              assert(fieldGroup.textContent.indexOf('과목명') !== -1);
              assert(fieldGroup.textContent.indexOf('마감 날짜') !== -1);

              // 사용자가 직접 과목명과 마감 날짜 입력 후 저장
              document.getElementById('course_name').value = '소프트웨어공학';
              document.getElementById('due_date').value = '2026-12-11';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(out.redirects, ['/?registered=1']);
            });
            """,
            extra_data={"rawNotice": raw_notice, "analyzeBody": analyze_api_body},
        )
        self.assertEqual(form_res["failed"], [], form_res["failed"])

        payload = [c["body"] for c in form_res["apiCalls"] if c["url"] == "/api/tasks"][0]
        self.assertEqual(payload["due_date"], "2026-12-11 23:59")
        self.assertEqual(payload["course_name"], "소프트웨어공학")

        created = self.client.post("/api/tasks", json=payload).get_json()
        self._verify_saved_task_across_all_views(created, expected_due_display="12월 11일 (금) 23:59")

    def test_03_scenario_c_multi_task_notice_no_mixing_and_warning_allows_save(self) -> None:
        """시나리오 C: 복수 과제 공지 -> 대표 과제 비혼합 추출 -> 복수 과제 경고 강조 -> 경고 존재 시에도 저장 허용 및 DB 비저장 확인."""
        raw_notice = (
            "[웹프로그래밍] 공지: 1) API 설계서 작성은 12월 8일 18:00까지 PDF 제출, "
            "2) UI 프로토타입 발표는 12월 15일 14:00까지 PPTX 제출하세요."
        )
        analyze_api_body = self._analyze_via_real_flask(
            raw_notice,
            {
                "title": "API 설계서 작성",
                "course_name": "웹프로그래밍",
                "due_date": "2026-12-08",
                "due_time": "18:00",
                "requirements": ["PDF 파일 제출"],
                "uncertain_fields": [
                    "공지 내에 2건의 과제가 포함되어 있습니다. 두 번째 과제(UI 프로토타입 발표, 2026-12-15 14:00)는 별도 등록해 주세요."
                ],
            },
        )

        form_main = self._get_main_html("/tasks/new")
        form_res = _run_page_script(
            form_main,
            "task_form",
            """
            var scrollCalls = 0;
            document.getElementById('analyze-feedback').scrollIntoView = function () { scrollCalls += 1; };
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              var parsed = opts && opts.body ? JSON.parse(opts.body) : null;
              out.apiCalls.push({ method: method, url: url, body: parsed });
              if (method === 'POST' && url === '/api/ai/analyze-notice') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.analyzeBody; }
                };
              }
              if (method === 'POST' && url === '/api/tasks') {
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return Object.assign({ id: 1001 }, parsed); }
                };
              }
              throw new Error('Unexpected fetch');
            };
            bootPageScript();

            await runStep('multitask_warning_highlighted_and_submission_allowed', async function () {
              document.getElementById('raw_notice').value = data.rawNotice;
              document.getElementById('analyze-btn').click();
              await tick();
              await tick();

              // 1번 과제 정보만 추출되고 2번 과제 마감일/형식은 섞이지 않음
              assertEq(document.getElementById('title').value, 'API 설계서 작성');
              assertEq(document.getElementById('due_date').value, '2026-12-08');
              assertEq(document.getElementById('due_time').value, '18:00');
              assertEq(document.getElementById('requirements').value, 'PDF 파일 제출');

              var priorityItem = document.querySelector('.analyze-feedback-item-priority');
              assert(priorityItem !== null, '복수 과제 경고 강조 스타일 적용');
              assert(scrollCalls >= 1, '경고 표시 시 scrollIntoView 호출');
              assertEq(document.getElementById('submit-btn').disabled, false, '경고가 있어도 저장 버튼 disabled 안 함');

              var confirmBox = document.getElementById('submit-confirm-box');
              var confirmCheckbox = document.getElementById('submit-confirm-checkbox');
              assert(!confirmBox.hidden && confirmBox.classList.contains('is-important'), '중요 확인 영역 표시');
              assert(!confirmCheckbox.checked, '초기 확인 체크 미선택');

              // 확인 체크 전 제출 시 차단 및 포커스 이동 확인
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              assertEq(
                out.apiCalls.filter(function (c) { return c.url === '/api/tasks'; }).length,
                0,
                '중요 경고 미확인 시 저장 API 호출 차단'
              );
              assertEq(document.activeElement, confirmCheckbox, '미확인 시 확인 체크박스로 포커스 이동');

              // 확인 체크 후 정상 저장 허용
              confirmCheckbox.click();
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(out.redirects, ['/?registered=1']);
            });
            """,
            extra_data={"rawNotice": raw_notice, "analyzeBody": analyze_api_body},
        )
        self.assertEqual(form_res["failed"], [], form_res["failed"])

        payload = [c["body"] for c in form_res["apiCalls"] if c["url"] == "/api/tasks"][0]
        self.assertNotIn("uncertain_fields", payload)
        self.assertEqual(payload["due_date"], "2026-12-08 18:00")
        self.assertEqual(payload["requirements"], "PDF 파일 제출")

        created = self.client.post("/api/tasks", json=payload).get_json()
        self._verify_saved_task_across_all_views(created, expected_due_display="12월 8일 (화) 18:00")

    def test_04_scenario_d_and_e_complex_requirements_and_manual_edits(self) -> None:
        """시나리오 D·E: 복합 제출 조건(형식·파일명·경로·지각 감점·추가 제출 금지) 보존 및 사용자 수동 수정 결과 저장·반영 검증."""
        raw_notice = (
            "[운영체제] 프로젝트 3: 페이지 교체 시뮬레이터\n"
            "마감: 2026-12-10 23:59. PDF 보고서와 C++ 소스를 ZIP으로 압축해 20260001_홍길동_과제3.zip 파일명으로 "
            "LMS 과제 제출함에 업로드하세요. 기한 이후 지각 제출은 하루당 15% 감점되며, 추가 이메일 제출은 불가합니다."
        )
        complex_reqs = [
            "제출 파일 형식: PDF 보고서 및 C++ 소스코드 ZIP 압축",
            "파일명 규칙: 학번_이름_과제3.zip",
            "제출 경로: LMS 과제 제출함 업로드",
            "기한 및 지각 감점: 2026-12-10 23:59 마감, 하루당 15% 감점",
            "추가 제출 금지: 마감 후 이메일 추가 제출 불가",
        ]
        analyze_api_body = self._analyze_via_real_flask(
            raw_notice,
            {
                "title": "페이지 교체 시뮬레이터",
                "course_name": None,
                "due_date": "2026-12-10",
                "due_time": "23:59",
                "requirements": complex_reqs,
                "uncertain_fields": [],
            },
        )

        form_main = self._get_main_html("/tasks/new")
        form_res = _run_page_script(
            form_main,
            "task_form",
            """
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              var parsed = opts && opts.body ? JSON.parse(opts.body) : null;
              out.apiCalls.push({ method: method, url: url, body: parsed });
              if (method === 'POST' && url === '/api/ai/analyze-notice') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.analyzeBody; }
                };
              }
              if (method === 'POST' && url === '/api/tasks') {
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return Object.assign({ id: 1002 }, parsed); }
                };
              }
              throw new Error('Unexpected fetch');
            };
            bootPageScript();

            await runStep('complex_requirements_preserved_and_manual_edits_applied', async function () {
              document.getElementById('raw_notice').value = data.rawNotice;
              document.getElementById('analyze-btn').click();
              await tick();
              await tick();

              // 5개 복합 요구사항 보존 확인
              var reqEl = document.getElementById('requirements');
              assertEq(reqEl.value.split('\\n').length, 5, '복합 요구사항 5건 보존');

              // 시나리오 E: 사용자 수동 수정 (과제명 수정, 과목명 직접 입력, 마감일시 수정, 상태 변경, 요구사항 삭제/추가)
              document.getElementById('title').value = '페이지 교체 알고리즘 시뮬레이터 (최종본)';
              document.getElementById('title').dispatchEvent(new Event('input'));
              document.getElementById('course_name').value = '운영체제론';
              document.getElementById('due_date').value = '2026-12-12';
              document.getElementById('due_time').value = '17:30';
              var inProgRadio = document.querySelector('input[name="status"][value="in_progress"]');
              inProgRadio.checked = true;
              inProgRadio.dispatchEvent(new Event('change'));

              // 기존 5개 중 첫 번째를 수정·마지막 1개 제거 + 직접 항목 추가 + 빠른 칩 클릭 추가
              var lines = reqEl.value.split('\\n').slice(0, 4);
              lines.push('테스트 케이스 실행 결과 캡처 포함');
              reqEl.value = lines.join('\\n');
              document.querySelector('[data-requirement-chip="A4 5장 이내"]').click();

              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(out.redirects, ['/?registered=1']);
            });
            """,
            extra_data={"rawNotice": raw_notice, "analyzeBody": analyze_api_body},
        )
        self.assertEqual(form_res["failed"], [], form_res["failed"])

        payload = [c["body"] for c in form_res["apiCalls"] if c["url"] == "/api/tasks"][0]
        self.assertEqual(payload["title"], "페이지 교체 알고리즘 시뮬레이터 (최종본)")
        self.assertEqual(payload["course_name"], "운영체제론")
        self.assertEqual(payload["due_date"], "2026-12-12 17:30")
        self.assertEqual(payload["status"], "in_progress")
        self.assertEqual(payload["raw_notice"], raw_notice)
        req_lines = payload["requirements"].split("\n")
        self.assertIn("파일명 규칙: 학번_이름_과제3.zip", req_lines)
        self.assertIn("테스트 케이스 실행 결과 캡처 포함", req_lines)
        self.assertIn("A4 5장 이내", req_lines)
        self.assertNotIn("추가 제출 금지: 마감 후 이메일 추가 제출 불가", req_lines)

        created = self.client.post("/api/tasks", json=payload).get_json()
        self._verify_saved_task_across_all_views(created, expected_due_display="12월 12일 (토) 17:30")

    def test_05_scenario_f_validation_api_errors_double_submit_and_data_preservation(self) -> None:
        """시나리오 F: 필수 누락, 잘못된 날짜, 저장 실패/네트워크 오류 시 입력 보존, 중복 제출 방지 및 재시도 성공 검증."""
        # 백엔드 API에서도 잘못된 날짜 / 필수 누락 시 400 차단 확인
        self.assertEqual(self.client.post("/api/tasks", json={"course_name": "CS101"}).status_code, 400)
        self.assertEqual(
            self.client.post("/api/tasks", json={"title": "잘못된 날짜 테스트", "due_date": "2026-02-30 18:00"}).status_code,
            400,
        )

        form_main = self._get_main_html("/tasks/new")
        res = _run_page_script(
            form_main,
            "task_form",
            """
            var mode = 'http500';
            var analyzeCalls = 0;
            var createCalls = 0;
            var releasePendingCreate = null;
            var releasePendingAnalyze = null;

            window.fetch = function (url, opts) {
              if (url === '/api/ai/analyze-notice') {
                analyzeCalls += 1;
                return new Promise(function (resolve) { releasePendingAnalyze = resolve; });
              }
              if (url === '/api/tasks') {
                createCalls += 1;
                var body = JSON.parse(opts.body);
                out.apiCalls.push(body);
                if (mode === 'http500') {
                  return Promise.resolve({
                    ok: false, status: 500,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return { error: '일시적 저장 오류' }; }
                  });
                }
                if (mode === 'network') {
                  return Promise.reject(new TypeError('Failed to fetch'));
                }
                if (mode === 'pending_then_ok') {
                  return new Promise(function (resolve) {
                    releasePendingCreate = function () {
                      resolve({
                        ok: true, status: 201,
                        headers: { get: function () { return 'application/json'; } },
                        json: async function () { return Object.assign({ id: 777 }, body); }
                      });
                    };
                  });
                }
              }
              throw new Error('Unexpected fetch: ' + url);
            };
            bootPageScript();

            await runStep('1_missing_title_blocked_client_side', function () {
              document.getElementById('raw_notice').value = '원본 공지 보존 테스트';
              document.getElementById('course_name').value = '보존과목';
              document.getElementById('requirements').value = 'PDF 제출';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));

              assertEq(createCalls, 0, '제목 누락 시 API 미호출');
              var titleErr = document.getElementById('title-error');
              assert(!titleErr.hidden && titleErr.textContent.indexOf('과제명') !== -1);
            });

            await runStep('2_invalid_date_or_missing_time_blocked_client_side', function () {
              document.getElementById('title').value = '예외 테스트 과제';
              document.getElementById('due_date').value = '2026-12-10';
              document.getElementById('due_time').value = '';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));

              assertEq(createCalls, 0, '마감 시간 누락 시 API 미호출');
              assert(!document.getElementById('due_time-error').hidden);

              // utils.validateTaskForm의 잘못된 날짜('2026-02-30') 검증 확인
              var invalidCheck = window.TaskPilot.utils.validateTaskForm({
                title: '유효성 검사',
                course_name: '',
                due_date: '2026-02-30',
                due_time: '18:00',
                status: 'todo',
                requirements: '',
                raw_notice: ''
              });
              assert(Boolean(invalidCheck.errors.due_date), '존재하지 않는 날짜 거부');
            });

            await runStep('3_analyze_pending_blocks_submit_and_preserves_warnings', async function () {
              document.getElementById('due_time').value = '21:00';
              document.getElementById('analyze-btn').click();
              assertEq(document.getElementById('submit-btn').disabled, true, 'AI 분석 중 등록 버튼 잠금');
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(createCalls, 0, '분석 진행 중 제출 차단');

              releasePendingAnalyze({
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () {
                  return {
                    success: true,
                    data: {
                      title: '예외 테스트 과제',
                      course_name: '보존과목',
                      due_date: '2026-12-10',
                      due_time: '21:00',
                      requirements: ['PDF 제출'],
                      uncertain_fields: ['유의사항 확인 필요']
                    }
                  };
                }
              });
              await tick();
              await tick();
              assertEq(document.getElementById('submit-btn').disabled, false);
              assert(!document.getElementById('analyze-feedback').hidden);
            });

            await runStep('4_api_500_and_network_error_preserve_inputs_then_double_click_prevented_on_retry', async function () {
              // HTTP 500 실패
              mode = 'http500';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              var banner = document.getElementById('form-error');
              assert(!banner.hidden && banner.textContent === '일시적 저장 오류', 'HTTP 500 오류 배너 표시');
              assertEq(document.getElementById('title').value, '예외 테스트 과제', '500 오류 후 제목 보존');
              assertEq(document.getElementById('course_name').value, '보존과목', '500 오류 후 과목 보존');
              assertEq(document.getElementById('raw_notice').value, '원본 공지 보존 테스트', '500 오류 후 원문 보존');
              assert(!document.getElementById('analyze-feedback').hidden, '500 오류 후 분석 경고 유지');
              assertEq(document.getElementById('submit-btn').disabled, false, '실패 후 재시도 가능');

              // 네트워크 오류 실패
              mode = 'network';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assert(!banner.hidden && banner.textContent.indexOf('네트워크 상태') !== -1, '네트워크 오류 배너 표시');
              assertEq(document.getElementById('requirements').value, 'PDF 제출', '네트워크 오류 후 요구사항 보존');
              assertEq(document.getElementById('submit-btn').disabled, false, '네트워크 오류 후 재시도 가능');

              // 재시도 + 연속 클릭 중복 제출 차단 검증
              mode = 'pending_then_ok';
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(createCalls, 3);
              assertEq(document.getElementById('submit-btn').disabled, true, '저장 중 버튼 비활성화');
              assertEq(document.getElementById('submit-btn').getAttribute('aria-busy'), 'true');
              assertEq(document.getElementById('submit-label').textContent, '등록 중...');

              // 두 번째, 세 번째 연속 클릭/제출 시도
              document.getElementById('submit-btn').click();
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(createCalls, 3, '저장 진행 중 중복 POST 요청 완전 차단');

              releasePendingCreate();
              await tick();
              await tick();
              assertEq(out.redirects, ['/?registered=1'], '재시도 완료 후 정상 이동');
            });
            """,
        )
        self.assertEqual(res["failed"], [], res["failed"])
        self.assertEqual(res["windowErrors"], [])
        self.assertEqual(res["unhandledRejections"], [])

        # 실제로 반환된 재시도 payload를 Flask API로 저장 시 DB 정상 생성 확인
        final_payload = res["apiCalls"][-1]
        save_resp = self.client.post("/api/tasks", json=final_payload)
        self.assertEqual(save_resp.status_code, 201)
        saved_row = db.get_task(save_resp.get_json()["id"])
        self.assertEqual(saved_row["title"], "예외 테스트 과제")
        self.assertEqual(saved_row["raw_notice"], "원본 공지 보존 테스트")

    def test_06_responsive_viewports_1440_768_390_create_form_ui(self) -> None:
        """데스크톱(1440x900), 태블릿(768x1024), 모바일(390x844) 환경에서 /tasks/new 폼·경고·오류 배너 레이아웃 검증."""
        full_html = self.client.get("/tasks/new").get_data(as_text=True)
        analysis_payload = {
            "title": "소켓 프로그래밍 과제 보고서",
            "course_name": None,
            "due_date": None,
            "due_time": None,
            "requirements": ["C 소스코드 제출", "PDF 보고서 첨부", "기한 이후 하루당 10% 감점"],
            "uncertain_fields": [
                "공지에 2건의 과제가 포함되어 있습니다. 두 번째 과제(2026-12-18)는 별도 등록해 주세요.",
                "제출 파일 최대 용량 확인 필요",
            ],
        }
        for width, height in ((1440, 900), (768, 1024), (390, 844)):
            with self.subTest(viewport=f"{width}x{height}"):
                m = _run_form_responsive_check(full_html, analysis_payload, width, height)
                self.assertTrue(m["noHorizontalOverflow"], m)
                self.assertTrue(m["controlsFit"], m)
                self.assertTrue(m["dueRowSeparated"], m)
                self.assertTrue(m["feedbackFits"], m)
                self.assertTrue(m["confirmBoxFits"], m)
                self.assertTrue(m["errorBannerFits"], m)
                self.assertTrue(m["statusFits"], m)
                self.assertTrue(m["hasPriorityHighlight"], m)


if __name__ == "__main__":
    unittest.main()
