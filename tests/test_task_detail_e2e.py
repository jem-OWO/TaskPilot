"""11단계-4차: 과제 상세 페이지(/tasks/<id>) 수정·상태 변경·체크리스트·삭제 통합 E2E 테스트."""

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


def _run_e2e_browser_script(
    main_html: str,
    test_script: str,
    *,
    url_query: str = "",
    extra_data: dict | None = None,
    include_tasks_js: bool = False,
) -> dict:
    """실제 Flask가 렌더링한 <main> 마크업과 프론트엔드 JS를 Headless Chrome에서 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    tasks_src = TASKS_JS_PATH.read_text(encoding="utf-8") if include_tasks_js else ""
    detail_src = TASK_DETAIL_JS_PATH.read_text(encoding="utf-8").replace(
        "window.location.assign(",
        "(window.__testLocationAssign || window.location.assign.bind(window.location))(",
    )
    extra_json = json.dumps(extra_data or {}, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="detail-e2e-result"></pre>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
<script>
(function () {{
  var out = {{ passed: [], failed: [], log: [] }};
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
  function bootTasksScript() {{
    {tasks_src}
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
    document.getElementById('detail-e2e-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_detail_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        html_file = tmp_path / "detail_e2e_runner.html"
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

        m = re.search(r'<pre id="detail-e2e-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"통합 E2E 결과를 DOM에서 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


def _run_integrated_viewport_check(
    rendered_full_html: str,
    task_data: dict,
    checklists_data: list,
    width: int,
    height: int,
) -> dict:
    """실제 CSS 4종을 적용한 상세 페이지 전체 HTML을 1440/768/390px 뷰포트에서 통합 측정합니다."""
    browser = _find_headless_browser()
    css_bundle = "\n".join(p.read_text(encoding="utf-8") for p in CSS_FILES)

    doc = re.sub(r'<link\s+rel="stylesheet"[^>]*>', "", rendered_full_html)
    doc = doc.replace("</head>", f"<style>\n{css_bundle}\n</style>\n</head>", 1)

    task_json = json.dumps(task_data, ensure_ascii=False).replace("</", "<\\/")
    cl_json = json.dumps(checklists_data, ensure_ascii=False).replace("</", "<\\/")
    before_js = f"""
    var TASK_DATA = {task_json};
    var CL_DATA = {cl_json};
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
          json: async function () {{ return CL_DATA.slice(); }}
        }};
      }}
      if (method === 'PUT' && url === '/api/tasks/' + TASK_DATA.id) {{
        TASK_DATA = Object.assign({{}}, TASK_DATA, JSON.parse(opts.body));
        return {{
          ok: true, status: 200,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return TASK_DATA; }}
        }};
      }}
      if (method === 'DELETE' && url === '/api/tasks/' + TASK_DATA.id) {{
        return {{
          ok: false, status: 500,
          headers: {{ get: function () {{ return 'application/json'; }} }},
          json: async function () {{ return {{ error: '삭제 오류 표시 레이아웃 확인' }}; }}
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
    <pre id="vp-e2e-report" hidden></pre>
    <script>
    (function () {
      function tick(ms) { return new Promise(function (r) { setTimeout(r, ms || 35); }); }
      window.addEventListener('load', async function () {
        await tick(50);
        var docEl = document.documentElement;

        // 1) 보기 모드(상태 변경 성공 배너 + 체크리스트 레이아웃) 측정
        var inProgRadio = document.querySelector('input[name="detail-status"][value="in_progress"]');
        inProgRadio.checked = true;
        inProgRadio.dispatchEvent(new Event('change'));
        await tick(35);

        var detailCardRect = document.querySelector('.detail-card').getBoundingClientRect();
        var statusBadgeRect = document.getElementById('detail-status').getBoundingClientRect();
        var statusGroupRect = document.getElementById('detail-status-group').getBoundingClientRect();
        var clSectionRect = document.getElementById('detail-checklist-section').getBoundingClientRect();
        var clItemRect = document.querySelector('[data-checklist-item]').getBoundingClientRect();
        var clAddFormRect = document.getElementById('checklist-add-form').getBoundingClientRect();
        var noticeRect = document.getElementById('detail-notice').getBoundingClientRect();
        var viewNoOverflow = docEl.scrollWidth <= docEl.clientWidth;

        // 2) 수정 모드(입력 필드 + 버튼 배치) 측정
        document.getElementById('edit-open-btn').click();
        await tick(25);
        var editCardRect = document.querySelector('#detail-edit-form .form-card').getBoundingClientRect();
        var editInputIds = ['edit-title', 'edit-course_name', 'edit-due_date', 'edit-due_time', 'edit-requirements'];
        var editInputsOk = editInputIds.every(function (id) {
          var r = document.getElementById(id).getBoundingClientRect();
          return r.width > 40 && r.left >= editCardRect.left - 1 && r.right <= editCardRect.right + 1.5;
        });
        var editNoOverflow = docEl.scrollWidth <= docEl.clientWidth;
        document.getElementById('edit-cancel-btn').click();
        await tick(20);

        // 3) 삭제 확인 모달(모달 위치 + 오류 메시지 + 버튼 배치) 측정
        document.getElementById('delete-open-btn').click();
        await tick(20);
        document.getElementById('delete-confirm-btn').click();
        await tick(35);
        var modalRect = document.getElementById('delete-modal').getBoundingClientRect();
        var modalErrRect = document.getElementById('delete-modal-error').getBoundingClientRect();
        var delCancelRect = document.getElementById('delete-cancel-btn').getBoundingClientRect();
        var delConfirmRect = document.getElementById('delete-confirm-btn').getBoundingClientRect();
        var modalNoOverflow = docEl.scrollWidth <= docEl.clientWidth;

        document.getElementById('vp-e2e-report').textContent = JSON.stringify({
          innerWidth: window.innerWidth,
          docClientWidth: docEl.clientWidth,
          docScrollWidth: docEl.scrollWidth,
          viewNoOverflow: viewNoOverflow,
          editNoOverflow: editNoOverflow,
          modalNoOverflow: modalNoOverflow,
          statusInsideCard: (
            statusBadgeRect.right <= detailCardRect.right + 1.5 &&
            statusGroupRect.left >= detailCardRect.left - 1 &&
            statusGroupRect.right <= detailCardRect.right + 1.5
          ),
          checklistLayoutOk: (
            clSectionRect.left >= 0 &&
            clSectionRect.right <= docEl.clientWidth + 1.5 &&
            clItemRect.left >= clSectionRect.left &&
            clItemRect.right <= clSectionRect.right + 1.5 &&
            clAddFormRect.right <= clSectionRect.right + 1.5
          ),
          noticeVisibleOk: noticeRect.width > 50 && noticeRect.right <= docEl.clientWidth + 1.5,
          editInputsOk: editInputsOk,
          modalLayoutOk: (
            modalRect.left >= 0 &&
            modalRect.right <= docEl.clientWidth + 1.5 &&
            modalErrRect.height > 10 &&
            delCancelRect.right <= delConfirmRect.left + 1.5
          )
        });
      });
    })();
    </script>
    """
    doc = doc.replace("</body>", after_js + "\n</body>", 1)

    with tempfile.TemporaryDirectory(prefix="taskpilot_e2e_vp_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        outer_file = tmp_path / f"outer_{width}x{height}.html"
        profile_dir = tmp_path / f"prof_{width}x{height}"
        escaped = html.escape(doc, quote=True)
        outer_doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="UTF-8"><style>body{{margin:0;padding:0;overflow:hidden;}}</style></head>
<body>
<iframe id="vp" srcdoc="{escaped}" style="width:{width}px;height:{height}px;border:0;display:block;"></iframe>
<pre id="outer-vp-e2e-report"></pre>
<script>
(function poll() {{
  var f = document.getElementById('vp');
  try {{
    var pre = f && f.contentDocument && f.contentDocument.getElementById('vp-e2e-report');
    if (pre && pre.textContent && pre.textContent.trim()) {{
      document.getElementById('outer-vp-e2e-report').textContent = pre.textContent;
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
        m = re.search(r'<pre id="outer-vp-e2e-report">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"통합 뷰포트 결과 누락:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1)))


class TaskDetailIntegratedE2ETest(IsolatedDbTestCase):
    """과제 상세 페이지 수정·상태 변경·체크리스트·삭제 통합 E2E 및 충돌·반응형 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

        self.target_id = db.create_task(
            title="데이터베이스 설계 초기 과제",
            course_name="DB101",
            due_date="2026-12-01 23:59",
            requirements="ERD 초안 제출",
            raw_notice="[DB101] 데이터베이스 설계 초기 공지 원문",
            status="todo",
        )
        self.other_id = db.create_task(
            title="운영체제 스케줄러 과제 (보존 대상)",
            course_name="OS202",
            due_date="2026-12-10 18:00",
            requirements="C 소스코드 제출",
            status="in_progress",
        )
        self.other_cl_id = db.create_checklist(self.other_id, "타 과제 체크리스트 보존 확인")

    def test_01_full_14_step_user_journey_and_db_integrity(self) -> None:
        """목록 진입 -> 상태 변경 -> 체크리스트 추가/완료 -> 수정 -> 새로고침 -> 완료 -> 삭제 취소/확정 14단계 검증."""
        # Step 1: 전체 과제 목록(/tasks)에서 대상 과제의 상세 페이지 진입 링크(/tasks/<id>?from=tasks) 확인
        tasks_api_list = self.client.get("/api/tasks").get_json()
        tasks_main_html = _extract_main_html(self.client.get("/tasks").get_data(as_text=True))
        list_res = _run_e2e_browser_script(
            tasks_main_html,
            """
            window.fetch = async function (url) {
              assertEq(url, '/api/tasks');
              return {
                ok: true, status: 200,
                headers: { get: function () { return 'application/json'; } },
                json: async function () { return data.tasks; }
              };
            };
            bootTasksScript();
            await tick();
            await tick();

            await runStep('step_01_enter_detail_from_tasks_list', function () {
              var link = document.querySelector('#tasks-list a.task-item[href="/tasks/' + data.targetId + '?from=tasks"]');
              assert(link !== null, '목록에 상세 진입 링크 존재');
              assertEq(link.querySelector('.task-title').textContent, '데이터베이스 설계 초기 과제');
            });
            """,
            extra_data={"tasks": tasks_api_list, "targetId": self.target_id},
            include_tasks_js=True,
        )
        self.assertEqual(list_res["failed"], [], list_res["failed"])

        # Step 2 ~ 7 (1차 세션: 상태 in_progress -> 체크리스트 추가 -> 완료 토글 -> 제목/과목/마감일/요구사항 수정)
        # 먼저 백엔드 Flask API에도 동일한 요청을 순차 실행해 실제 DB 상태와 응답 스키마를 동기화 검증
        r_step2 = self.client.put(f"/api/tasks/{self.target_id}", json={"status": "in_progress"})
        self.assertEqual(r_step2.status_code, 200)

        r_step3 = self.client.post(
            f"/api/tasks/{self.target_id}/checklists",
            json={"content": "ERD 정규화 검증 완료"},
        )
        self.assertEqual(r_step3.status_code, 201)
        created_cl = r_step3.get_json()
        cl_id = created_cl["id"]

        r_step4 = self.client.put(
            f"/api/tasks/{self.target_id}/checklists/{cl_id}",
            json={"is_done": True},
        )
        self.assertEqual(r_step4.status_code, 200)
        toggled_cl = r_step4.get_json()

        edit_payload = {
            "title": "데이터베이스 정규화 및 인덱싱 설계",
            "course_name": "데이터베이스시스템",
            "due_date": "2026-12-18 18:00",
            "requirements": "1. 3차 정규화 보고서 PDF\n2. DDL 스크립트 제출",
        }
        r_step5_6 = self.client.put(f"/api/tasks/{self.target_id}", json=edit_payload)
        self.assertEqual(r_step5_6.status_code, 200)
        updated_task_after_edit = r_step5_6.get_json()

        # DB 무결성 중간 확인 (Step 7 시점)
        db_after_edit = db.get_task(self.target_id)
        self.assertEqual(db_after_edit["title"], edit_payload["title"])
        self.assertEqual(db_after_edit["course_name"], edit_payload["course_name"])
        self.assertEqual(db_after_edit["due_date"], edit_payload["due_date"])
        self.assertEqual(db_after_edit["requirements"], edit_payload["requirements"])
        self.assertEqual(db_after_edit["status"], "in_progress")
        self.assertEqual(db_after_edit["raw_notice"], "[DB101] 데이터베이스 설계 초기 공지 원문")

        detail_main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.target_id}?from=tasks").get_data(as_text=True)
        )
        initial_task = {
            **updated_task_after_edit,
            "title": "데이터베이스 설계 초기 과제",
            "course_name": "DB101",
            "due_date": "2026-12-01 23:59",
            "requirements": "ERD 초안 제출",
            "status": "todo",
        }

        phase1_res = _run_e2e_browser_script(
            detail_main_html,
            """
            var currentTask = Object.assign({}, data.initialTask);
            var checklistItems = [];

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
                var patch = JSON.parse(opts.body);
                currentTask = Object.assign({}, currentTask, patch);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'POST' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                var body = JSON.parse(opts.body);
                assertEq(body, { content: 'ERD 정규화 검증 완료' });
                return {
                  ok: true, status: 201,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.createdCl; }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id + '/checklists/' + data.createdCl.id) {
                var clPatch = JSON.parse(opts.body);
                assertEq(clPatch, { is_done: true });
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return data.toggledCl; }
                };
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };

            bootDetailScript();
            await tick();
            await tick();

            await runStep('step_02_change_status_todo_to_in_progress', async function () {
              var inProg = document.querySelector('input[name="detail-status"][value="in_progress"]');
              inProg.checked = true;
              inProg.dispatchEvent(new Event('change'));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-status').textContent, '진행 중');
              assert(document.getElementById('detail-status').classList.contains('badge-in-progress'));
            });

            await runStep('step_03_add_checklist_item', async function () {
              document.getElementById('checklist-new-input').value = 'ERD 정규화 검증 완료';
              document.getElementById('checklist-add-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();
              assertEq(document.querySelectorAll('#checklist-list [data-checklist-item]').length, 1);
              assertEq(document.getElementById('checklist-done-count').textContent, '0');
              assertEq(document.getElementById('checklist-total-count').textContent, '1');
              assertEq(document.getElementById('checklist-percent').textContent, '0%');
            });

            await runStep('step_04_toggle_checklist_done', async function () {
              var toggle = document.querySelector('#checklist-list [data-checklist-toggle]');
              toggle.checked = true;
              toggle.dispatchEvent(new Event('change', { bubbles: true }));
              await tick();
              await tick();
              assert(document.querySelector('#checklist-list [data-checklist-item]').classList.contains('is-done'));
              assertEq(document.getElementById('checklist-done-count').textContent, '1');
              assertEq(document.getElementById('checklist-total-count').textContent, '1');
              assertEq(document.getElementById('checklist-percent').textContent, '100%');
            });

            await runStep('step_05_06_07_edit_title_course_due_requirements_and_verify_view', async function () {
              document.getElementById('edit-open-btn').click();
              document.getElementById('edit-title').value = '데이터베이스 정규화 및 인덱싱 설계';
              document.getElementById('edit-course_name').value = '데이터베이스시스템';
              document.getElementById('edit-due_date').value = '2026-12-18';
              document.getElementById('edit-due_time').value = '18:00';
              document.getElementById('edit-requirements').value = '1. 3차 정규화 보고서 PDF\\n2. DDL 스크립트 제출';

              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();

              assert(document.getElementById('detail-edit-form').hidden, '보기 모드 복귀');
              assertEq(document.getElementById('detail-title').textContent, '데이터베이스 정규화 및 인덱싱 설계');
              assertEq(document.getElementById('detail-course').textContent, '데이터베이스시스템');
              assertEq(document.getElementById('detail-due').textContent, '12월 18일 (금) 18:00');
              assertEq(document.getElementById('detail-requirements').textContent, '1. 3차 정규화 보고서 PDF\\n2. DDL 스크립트 제출');
              assertEq(document.getElementById('detail-status').textContent, '진행 중');
              assertEq(document.getElementById('detail-raw-notice').textContent, '[DB101] 데이터베이스 설계 초기 공지 원문');
              assertEq(document.getElementById('checklist-percent').textContent, '100%');
            });
            """,
            url_query="?from=tasks",
            extra_data={
                "initialTask": initial_task,
                "createdCl": created_cl,
                "toggledCl": toggled_cl,
            },
        )
        self.assertEqual(phase1_res["failed"], [], phase1_res["failed"])
        self.assertEqual(len(phase1_res["passed"]), 4)

        # Step 8 ~ 14 (2차 세션: 실제 DB에서 새로고침 로드 -> 상태 done 변경 -> 삭제 모달 취소 -> 실제 삭제 및 /tasks 이동 -> DB Cascade 확인)
        reloaded_task_from_api = self.client.get(f"/api/tasks/{self.target_id}").get_json()
        reloaded_checklists_from_api = self.client.get(
            f"/api/tasks/{self.target_id}/checklists"
        ).get_json()

        phase2_res = _run_e2e_browser_script(
            detail_main_html,
            """
            var currentTask = Object.assign({}, data.reloadedTask);
            var checklistItems = data.reloadedChecklists.slice();
            var deleteCalls = 0;
            var redirects = [];
            window.__testLocationAssign = function (url) { redirects.push(url); };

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
                var patch = JSON.parse(opts.body);
                currentTask = Object.assign({}, currentTask, patch);
                return {
                  ok: true, status: 200,
                  headers: { get: function () { return 'application/json'; } },
                  json: async function () { return currentTask; }
                };
              }
              if (method === 'DELETE' && url === '/api/tasks/' + currentTask.id) {
                deleteCalls += 1;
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

            await runStep('step_08_reload_preserves_edited_task_status_and_checklists', function () {
              assertEq(document.getElementById('detail-title').textContent, '데이터베이스 정규화 및 인덱싱 설계');
              assertEq(document.getElementById('detail-course').textContent, '데이터베이스시스템');
              assertEq(document.getElementById('detail-due').textContent, '12월 18일 (금) 18:00');
              assertEq(document.getElementById('detail-requirements').textContent, '1. 3차 정규화 보고서 PDF\\n2. DDL 스크립트 제출');
              assertEq(document.getElementById('detail-status').textContent, '진행 중');
              assertEq(document.getElementById('checklist-done-count').textContent, '1');
              assertEq(document.getElementById('checklist-total-count').textContent, '1');
              assertEq(document.getElementById('checklist-percent').textContent, '100%');
              assertEq(document.getElementById('detail-back-bottom').getAttribute('href'), '/tasks');
            });

            await runStep('step_09_change_status_to_done', async function () {
              var doneRadio = document.querySelector('input[name="detail-status"][value="done"]');
              doneRadio.checked = true;
              doneRadio.dispatchEvent(new Event('change'));
              await tick();
              await tick();
              assertEq(document.getElementById('detail-status').textContent, '완료');
              assert(document.getElementById('detail-status').classList.contains('badge-done'));
            });

            await runStep('step_10_11_open_delete_modal_then_cancel_preserves_data', function () {
              var backdrop = document.getElementById('delete-modal-backdrop');
              document.getElementById('delete-open-btn').click();
              assert(!backdrop.hidden && backdrop.classList.contains('is-open'));
              assertEq(
                document.getElementById('delete-modal-task-title').textContent,
                '데이터베이스 정규화 및 인덱싱 설계'
              );

              document.getElementById('delete-cancel-btn').click();
              assert(backdrop.hidden && !backdrop.classList.contains('is-open'));
              assertEq(deleteCalls, 0);
              assertEq(document.getElementById('detail-title').textContent, '데이터베이스 정규화 및 인덱싱 설계');
              assertEq(document.querySelectorAll('#checklist-list [data-checklist-item]').length, 1);
            });

            await runStep('step_12_13_reopen_delete_modal_confirm_and_redirect_to_tasks', async function () {
              document.getElementById('delete-open-btn').click();
              document.getElementById('delete-confirm-btn').click();
              await tick();
              await tick();
              assertEq(deleteCalls, 1);
              assertEq(redirects, ['/tasks']);
            });
            """,
            url_query="?from=tasks",
            extra_data={
                "reloadedTask": reloaded_task_from_api,
                "reloadedChecklists": reloaded_checklists_from_api,
            },
        )
        self.assertEqual(phase2_res["failed"], [], phase2_res["failed"])
        self.assertEqual(len(phase2_res["passed"]), 4)

        # Step 9 & 14 실제 백엔드 API 반영 및 DB Cascade/타 과제 보존 검증
        self.assertEqual(
            self.client.put(f"/api/tasks/{self.target_id}", json={"status": "done"}).status_code,
            200,
        )
        self.assertEqual(db.get_task(self.target_id)["status"], "done")

        del_resp = self.client.delete(f"/api/tasks/{self.target_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertIsNone(db.get_task(self.target_id))
        self.assertEqual(db.get_checklists(self.target_id), [])
        self.assertIsNone(db.get_checklist(cl_id))

        # 다른 과제 및 그 체크리스트는 영향 없이 보존됨
        other_task = db.get_task(self.other_id)
        self.assertIsNotNone(other_task)
        self.assertEqual(other_task["title"], "운영체제 스케줄러 과제 (보존 대상)")
        other_cls = db.get_checklists(self.other_id)
        self.assertEqual(len(other_cls), 1)
        self.assertEqual(other_cls[0]["id"], self.other_cl_id)

    def test_02_cross_feature_conflict_and_error_recovery_matrix(self) -> None:
        """수정·상태 변경·삭제·체크리스트 간 상호 잠금, 충돌 방지 및 오류 후 복구 통합 검증."""
        detail_main_html = _extract_main_html(
            self.client.get(f"/tasks/{self.target_id}").get_data(as_text=True)
        )
        initial_task = db.get_task(self.target_id)
        cl_id = db.create_checklist(self.target_id, "초기 항목")
        initial_cl = db.get_checklist(cl_id)

        conflict_res = _run_e2e_browser_script(
            detail_main_html,
            """
            var currentTask = Object.assign({}, data.task);
            var checklistItems = [data.checklist];
            var mode = 'normal';
            var resolvePendingStatus = null;
            var resolvePendingEdit = null;
            var resolvePendingDelete = null;
            var resolvePendingChecklist = null;
            var statusCalls = 0;
            var editCalls = 0;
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
                  json: async function () { return checklistItems.slice(); }
                };
              }
              if (method === 'PUT' && url === '/api/tasks/' + currentTask.id) {
                var body = JSON.parse(opts.body);
                if (body.title !== undefined) {
                  editCalls += 1;
                  if (mode === 'defer_edit') {
                    return new Promise(function (resolve) {
                      resolvePendingEdit = function (ok) {
                        if (ok) currentTask = Object.assign({}, currentTask, body);
                        resolve({
                          ok: ok, status: ok ? 200 : 500,
                          headers: { get: function () { return 'application/json'; } },
                          json: async function () { return ok ? currentTask : { error: '수정 저장 오류' }; }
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
                statusCalls += 1;
                if (mode === 'defer_status') {
                  return new Promise(function (resolve) {
                    resolvePendingStatus = function (ok) {
                      if (ok) currentTask = Object.assign({}, currentTask, body);
                      resolve({
                        ok: ok, status: ok ? 200 : 500,
                        headers: { get: function () { return 'application/json'; } },
                        json: async function () { return ok ? currentTask : { error: '상태 변경 오류' }; }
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
              if (method === 'DELETE' && url === '/api/tasks/' + currentTask.id) {
                deleteCalls += 1;
                return new Promise(function (resolve) {
                  resolvePendingDelete = function (ok) {
                    resolve({
                      ok: ok, status: ok ? 200 : 500,
                      headers: { get: function () { return 'application/json'; } },
                      json: async function () { return ok ? { message: 'ok' } : { error: '삭제 오류' }; }
                    });
                  };
                });
              }
              if (method === 'POST' && url === '/api/tasks/' + currentTask.id + '/checklists') {
                return new Promise(function (resolve) {
                  resolvePendingChecklist = function () {
                    var created = { id: 55, task_id: currentTask.id, content: JSON.parse(opts.body).content, is_done: false };
                    resolve({
                      ok: true, status: 201,
                      headers: { get: function () { return 'application/json'; } },
                      json: async function () { return created; }
                    });
                  };
                });
              }
              throw new Error('Unexpected fetch: ' + method + ' ' + url);
            };

            bootDetailScript();
            await tick();
            await tick();

            // 1) 상태 변경 중 수정 진입 및 삭제 모달 열기 시도 차단 -> 오류 후 잠금 해제
            await runStep('conflict_01_edit_and_delete_blocked_during_status_change_and_unlocked_on_error', async function () {
              mode = 'defer_status';
              var inProg = document.querySelector('input[name="detail-status"][value="in_progress"]');
              inProg.checked = true;
              inProg.dispatchEvent(new Event('change'));
              await tick();

              assert(document.getElementById('edit-open-btn').disabled, '상태 변경 중 수정 버튼 잠금');
              assert(document.getElementById('delete-open-btn').disabled, '상태 변경 중 삭제 버튼 잠금');
              document.getElementById('edit-open-btn').click();
              document.getElementById('delete-open-btn').click();
              assert(document.getElementById('detail-edit-form').hidden, '수정 모드 진입 차단');
              assert(document.getElementById('delete-modal-backdrop').hidden, '삭제 모달 진입 차단');

              // 상태 변경 API 오류 발생 후 잠금 해제 및 다른 기능 정상 사용 가능
              resolvePendingStatus(false);
              await tick();
              await tick();
              assert(!document.getElementById('edit-open-btn').disabled, '오류 후 수정 버튼 해제');
              assertEq(document.getElementById('detail-status').textContent, '시작 전');
            });

            // 2) 수정 모드 및 수정 저장 중 상태 변경 시도 차단 -> 오류 후 취소·잠금 해제
            await runStep('conflict_02_status_change_blocked_during_edit_save_and_unlocked_on_error', async function () {
              mode = 'defer_edit';
              document.getElementById('edit-open-btn').click();
              assert(document.getElementById('detail-content').hidden, '수정 모드에서는 상태 영역 숨김');

              document.getElementById('edit-title').value = '충돌 검증 제목';
              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();

              var doneRadio = document.querySelector('input[name="detail-status"][value="done"]');
              assert(doneRadio.disabled, '수정 저장 중 상태 라디오 잠금');
              var prevStatusCalls = statusCalls;
              doneRadio.checked = true;
              doneRadio.dispatchEvent(new Event('change'));
              await tick();
              assertEq(statusCalls, prevStatusCalls, '수정 저장 중 상태 변경 차단');

              resolvePendingEdit(false);
              await tick();
              await tick();
              assert(!document.getElementById('edit-cancel-btn').disabled, '수정 실패 후 취소 가능');
              document.getElementById('edit-cancel-btn').click();
              assert(!document.getElementById('detail-content').hidden, '보기 모드 복귀');
            });

            // 3) 삭제 진행 중 모든 다른 버튼 클릭 차단 -> 실패 후 다른 기능 사용 가능
            await runStep('conflict_03_all_controls_locked_during_delete_and_usable_after_error', async function () {
              document.getElementById('delete-open-btn').click();
              document.getElementById('delete-confirm-btn').click();
              await tick();

              assert(document.getElementById('edit-open-btn').disabled);
              assert(document.getElementById('checklist-new-input').disabled);
              assert(document.getElementById('checklist-add-btn').disabled);
              assert(document.querySelector('[data-checklist-toggle]').disabled);

              resolvePendingDelete(false);
              await tick();
              await tick();
              document.getElementById('delete-cancel-btn').click();
              assert(!document.getElementById('edit-open-btn').disabled, '삭제 실패 취소 후 모든 컨트롤 정상 해제');
              assert(!document.getElementById('checklist-new-input').disabled);
            });

            // 4) 체크리스트 요청 중 과제 수정 저장 (독립 리소스 병행 동작 및 잠금 해제 확인)
            await runStep('conflict_04_checklist_request_and_task_edit_complete_cleanly', async function () {
              mode = 'normal';
              document.getElementById('checklist-new-input').value = '병행 추가 항목';
              document.getElementById('checklist-add-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();

              assert(document.getElementById('checklist-add-btn').disabled, '체크리스트 추가 버튼은 잠금');
              assert(!document.getElementById('edit-open-btn').disabled, '과제 수정은 독립 진입 가능');

              document.getElementById('edit-open-btn').click();
              document.getElementById('edit-title').value = '병행 수정 완료 제목';
              document.getElementById('detail-edit-form').dispatchEvent(new Event('submit', { cancelable: true }));
              await tick();
              await tick();

              resolvePendingChecklist();
              await tick();
              await tick();

              assertEq(document.getElementById('detail-title').textContent, '병행 수정 완료 제목');
              assertEq(document.querySelectorAll('#checklist-list [data-checklist-item]').length, 2);
              assert(!document.getElementById('checklist-add-btn').disabled, '완료 후 모든 잠금 해제');
            });
            """,
            extra_data={"task": initial_task, "checklist": initial_cl},
        )
        self.assertEqual(conflict_res["failed"], [], conflict_res["failed"])
        self.assertEqual(len(conflict_res["passed"]), 4)

    def test_03_responsive_viewports_1440_768_390_integrated_ui(self) -> None:
        """데스크톱(1440x900)·태블릿(768x1024)·모바일(390x844) CSS 4종 적용 통합 반응형 검증."""
        cl_id = db.create_checklist(self.target_id, "반응형 레이아웃 체크리스트 항목")
        rendered_full = self.client.get(f"/tasks/{self.target_id}?from=tasks").get_data(
            as_text=True
        )
        task_data = db.get_task(self.target_id)
        checklists_data = [db.get_checklist(cl_id)]

        for w, h in ((1440, 900), (768, 1024), (390, 844)):
            with self.subTest(viewport=f"{w}x{h}"):
                metrics = _run_integrated_viewport_check(
                    rendered_full, task_data, checklists_data, w, h
                )
                self.assertEqual(metrics["innerWidth"], w)
                self.assertTrue(metrics["viewNoOverflow"], metrics)
                self.assertTrue(metrics["editNoOverflow"], metrics)
                self.assertTrue(metrics["modalNoOverflow"], metrics)
                self.assertTrue(metrics["statusInsideCard"], metrics)
                self.assertTrue(metrics["checklistLayoutOk"], metrics)
                self.assertTrue(metrics["noticeVisibleOk"], metrics)
                self.assertTrue(metrics["editInputsOk"], metrics)
                self.assertTrue(metrics["modalLayoutOk"], metrics)


if __name__ == "__main__":
    unittest.main()
