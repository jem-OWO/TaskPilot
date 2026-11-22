"""과제 상세 페이지(/tasks/<id>) 상태 변경·오류 복구·중복 차단·상호 잠금·데이터 무결성·UI 테스트."""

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


def _run_detail_status_browser_test(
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
<pre id="detail-status-test-result"></pre>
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
    document.getElementById('detail-status-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_status_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "detail_status_runner.html"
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

        m = re.search(r'<pre id="detail-status-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"상세 상태 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_detail_status_viewport_layout(
    rendered_full_html: str,
    task_data: dict,
    width: int,
    height: int,
) -> dict:
    """실제 CSS 4종이 적용된 task_detail 전체 HTML을 지정 뷰포트(iframe)에서 실행해 상태 UI 레이아웃을 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    task_json = json.dumps(task_data, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    var TASK_DATA = {task_json};
    window.PUT_MODE = 'success';
    window.RESOLVE_PUT = null;
    window.fetch = async function (url, opts) {{
      var method = (opts && opts.method) || 'GET';
      if (method === 'GET' && url === '/api/tasks/' + TASK_DATA.id) {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return TASK_DATA; }}
        }};
      }}
      if (method === 'GET' && url === '/api/tasks/' + TASK_DATA.id + '/checklists') {{
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return []; }}
        }};
      }}
      if (method === 'PUT' && url === '/api/tasks/' + TASK_DATA.id) {{
        if (window.PUT_MODE === 'error') {{
          return {{
            ok: false, status: 500,
            headers: {{ get: function () {{ return 'application/json'; }} }},
            json: async function () {{ return {{ error: '상태 변경 실패 테스트 오류' }}; }}
          }};
        }}
        if (window.PUT_MODE === 'deferred') {{
          return new Promise(function (resolve) {{
            window.RESOLVE_PUT = function () {{
              TASK_DATA = Object.assign({{}}, TASK_DATA, JSON.parse(opts.body));
              resolve({{
                ok: true, status: 200,
                headers: {{ get: function () {{ return 'application/json'; }} }},
                json: async function () {{ return TASK_DATA; }}
              }});
            }};
          }});
        }}
        TASK_DATA = Object.assign({{}}, TASK_DATA, JSON.parse(opts.body));
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return TASK_DATA; }}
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
    <pre id="status-layout-report" hidden></pre>
    <script>
    (function () {
      function tick(ms) { return new Promise(function (r) { setTimeout(r, ms || 35); }); }
      window.addEventListener('load', async function () {
        await tick(50);
        var docEl = document.documentElement;
        var cardRect = document.querySelector('.detail-card').getBoundingClientRect();
        var badgeRect = document.getElementById('detail-status').getBoundingClientRect();
        var groupEl = document.getElementById('detail-status-group');
        var groupRect = groupEl.getBoundingClientRect();

        // 1) 진행 중 변경 (deferred로 잠금 상태 측정 후 완료)
        window.PUT_MODE = 'deferred';
        var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
        inProgRadio.checked = true;
        inProgRadio.dispatchEvent(new Event('change'));
        await tick(20);
        var busyDuringUpdate = groupEl.getAttribute('aria-busy');
        var editDisabledDuringUpdate = document.getElementById('edit-open-btn').disabled;
        window.RESOLVE_PUT();
        await tick(30);

        var noticeRectSuccess = document.getElementById('detail-notice').getBoundingClientRect();
        var successScrollCheck = docEl.scrollWidth <= docEl.clientWidth;

        // 2) 오류 상태 배너 레이아웃 확인
        window.PUT_MODE = 'error';
        var doneRadio = document.querySelector('input[name="detail-status"][value="done"]');
        doneRadio.checked = true;
        doneRadio.dispatchEvent(new Event('change'));
        await tick(30);
        var noticeEl = document.getElementById('detail-notice');
        var noticeRectError = noticeEl.getBoundingClientRect();

        document.getElementById('status-layout-report').textContent = JSON.stringify({
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          noHorizontalScrollSuccess: successScrollCheck,
          noHorizontalScrollError: docEl.scrollWidth <= docEl.clientWidth,
          badgeInsideCard: badgeRect.left >= cardRect.left - 1 && badgeRect.right <= cardRect.right + 1.5,
          groupInsideCard: groupRect.left >= cardRect.left - 1 && groupRect.right <= cardRect.right + 1.5,
          busyDuringUpdate: busyDuringUpdate,
          editDisabledDuringUpdate: editDisabledDuringUpdate,
          successNoticeInsideViewport: noticeRectSuccess.width > 0 && noticeRectSuccess.right <= docEl.clientWidth + 1.5,
          errorNoticeInsideViewport: noticeRectError.width > 0 && noticeRectError.right <= docEl.clientWidth + 1.5,
          errorNoticeVisible: !noticeEl.hidden && noticeEl.classList.contains('alert-error'),
          badgeTextAfterError: document.getElementById('detail-status').textContent
        });
      });
    })();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_status_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-status-layout-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('status-layout-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-status-layout-report').textContent = pre.textContent;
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
        m = re.search(r'<pre id="outer-status-layout-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"상태 레이아웃 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskDetailStatusTest(IsolatedDbTestCase):
    """과제 상세 페이지 상태 변경 기능 종합 테스트."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.task_id = db.create_task(
            title="알고리즘 그래프 탐색",
            course_name="CS201",
            due_date="2026-12-05 23:59",
            requirements="C++ 소스코드 및 보고서 PDF 제출",
            raw_notice="[CS201] 그래프 탐색 과제 공지 원문",
            status="todo",
        )
        self.checklist_id = db.create_checklist(self.task_id, "DFS/BFS 구현 완료하기")
        self.task = db.get_task(self.task_id)

    def test_01_status_transitions_db_persistence_reload_and_data_integrity(self) -> None:
        """3종 상태 양방향 전환, 허용 payload 검증, DB 영속성, 새로고침 유지, 타 필드·체크리스트 보존 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var checklistItems = [data.checklist];
        var putPayloads = [];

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
              json: async function () { return checklistItems.slice(); }
            };
          }
          if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
            var body = JSON.parse(opts.body);
            putPayloads.push(body);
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

        await runCase('initial_status_and_same_status_noop', async function () {
          assertEq(document.getElementById('detail-status').textContent, '시작 전');
          assert(document.getElementById('detail-status').classList.contains('badge-todo'));
          var todoRadio = document.querySelector('input[name="detail-status"][value="todo"]');
          assert(todoRadio.checked, '초기 todo 라디오 선택');

          todoRadio.dispatchEvent(new Event('change'));
          await tick();
          assertEq(putPayloads.length, 0, '동일 상태 재선택 시 PUT 미호출');
        });

        await runCase('bidirectional_transitions_todo_in_progress_done_todo', async function () {
          var steps = [
            { val: 'in_progress', label: '진행 중', badge: 'badge-in-progress' },
            { val: 'done', label: '완료', badge: 'badge-done' },
            { val: 'todo', label: '시작 전', badge: 'badge-todo' },
            { val: 'done', label: '완료', badge: 'badge-done' }
          ];
          for (var i = 0; i < steps.length; i += 1) {
            var step = steps[i];
            var radio = document.querySelector('input[name="detail-status"][value="' + step.val + '"]');
            radio.checked = true;
            radio.dispatchEvent(new Event('change'));
            await tick();
            await tick();

            assertEq(putPayloads[i], { status: step.val }, 'status 필드만 전송');
            assertEq(document.getElementById('detail-status').textContent, step.label);
            assert(document.getElementById('detail-status').classList.contains(step.badge));
            assertEq(
              document.getElementById('detail-notice').textContent,
              "과제 상태가 '" + step.label + "'(으)로 변경되었습니다."
            );
          }
        });

        await runCase('preserves_other_fields_and_survives_reload', async function () {
          assertEq(document.getElementById('detail-title').textContent, '알고리즘 그래프 탐색');
          assertEq(document.getElementById('detail-course').textContent, 'CS201');
          assertEq(document.getElementById('detail-requirements').textContent, 'C++ 소스코드 및 보고서 PDF 제출');
          assertEq(document.getElementById('detail-raw-notice').textContent, '[CS201] 그래프 탐색 과제 공지 원문');
          assertEq(document.querySelectorAll('[data-checklist-item]').length, 1);

          // 새로고침(재부팅) 시 서버에 저장된 done 상태 유지 확인
          bootDetailScript();
          await tick();
          await tick();
          assertEq(document.getElementById('detail-status').textContent, '완료');
          assert(document.querySelector('input[name="detail-status"][value="done"]').checked);
        });
        """
        checklist_row = db.get_checklist(self.checklist_id)
        res = _run_detail_status_browser_test(
            main_html,
            test_script,
            extra_data={"task": self.task, "checklist": checklist_row},
        )
        self.assertEqual(res["failed"], [], f"실패: {res['failed']}")
        self.assertEqual(len(res["passed"]), 3)

        # 실제 Flask PUT /api/tasks/<id> + SQLite DB 영속성 + 새로고침 + 404 검증
        for next_status in ("in_progress", "done", "todo"):
            put_res = self.client.put(
                f"/api/tasks/{self.task_id}",
                json={"status": next_status},
            )
            self.assertEqual(put_res.status_code, 200)
            self.assertEqual(put_res.get_json()["status"], next_status)

            persisted = db.get_task(self.task_id)
            self.assertEqual(persisted["status"], next_status)
            self.assertEqual(persisted["title"], "알고리즘 그래프 탐색")
            self.assertEqual(persisted["course_name"], "CS201")
            self.assertEqual(persisted["due_date"], "2026-12-05 23:59")
            self.assertEqual(persisted["requirements"], "C++ 소스코드 및 보고서 PDF 제출")
            self.assertEqual(persisted["raw_notice"], "[CS201] 그래프 탐색 과제 공지 원문")

        # 체크리스트 보존 및 미존재 과제 ID 404 확인
        self.assertEqual(len(db.get_checklists(self.task_id)), 1)
        not_found_res = self.client.put("/api/tasks/999999", json={"status": "done"})
        self.assertEqual(not_found_res.status_code, 404)
        self.assertEqual(db.get_task(self.task_id)["status"], "todo")

    def test_02_error_recovery_and_duplicate_request_prevention(self) -> None:
        """API 실패 시 기존 상태 복원·오류 표시·재시도, 요청 중 중복 클릭 차단·잠금 해제 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var putCalls = 0;
        var putMode = 'error';
        var resolveDeferred = null;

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
            if (putMode === 'error') {
              return {
                ok: false, status: 500,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return { error: '상태 저장 서버 오류' }; }
              };
            }
            if (putMode === 'deferred') {
              return new Promise(function (resolve) {
                resolveDeferred = function () {
                  currentTask = Object.assign({}, currentTask, body);
                  resolve({
                    ok: true, status: 200,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return currentTask; }
                  });
                };
              });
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

        await runCase('api_error_restores_previous_status_and_allows_retry', async function () {
          var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
          inProgRadio.checked = true;
          inProgRadio.dispatchEvent(new Event('change'));
          await tick();
          await tick();

          assertEq(putCalls, 1);
          assertEq(document.getElementById('detail-status').textContent, '시작 전', '배지 유지');
          assert(document.querySelector('input[name="detail-status"][value="todo"]').checked, '기존 라디오 복원');
          var notice = document.getElementById('detail-notice');
          assert(!notice.hidden && notice.classList.contains('alert-error'));
          assertEq(notice.getAttribute('role'), 'alert');
          assertEq(notice.textContent, '상태 저장 서버 오류');
          assert(!inProgRadio.disabled, '오류 후 라디오 재활성');
        });

        await runCase('concurrent_duplicate_status_change_blocked_and_unlocked_after_done', async function () {
          putMode = 'deferred';
          putCalls = 0;

          var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
          inProgRadio.checked = true;
          inProgRadio.dispatchEvent(new Event('change'));
          await tick();

          assertEq(putCalls, 1, '첫 요청 전송');
          assertEq(document.getElementById('detail-status-group').getAttribute('aria-busy'), 'true');
          assert(inProgRadio.disabled, '변경 중 라디오 비활성');
          assert(document.getElementById('edit-open-btn').disabled, '변경 중 수정 진입 버튼 잠금');
          assert(document.getElementById('delete-open-btn').disabled, '변경 중 삭제 버튼 잠금');

          // 진행 중 중복 요청 시도
          var doneRadio = document.querySelector('input[name="detail-status"][value="done"]');
          doneRadio.checked = true;
          doneRadio.dispatchEvent(new Event('change'));
          await tick();
          assertEq(putCalls, 1, '중복 상태 변경 요청 차단');

          resolveDeferred();
          await tick();
          await tick();

          assertEq(document.getElementById('detail-status').textContent, '진행 중');
          assertEq(document.getElementById('detail-status-group').getAttribute('aria-busy'), 'false');
          assert(!inProgRadio.disabled, '완료 후 잠금 해제');
          assert(!document.getElementById('edit-open-btn').disabled);
          assert(!document.getElementById('delete-open-btn').disabled);
        });
        """
        res = _run_detail_status_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(res["failed"], [], f"실패: {res['failed']}")
        self.assertEqual(len(res["passed"]), 2)

    def test_03_mutual_locks_with_edit_delete_and_checklist(self) -> None:
        """수정 저장·삭제 처리·체크리스트 요청과의 상호 잠금 및 독립 동작 규칙 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var checklistItems = [];
        var resolveEditPut = null;
        var resolveDelete = null;
        var resolveChecklistPost = null;
        var statusPutCalls = 0;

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
              json: async function () { return checklistItems.slice(); }
            };
          }
          if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
            var body = JSON.parse(opts.body);
            if (body.title !== undefined) {
              return new Promise(function (resolve) {
                resolveEditPut = function () {
                  currentTask = Object.assign({}, currentTask, body);
                  resolve({
                    ok: true, status: 200,
                    headers: { get: function () { return 'application/json'; } },
                    json: async function () { return currentTask; }
                  });
                };
              });
            }
            statusPutCalls += 1;
            currentTask = Object.assign({}, currentTask, body);
            return {
              ok: true, status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return currentTask; }
            };
          }
          if (method === 'DELETE' && url === '/api/tasks/' + currentTask.id) {
            return new Promise(function (resolve) {
              resolveDelete = function (ok) {
                resolve({
                  ok: ok, status: ok ? 200 : 500,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return ok ? { message: 'deleted' } : { error: '삭제 실패' }; }
                });
              };
            });
          }
          if (method === 'POST' && url === '/api/tasks/' + currentTask.id + '/checklists') {
            return new Promise(function (resolve) {
              resolveChecklistPost = function () {
                var item = { id: 99, task_id: currentTask.id, content: '테스트 항목', is_done: false };
                checklistItems.push(item);
                resolve({
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return item; }
                });
              };
            });
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        await runCase('saving_edit_blocks_status_change', async function () {
          document.getElementById('edit-open-btn').click();
          document.getElementById('edit-title').value = '수정 중 제목';
          document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();

          var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
          assert(inProgRadio.disabled, '수정 저장 중 상태 라디오 비활성');
          inProgRadio.checked = true;
          inProgRadio.dispatchEvent(new Event('change'));
          await tick();
          assertEq(statusPutCalls, 0, '수정 저장 중 상태 변경 요청 차단');
          assert(document.querySelector('input[name="detail-status"][value="todo"]').checked);

          resolveEditPut();
          await tick();
          await tick();
          assert(!inProgRadio.disabled, '저장 완료 후 상태 라디오 활성화');
        });

        await runCase('deleting_task_blocks_status_change_and_unlocks_on_failure', async function () {
          document.getElementById('delete-open-btn').click();
          document.getElementById('delete-confirm-btn').click();
          await tick();

          var doneRadio = document.querySelector('input[name="detail-status"][value="done"]');
          assert(doneRadio.disabled, '삭제 중 상태 라디오 비활성');
          doneRadio.checked = true;
          doneRadio.dispatchEvent(new Event('change'));
          await tick();
          assertEq(statusPutCalls, 0, '삭제 중 상태 변경 요청 차단');

          resolveDelete(false);
          await tick();
          await tick();
          document.getElementById('delete-cancel-btn').click();
          assert(!doneRadio.disabled, '삭제 실패 복구 후 라디오 활성화');
        });

        await runCase('checklist_request_remains_independent_from_status_change', async function () {
          // 기존 syncControlLocks() 규칙상 체크리스트 추가 요청(isCreatingChecklist)과 상태 변경은 독립 동작
          document.getElementById('checklist-new-input').value = '테스트 항목';
          document.getElementById('checklist-add-form').dispatchEvent(new Event('submit', { cancelable: true }));
          await tick();

          var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
          assert(!inProgRadio.disabled, '체크리스트 추가 중에도 상태 변경 라디오 활성 유지');
          inProgRadio.checked = true;
          inProgRadio.dispatchEvent(new Event('change'));
          await tick();
          await tick();
          assertEq(statusPutCalls, 1, '독립적으로 상태 변경 허용');

          resolveChecklistPost();
          await tick();
          await tick();
          var renderedIds = Array.prototype.slice.call(
            document.querySelectorAll('#checklist-list [data-checklist-item]')
          ).map(function (el) { return el.getAttribute('data-checklist-id'); });
          assertEq(renderedIds, ['99'], '체크리스트 1건 추가 확인');
          assertEq(document.getElementById('detail-status').textContent, '진행 중');
        });
        """
        res = _run_detail_status_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(res["failed"], [], f"실패: {res['failed']}")
        self.assertEqual(len(res["passed"]), 3)

    def test_04_desktop_and_mobile_status_ui_layout_and_states(self) -> None:
        """데스크톱(1440px)·모바일(390px) 실제 CSS 환경에서 상태 UI, 로딩/오류 상태, 가로 넘침 없음 검증."""
        rendered_full = self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        for w, h in ((1440, 900), (390, 844)):
            with self.subTest(viewport=f"{w}x{h}"):
                metrics = _run_detail_status_viewport_layout(rendered_full, self.task, w, h)
                self.assertEqual(metrics["innerWidth"], w)
                self.assertTrue(metrics["noHorizontalScrollSuccess"], metrics)
                self.assertTrue(metrics["noHorizontalScrollError"], metrics)
                self.assertTrue(metrics["badgeInsideCard"], metrics)
                self.assertTrue(metrics["groupInsideCard"], metrics)
                self.assertEqual(metrics["busyDuringUpdate"], "true")
                self.assertTrue(metrics["editDisabledDuringUpdate"])
                self.assertTrue(metrics["successNoticeInsideViewport"], metrics)
                self.assertTrue(metrics["errorNoticeInsideViewport"], metrics)
                self.assertTrue(metrics["errorNoticeVisible"], metrics)
                self.assertEqual(metrics["badgeTextAfterError"], "진행 중")


if __name__ == "__main__":
    unittest.main()
