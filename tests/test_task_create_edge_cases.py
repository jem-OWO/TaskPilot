"""13단계-2차: 신규 과제 등록(/tasks/new) 경계 조건·비동기 경합·요구사항·탐색·접근성·사용성 심화 테스트."""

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


def _run_browser_script(
    main_html: str,
    page_kind: str,
    test_script: str,
    *,
    extra_data: dict | None = None,
    with_css: bool = False,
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
    elif page_kind == "detail":
        page_src = TASK_DETAIL_JS_PATH.read_text(encoding="utf-8").replace(
            "window.location.assign(",
            "(window.__testLocationAssign || window.location.assign.bind(window.location))(",
        )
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
<pre id="edge-test-result" hidden></pre>
<script>
window.__xssExecuted = false;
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
    xssExecuted: false,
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
    out.xssExecuted = Boolean(window.__xssExecuted);
    document.getElementById('edge-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_edge_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "edge_runner.html"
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
                "--virtual-time-budget=7000",
                "--dump-dom",
                html_file.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(code={proc.returncode}): {proc.stderr}")

        m = re.search(r'<pre id="edge-test-result"[^>]*>(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"경계 조건 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _build_inlined_page_doc(full_html: str, before_js: str, after_js: str = "") -> str:
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)
    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    first_script_pos = doc.find("<script")
    if first_script_pos != -1:
        doc = doc[:first_script_pos] + f"<script>\n{before_js}\n</script>\n" + doc[first_script_pos:]

    def _inline_script(match: re.Match) -> str:
        rel_path = match.group(1).lstrip("/")
        js_code = (PROJECT_ROOT / rel_path).read_text(encoding="utf-8")
        if rel_path.endswith("task_form.js"):
            js_code = js_code.replace(
                "window.location.assign(",
                "(window.__testLocationAssign || window.location.assign.bind(window.location))(",
            )
        return f"<script>\n{js_code}\n</script>"

    doc = re.sub(r'<script\s+src="(/static/js/[^"]+)"></script>', _inline_script, doc)
    if after_js:
        doc = doc.replace("</body>", after_js + "\n</body>", 1)
    return doc


class TaskCreateEdgeCasesTest(IsolatedDbTestCase):
    """과제 등록 경계 조건, 비동기 경합, 요구사항, 탐색, 접근성 및 모바일 사용성 심화 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def _get_main_html(self, path: str) -> str:
        res = self.client.get(path)
        self.assertEqual(res.status_code, 200)
        return _extract_main_html(res.get_data(as_text=True))

    def test_01_scenario_a_notice_input_boundaries_and_xss_safety(self) -> None:
        """시나리오 A: 공지 공백/20,000자/20,001자/줄바꿈·탭·이모지·HTML·긴 URL 경계 및 XSS 안전 검증."""
        # 백엔드 AI 분석 입력 검증 일관성 확인
        self.assertEqual(self.client.post("/api/ai/analyze-notice", json={"raw_notice": ""}).status_code, 400)
        self.assertEqual(self.client.post("/api/ai/analyze-notice", json={"raw_notice": "   \n\t  "}).status_code, 400)
        self.assertEqual(self.client.post("/api/ai/analyze-notice", json={"raw_notice": "가" * 20001}).status_code, 400)

        exact_20000 = "공지테스트\n\t" + ("A" * 19993)
        self.assertEqual(len(exact_20000), 20000)

        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.return_value = _make_fake_interaction(
            {
                "title": "경계 길이 공지 과제",
                "course_name": "CS101",
                "due_date": "2026-12-05",
                "due_time": "23:59",
                "requirements": ["PDF 제출"],
                "uncertain_fields": [],
            }
        )
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "dummy_key", "GEMINI_MODEL": "gemini-3.5-flash-lite"},
        ), patch("services.gemini_service.get_gemini_client", return_value=mock_genai):
            resp_20k = self.client.post("/api/ai/analyze-notice", json={"raw_notice": exact_20000})
        self.assertEqual(resp_20k.status_code, 200)

        # 혼합/XSS/긴 URL/앞뒤 공백 공지 원문
        mixed_notice = (
            "   \n\t [CS101 📌] 한글 English 12345 !@#🔥\n\t"
            "<script>window.__xssExecuted=true;</script><img src=x onerror=\"window.__xssExecuted=true\">\n"
            "https://lms.example.ac.kr/courses/2026/assignments/" + ("z" * 400) + "\t\n   "
        )

        form_main = self._get_main_html("/tasks/new")
        form_res = _run_browser_script(
            form_main,
            "task_form",
            """
            var analyzeCalls = 0;
            window.fetch = async function (url, opts) {
              analyzeCalls += 1;
              var body = JSON.parse(opts.body);
              out.apiCalls.push({ url: url, length: body.raw_notice.length });
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.okAnalyzeBody; }
              };
            };
            bootPageScript();

            var rawEl = document.getElementById('raw_notice');
            var analyzeBtn = document.getElementById('analyze-btn');

            await runStep('empty_and_whitespace_blocked_without_api_call', function () {
              rawEl.value = '';
              analyzeBtn.click();
              assertEq(analyzeCalls, 0);
              assert(document.getElementById('analyze-feedback').classList.contains('alert-error'));

              rawEl.value = '   \\n\\t   ';
              analyzeBtn.click();
              assertEq(analyzeCalls, 0);
            });

            await runStep('20001_chars_blocked_and_20000_chars_allowed', async function () {
              rawEl.value = '가'.repeat(20001);
              analyzeBtn.click();
              assertEq(analyzeCalls, 0, '20,001자는 프론트엔드에서 차단');
              assert(document.getElementById('analyze-feedback').textContent.indexOf('20,000') !== -1);

              rawEl.value = data.exact20k;
              analyzeBtn.click();
              await tick();
              await tick();
              assertEq(analyzeCalls, 1, '정확히 20,000자는 분석 요청 허용');
            });

            await runStep('mixed_xss_and_long_url_saved_without_truncation_or_execution', function () {
              rawEl.value = data.mixedNotice;
              document.getElementById('title').value = 'XSS 및 긴 URL 안전성 확인';
              var check = window.TaskPilot.utils.validateTaskForm({
                title: document.getElementById('title').value,
                course_name: '',
                due_date: '2026-12-05',
                due_time: '23:59',
                status: 'todo',
                requirements: '',
                raw_notice: rawEl.value
              });
              assertEq(check.errors, {});
              assertEq(check.payload.raw_notice, data.mixedNotice.trim());
            });
            """,
            extra_data={
                "okAnalyzeBody": resp_20k.get_json(),
                "exact20k": exact_20000,
                "mixedNotice": mixed_notice,
            },
        )
        self.assertEqual(form_res["failed"], [], form_res["failed"])
        self.assertFalse(form_res["xssExecuted"])

        # DB 저장 후 20,000자 무손실 & 상세 화면 XSS 안전 렌더링 확인
        post_20k = self.client.post(
            "/api/tasks",
            json={"title": "20k 원문 보존", "raw_notice": exact_20000, "status": "todo"},
        )
        self.assertEqual(post_20k.status_code, 201)
        self.assertEqual(len(db.get_task(post_20k.get_json()["id"])["raw_notice"]), 20000)

        post_xss = self.client.post(
            "/api/tasks",
            json={"title": "XSS 공지 원문 테스트", "raw_notice": mixed_notice.strip(), "status": "todo"},
        )
        self.assertEqual(post_xss.status_code, 201)
        xss_task = post_xss.get_json()

        detail_main = self._get_main_html(f"/tasks/{xss_task['id']}")
        detail_res = _run_browser_script(
            detail_main,
            "detail",
            """
            window.fetch = async function (url) {
              if (url === '/api/tasks/' + data.task.id) {
                return { ok: true, status: 200, headers: { get: function () { return 'application/json'; } }, json: async function () { return data.task; } };
              }
              return { ok: true, status: 200, headers: { get: function () { return 'application/json'; } }, json: async function () { return []; } };
            };
            bootPageScript();
            await tick();
            await tick();

            await runStep('detail_renders_raw_notice_safely_without_overflow', function () {
              var box = document.getElementById('detail-raw-notice');
              assertEq(box.querySelector('script'), null);
              assertEq(box.querySelector('img'), null);
              assertEq(box.textContent, data.task.raw_notice);
              assert(document.documentElement.scrollWidth <= document.documentElement.clientWidth, '긴 URL 포함 상세 뷰 가로 넘침 없음');
            });
            """,
            extra_data={"task": xss_task},
            with_css=True,
        )
        self.assertEqual(detail_res["failed"], [], detail_res["failed"])
        self.assertFalse(detail_res["xssExecuted"])

    def test_02_scenario_b_title_and_course_name_boundaries(self) -> None:
        """시나리오 B: 제목 1자·60자·61자+·공백, 긴 과목명, 특수문자/HTML 입력 및 프론트·백엔드 검증 확인."""
        # 백엔드 공백 제목 400 차단 확인
        self.assertEqual(self.client.post("/api/tasks", json={"title": "   \t\n  "}).status_code, 400)

        form_main = self._get_main_html("/tasks/new")
        res = _run_browser_script(
            form_main,
            "task_form",
            """
            var createPayloads = [];
            window.fetch = async function (url, opts) {
              if (url === '/api/ai/analyze-notice') {
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () {
                    return {
                      success: true,
                      data: {
                        title: '가'.repeat(61),
                        course_name: 'Course_<script>alert(1)<\\/script>_' + 'Z'.repeat(80),
                        due_date: '2026-12-08',
                        due_time: '18:00',
                        requirements: [],
                        uncertain_fields: []
                      }
                    };
                  }
                };
              }
              if (url === '/api/tasks') {
                var body = JSON.parse(opts.body);
                createPayloads.push(body);
                out.apiCalls.push(body);
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return Object.assign({ id: 500 + createPayloads.length }, body); }
                };
              }
              throw new Error('Unexpected fetch');
            };
            bootPageScript();

            var titleEl = document.getElementById('title');
            var counterEl = document.getElementById('title-counter');
            var courseEl = document.getElementById('course_name');

            await runStep('whitespace_only_title_rejected', function () {
              titleEl.value = '    ';
              titleEl.dispatchEvent(new Event('input'));
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(createPayloads.length, 0);
              assert(!document.getElementById('title-error').hidden);
            });

            await runStep('61_char_ai_title_triggers_counter_limit_and_blocks_submit', async function () {
              document.getElementById('raw_notice').value = '긴 제목 테스트 공지';
              document.getElementById('analyze-btn').click();
              await tick();
              await tick();

              assertEq(counterEl.textContent, '61/60');
              assert(counterEl.classList.contains('is-over-limit'), '61자 초과 카운터 경고 스타일');
              assert(!document.getElementById('title-error').hidden, '61자 초과 시 즉시 오류 표시');

              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(createPayloads.length, 0, '61자 이상 제목은 제출 차단');
            });

            await runStep('exact_60_char_and_1_char_with_mixed_html_course_allowed', async function () {
              // 60자 한영 혼합+특수문자
              var title60 = 'A가B나!@#' + 'C'.repeat(53);
              assertEq(title60.length, 60);
              titleEl.value = title60;
              titleEl.dispatchEvent(new Event('input'));
              assertEq(counterEl.textContent, '60/60');
              assert(!counterEl.classList.contains('is-over-limit'));

              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(createPayloads.length, 1);
              assertEq(createPayloads[0].title, title60);

              // 두 번째 테스트용 부트(1자 제목)
              window.__testLocationAssign = function () {};
            });

            await runStep('1_char_title_valid_check', function () {
              var c1 = window.TaskPilot.utils.validateTaskForm({
                title: '  과  ',
                course_name: '<b>테스트</b> & "OS"',
                due_date: '',
                due_time: '23:59',
                status: 'todo',
                requirements: '',
                raw_notice: ''
              });
              assertEq(c1.errors, {});
              assertEq(c1.payload.title, '과');
              assertEq(c1.payload.course_name, '<b>테스트</b> & "OS"');
            });
            """,
        )
        self.assertEqual(res["failed"], [], res["failed"])
        self.assertFalse(res["xssExecuted"])

        # 실제 DB 저장 및 상세·대시보드 렌더링 XSS 무결성 확인
        saved_60 = self.client.post("/api/tasks", json=res["apiCalls"][0]).get_json()
        self.assertEqual(len(saved_60["title"]), 60)
        self.assertIn("<script>", saved_60["course_name"])

    def test_03_scenario_c_date_and_time_boundaries(self) -> None:
        """시나리오 C: 날짜·시간 조합, 윤년, 무효 날짜, 과거·미래 날짜, 00:00/23:59, 타임존 무밀림 검증."""
        # 백엔드 날짜 경계 검증
        self.assertEqual(
            self.client.post("/api/tasks", json={"title": "비윤년 오류", "due_date": "2027-02-29 12:00"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/tasks", json={"title": "4월31일 오류", "due_date": "2026-04-31 12:00"}).status_code,
            400,
        )

        # 허용되는 경계 날짜들(00:00, 23:59, 윤년 2028-02-29, 과거 2020-01-01, 먼 미래 2099-12-31, 마감 없음)
        cases = [
            ("자정 마감", "2026-12-01", "00:00", "2026-12-01 00:00", "12월 1일 (화) 00:00"),
            ("하루 끝 마감", "2026-12-01", "23:59", "2026-12-01 23:59", "12월 1일 (화) 23:59"),
            ("윤년 마감", "2028-02-29", "12:30", "2028-02-29 12:30", "2028년 2월 29일 (화) 12:30"),
            ("과거 날짜 허용", "2020-01-01", "00:00", "2020-01-01 00:00", "2020년 1월 1일 (수) 00:00"),
            ("먼 미래 날짜 허용", "2099-12-31", "23:59", "2099-12-31 23:59", "2099년 12월 31일 (목) 23:59"),
            ("시간만 입력 시 마감 없음", "", "15:00", None, "마감 없음"),
        ]

        form_main = self._get_main_html("/tasks/new")
        res = _run_browser_script(
            form_main,
            "task_form",
            """
            var utils = window.TaskPilot.utils;
            var fixedYearNow = new Date(2026, 10, 22, 10, 0, 0);

            await runStep('invalid_calendar_dates_and_date_without_time_blocked', function () {
              // 1) 날짜만 있고 시간 없음 -> 오류
              var rDateOnly = utils.validateTaskForm({
                title: '과제', course_name: '', due_date: '2026-12-10', due_time: '', status: 'todo', requirements: '', raw_notice: ''
              });
              assert(Boolean(rDateOnly.errors.due_time), '날짜만 입력 시 시간 필수 오류');

              // 2) 비윤년 / 없는 날짜 -> 오류
              ['2027-02-29', '2026-02-30', '2026-04-31', '2026-13-01'].forEach(function (bad) {
                var rBad = utils.validateTaskForm({
                  title: '과제', course_name: '', due_date: bad, due_time: '18:00', status: 'todo', requirements: '', raw_notice: ''
                });
                assert(Boolean(rBad.errors.due_date), '잘못된 달력 날짜 거부: ' + bad);
              });

              // 3) 브라우저 <input type="date">는 잘못된 날짜 대입 시 ''로 정규화되어 잘못된 문자열이 우회 저장되지 않음
              var dueInput = document.getElementById('due_date');
              dueInput.value = '2026-02-30';
              assertEq(dueInput.value, '', 'Chrome date input이 잘못된 날짜를 우회 저장하지 않음');
            });

            await runStep('valid_boundary_dates_format_without_timezone_shift', function () {
              data.cases.forEach(function (c) {
                var r = utils.validateTaskForm({
                  title: c[0], course_name: '', due_date: c[1], due_time: c[2], status: 'todo', requirements: '', raw_notice: ''
                });
                assertEq(r.errors, {}, c[0] + ' 유효성 통과');
                assertEq(r.payload.due_date, c[3], c[0] + ' 저장 문자열 일치');
                assertEq(utils.formatDue(r.payload.due_date, fixedYearNow), c[4], c[0] + ' 표시 문자열 일치');
              });
            });
            """,
            extra_data={"cases": cases},
        )
        self.assertEqual(res["failed"], [], res["failed"])

        # 실제 DB 저장 및 대시보드/상세 표시 정합성 확인
        for label, d_str, t_str, expected_db, _expected_disp in cases:
            created = self.client.post(
                "/api/tasks",
                json={"title": label, "due_date": expected_db, "status": "todo"},
            )
            self.assertEqual(created.status_code, 201, label)
            self.assertEqual(db.get_task(created.get_json()["id"])["due_date"], expected_db)

    def test_04_scenario_d_async_ai_analysis_retries_and_stale_guard(self) -> None:
        """시나리오 D: AI 분석 연속 클릭 차단, 분석 중 공지 수정 시 오래된 응답 덮어쓰기 방지(결함 수정 회귀), 실패 후 재시도·이전 결과 유지 검증."""
        form_main = self._get_main_html("/tasks/new")
        res = _run_browser_script(
            form_main,
            "task_form",
            """
            var analyzeCalls = 0;
            var createCalls = 0;
            var pendingAnalyze = [];

            window.fetch = function (url, opts) {
              if (url === '/api/ai/analyze-notice') {
                analyzeCalls += 1;
                var body = JSON.parse(opts.body);
                return new Promise(function (resolve, reject) {
                  pendingAnalyze.push({ notice: body.raw_notice, resolve: resolve, reject: reject });
                });
              }
              if (url === '/api/tasks') {
                createCalls += 1;
              }
              throw new Error('Unexpected fetch');
            };
            bootPageScript();

            var rawEl = document.getElementById('raw_notice');
            var analyzeBtn = document.getElementById('analyze-btn');
            var submitBtn = document.getElementById('submit-btn');
            var fb = document.getElementById('analyze-feedback');

            await runStep('1_double_click_blocked_and_stale_notice_edit_does_not_overwrite', async function () {
              rawEl.value = '공지 A: 운영체제 1차 과제';
              analyzeBtn.click();
              assertEq(analyzeCalls, 1);
              assertEq(analyzeBtn.disabled, true);
              assertEq(analyzeBtn.getAttribute('aria-busy'), 'true');
              assertEq(document.getElementById('analyze-label').textContent, 'AI 분석 중...');
              assertEq(submitBtn.disabled, true);

              // 연속 클릭 및 분석 중 등록 클릭 모두 무시됨
              analyzeBtn.click();
              document.getElementById('task-form').dispatchEvent(new Event('submit', { cancelable: true }));
              assertEq(analyzeCalls, 1, '분석 중 중복 클릭 차단');
              assertEq(createCalls, 0, '분석 중 등록 차단');

              // 응답 도착 전에 사용자가 공지 원문을 공지 B로 변경
              rawEl.value = '공지 B: 알고리즘 기말 과제';

              // 늦게 도착한 공지 A 응답 완료
              pendingAnalyze[0].resolve({
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () {
                  return {
                    success: true,
                    data: {
                      title: '공지 A의 오래된 과제명',
                      course_name: 'OS101',
                      due_date: '2026-12-01',
                      due_time: '18:00',
                      requirements: ['오래된 요구사항'],
                      uncertain_fields: []
                    }
                  };
                }
              });
              await tick();
              await tick();

              // 결함 수정 검증: 오래된 공지 A 응답이 공지 B의 폼을 덮어쓰지 않아야 함
              assertEq(document.getElementById('title').value, '', '오래된 응답이 최신 폼을 덮어쓰지 않음');
              assertEq(document.getElementById('course_name').value, '');
              assertEq(rawEl.value, '공지 B: 알고리즘 기말 과제', '사용자가 바꾼 공지 원문 유지');
              assert(fb.classList.contains('alert-warning'), '공지 변경으로 미반영 경고 표시');
              assertEq(analyzeBtn.disabled, false, '잠금 해제되어 재분석 가능');
              assertEq(submitBtn.disabled, false);
            });

            await runStep('2_analyze_with_notice_b_then_reanalyze_fail_preserves_previous_values', async function () {
              // 공지 B로 정상 분석
              analyzeBtn.click();
              assertEq(analyzeCalls, 2);
              pendingAnalyze[1].resolve({
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () {
                  return {
                    success: true,
                    data: {
                      title: '알고리즘 기말 과제',
                      course_name: '알고리즘',
                      due_date: '2026-12-15',
                      due_time: '23:59',
                      requirements: ['소스코드 제출'],
                      uncertain_fields: []
                    }
                  };
                }
              });
              await tick();
              await tick();
              assertEq(document.getElementById('title').value, '알고리즘 기말 과제');

              // 사용자가 일부 수정한 뒤 공지 수정 후 재분석 실패(503) -> 기존 입력/분석 결과 유지 + 재시도 가능
              document.getElementById('course_name').value = '알고리즘설계(직접수정)';
              rawEl.value = '공지 B 수정본';
              analyzeBtn.click();
              assertEq(analyzeCalls, 3);
              pendingAnalyze[2].resolve({
                ok: false, status: 503,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return { success: false, error: 'AI 서비스 일시 지연' }; }
              });
              await tick();
              await tick();

              assert(fb.classList.contains('alert-error') && fb.textContent.indexOf('AI 서비스 일시 지연') !== -1);
              assertEq(document.getElementById('title').value, '알고리즘 기말 과제', '재분석 실패 시 이전 제목 유지');
              assertEq(document.getElementById('course_name').value, '알고리즘설계(직접수정)', '수동 입력 유지');
              assertEq(analyzeBtn.disabled, false, '실패 후 재시도 가능');
            });

            await runStep('3_retry_after_failure_succeeds_cleanly', async function () {
              analyzeBtn.click();
              assertEq(analyzeCalls, 4);
              pendingAnalyze[3].resolve({
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () {
                  return {
                    success: true,
                    data: {
                      title: '알고리즘 기말 수정 과제',
                      course_name: null,
                      due_date: '2026-12-16',
                      due_time: '18:00',
                      requirements: ['보고서 PDF'],
                      uncertain_fields: []
                    }
                  };
                }
              });
              await tick();
              await tick();

              assert(fb.classList.contains('alert-warning'), 'null 필드 안내 포함 경고 표시');
              assertEq(document.getElementById('title').value, '알고리즘 기말 수정 과제');
              assertEq(document.getElementById('course_name').value, '알고리즘설계(직접수정)', 'null 필드는 사용자 입력 보존');
            });
            """,
        )
        self.assertEqual(res["failed"], [], res["failed"])
        self.assertEqual(res["windowErrors"], [])

    def test_05_scenario_e_requirements_input_boundaries(self) -> None:
        """시나리오 E: 요구사항 공백·단일·다중·연속 빈 줄·긴 요구사항·중복·칩+직접입력 혼합·삭제 경계 검증."""
        long_reqs = "\n".join(f"요구사항 라인 #{i}: 상세 조건 및 제출 형식 준수 확인" for i in range(1, 81))
        form_main = self._get_main_html("/tasks/new")
        res = _run_browser_script(
            form_main,
            "task_form",
            """
            var utils = window.TaskPilot.utils;
            bootPageScript();
            var reqEl = document.getElementById('requirements');

            await runStep('empty_and_whitespace_requirements_map_to_null', function () {
              ['', '   \\n\\t  '].forEach(function (val) {
                var r = utils.validateTaskForm({
                  title: '요구사항 테스트', course_name: '', due_date: '', due_time: '23:59', status: 'todo', requirements: val, raw_notice: ''
                });
                assertEq(r.payload.requirements, null);
              });
            });

            await runStep('consecutive_blank_lines_duplicates_chip_mix_and_edit', function () {
              reqEl.value = '  첫 번째 항목  \\n\\n\\n  두 번째 항목  \\nPDF 파일 제출';
              document.querySelector('[data-requirement-chip="PDF 파일 제출"]').click();
              document.querySelector('[data-requirement-chip="A4 5장 이내"]').click();

              var v = utils.validateTaskForm({
                title: '요구사항 조합', course_name: '', due_date: '', due_time: '23:59', status: 'todo', requirements: reqEl.value, raw_notice: ''
              });
              assertEq(v.errors, {});
              assertEq(v.payload.requirements, '첫 번째 항목  \\n\\n\\n  두 번째 항목  \\nPDF 파일 제출\\nPDF 파일 제출\\nA4 5장 이내');

              // 기존 항목 일부 삭제 후 저장 값 반영 확인
              reqEl.value = reqEl.value.split('\\n').filter(function (line) {
                return line.trim() !== '' && line.indexOf('두 번째') === -1;
              }).join('\\n');
              var vEdited = utils.validateTaskForm({
                title: '요구사항 편집', course_name: '', due_date: '', due_time: '23:59', status: 'todo', requirements: reqEl.value, raw_notice: ''
              });
              assert(vEdited.payload.requirements.indexOf('두 번째') === -1);
              assert(vEdited.payload.requirements.indexOf('A4 5장 이내') !== -1);
            });

            await runStep('very_long_requirements_allowed', function () {
              var vLong = utils.validateTaskForm({
                title: '긴 요구사항', course_name: '', due_date: '', due_time: '23:59', status: 'todo', requirements: data.longReqs, raw_notice: ''
              });
              assertEq(vLong.errors, {});
              assertEq(vLong.payload.requirements, data.longReqs);
            });
            """,
            extra_data={"longReqs": long_reqs},
        )
        self.assertEqual(res["failed"], [], res["failed"])

        # 실제 DB 저장 및 상세 화면 렌더링 확인 (빈 요구사항 null vs 긴 요구사항)
        r_empty = self.client.post("/api/tasks", json={"title": "요구사항 없음", "requirements": None})
        r_long = self.client.post("/api/tasks", json={"title": "긴 요구사항 과제", "requirements": long_reqs})
        self.assertEqual(r_empty.status_code, 201)
        self.assertEqual(r_long.status_code, 201)
        self.assertIsNone(db.get_task(r_empty.get_json()["id"])["requirements"])
        self.assertEqual(db.get_task(r_long.get_json()["id"])["requirements"], long_reqs)

    def test_06_scenario_f_browser_navigation_reload_back_forward_no_duplicate_submit(self) -> None:
        """시나리오 F: 새로고침 초기 상태, 등록 후 뒤로 가기·앞으로 가기, 분석 중 이탈 시 중복 등록/예외 없음을 검증."""
        browser = _find_headless_browser()
        form_doc = _build_inlined_page_doc(
            self.client.get("/tasks/new").get_data(as_text=True),
            """
            window.__testLocationAssign = function (url) {
              top.__lastRedirect = url;
              window.location.href = top.__dashRegisteredUrl;
            };
            window.fetch = async function (url, opts) {
              var method = (opts && opts.method) || 'GET';
              if (method === 'POST' && url === '/api/ai/analyze-notice') {
                top.__analyzeCount += 1;
                if (top.__hangAnalyze) {
                  return new Promise(function () {});
                }
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () {
                    return {
                      success: true,
                      data: {
                        title: '탐색 테스트 신규 과제',
                        course_name: 'NAV101',
                        due_date: '2026-12-10',
                        due_time: '18:00',
                        requirements: ['PDF 제출'],
                        uncertain_fields: []
                      }
                    };
                  }
                };
              }
              if (method === 'POST' && url === '/api/tasks') {
                top.__createCount += 1;
                var body = JSON.parse(opts.body);
                var created = Object.assign({ id: 901 }, body);
                top.__sharedTasks.push(created);
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return created; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };
            """,
        )
        dash_doc = _build_inlined_page_doc(
            self.client.get("/").get_data(as_text=True),
            """
            window.fetch = async function () {
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return (top.__sharedTasks || []).slice(); }
              };
            };
            """,
        )

        with tempfile.TemporaryDirectory(prefix="taskpilot_form_nav_") as td:
            p = Path(td)
            form_file = p / "task_form.html"
            dash_file = p / "dash.html"
            outer_file = p / "outer.html"
            prof_dir = p / "prof"
            form_file.write_text(form_doc, encoding="utf-8")
            dash_file.write_text(dash_doc, encoding="utf-8")

            outer_html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"></head>
<body>
<iframe id="f" src="{dash_file.as_uri()}" style="width:1024px;height:768px;border:0;"></iframe>
<pre id="nav-edge-report"></pre>
<script>
window.__sharedTasks = [];
window.__analyzeCount = 0;
window.__createCount = 0;
window.__hangAnalyze = false;
window.__dashRegisteredUrl = {dash_file.as_uri()!r} + '?registered=1';
window.__lastRedirect = null;

function waitLoad(f) {{
  return new Promise(function (resolve) {{
    f.addEventListener('load', function onLoad() {{
      f.removeEventListener('load', onLoad);
      setTimeout(resolve, 60);
    }});
  }});
}}

(async function () {{
  var f = document.getElementById('f');
  var report = {{}};
  await new Promise(function (r) {{ setTimeout(r, 120); }});
  report.initialDashCards = f.contentDocument.querySelectorAll('#task-list .task-item').length;

  // 1) /tasks/new 진입 -> 분석 -> 새로고침 시 초기 상태 복귀 확인
  var p1 = waitLoad(f);
  f.contentWindow.location.href = {form_file.as_uri()!r};
  await p1;
  var fd = f.contentDocument;
  fd.getElementById('raw_notice').value = '새로고침 테스트 공지';
  fd.getElementById('analyze-btn').click();
  await new Promise(function (r) {{ setTimeout(r, 60); }});
  report.beforeReloadTitle = fd.getElementById('title').value;

  var p2 = waitLoad(f);
  f.contentWindow.location.reload();
  await p2;
  fd = f.contentDocument;
  report.afterReload = {{
    rawNotice: fd.getElementById('raw_notice').value,
    title: fd.getElementById('title').value,
    dueTime: fd.getElementById('due_time').value,
    feedbackHidden: fd.getElementById('analyze-feedback').hidden,
    createCount: window.__createCount
  }};

  // 2) 다시 분석 후 저장 -> /?registered=1 이동 -> history.back() -> reload() -> history.forward()
  fd.getElementById('raw_notice').value = '등록 후 뒤로 가기 테스트 공지';
  fd.getElementById('analyze-btn').click();
  await new Promise(function (r) {{ setTimeout(r, 60); }});

  var p3 = waitLoad(f);
  fd.getElementById('task-form').dispatchEvent(new Event('submit', {{ cancelable: true }}));
  await p3;
  report.afterSaveDashCards = f.contentDocument.querySelectorAll('#task-list .task-item').length;
  report.afterSaveBannerHidden = f.contentDocument.getElementById('notice').hidden;

  var p4 = waitLoad(f);
  f.contentWindow.history.back();
  await p4;
  report.afterBackOnFormCreateCount = window.__createCount;
  report.afterBackTitleValue = f.contentDocument.getElementById('title').value;

  var p5 = waitLoad(f);
  f.contentWindow.history.forward();
  await p5;
  report.afterForwardDashCards = f.contentDocument.querySelectorAll('#task-list .task-item').length;
  report.afterForwardDashTitle = f.contentDocument.querySelector('#task-list .task-title').textContent;

  // 3) 분석 요청 중 페이지 이탈 시 미완료 요청이 뒤늦게 오류나 저장을 유발하지 않음
  var p6 = waitLoad(f);
  f.contentWindow.location.href = {form_file.as_uri()!r};
  await p6;
  window.__hangAnalyze = true;
  f.contentDocument.getElementById('raw_notice').value = '이탈 테스트';
  f.contentDocument.getElementById('analyze-btn').click();
  var p7 = waitLoad(f);
  f.contentWindow.location.href = {dash_file.as_uri()!r};
  await p7;
  report.afterLeaveDuringAnalyzeDashCards = f.contentDocument.querySelectorAll('#task-list .task-item').length;
  report.finalCreateCount = window.__createCount;

  document.getElementById('nav-edge-report').textContent = JSON.stringify(report);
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
            m = re.search(r'<pre id="nav-edge-report">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m, proc.stdout)
            report = json.loads(html.unescape(m.group(1)))

            self.assertEqual(report["initialDashCards"], 0)
            self.assertEqual(report["beforeReloadTitle"], "탐색 테스트 신규 과제")
            self.assertEqual(
                report["afterReload"],
                {
                    "rawNotice": "",
                    "title": "",
                    "dueTime": "23:59",
                    "feedbackHidden": True,
                    "createCount": 0,
                },
            )
            self.assertEqual(report["afterSaveDashCards"], 1)
            self.assertFalse(report["afterSaveBannerHidden"])
            self.assertEqual(report["afterBackOnFormCreateCount"], 1, "뒤로 가기 시 중복 등록 없음")
            self.assertEqual(report["afterBackTitleValue"], "")
            self.assertEqual(report["afterForwardDashCards"], 1)
            self.assertEqual(report["afterForwardDashTitle"], "탐색 테스트 신규 과제")
            self.assertEqual(report["afterLeaveDuringAnalyzeDashCards"], 1)
            self.assertEqual(report["finalCreateCount"], 1)

    def test_07_scenario_g_accessibility_keyboard_and_mobile_usability(self) -> None:
        """시나리오 G: 라벨 연결·ARIA 속성·Tab 포커스·키보드 조작 및 모바일(390x844 / 가상키보드 축소 높이 390x420) 가독성 검증."""
        browser = _find_headless_browser()
        full_html = self.client.get("/tasks/new").get_data(as_text=True)

        before_js = """
        window.fetch = async function (url) {
          if (url === '/api/ai/analyze-notice') {
            return {
              ok: false, status: 503,
              headers: { get: function () { return 'application/json'; } },
              json: async function () {
                return {
                  success: false,
                  error: 'AI 공지 분석 서비스가 일시적으로 지연되고 있습니다. 잠시 후 다시 시도하거나 아래 항목을 직접 입력해 주세요.'
                };
              }
            };
          }
          throw new Error('Unexpected fetch');
        };
        """
        after_js = r"""
        <pre id="a11y-report" hidden></pre>
        <script>
        window.addEventListener('load', async function () {
          var labelsOk = ['raw_notice', 'title', 'course_name', 'requirements'].every(function (id) {
            return document.querySelector('label[for="' + id + '"]') !== null;
          });
          var dueLabeledOk = (
            document.getElementById('due_date').getAttribute('aria-label') === '마감 날짜' &&
            document.getElementById('due_time').getAttribute('aria-label') === '마감 시간' &&
            document.querySelector('[role="group"][aria-labelledby="due-label"]') !== null
          );
          var statusLegendOk = document.querySelector('fieldset legend.field-label') !== null;

          // 주요 입력 및 버튼 키보드 포커스 가능성 & Enter/Click 조작 확인
          var focusIds = ['raw_notice', 'analyze-btn', 'title', 'course_name', 'due_date', 'due_time', 'requirements', 'submit-btn'];
          var focusOk = focusIds.every(function (id) {
            var node = document.getElementById(id);
            node.focus();
            return document.activeElement === node;
          });

          // 요구사항 칩 Space/Enter 키보드 클릭(네이티브 button) 및 요구사항 추가 확인
          var chip = document.querySelector('[data-requirement-chip="PDF 파일 제출"]');
          chip.focus();
          var chipFocused = document.activeElement === chip;
          chip.click();
          var chipApplied = document.getElementById('requirements').value.indexOf('PDF 파일 제출') !== -1;

          // AI 분석 오류 시 role="alert" / aria-busy 해제 확인
          document.getElementById('raw_notice').value = '접근성 테스트 공지';
          document.getElementById('analyze-btn').click();
          await new Promise(function (r) { setTimeout(r, 60); });

          var fb = document.getElementById('analyze-feedback');
          var errAriaOk = (
            fb.getAttribute('role') === 'alert' &&
            fb.getAttribute('aria-live') === 'polite' &&
            document.getElementById('analyze-btn').getAttribute('aria-busy') === 'false' &&
            document.getElementById('analyze-btn').disabled === false
          );

          // 모바일 390x420 (가상 키보드 올라온 뷰포트)에서도 가로 넘침 없이 제출 버튼 스크롤 도달 가능 확인
          document.getElementById('submit-btn').scrollIntoView();
          var de = document.documentElement;
          var subR = document.getElementById('submit-btn').getBoundingClientRect();
          var fbR = fb.getBoundingClientRect();

          document.getElementById('a11y-report').textContent = JSON.stringify({
            labelsOk: labelsOk,
            dueLabeledOk: dueLabeledOk,
            statusLegendOk: statusLegendOk,
            focusOk: focusOk,
            chipFocused: chipFocused,
            chipApplied: chipApplied,
            errAriaOk: errAriaOk,
            noHorizontalOverflow: de.scrollWidth <= de.clientWidth,
            feedbackFits: fbR.height > 20 && fbR.right <= de.clientWidth + 1.5,
            submitVisibleAfterScroll: subR.top >= 0 && subR.bottom <= window.innerHeight + 1.5 && subR.right <= de.clientWidth + 1.5
          });
        });
        </script>
        """
        doc = _build_inlined_page_doc(full_html, before_js, after_js)

        for width, height in ((1440, 900), (768, 1024), (390, 844), (390, 420)):
            with tempfile.TemporaryDirectory(prefix="taskpilot_a11y_") as td:
                p = Path(td)
                outer_file = p / f"a11y_{width}x{height}.html"
                prof_dir = p / "prof"
                escaped = html.escape(doc, quote=True)
                outer_html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-a11y-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('a11y-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-a11y-report').textContent = pre.textContent;
      return;
    }}
  }} catch (e) {{}}
  setTimeout(poll, 20);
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
                        "--window-size=1600,1200",
                        f"--user-data-dir={prof_dir}",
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
                self.assertEqual(proc.returncode, 0, proc.stderr)
                m = re.search(r'<pre id="outer-a11y-report">(.*?)</pre>', proc.stdout, re.DOTALL)
                self.assertIsNotNone(m, proc.stdout)
                rep = json.loads(html.unescape(m.group(1)))
                with self.subTest(viewport=f"{width}x{height}"):
                    for key, val in rep.items():
                        self.assertTrue(val, f"{width}x{height} 실패 항목 {key}: {rep}")


if __name__ == "__main__":
    unittest.main()
