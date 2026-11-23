"""과제 등록 화면(/tasks/new) AI 공지 분석 진행 안내·취소 UI 프런트엔드 테스트.

실제 Flask가 렌더링한 /tasks/new <main> 마크업과 utils/api/task_form.js를 헤드리스 브라우저에서 실행합니다.
실제 Gemini API와 서버 요청은 사용하지 않습니다(`api.analyzeNotice`/`fetch`를 가짜로 대체).

10초/30초 안내와 3초 재분석 제한은 실시간 대기 없이 가짜 시계로 검증합니다:
- `performance.now`를 가짜 시간으로 교체하고,
- 1000ms 이상 `setTimeout`/`clearTimeout`만 가짜 타이머로 가로채며(0ms 틱은 실제 타이머 사용),
- `advance(ms)`로 가짜 시간을 흘려 보냅니다.
"""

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
STATIC_DIR = PROJECT_ROOT / "static"
UTILS_JS_PATH = STATIC_DIR / "js" / "utils.js"
API_JS_PATH = STATIC_DIR / "js" / "api.js"
TASK_FORM_JS_PATH = STATIC_DIR / "js" / "task_form.js"
CSS_FILES = ("tokens.css", "components.css", "layout.css", "pages.css")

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
        raise AssertionError("렌더링된 /tasks/new HTML에서 <main> 영역을 찾지 못했습니다.")
    return m.group(0)


# 모든 시나리오가 공유하는 JS 헬퍼: 가짜 시계, 제어 가능한 analyzeNotice 가짜, AbortController 추적
COMMON_JS = r"""
var realSetTimeout = window.setTimeout.bind(window);
var realClearTimeout = window.clearTimeout.bind(window);
var fakeNow = 0;
var fakeTimers = [];
var fakeTimerSeq = 1000000;
performance.now = function () { return fakeNow; };
window.setTimeout = function (fn, ms) {
  var extra = Array.prototype.slice.call(arguments, 2);
  if (!(ms >= 1000)) return realSetTimeout.apply(null, [fn, ms].concat(extra));
  var id = ++fakeTimerSeq;
  fakeTimers.push({ id: id, at: fakeNow + ms, fn: fn, args: extra });
  return id;
};
window.clearTimeout = function (id) {
  for (var i = 0; i < fakeTimers.length; i += 1) {
    if (fakeTimers[i].id === id) { fakeTimers.splice(i, 1); return; }
  }
  realClearTimeout(id);
};
function advance(ms) {
  var target = fakeNow + ms;
  for (;;) {
    var due = fakeTimers
      .filter(function (t) { return t.at <= target; })
      .sort(function (a, b) { return a.at - b.at || a.id - b.id; })[0];
    if (!due) break;
    fakeTimers.splice(fakeTimers.indexOf(due), 1);
    fakeNow = Math.max(fakeNow, due.at);
    due.fn.apply(null, due.args);
  }
  fakeNow = Math.max(fakeNow, target);
}
async function settle() { await tick(); await tick(); }

var RealAbortController = window.AbortController;
var createdControllers = [];
window.AbortController = function () {
  var c = new RealAbortController();
  createdControllers.push(c);
  return c;
};

function makeAbortError() {
  var e = new Error('요청이 취소되었습니다.');
  e.name = 'AbortError';
  e.aborted = true;
  return e;
}

var honorAbort = true;
var calls = [];
window.TaskPilot.api.analyzeNotice = function (raw, opts) {
  var call = { raw: raw, opts: opts, signal: opts && opts.signal };
  call.promise = new Promise(function (resolve, reject) {
    call.resolve = resolve;
    call.reject = reject;
  });
  if (call.signal) {
    call.signal.addEventListener('abort', function () {
      if (honorAbort) call.reject(makeAbortError());
    });
  }
  calls.push(call);
  return call.promise;
};
window.TaskPilot.api.createTask = function () { return new Promise(function () {}); };

function okData(title) {
  return {
    title: title || 'AI 분석 과제',
    course_name: '자료구조',
    due_date: '2026-12-01',
    due_time: '23:59',
    requirements: ['PDF 제출'],
    uncertain_fields: []
  };
}

bootTaskFormScript();

var rawEl = document.getElementById('raw_notice');
var analyzeBtn = document.getElementById('analyze-btn');
var analyzeLabel = document.getElementById('analyze-label');
var cancelBtn = document.getElementById('analyze-cancel-btn');
var progressEl = document.getElementById('analyze-progress');
var feedbackEl = document.getElementById('analyze-feedback');
var submitBtn = document.getElementById('submit-btn');
var titleEl = document.getElementById('title');

async function startAnalysis(rawText) {
  rawEl.value = rawText;
  analyzeBtn.click();
  await tick();
  return calls[calls.length - 1];
}
function assertIdle(msg) {
  assert(!isAnalyzingUi(), (msg || '') + ' 분석 중 UI가 남아 있음');
  assert(cancelBtn.hidden, (msg || '') + ' 취소 버튼 숨김');
  assertEq(progressEl.textContent, '', (msg || '') + ' 진행 안내 비움');
  assert(!analyzeBtn.disabled, (msg || '') + ' 분석 버튼 활성');
  assertEq(analyzeBtn.getAttribute('aria-busy'), 'false', (msg || '') + ' aria-busy');
  assert(!submitBtn.disabled, (msg || '') + ' 등록 버튼 활성');
}
function isAnalyzingUi() {
  return analyzeBtn.getAttribute('aria-busy') === 'true';
}
"""


