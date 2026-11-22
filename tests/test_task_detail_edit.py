"""과제 상세 페이지(/tasks/<id>) 수정 모드 진입·저장·취소·검증·보안·반응형 UI 테스트."""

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
        raise AssertionError("렌더링된 상세 HTML에서 <main> 영역을 찾지 못했습니다.")
    return m.group(0)


def _run_detail_edit_browser_test(
    main_html: str,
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
<pre id="detail-edit-test-result"></pre>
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
    document.getElementById('detail-edit-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_edit_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "detail_edit_runner.html"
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

        m = re.search(r'<pre id="detail-edit-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"상세 수정 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_detail_edit_viewport_layout(
    rendered_full_html: str,
    task_data: dict,
    width: int,
    height: int,
) -> dict:
    """실제 CSS 4종이 적용된 task_detail 전체 HTML을 지정 뷰포트(iframe)에서 실행해 레이아웃을 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    task_json = json.dumps(task_data, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    var TASK_DATA = {task_json};
    window.fetch = async function (url) {{
      if (url === '/api/tasks/' + TASK_DATA.id) {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return TASK_DATA; }}
        }};
      }}
      if (url === '/api/tasks/' + TASK_DATA.id + '/checklists') {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return []; }}
        }};
      }}
      throw new Error('Unexpected fetch: ' + url);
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
    <pre id="layout-report" hidden></pre>
    <script>
    (function () {
      function tick(ms) { return new Promise(function (r) { setTimeout(r, ms || 35); }); }
      window.addEventListener('load', async function () {
        await tick(50);
        document.getElementById('edit-open-btn').click();
        await tick(30);

        var docEl = document.documentElement;
        var formEl = document.getElementById('detail-edit-form');
        var cardEl = formEl.querySelector('.form-card');
        var cardRect = cardEl.getBoundingClientRect();
        var inputIds = ['edit-title', 'edit-course_name', 'edit-due_date', 'edit-due_time', 'edit-requirements'];
        var inputsInsideCard = inputIds.every(function (id) {
          var r = document.getElementById(id).getBoundingClientRect();
          return r.width > 40 && r.left >= cardRect.left - 1 && r.right <= cardRect.right + 1.5;
        });
        var cancelRect = document.getElementById('edit-cancel-btn').getBoundingClientRect();
        var submitRect = document.getElementById('edit-submit-btn').getBoundingClientRect();

        document.getElementById('layout-report').textContent = JSON.stringify({
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          noHorizontalScroll: docEl.scrollWidth <= docEl.clientWidth,
          editFormVisible: !formEl.hidden,
          viewHidden: document.getElementById('detail-content').hidden,
          inputsInsideCard: inputsInsideCard,
          buttonsInsideViewport: (
            cancelRect.left >= 0 && cancelRect.right <= docEl.clientWidth + 1.5 &&
            submitRect.left >= 0 && submitRect.right <= docEl.clientWidth + 1.5
          )
        });
      });
    })();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-layout-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('layout-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-layout-report').textContent = pre.textContent;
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
        m = re.search(r'<pre id="outer-layout-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"레이아웃 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskDetailEditTest(IsolatedDbTestCase):
    """과제 상세 페이지 수정 기능 종합 테스트."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.task_id = db.create_task(
            title="데이터베이스 설계 과제",
            course_name="DB101",
            due_date="2026-12-01 18:30",
            requirements="ERD PDF 제출",
            raw_notice="DB 공지 원문 보존 확인용",
            status="in_progress",
        )
        self.task = db.get_task(self.task_id)

    def test_01_view_enter_edit_populate_and_cancel_restore(self) -> None:
        """조회 표시, 수정 모드 전환 시 기존 값 채움(null 포함), 취소 시 변경 폐기·복원 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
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
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('initial_view_mode_displays_task_data', function () {
          assert(!document.getElementById('detail-content').hidden, '보기 모드 표시');
          assert(document.getElementById('detail-edit-form').hidden, '초기 수정 폼 숨김');
          assertEq(document.getElementById('detail-title').textContent, '데이터베이스 설계 과제');
          assertEq(document.getElementById('detail-course').textContent, 'DB101');
          assertEq(document.getElementById('detail-requirements').textContent, 'ERD PDF 제출');
        });

        await runCase('enter_edit_mode_populates_all_fields', function () {
          document.getElementById('edit-open-btn').click();
          assert(document.getElementById('detail-content').hidden, '보기 모드 숨김');
          assert(!document.getElementById('detail-edit-form').hidden, '수정 폼 표시');
          assertEq(document.getElementById('edit-title').value, '데이터베이스 설계 과제');
          assertEq(document.getElementById('edit-course_name').value, 'DB101');
          assertEq(document.getElementById('edit-due_date').value, '2026-12-01');
          assertEq(document.getElementById('edit-due_time').value, '18:30');
          assertEq(document.getElementById('edit-requirements').value, 'ERD PDF 제출');
          assertEq(document.getElementById('edit-title-counter').textContent, '12/60');
        });

        await runCase('cancel_discards_draft_and_restores_original_data', function () {
          document.getElementById('edit-title').value = '임시로 바꾼 제목';
          document.getElementById('edit-course_name').value = '임시 과목';
          document.getElementById('edit-due_date').value = '2026-12-25';
          document.getElementById('edit-due_time').value = '09:00';
          document.getElementById('edit-requirements').value = '임시 요구사항';

          document.getElementById('edit-cancel-btn').click();
          assert(document.getElementById('detail-edit-form').hidden, '수정 폼 숨김');
          assert(!document.getElementById('detail-content').hidden, '보기 모드 복귀');
          assertEq(document.getElementById('detail-title').textContent, '데이터베이스 설계 과제');
          assertEq(document.getElementById('detail-course').textContent, 'DB101');
          assertEq(document.getElementById('detail-requirements').textContent, 'ERD PDF 제출');

          // 다시 수정 모드 진입 시에도 원본 값이 복원되어 있어야 함
          document.getElementById('edit-open-btn').click();
          assertEq(document.getElementById('edit-title').value, '데이터베이스 설계 과제');
          assertEq(document.getElementById('edit-due_date').value, '2026-12-01');
          assertEq(document.getElementById('edit-due_time').value, '18:30');
        });
        """
        result = _run_detail_edit_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(result["failed"], [], f"실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 3)

    def test_02_save_single_multi_fields_payload_and_real_api_persistence(self) -> None:
        """단일/복합 필드 수정 저장, 허용 4필드만 전송, status/raw_notice 보존, 체크리스트 유지 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var checklistItems = [{ id: 1, task_id: currentTask.id, content: '초안 작성', is_done: false }];
        var capturedPayloads = [];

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
              json: async function () { return checklistItems; }
            };
          }
          if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
            var body = JSON.parse(opts.body);
            capturedPayloads.push(body);
            currentTask = Object.assign({}, currentTask, body);
            return {
              ok: true, status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return currentTask; }
            };
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('multi_field_update_sends_only_allowed_4_fields_and_updates_view', async function () {
          document.getElementById('edit-open-btn').click();
          document.getElementById('edit-title').value = '정규화 및 SQL 설계 과제';
          document.getElementById('edit-course_name').value = '데이터베이스설계';
          document.getElementById('edit-due_date').value = '2026-12-15';
          document.getElementById('edit-due_time').value = '23:59';
          document.querySelector('#detail-edit-form [data-requirement-chip="소스코드 zip 포함"]').click();

          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          await tick();

          assertEq(capturedPayloads.length, 1, 'PUT 1회 호출');
          var sentKeys = Object.keys(capturedPayloads[0]).sort();
          assertEq(sentKeys, ['course_name', 'due_date', 'requirements', 'title'], '허용된 4개 필드만 전송');
          assertEq(capturedPayloads[0].due_date, '2026-12-15 23:59');
          assertEq(capturedPayloads[0].requirements, 'ERD PDF 제출\\n소스코드 zip 포함');

          // 보기 모드 복귀, 성공 안내, 기존 status·raw_notice·체크리스트 유지 확인
          assert(document.getElementById('detail-edit-form').hidden, '저장 후 보기 모드 복귀');
          assert(!document.getElementById('detail-content').hidden);
          assertEq(document.getElementById('detail-notice').textContent, '과제 정보가 수정되었습니다.');
          assertEq(document.getElementById('detail-title').textContent, '정규화 및 SQL 설계 과제');
          assertEq(document.getElementById('detail-course').textContent, '데이터베이스설계');
          assertEq(document.getElementById('detail-status').textContent, '진행 중');
          assertEq(document.getElementById('detail-raw-notice').textContent, 'DB 공지 원문 보존 확인용');
          assertEq(document.querySelectorAll('[data-checklist-item]').length, 1, '체크리스트 유지');
        });

        await runCase('clear_optional_course_and_due_date_saves_null', async function () {
          document.getElementById('edit-open-btn').click();
          document.getElementById('edit-course_name').value = '   ';
          document.getElementById('edit-due_date').value = '';
          document.getElementById('edit-requirements').value = '';

          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          await tick();

          var last = capturedPayloads[1];
          assertEq(last.course_name, null);
          assertEq(last.due_date, null);
          assertEq(last.requirements, null);
          assertEq(document.getElementById('detail-course').textContent, '과목 미지정');
          assertEq(document.getElementById('detail-due').textContent, '마감 없음');
        });
        """
        result = _run_detail_edit_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(result["failed"], [], f"실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 2)

        # 실제 Flask PUT /api/tasks/<id> + SQLite DB 부분 업데이트 회귀 확인
        api_res = self.client.put(
            f"/api/tasks/{self.task_id}",
            json={
                "title": "정규화 및 SQL 설계 과제",
                "course_name": "데이터베이스설계",
                "due_date": "2026-12-15 23:59",
                "requirements": "ERD PDF 제출\n소스코드 zip 포함",
            },
        )
        self.assertEqual(api_res.status_code, 200)
        saved = db.get_task(self.task_id)
        self.assertEqual(saved["title"], "정규화 및 SQL 설계 과제")
        self.assertEqual(saved["status"], "in_progress")
        self.assertEqual(saved["raw_notice"], "DB 공지 원문 보존 확인용")

    def test_03_validation_duplicate_submit_and_api_error_recovery(self) -> None:
        """필수값·길이·날짜/시간 유효성 검사, 저장 중 중복 요청 방지, API 오류 시 입력 보존 및 재저장 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var putCalls = 0;
        var nextPutMode = 'deferred';
        var resolveDeferredPut = null;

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
            putCalls += 1;
            var body = JSON.parse(opts.body);
            if (nextPutMode === 'deferred') {
              return new Promise(function (resolve) {
                resolveDeferredPut = function () {
                  currentTask = Object.assign({}, currentTask, body);
                  resolve({
                    ok: true, status: 200,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return currentTask; }
                  });
                };
              });
            }
            if (nextPutMode === 'error') {
              return {
                ok: false, status: 500,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return { error: '일시적 서버 오류가 발생했습니다.' }; }
              };
            }
            currentTask = Object.assign({}, currentTask, body);
            return {
              ok: true, status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return currentTask; }
            };
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        document.getElementById('edit-open-btn').click();

        await runCase('validation_blocks_empty_title_over_60_and_bad_due_datetime', async function () {
          // 1) 빈 과제명
          document.getElementById('edit-title').value = '   ';
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          assertEq(putCalls, 0, '빈 제목은 PUT 미호출');
          assert(!document.getElementById('edit-title-error').hidden);

          // 2) 60자 초과
          document.getElementById('edit-title').value = '가'.repeat(61);
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          assertEq(putCalls, 0, '61자 제목은 PUT 미호출');
          assert(!document.getElementById('edit-title-error').hidden);

          // 3) 날짜만 있고 시간 없음 / 잘못된 날짜 (type="date"는 잘못된 날짜를 ''로 초기화하므로 text 폴백 경로로 검증)
          document.getElementById('edit-title').value = '정상 제목';
          var dueDateEl = document.getElementById('edit-due_date');
          dueDateEl.type = 'text';
          dueDateEl.value = '2026-02-30';
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          assertEq(putCalls, 0, '존재하지 않는 날짜 차단');
          assert(!document.getElementById('edit-due_date-error').hidden);
          dueDateEl.type = 'date';

          document.getElementById('edit-due_date').value = '2026-12-20';
          document.getElementById('edit-due_time').value = '';
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          assertEq(putCalls, 0, '날짜 입력 후 시간 누락 차단');
          assert(!document.getElementById('edit-due_time-error').hidden);
        });

        await runCase('api_error_preserves_user_edits_and_allows_retry', async function () {
          nextPutMode = 'error';
          document.getElementById('edit-title').value = '오류 후 재시도할 과제명';
          document.getElementById('edit-course_name').value = '수정 과목';
          document.getElementById('edit-due_date').value = '2026-12-20';
          document.getElementById('edit-due_time').value = '23:59';

          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          await tick();

          assertEq(putCalls, 1);
          assert(!document.getElementById('detail-edit-form').hidden, '오류 시 수정 모드 유지');
          assertEq(document.getElementById('edit-form-error').textContent, '일시적 서버 오류가 발생했습니다.');
          assertEq(document.getElementById('edit-title').value, '오류 후 재시도할 과제명', '입력 내용 보존');
          assertEq(document.getElementById('edit-course_name').value, '수정 과목');
          assert(!document.getElementById('edit-submit-btn').disabled, '오류 후 저장 버튼 재활성');
        });

        await runCase('saving_locks_buttons_prevents_duplicate_requests_then_succeeds', async function () {
          nextPutMode = 'deferred';
          putCalls = 0;

          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();

          assertEq(putCalls, 1, '첫 번째 저장 요청 전송');
          assert(document.getElementById('edit-submit-btn').disabled, '저장 중 버튼 비활성화');
          assertEq(document.getElementById('edit-submit-btn').getAttribute('aria-busy'), 'true');
          assertEq(document.getElementById('edit-submit-label').textContent, '저장 중...');
          assert(document.getElementById('edit-cancel-btn').disabled, '저장 중 취소 버튼 비활성화');

          // 중복 submit 시도
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          assertEq(putCalls, 1, '저장 중 중복 요청 차단');

          resolveDeferredPut();
          await tick();
          await tick();

          assert(document.getElementById('detail-edit-form').hidden, '저장 완료 후 보기 모드 복귀');
          assertEq(document.getElementById('detail-title').textContent, '오류 후 재시도할 과제명');
          assert(!document.getElementById('edit-submit-btn').disabled, '완료 후 잠금 해제');
        });
        """
        result = _run_detail_edit_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(result["failed"], [], f"실패: {result['failed']}")
        self.assertEqual(len(result["passed"]), 3)

    def test_04_xss_safety_and_desktop_mobile_edit_layout(self) -> None:
        """XSS 입력 안전 렌더링 및 데스크톱(1440px)·모바일(390px) 수정 모드 레이아웃 검증."""
        rendered_full = self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        main_html = _extract_main_html(rendered_full)

        # 1) XSS 입력 저장 후 DOM 내 script/img 태그 미생성 확인
        xss_script = """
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
            currentTask = Object.assign({}, currentTask, JSON.parse(opts.body));
            return {
              ok: true, status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return currentTask; }
            };
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('xss_payload_rendered_safely_via_textContent', async function () {
          document.getElementById('edit-open-btn').click();
          document.getElementById('edit-title').value = '<img src=x onerror=alert(1)>';
          document.getElementById('edit-course_name').value = '<script>alert(2)<' + '/script>';
          document.getElementById('edit-requirements').value = '<svg onload=alert(3)>';

          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();
          await tick();

          assertEq(document.getElementById('detail-title').textContent, '<img src=x onerror=alert(1)>');
          assertEq(document.getElementById('detail-course').textContent, '<script>alert(2)<' + '/script>');
          assertEq(document.getElementById('detail-requirements').textContent, '<svg onload=alert(3)>');
          assertEq(document.querySelectorAll('#detail-content img, #detail-content svg').length, 0, 'XSS 태그 미생성');
        });
        """
        xss_res = _run_detail_edit_browser_test(main_html, xss_script, extra_data={"task": self.task})
        self.assertEqual(xss_res["failed"], [], f"XSS 테스트 실패: {xss_res['failed']}")
        self.assertEqual(len(xss_res["passed"]), 1)

        # 2) 데스크톱(1440x900) 및 모바일(390x844) 수정 모드 실제 CSS 레이아웃 검증
        for w, h in ((1440, 900), (390, 844)):
            with self.subTest(viewport=f"{w}x{h}"):
                layout = _run_detail_edit_viewport_layout(rendered_full, self.task, w, h)
                self.assertEqual(layout["innerWidth"], w)
                self.assertTrue(layout["noHorizontalScroll"], layout)
                self.assertTrue(layout["editFormVisible"], layout)
                self.assertTrue(layout["viewHidden"], layout)
                self.assertTrue(layout["inputsInsideCard"], layout)
                self.assertTrue(layout["buttonsInsideViewport"], layout)


if __name__ == "__main__":
    unittest.main()
