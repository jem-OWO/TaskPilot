"""과제 상세 페이지(/tasks/<id>) 삭제 확인 모달·실제 삭제·Cascade 무결성·오류·잠금·UI 테스트."""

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


def _run_detail_delete_browser_test(
    main_html: str,
    test_script: str,
    *,
    url_query: str = "",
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
<pre id="detail-delete-test-result"></pre>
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
    {detail_src.replace("window.location.assign(", "(window.__testLocationAssign || window.location.assign.bind(window.location))(")}
  }}
  (async function () {{
    try {{
      {test_script}
    }} catch (fatal) {{
      out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
    }}
    document.getElementById('detail-delete-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_del_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "detail_delete_runner.html"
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

        m = re.search(r'<pre id="detail-delete-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"상세 삭제 테스트 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_detail_delete_viewport_layout(
    rendered_full_html: str,
    task_data: dict,
    width: int,
    height: int,
) -> dict:
    """실제 CSS 4종이 적용된 task_detail 전체 HTML을 지정 뷰포트(iframe)에서 실행해 삭제 모달 UI를 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    task_json = json.dumps(task_data, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    var TASK_DATA = {task_json};
    window.DELETE_MODE = 'error';
    window.RESOLVE_DELETE = null;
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
      if (method === 'DELETE' && url === '/api/tasks/' + TASK_DATA.id) {{
        if (window.DELETE_MODE === 'error') {{
          return {{
            ok: false, status: 500,
            headers: {{ get: function () {{ return 'application/json'; }} }},
            json: async function () {{ return {{ error: '삭제 중 서버 오류가 발생했습니다.' }}; }}
          }};
        }}
        return new Promise(function (resolve) {{
          window.RESOLVE_DELETE = function () {{
            resolve({{
              ok: true, status: 200,
              headers: {{ get: function () {{ return 'application/json'; }} }},
              json: async function () {{ return {{ message: '과제가 삭제되었습니다.' }}; }}
            }});
          }};
        }});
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
    <pre id="delete-layout-report" hidden></pre>
    <script>
    (function () {
      function tick(ms) { return new Promise(function (r) { setTimeout(r, ms || 35); }); }
      window.addEventListener('load', async function () {
        await tick(50);
        document.getElementById('delete-open-btn').click();
        await tick(25);

        var docEl = document.documentElement;
        var modal = document.getElementById('delete-modal');
        var cancelBtn = document.getElementById('delete-cancel-btn');
        var confirmBtn = document.getElementById('delete-confirm-btn');
        var modalRect = modal.getBoundingClientRect();
        var cancelRect = cancelBtn.getBoundingClientRect();
        var confirmRect = confirmBtn.getBoundingClientRect();

        // 1) 삭제 실패 시 모달 오류 배너 측정
        window.DELETE_MODE = 'error';
        confirmBtn.click();
        await tick(35);
        var errEl = document.getElementById('delete-modal-error');
        var errRect = errEl.getBoundingClientRect();
        var errorVisibleInsideModal = (
          !errEl.hidden &&
          errRect.height > 10 &&
          errRect.left >= modalRect.left &&
          errRect.right <= modalRect.right + 1.5
        );

        // 2) 삭제 중 로딩 라벨('삭제 중...') 측정
        window.DELETE_MODE = 'deferred';
        confirmBtn.click();
        await tick(20);
        var busyLabel = document.getElementById('delete-confirm-label').textContent;
        var busyAria = confirmBtn.getAttribute('aria-busy');

        document.getElementById('delete-layout-report').textContent = JSON.stringify({
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          noHorizontalScroll: docEl.scrollWidth <= docEl.clientWidth,
          modalInsideViewport: (
            modalRect.width > 100 &&
            modalRect.left >= 0 &&
            modalRect.right <= docEl.clientWidth + 1.5 &&
            modalRect.bottom <= window.innerHeight + 1.5
          ),
          buttonsInsideModalAndNonOverlapping: (
            cancelRect.left >= modalRect.left &&
            confirmRect.right <= modalRect.right + 1.5 &&
            cancelRect.right <= confirmRect.left + 1.5
          ),
          errorVisibleInsideModal: errorVisibleInsideModal,
          busyLabel: busyLabel,
          busyAria: busyAria
        });
      });
    })();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_del_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-delete-layout-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('delete-layout-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-delete-layout-report').textContent = pre.textContent;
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
        m = re.search(r'<pre id="outer-delete-layout-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"삭제 모달 레이아웃 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskDetailDeleteTest(IsolatedDbTestCase):
    """과제 상세 페이지 삭제 기능 종합 테스트."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()
        self.task_id = db.create_task(
            title="운영체제 삭제 테스트 <img src=x onerror=alert(1)>",
            course_name="OS101",
            due_date="2026-12-08 23:59",
            requirements="보고서 제출",
            status="todo",
        )
        self.cl_1 = db.create_checklist(self.task_id, "체크리스트 1")
        self.cl_2 = db.create_checklist(self.task_id, "체크리스트 2")

        self.other_task_id = db.create_task(
            title="보존되어야 할 다른 과제",
            course_name="DB202",
            status="in_progress",
        )
        self.other_cl_id = db.create_checklist(self.other_task_id, "다른 과제 체크리스트")
        self.task = db.get_task(self.task_id)

    def test_01_delete_modal_open_cancel_esc_backdrop_and_reopen_reset(self) -> None:
        """삭제 모달 열기, 취소/ESC/배경 클릭 닫기, 데이터 유지, 실패 후 재진입 초기화 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var deleteCalls = 0;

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
          if (method === 'DELETE' && url === '/api/tasks/' + currentTask.id) {
            deleteCalls += 1;
            return {
              ok: false, status: 500,
              headers: { get: function () { return 'application/json'; } },
              json: async function () { return { error: '일시적 삭제 오류' }; }
            };
          }
          throw new Error('Unexpected fetch: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        var backdrop = document.getElementById('delete-modal-backdrop');
        var modal = document.getElementById('delete-modal');

        await runCase('open_modal_displays_safe_title_and_cancel_closes_without_delete', function () {
          assert(backdrop.hidden, '초기 모달 숨김');
          document.getElementById('delete-open-btn').click();

          assert(!backdrop.hidden && backdrop.classList.contains('is-open'), '모달 열림');
          assertEq(
            document.getElementById('delete-modal-task-title').textContent,
            '운영체제 삭제 테스트 <img src=x onerror=alert(1)>'
          );
          assertEq(document.querySelectorAll('#delete-modal-task-title img').length, 0, 'XSS 방지');
          assert(document.getElementById('delete-modal-error').hidden, '초기 모달 오류 숨김');

          document.getElementById('delete-cancel-btn').click();
          assert(backdrop.hidden && !backdrop.classList.contains('is-open'), '취소로 모달 닫힘');
          assertEq(deleteCalls, 0, '취소 시 DELETE 미호출');
          assertEq(document.getElementById('detail-title').textContent, currentTask.title, '과제 데이터 유지');
        });

        await runCase('esc_and_backdrop_click_close_modal_while_modal_body_click_keeps_open', function () {
          // 1) ESC 닫기
          document.getElementById('delete-open-btn').click();
          assert(!backdrop.hidden);
          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
          assert(backdrop.hidden, 'ESC 키로 모달 닫힘');

          // 2) 모달 내부 클릭 시 유지, 배경 클릭 시 닫힘
          document.getElementById('delete-open-btn').click();
          modal.dispatchEvent(new MouseEvent('click', { bubbles: true }));
          assert(!backdrop.hidden, '모달 내부 클릭 시 유지');
          backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }));
          assert(backdrop.hidden, '배경 클릭으로 모달 닫힘');
          assertEq(deleteCalls, 0);
        });

        await runCase('reopen_clears_previous_delete_error', async function () {
          document.getElementById('delete-open-btn').click();
          document.getElementById('delete-confirm-btn').click();
          await tick();
          await tick();

          var errEl = document.getElementById('delete-modal-error');
          assert(!errEl.hidden && errEl.textContent === '일시적 삭제 오류', '오류 표시 확인');

          document.getElementById('delete-cancel-btn').click();
          assert(backdrop.hidden);

          // 재진입 시 오류 메시지가 초기화되어야 함
          document.getElementById('delete-open-btn').click();
          assert(errEl.hidden && errEl.textContent === '', '재진입 시 오류 초기화');
        });
        """
        res = _run_detail_delete_browser_test(main_html, test_script, extra_data={"task": self.task})
        self.assertEqual(res["failed"], [], f"실패: {res['failed']}")
        self.assertEqual(len(res["passed"]), 3)
        self.assertIsNotNone(db.get_task(self.task_id))

    def test_02_delete_confirm_redirect_and_real_db_cascade_integrity(self) -> None:
        """삭제 확인 후 DELETE 호출·이동 경로(?from=tasks / 기본)·실제 DB Cascade 및 타 과제 보존 검증."""
        for query, expected_redirect in (("", "/"), ("?from=tasks", "/tasks")):
            with self.subTest(query=query):
                main_html = _extract_main_html(
                    self.client.get(f"/tasks/{self.task_id}{query}").get_data(as_text=True)
                )
                test_script = """
                var currentTask = Object.assign({}, data.task);
                var deletedUrls = [];
                var assignedUrls = [];

                window.__testLocationAssign = function (url) { assignedUrls.push(url); };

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
                  if (method === 'DELETE') {
                    deletedUrls.push(url);
                    return {
                      ok: true, status: 200,
                      headers: { get: function () { return 'application/json'; } },
                      json: async function () { return { message: '과제가 삭제되었습니다.' }; }
                    };
                  }
                  throw new Error('Unexpected fetch: ' + method + ' ' + url);
                };

                bootDetailScript();
                await tick();
                await tick();

                await runCase('confirm_calls_delete_with_id_and_redirects', async function () {
                  document.getElementById('delete-open-btn').click();
                  document.getElementById('delete-confirm-btn').click();
                  await tick();
                  await tick();

                  assertEq(deletedUrls, ['/api/tasks/' + currentTask.id], '올바른 ID로 DELETE 호출');
                  assertEq(assignedUrls, [data.expectedRedirect], '지정 경로로 이동');
                });
                """
                res = _run_detail_delete_browser_test(
                    main_html,
                    test_script,
                    url_query=query,
                    extra_data={
                        "task": self.task,
                        "query": query,
                        "expectedRedirect": expected_redirect,
                    },
                )
                self.assertEqual(res["failed"], [], f"실패: {res['failed']}")

        # 실제 Flask DELETE /api/tasks/<id> + SQLite ON DELETE CASCADE 및 타 과제 무결성 확인
        del_res = self.client.delete(f"/api/tasks/{self.task_id}")
        self.assertEqual(del_res.status_code, 200)
        self.assertIsNone(db.get_task(self.task_id))
        self.assertEqual(db.get_checklists(self.task_id), [])
        self.assertIsNone(db.get_checklist(self.cl_1))
        self.assertIsNone(db.get_checklist(self.cl_2))
        self.assertEqual(self.client.get(f"/api/tasks/{self.task_id}").status_code, 404)

        # 다른 과제 및 그 체크리스트는 영향 없이 보존됨
        preserved_task = db.get_task(self.other_task_id)
        self.assertIsNotNone(preserved_task)
        self.assertEqual(preserved_task["title"], "보존되어야 할 다른 과제")
        preserved_cls = db.get_checklists(self.other_task_id)
        self.assertEqual(len(preserved_cls), 1)
        self.assertEqual(preserved_cls[0]["id"], self.other_cl_id)

        # 존재하지 않는 ID / 범위 밖 ID 404 확인
        for bad_id in ("999999", "0", "9223372036854775808"):
            self.assertEqual(self.client.delete(f"/api/tasks/{bad_id}").status_code, 404)

    def test_03_delete_error_retry_duplicate_guard_and_post_delete_locks(self) -> None:
        """삭제 실패 시 재시도, 진행 중 중복/ESC/배경/타 컨트롤 잠금, 성공 후 잠금 유지 검증."""
        main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        )
        test_script = """
        var currentTask = Object.assign({}, data.task);
        var checklistItems = [data.checklist];
        var deleteCalls = 0;
        var otherMutationCalls = 0;
        var deleteMode = 'error';
        var resolveDeferredDelete = null;
        var assignedUrls = [];

        window.__testLocationAssign = function (url) { assignedUrls.push(url); };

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
          if (method === 'DELETE' && url === '/api/tasks/' + currentTask.id) {
            deleteCalls += 1;
            if (deleteMode === 'error') {
              return {
                ok: false, status: 500,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return { error: '삭제 실패 오류' }; }
              };
            }
            return new Promise(function (resolve) {
              resolveDeferredDelete = function () {
                resolve({
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return { message: '삭제됨' }; }
                });
              };
            });
          }
          otherMutationCalls += 1;
          throw new Error('Unexpected mutation: ' + method + ' ' + url);
        };

        bootDetailScript();
        await tick();
        await tick();

        var backdrop = document.getElementById('delete-modal-backdrop');
        var confirmBtn = document.getElementById('delete-confirm-btn');
        var cancelBtn = document.getElementById('delete-cancel-btn');

        await runCase('delete_error_keeps_modal_and_allows_retry', async function () {
          document.getElementById('delete-open-btn').click();
          confirmBtn.click();
          await tick();
          await tick();

          assertEq(deleteCalls, 1);
          assert(!backdrop.hidden, '실패 시 모달 유지');
          var errEl = document.getElementById('delete-modal-error');
          assert(!errEl.hidden && errEl.textContent === '삭제 실패 오류');
          assert(!confirmBtn.disabled && !cancelBtn.disabled, '실패 후 재시도·취소 가능');
        });

        await runCase('deleting_locks_all_controls_blocks_duplicate_and_stays_locked_after_success', async function () {
          deleteMode = 'deferred';
          deleteCalls = 0;

          confirmBtn.click();
          await tick();

          assertEq(deleteCalls, 1);
          assert(confirmBtn.disabled && cancelBtn.disabled, '삭제 중 모달 버튼 비활성');
          assertEq(confirmBtn.getAttribute('aria-busy'), 'true');
          assertEq(document.getElementById('delete-confirm-label').textContent, '삭제 중...');
          assert(document.getElementById('edit-open-btn').disabled, '삭제 중 수정 버튼 잠금');
          assert(document.getElementById('checklist-new-input').disabled, '삭제 중 체크리스트 입력 잠금');
          assert(document.getElementById('checklist-add-btn').disabled, '삭제 중 체크리스트 추가 잠금');
          document.querySelectorAll('input[name="detail-status"]').forEach(function (r) {
            assert(r.disabled, '삭제 중 상태 변경 라디오 잠금');
          });

          // 삭제 중 ESC·배경 클릭·중복 확인·상태 변경 모두 차단
          document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
          backdrop.dispatchEvent(new MouseEvent('click', { bubbles: true }));
          assert(!backdrop.hidden, '삭제 중 모달 닫기 차단');
          confirmBtn.click();
          await tick();
          assertEq(deleteCalls, 1, '중복 DELETE 차단');

          resolveDeferredDelete();
          await tick();
          await tick();

          assertEq(assignedUrls, ['/'], '삭제 성공 후 이동 호출');
          // 이동 직전까지 isDeleting 잠금 유지되어 추가 요청 불가
          assert(document.getElementById('edit-open-btn').disabled, '삭제 완료 후 수정 잠금 유지');
          assert(confirmBtn.disabled, '삭제 완료 후 재클릭 차단 유지');
          assertEq(otherMutationCalls, 0);
        });
        """
        cl_row = db.get_checklist(self.cl_1)
        res = _run_detail_delete_browser_test(
            main_html,
            test_script,
            extra_data={"task": self.task, "checklist": cl_row},
        )
        self.assertEqual(res["failed"], [], f"실패: {res['failed']}")
        self.assertEqual(len(res["passed"]), 2)

    def test_04_desktop_and_mobile_delete_modal_ui_layout(self) -> None:
        """데스크톱(1440px)·모바일(390px) 실제 CSS 환경에서 삭제 모달 배치·오류·로딩 UI 검증."""
        rendered_full = self.client.get(f"/tasks/{self.task_id}").get_data(as_text=True)
        for w, h in ((1440, 900), (390, 844)):
            with self.subTest(viewport=f"{w}x{h}"):
                metrics = _run_detail_delete_viewport_layout(rendered_full, self.task, w, h)
                self.assertEqual(metrics["innerWidth"], w)
                self.assertTrue(metrics["noHorizontalScroll"], metrics)
                self.assertTrue(metrics["modalInsideViewport"], metrics)
                self.assertTrue(metrics["buttonsInsideModalAndNonOverlapping"], metrics)
                self.assertTrue(metrics["errorVisibleInsideModal"], metrics)
                self.assertEqual(metrics["busyLabel"], "삭제 중...")
                self.assertEqual(metrics["busyAria"], "true")


if __name__ == "__main__":
    unittest.main()