def _render_new_task_main() -> str:
    rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
    return _extract_main_html(rendered)


def _run_scenarios(
    main_html: str,
    scenarios_js: str,
    *,
    with_css: bool = False,
    iframe_width: int | None = None,
    use_common: bool = True,
) -> dict:
    """시나리오를 헤드리스 브라우저에서 실행하고 {passed, failed} 결과를 반환합니다.

    `iframe_width`를 주면 페이지를 해당 폭의 iframe 안에서 실행합니다. 헤드리스 Chrome의 최소 창 폭은
    약 485px라 `--window-size=390`만으로는 `max-width: 480px` 미디어쿼리가 적용되지 않기 때문입니다.
    """
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    task_form_src = TASK_FORM_JS_PATH.read_text(encoding="utf-8")
    css_bundle = (
        "\n".join((STATIC_DIR / "css" / name).read_text(encoding="utf-8") for name in CSS_FILES)
        if with_css
        else ""
    )

    template = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>/*__CSS__*/</style>
</head>
<body>
/*__MAIN__*/
<pre id="ui-test-result"></pre>
<script>/*__UTILS__*/</script>
<script>/*__API__*/</script>
<script>
(function () {
  var out = { passed: [], failed: [] };
  function assert(cond, msg) { if (!cond) throw new Error(msg || 'Assertion failed'); }
  function assertEq(actual, expected, msg) {
    var a = JSON.stringify(actual);
    var e = JSON.stringify(expected);
    if (a !== e) throw new Error((msg || 'Mismatch') + ': actual=' + a + ', expected=' + e);
  }
  function tick() { return new Promise(function (resolve) { setTimeout(resolve, 0); }); }
  async function runScenario(name, fn) {
    try { await fn(); out.passed.push(name); }
    catch (err) { out.failed.push({ name: name, error: err && err.message ? err.message : String(err) }); }
  }
  function bootTaskFormScript() {
/*__TASK_FORM__*/
  }
  (async function () {
    try {
/*__COMMON__*/
/*__SCENARIOS__*/
    } catch (fatal) {
      out.failed.push({ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) });
    }
    document.getElementById('ui-test-result').textContent = JSON.stringify(out);
  })();
})();
</script>
</body>
</html>
"""
    html_doc = (
        template.replace("/*__CSS__*/", css_bundle)
        .replace("/*__MAIN__*/", main_html)
        .replace("/*__UTILS__*/", utils_src)
        .replace("/*__API__*/", api_src)
        .replace("/*__TASK_FORM__*/", task_form_src)
        .replace("/*__COMMON__*/", COMMON_JS if use_common else "")
        .replace("/*__SCENARIOS__*/", scenarios_js)
    )
    if iframe_width:
        # 내부 문서의 결과를 바깥 문서의 #ui-test-result로 복사해 --dump-dom에서 읽습니다.
        html_doc = (
            '<!DOCTYPE html><html><head><meta charset="UTF-8"></head><body style="margin:0">'
            f'<iframe id="f" style="width:{iframe_width}px;height:844px;border:0" '
            f'srcdoc="{html.escape(html_doc, quote=True)}"></iframe>'
            '<pre id="ui-test-result"></pre>'
            "<script>(function poll() {"
            "  var d = document.getElementById('f').contentDocument;"
            "  var r = d && d.getElementById('ui-test-result');"
            "  if (r && r.textContent.trim()) {"
            "    document.getElementById('ui-test-result').textContent = r.textContent;"
            "  } else { setTimeout(poll, 20); }"
            "})();</script></body></html>"
        )

    with tempfile.TemporaryDirectory(prefix="taskpilot_analyze_cancel_") as tmp_dir:
        tmp_path = Path(tmp_dir) / "analyze_cancel_test.html"
        profile_dir = Path(tmp_dir) / "profile"
        tmp_path.write_text(html_doc, encoding="utf-8")
        args = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--user-data-dir={profile_dir}",
            "--virtual-time-budget=5000",
            "--dump-dom",
            tmp_path.as_uri(),
        ]
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"브라우저 실행 실패(exit={proc.returncode}): {proc.stderr}")
        m = re.search(r'<pre id="ui-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
        if not m or not m.group(1).strip():
            raise AssertionError(f"브라우저 출력에서 #ui-test-result를 찾지 못했습니다:\n{proc.stdout}")
        return json.loads(html.unescape(m.group(1).strip()))


class AnalyzeCancelMarkupTest(IsolatedDbTestCase):
    """서버가 렌더링한 마크업에 취소 버튼·진행 안내 영역과 접근성 속성이 있는지 확인."""

    def test_01_markup_has_cancel_button_and_live_progress_region(self) -> None:
        rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
        main_html = _extract_main_html(rendered)

        cancel = re.search(r'<button\b[^>]*id="analyze-cancel-btn"[^>]*>', main_html)
        self.assertIsNotNone(cancel, "취소 버튼이 렌더링되어야 합니다.")
        cancel_tag = cancel.group(0)
        self.assertIn('type="button"', cancel_tag, "폼 제출을 일으키지 않는 button type")
        self.assertRegex(cancel_tag, r"\bhidden\b", "분석 중에만 보이도록 초기에는 숨김")

        progress = re.search(r'<p\b[^>]*id="analyze-progress"[^>]*>', main_html)
        self.assertIsNotNone(progress, "진행 안내 영역이 렌더링되어야 합니다.")
        progress_tag = progress.group(0)
        self.assertIn('role="status"', progress_tag)
        self.assertIn('aria-live="polite"', progress_tag)
        self.assertNotRegex(progress_tag, r"\bhidden\b", "라이브 영역은 항상 DOM에 보여야 알림이 안정적입니다.")


class AnalyzeProgressAndCancelUiTest(IsolatedDbTestCase):
    """진행 안내 단계, 취소, 재분석 제한, 요청 경쟁 상태를 헤드리스 브라우저에서 검증."""

    def _run(self, scenarios_js: str, expected_passed: int, **kwargs) -> None:
        result = _run_scenarios(_render_new_task_main(), scenarios_js, **kwargs)
        self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
        self.assertEqual(len(result["passed"]), expected_passed, result["passed"])

    def test_01_progress_stages_at_0_10_30_seconds_and_timer_cleanup(self) -> None:
        scenarios_js = r"""
        await runScenario('progress_start_immediately_with_busy_state', async function () {
          var call = await startAnalysis('공지 원문 A');
          assert(call, 'analyzeNotice 호출됨');
          assertEq(progressEl.getAttribute('data-stage'), 'start', '시작 단계');
          assert(progressEl.textContent.indexOf('분석하고 있습니다') !== -1, '시작 안내 문구');
          assertEq(analyzeLabel.textContent, 'AI 분석 중...', '기존 분석 중 표시 유지');
          assert(analyzeBtn.disabled, '분석 중 분석 버튼 비활성');
          assertEq(analyzeBtn.getAttribute('aria-busy'), 'true');
          assert(submitBtn.disabled, '분석 중 등록 버튼 비활성');
          assert(!cancelBtn.hidden, '분석 중 취소 버튼 표시');
          assertEq(progressEl.getAttribute('role'), 'status');
          assertEq(progressEl.getAttribute('aria-live'), 'polite');
          assertEq(fakeTimers.length, 1, '다음 단계(10초) 타이머 1개만 예약');
          call.resolve(okData());
          await settle();
        });

        await runScenario('progress_10s_and_30s_notices_from_request_start', async function () {
          var call = await startAnalysis('공지 원문 B');
          advance(9999);
          assertEq(progressEl.getAttribute('data-stage'), 'start', '9.999초까지는 시작 단계');
          advance(1);
          assertEq(progressEl.getAttribute('data-stage'), 'slow', '10초 안내');
          assert(progressEl.textContent.indexOf('시간이 조금 더 걸릴 수 있어요') !== -1, '10초 문구');
          advance(19999);
          assertEq(progressEl.getAttribute('data-stage'), 'slow', '29.999초까지는 10초 안내 유지');
          advance(1);
          assertEq(progressEl.getAttribute('data-stage'), 'long', '30초 안내');
          assert(progressEl.textContent.indexOf('시간이 걸리고 있습니다') !== -1, '30초 문구');
          assertEq(fakeTimers.length, 0, '마지막 단계 이후 남은 타이머 없음');
          assert(!cancelBtn.hidden, '30초 후에도 취소 가능');
          call.resolve(okData());
          await settle();
        });

        await runScenario('late_timer_uses_elapsed_time_not_timer_count', async function () {
          var call = await startAnalysis('공지 원문 C');
          fakeNow += 35000;   // 백그라운드 탭 등으로 타이머가 늦게 실행되는 상황
          advance(0);
          assertEq(progressEl.getAttribute('data-stage'), 'long', '늦은 타이머도 경과 시간 기준 단계');
          call.resolve(okData());
          await settle();
        });

        await runScenario('success_clears_progress_and_timers', async function () {
          var call = await startAnalysis('공지 원문 D');
          advance(10000);
          assertEq(progressEl.getAttribute('data-stage'), 'slow');
          call.resolve(okData('정상 응답 제목'));
          await settle();
          assertEq(titleEl.value, '정상 응답 제목', '응답이 폼에 반영');
          assertIdle('정상 응답 후');
          assertEq(fakeTimers.length, 0, '정상 응답 후 타이머 정리');
          advance(60000);
          assertEq(progressEl.textContent, '', '정리 후 시간이 지나도 안내가 다시 나타나지 않음');
        });

        await runScenario('error_response_clears_progress_and_timers', async function () {
          var call = await startAnalysis('공지 원문 E');
          call.reject(new Error('AI 분석 실패 테스트'));
          await settle();
          assert(!feedbackEl.hidden && feedbackEl.classList.contains('alert-error'), '일반 오류는 오류로 표시');
          assert(feedbackEl.textContent.indexOf('AI 분석 실패 테스트') !== -1);
          assertIdle('오류 후');
          assertEq(fakeTimers.length, 0, '오류 후 타이머 정리');
        });
        """
        self._run(scenarios_js, 5)

    def test_02_cancel_aborts_controller_and_is_not_reported_as_error(self) -> None:
        scenarios_js = r"""
        await runScenario('cancel_aborts_signal_and_shows_notice', async function () {
          titleEl.value = '기존 제목 유지';
          var call = await startAnalysis('취소할 공지 원문');
          assertEq(createdControllers.length >= 1, true, 'AbortController 생성');
          var controller = createdControllers[createdControllers.length - 1];
          assert(call.signal === controller.signal, 'analyzeNotice(raw, { signal })로 signal 전달');
          assert(!call.signal.aborted, '취소 전에는 abort 아님');
          advance(10000);

          cancelBtn.click();
          assert(call.signal.aborted, '취소 시 AbortController.abort() 호출');
          assert(cancelBtn.hidden, '취소 후 취소 버튼 숨김');
          assertEq(progressEl.textContent, '', '취소 후 진행 안내 정리');
          assertEq(analyzeBtn.getAttribute('aria-busy'), 'false');
          assert(!submitBtn.disabled, '취소 후 등록 버튼 다시 활성');
          assert(!feedbackEl.hidden, '취소 안내 표시');
          assert(!feedbackEl.classList.contains('alert-error'), '취소는 오류 스타일이 아님');
          assert(!feedbackEl.classList.contains('alert-warning'), '취소는 경고 스타일이 아님');
          var text = feedbackEl.textContent;
          assert(text.indexOf('화면에서의 대기만 취소했습니다') !== -1, '화면 대기만 취소 문구');
          assert(text.indexOf('서버에서 최대 45초') !== -1, '서버 45초 안내');
          assert(text.indexOf('API 사용량이 늘 수 있습니다') !== -1, 'API 사용량 안내');
          assert(document.getElementById('form-error').hidden, '등록 오류 배너 미표시');
          assertEq(titleEl.value, '기존 제목 유지', '취소해도 입력 내용 유지');

          // abort가 유발한 AbortError 거부가 늦게 처리돼도 오류로 바뀌지 않음
          await settle();
          assert(!feedbackEl.classList.contains('alert-error'), 'AbortError는 오류로 표시되지 않음');
          assert(feedbackEl.textContent.indexOf('화면에서의 대기만 취소했습니다') !== -1, '취소 안내 유지');
          assertEq(fakeTimers.length, 1, '남은 타이머는 3초 재분석 제한 1개뿐');
          advance(3000);
          assertEq(fakeTimers.length, 0);
        });

        await runScenario('late_non_abort_rejection_after_cancel_is_ignored', async function () {
          honorAbort = false;
          var call = await startAnalysis('취소 후 늦은 오류');
          cancelBtn.click();
          call.reject(new Error('늦게 도착한 서버 오류'));
          await settle();
          assert(!feedbackEl.classList.contains('alert-error'), '취소된 요청의 늦은 오류는 표시하지 않음');
          assert(feedbackEl.textContent.indexOf('늦게 도착한 서버 오류') === -1);
          honorAbort = true;
          advance(3000);
        });

        await runScenario('abort_error_without_cancel_is_silent_and_cleans_up', async function () {
          honorAbort = false;
          var call = await startAnalysis('외부 abort');
          call.reject(makeAbortError());
          await settle();
          assert(feedbackEl.hidden || !feedbackEl.classList.contains('alert-error'), 'AbortError는 오류로 표시되지 않음');
          assertIdle('AbortError 정리');
          assertEq(fakeTimers.length, 0);
          honorAbort = true;
        });

        await runScenario('network_error_still_shown_as_error', async function () {
          var call = await startAnalysis('네트워크 오류');
          call.reject(new window.TaskPilot.api.ApiError('서버에 연결할 수 없습니다. 테스트', 0));
          await settle();
          assert(feedbackEl.classList.contains('alert-error'), '네트워크 오류는 오류로 표시');
          assert(feedbackEl.textContent.indexOf('서버에 연결할 수 없습니다') !== -1);
          assertIdle('네트워크 오류 후');
        });
        """
        self._run(scenarios_js, 4)

    def test_03_reanalyze_is_limited_for_three_seconds_after_cancel(self) -> None:
        scenarios_js = r"""
        await runScenario('cooldown_blocks_then_allows_reanalysis', async function () {
          var first = await startAnalysis('재분석 제한 원문');
          cancelBtn.click();
          var callCount = calls.length;

          assertEq(analyzeBtn.getAttribute('aria-disabled'), 'true', '제한 중 aria-disabled');
          assert(analyzeLabel.textContent.indexOf('잠시 후') !== -1, '제한 중 버튼 문구');
          analyzeBtn.click();
          await tick();
          assertEq(calls.length, callCount, '제한 중 클릭은 새 요청을 시작하지 않음');

          advance(2999);
          analyzeBtn.click();
          await tick();
          assertEq(calls.length, callCount, '2.999초에도 제한 유지');
          assertEq(analyzeBtn.getAttribute('aria-disabled'), 'true');

          advance(1);
          assert(!analyzeBtn.hasAttribute('aria-disabled'), '3초 후 제한 해제');
          assertEq(analyzeLabel.textContent, 'AI로 공지 분석', '버튼 문구 복원');
          analyzeBtn.click();
          await tick();
          assertEq(calls.length, callCount + 1, '제한 종료 후 재분석 가능');
          assert(calls[calls.length - 1].signal !== first.signal, '새 요청은 새 AbortController 사용');
          assert(!calls[calls.length - 1].signal.aborted, '새 요청 signal은 abort되지 않음');
          assertEq(progressEl.getAttribute('data-stage'), 'start', '새 요청 진행 안내 시작');
          calls[calls.length - 1].resolve(okData());
          await settle();
          assertIdle('재분석 완료 후');
        });

        await runScenario('cooldown_does_not_block_form_submit_button', async function () {
          await startAnalysis('제한 중 등록');
          cancelBtn.click();
          assert(!submitBtn.disabled, '재분석 제한은 과제 등록을 막지 않음');
          advance(3000);
        });

        await runScenario('keyboard_focus_moves_to_analyze_button_after_cancel', async function () {
          await startAnalysis('포커스 이동');
          assert(cancelBtn.tabIndex >= 0, '취소 버튼은 키보드로 접근 가능');
          cancelBtn.focus();
          assert(document.activeElement === cancelBtn, '취소 버튼 포커스');
          cancelBtn.click();
          assert(document.activeElement === analyzeBtn, '취소 후 포커스가 분석 버튼으로 이동(포커스 유실 없음)');
          advance(3000);
        });

        await runScenario('keyboard_focus_moves_to_analyze_button_after_completion', async function () {
          var call = await startAnalysis('완료 후 포커스');
          cancelBtn.focus();
          call.resolve(okData());
          await settle();
          assert(document.activeElement === analyzeBtn, '정상 완료 후에도 포커스 유실 없음');
        });
        """
        self._run(scenarios_js, 4)

    def test_04_request_races_between_cancel_stale_responses_and_new_requests(self) -> None:
        scenarios_js = r"""
        await runScenario('stale_response_after_cancel_does_not_overwrite_new_request', async function () {
          honorAbort = false;   // 서버가 이미 처리 중이라 이전 요청이 나중에 정상 응답하는 상황
          titleEl.value = '';
          var a = await startAnalysis('요청 A 원문');
          cancelBtn.click();
          advance(3000);
          var b = await startAnalysis('요청 B 원문');
          assert(b !== a, '새 요청 시작');

          a.resolve(okData('A의 늦은 응답'));
          await settle();
          assertEq(titleEl.value, '', '이전 요청 응답이 폼을 덮어쓰지 않음');
          assert(feedbackEl.textContent.indexOf('원문이 변경') === -1, '단순 무효화에 원문 변경 경고가 나타나지 않음');
          assertEq(analyzeBtn.getAttribute('aria-busy'), 'true', '새 요청 분석 중 상태 유지');
          assert(!cancelBtn.hidden, '새 요청 취소 버튼 유지');
          assertEq(progressEl.getAttribute('data-stage'), 'start', '새 요청 진행 안내 유지');

          b.resolve(okData('B 응답'));
          await settle();
          assertEq(titleEl.value, 'B 응답', '새 요청 응답이 반영');
          assertIdle('B 완료 후');
          honorAbort = true;
        });

        await runScenario('previous_request_finally_does_not_reset_new_request_state', async function () {
          honorAbort = false;
          var a = await startAnalysis('요청 A2');
          cancelBtn.click();
          advance(3000);
          var b = await startAnalysis('요청 B2');

          a.reject(makeAbortError());   // 이전 요청의 catch/finally가 새 요청 시작 뒤 실행
          await settle();
          assertEq(analyzeBtn.getAttribute('aria-busy'), 'true', '이전 finally가 새 요청의 busy 상태를 풀지 않음');
          assert(analyzeBtn.disabled && submitBtn.disabled, '새 요청 중 버튼 비활성 유지');
          assert(!cancelBtn.hidden, '새 요청의 취소 버튼 유지');
          assertEq(progressEl.getAttribute('data-stage'), 'start');
          assert(!b.signal.aborted, '새 요청 signal은 영향받지 않음');
          assert(!feedbackEl.classList.contains('alert-error'));

          advance(10000);
          assertEq(progressEl.getAttribute('data-stage'), 'slow', '새 요청의 10초 안내는 정상 동작');

          cancelBtn.click();   // 새 요청도 정상적으로 취소 가능(소유권 확인)
          assert(b.signal.aborted, '새 요청만 abort');
          b.reject(makeAbortError());
          await settle();
          assert(feedbackEl.textContent.indexOf('화면에서의 대기만 취소했습니다') !== -1);
          advance(3000);
          honorAbort = true;
        });

        await runScenario('old_progress_timer_does_not_affect_new_request_stages', async function () {
          var a = await startAnalysis('요청 A3');
          advance(5000);
          cancelBtn.click();             // A의 10초 타이머(원래 t=10초)는 정리되어야 함
          advance(3000);                 // t=8초: 재분석 가능
          var b = await startAnalysis('요청 B3');
          advance(2000);                 // t=10초: A였다면 slow 시점, B는 경과 2초
          assertEq(progressEl.getAttribute('data-stage'), 'start', 'A의 타이머가 B 안내를 바꾸지 않음');
          advance(8000);                 // B 경과 10초
          assertEq(progressEl.getAttribute('data-stage'), 'slow', 'B 기준 10초 안내');
          b.resolve(okData());
          await settle();
        });

        await runScenario('raw_notice_changed_during_analysis_discards_response', async function () {
          titleEl.value = '';
          var call = await startAnalysis('원문 변경 전');
          rawEl.value = '분석 중에 바뀐 원문';
          call.resolve(okData('버려질 응답'));
          await settle();
          assertEq(titleEl.value, '', '원문이 바뀌면 이전 분석 결과 미반영');
          assert(feedbackEl.classList.contains('alert-warning'), '원문 변경 경고 표시');
          assert(feedbackEl.textContent.indexOf('원문이 변경되어') !== -1, '원문 변경 문구');
          assertIdle('원문 변경 후');
          assertEq(fakeTimers.length, 0, '원문 변경 경로에서도 타이머 정리');
        });

        await runScenario('cancelled_request_with_changed_raw_shows_only_cancel_notice', async function () {
          honorAbort = false;
          titleEl.value = '';
          var call = await startAnalysis('취소와 원문 변경');
          cancelBtn.click();
          rawEl.value = '취소 후 바뀐 원문';
          call.resolve(okData('버려질 응답 2'));
          await settle();
          assertEq(titleEl.value, '');
          assert(feedbackEl.textContent.indexOf('원문이 변경') === -1, '무효화된 요청에는 원문 변경 경고를 띄우지 않음');
          assert(feedbackEl.textContent.indexOf('화면에서의 대기만 취소했습니다') !== -1, '취소 안내 유지');
          advance(3000);
          honorAbort = true;
        });

        await runScenario('cancel_and_response_completion_overlap_cancel_wins', async function () {
          honorAbort = false;
          titleEl.value = '';
          var call = await startAnalysis('동시 발생 1');
          call.resolve(okData('동시 응답'));   // 응답은 이미 해결됐지만 처리 전
          cancelBtn.click();                    // 같은 틱에서 취소
          await settle();
          assertEq(titleEl.value, '', '취소가 먼저면 응답은 반영되지 않음');
          assert(feedbackEl.textContent.indexOf('화면에서의 대기만 취소했습니다') !== -1);
          assertIdle('겹침(취소 우선) 후');
          advance(3000);
          honorAbort = true;
        });

        await runScenario('response_applied_then_late_cancel_click_is_noop', async function () {
          titleEl.value = '';
          var call = await startAnalysis('동시 발생 2');
          call.resolve(okData('먼저 도착한 응답'));
          await settle();
          assertEq(titleEl.value, '먼저 도착한 응답', '응답 반영');
          var feedbackBefore = feedbackEl.textContent;
          var seqControllers = createdControllers.length;
          cancelBtn.click();   // 숨겨진 버튼이라도 늦은 취소 이벤트는 무시되어야 함
          await settle();
          assert(!call.signal.aborted, '완료된 요청에는 abort를 호출하지 않음');
          assertEq(feedbackEl.textContent, feedbackBefore, '늦은 취소는 UI를 바꾸지 않음');
          assertEq(fakeTimers.length, 0, '늦은 취소가 재분석 제한을 시작하지 않음');
          assert(!analyzeBtn.hasAttribute('aria-disabled'));
          assertIdle('늦은 취소 클릭 후');
        });

        await runScenario('double_cancel_click_is_idempotent', async function () {
          honorAbort = false;
          var call = await startAnalysis('이중 취소');
          cancelBtn.click();
          cancelBtn.click();
          assertEq(fakeTimers.length, 1, '재분석 제한 타이머는 1개');
          advance(3000);
          assertEq(fakeTimers.length, 0);
          honorAbort = true;
        });
        """
        self._run(scenarios_js, 8)

    def test_05_mobile_layout_and_accessibility_during_analysis(self) -> None:
        scenarios_js = r"""
        function rectOf(el) { return el.getBoundingClientRect(); }
        function overlaps(a, b) {
          return !(a.right <= b.left + 0.5 || b.right <= a.left + 0.5 || a.bottom <= b.top + 0.5 || b.bottom <= a.top + 0.5);
        }
        function withinViewport(r) {
          return r.left >= -0.5 && r.right <= document.documentElement.clientWidth + 0.5;
        }

        await runScenario('mobile_buttons_and_progress_do_not_overlap', async function () {
          var vw = document.documentElement.clientWidth;
          assert(vw <= 480, '모바일 폭(<=480px) 미디어쿼리가 적용되는 뷰포트여야 함: ' + vw);

          var call = await startAnalysis('모바일 공지');
          advance(30000);   // 가장 긴 안내 문구 상태에서 확인
          assertEq(progressEl.getAttribute('data-stage'), 'long');

          var rAnalyze = rectOf(analyzeBtn);
          var rCancel = rectOf(cancelBtn);
          var rProgress = rectOf(progressEl);
          assert(rAnalyze.width > 0 && rCancel.width > 0 && rProgress.height > 0, '요소 가시성');
          assert(!overlaps(rAnalyze, rCancel), '분석/취소 버튼 겹침 없음');
          assert(!overlaps(rCancel, rProgress), '취소 버튼/안내 문구 겹침 없음');
          assert(!overlaps(rAnalyze, rProgress), '분석 버튼/안내 문구 겹침 없음');
          assert(withinViewport(rAnalyze) && withinViewport(rCancel) && withinViewport(rProgress), '가로 범위 이탈 없음');
          assert(rCancel.height >= 36, '취소 버튼 터치 영역 충분: ' + rCancel.height);
          assert(rCancel.width >= vw * 0.5, '모바일에서 취소 버튼이 넓게 표시: ' + rCancel.width);
          assert(
            document.documentElement.scrollWidth <= document.documentElement.clientWidth,
            '가로 넘침 없음'
          );

          // 분석 중 버튼 비활성 표현
          assert(analyzeBtn.disabled, '분석 버튼 disabled');
          assert(parseFloat(getComputedStyle(analyzeBtn).opacity) < 1, '비활성 버튼은 흐리게 표시');
          assertEq(getComputedStyle(analyzeBtn).cursor, 'not-allowed');
          call.resolve(okData());
          await settle();
        });

        await runScenario('cancel_notice_and_cooldown_label_fit_mobile', async function () {
          await startAnalysis('모바일 취소');
          cancelBtn.click();
          var rFeedback = rectOf(feedbackEl);
          var rAnalyze = rectOf(analyzeBtn);
          assert(!feedbackEl.hidden && rFeedback.height > 0, '취소 안내 표시');
          assert(withinViewport(rFeedback) && withinViewport(rAnalyze), '취소 후 가로 범위 이탈 없음');
          assert(!overlaps(rAnalyze, rFeedback), '분석 버튼/취소 안내 겹침 없음');
          assert(analyzeBtn.scrollWidth <= analyzeBtn.clientWidth + 1, '제한 중 버튼 문구가 버튼을 넘치지 않음');
          assert(
            document.documentElement.scrollWidth <= document.documentElement.clientWidth,
            '취소 후 가로 넘침 없음'
          );
          advance(3000);
        });

        await runScenario('accessibility_attributes_and_dom_order', async function () {
          var call = await startAnalysis('접근성');
          assertEq(cancelBtn.tagName, 'BUTTON');
          assertEq(cancelBtn.getAttribute('type'), 'button');
          assert(cancelBtn.textContent.trim().length > 0, '취소 버튼에 텍스트 레이블');
          assert(!progressEl.contains(cancelBtn), '라이브 영역에 버튼이 포함되지 않음');
          assertEq(progressEl.getAttribute('aria-atomic'), 'true');
          assert(feedbackEl.getAttribute('aria-live') === 'polite', '취소 안내 라이브 영역');
          call.resolve(okData());
          await settle();
        });
        """
        self._run(scenarios_js, 3, with_css=True, iframe_width=390)


class ApiAnalyzeNoticeAbortTest(IsolatedDbTestCase):
    """api.analyzeNotice가 signal을 fetch에 연결하고 AbortError를 일반 오류와 구분하는지 검증."""

    def test_01_api_passes_signal_and_distinguishes_abort_from_network_error(self) -> None:
        scenarios_js = r"""
        var api = window.TaskPilot.api;
        var realFetch = window.fetch;
        function jsonResponse(obj, status) {
          return {
            ok: !status || status < 400,
            status: status || 200,
            headers: { get: function () { return 'application/json'; } },
            json: function () { return Promise.resolve(obj); }
          };
        }

        await runScenario('signal_is_forwarded_to_fetch', async function () {
          var seen = null;
          window.fetch = function (url, options) {
            seen = { url: url, options: options };
            return Promise.resolve(jsonResponse({ success: true, data: { title: 'x' } }));
          };
          var controller = new AbortController();
          var data = await api.analyzeNotice('공지', { signal: controller.signal });
          assertEq(data.title, 'x');
          assert(seen.options.signal === controller.signal, 'fetch 옵션에 signal 연결');
          assertEq(seen.url, '/api/ai/analyze-notice');
          assertEq(JSON.parse(seen.options.body), { raw_notice: '공지' }, '요청 본문 계약 유지');
        });

        await runScenario('no_signal_keeps_previous_call_shape', async function () {
          var seen = null;
          window.fetch = function (url, options) {
            seen = options;
            return Promise.resolve(jsonResponse({ success: true, data: { title: 'y' } }));
          };
          await api.analyzeNotice('공지');
          assert(!('signal' in seen), 'signal 없이 호출하면 fetch 옵션에 signal 없음');
        });

        await runScenario('abort_during_fetch_is_abort_error_not_network_error', async function () {
          window.fetch = function (url, options) {
            return new Promise(function (resolve, reject) {
              options.signal.addEventListener('abort', function () {
                reject(new DOMException('The user aborted a request.', 'AbortError'));
              });
            });
          };
          var controller = new AbortController();
          var pending = api.analyzeNotice('공지', { signal: controller.signal });
          controller.abort();
          var caught = null;
          try { await pending; } catch (e) { caught = e; }
          assert(caught !== null, '취소 시 거부됨');
          assert(api.isAbortError(caught), 'isAbortError(true)');
          assert(caught.message.indexOf('서버에 연결할 수 없습니다') === -1, '네트워크 오류 문구가 아님');
        });

        await runScenario('network_failure_is_not_abort_error', async function () {
          window.fetch = function () { return Promise.reject(new TypeError('Failed to fetch')); };
          var controller = new AbortController();
          var caught = null;
          try { await api.analyzeNotice('공지', { signal: controller.signal }); } catch (e) { caught = e; }
          assert(caught !== null);
          assert(!api.isAbortError(caught), '일반 네트워크 오류는 abort가 아님');
          assert(caught.message.indexOf('서버에 연결할 수 없습니다') !== -1, '기존 네트워크 오류 문구 유지');
          assertEq(caught.status, 0);
        });

        await runScenario('abort_while_reading_body_is_abort_error', async function () {
          var controller = new AbortController();
          window.fetch = function () {
            return Promise.resolve({
              ok: true,
              status: 200,
              headers: { get: function () { return 'application/json'; } },
              json: function () {
                controller.abort();
                return Promise.reject(new DOMException('aborted', 'AbortError'));
              }
            });
          };
          var caught = null;
          try { await api.analyzeNotice('공지', { signal: controller.signal }); } catch (e) { caught = e; }
          assert(caught !== null);
          assert(api.isAbortError(caught), '본문 수신 중 취소도 abort 오류');
          assert(caught.message.indexOf('해석할 수 없습니다') === -1, '해석 실패 오류로 바뀌지 않음');
        });

        await runScenario('server_error_is_not_abort_error', async function () {
          window.fetch = function () {
            return Promise.resolve(jsonResponse({ error: '서버 오류 테스트' }, 503));
          };
          var caught = null;
          try { await api.analyzeNotice('공지', { signal: new AbortController().signal }); } catch (e) { caught = e; }
          assert(caught !== null);
          assert(!api.isAbortError(caught));
          assertEq(caught.message, '서버 오류 테스트');
          assertEq(caught.status, 503);
        });

        await runScenario('non_abort_errors_have_no_abort_flags', async function () {
          assertEq(api.isAbortError(new Error('x')), false);
          assertEq(api.isAbortError(null), false);
          assertEq(api.isAbortError(undefined), false);
          assertEq(api.isAbortError(new api.ApiError('x', 500)), false);
          assertEq(api.isAbortError(new DOMException('a', 'AbortError')), true);
        });

        window.fetch = realFetch;
        """
        # task_form.js 부팅 없이 api.js만 검증(공통 가짜 헬퍼 불필요)
        result = _run_scenarios(_render_new_task_main(), scenarios_js, use_common=False)
        self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
        self.assertEqual(len(result["passed"]), 7, result["passed"])


if __name__ == "__main__":
    unittest.main()
