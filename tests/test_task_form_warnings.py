"""과제 등록 화면(/tasks/new) AI 분석 경고 UX 및 mergeNoticeAnalysis 프론트엔드 테스트."""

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
API_JS_PATH = PROJECT_ROOT / "static" / "js" / "api.js"
TASK_FORM_JS_PATH = PROJECT_ROOT / "static" / "js" / "task_form.js"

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


def _run_task_form_ui_scenarios(main_html: str, scenarios_js: str) -> dict:
    """실제 Flask가 렌더링한 /tasks/new <main> 마크업과 utils/api/task_form.js를 실행합니다."""
    browser = _find_headless_browser()
    utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
    api_src = API_JS_PATH.read_text(encoding="utf-8")
    task_form_src = TASK_FORM_JS_PATH.read_text(encoding="utf-8")

    html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8"></head>
<body>
{main_html}
<pre id="ui-test-result"></pre>
<script>
{utils_src}
</script>
<script>
{api_src}
</script>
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
  function tick() {{
    return new Promise(function (resolve) {{ setTimeout(resolve, 0); }});
  }}
  async function runScenario(name, fn) {{
    try {{
      await fn();
      out.passed.push(name);
    }} catch (err) {{
      out.failed.push({{ name: name, error: err && err.message ? err.message : String(err) }});
    }}
  }}
  function bootTaskFormScript() {{
    {task_form_src}
  }}
  (async function () {{
    try {{
      {scenarios_js}
    }} catch (fatal) {{
      out.failed.push({{ name: '__fatal__', error: fatal && fatal.message ? fatal.message : String(fatal) }});
    }}
    document.getElementById('ui-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
    with tempfile.TemporaryDirectory(prefix="taskpilot_form_warn_") as tmp_dir:
        tmp_path = Path(tmp_dir) / "task_form_test.html"
        profile_dir = Path(tmp_dir) / "profile"
        tmp_path.write_text(html_doc, encoding="utf-8")
        proc = subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--user-data-dir={profile_dir}",
                "--virtual-time-budget=5000",
                "--dump-dom",
                tmp_path.as_uri(),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"브라우저 실행 실패(exit={proc.returncode}): {proc.stderr}"
            )
        m = re.search(
            r'<pre id="ui-test-result">(.*?)</pre>', proc.stdout, re.DOTALL
        )
        if not m or not m.group(1).strip():
            raise AssertionError(
                f"브라우저 출력에서 #ui-test-result를 찾지 못했습니다:\n{proc.stdout}"
            )
        return json.loads(html.unescape(m.group(1).strip()))


class TaskFormWarningsFrontendTest(IsolatedDbTestCase):
    """과제 등록 폼의 AI 분석 경고 구분, 스크롤 처리, 등록 흐름 유지 검증."""

    def test_01_merge_notice_analysis_separates_ai_warnings_and_deduplicates(self) -> None:
        """utils.mergeNoticeAnalysis가 AI 경고/필드 안내 분리, 중복·공백 제거, 입력 병합을 수행."""
        rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
        main_html = _extract_main_html(rendered)

        scenarios_js = """
        var utils = window.TaskPilot.utils;

        await runScenario('dedup_and_blank_uncertain_fields', async function () {
          var merged = utils.mergeNoticeAnalysis(
            {
              title: '기존 제목',
              course_name: '기존 과목',
              due_date: '2026-12-01',
              due_time: '23:59',
              requirements: '',
              raw_notice: '원문 유지',
              status: 'in_progress'
            },
            {
              title: '새 과제명',
              course_name: null,
              due_date: null,
              due_time: null,
              requirements: ['PDF 제출'],
              uncertain_fields: ['   ', '경고 1', '경고 1', '  경고 2  ']
            }
          );
          assertEq(merged.aiWarnings, ['경고 1', '경고 2'], 'AI 경고 공백·중복 제거');
          assertEq(
            merged.fieldNotices,
            [
              '수강 과목명이 추출되지 않았습니다. 과목명을 확인해 주세요.',
              '마감일이 추출되지 않았습니다. 마감 날짜를 확인해 주세요.'
            ],
            '미추출 필드 안내 분리'
          );
          assertEq(
            merged.warnings,
            [
              '경고 1',
              '경고 2',
              '수강 과목명이 추출되지 않았습니다. 과목명을 확인해 주세요.',
              '마감일이 추출되지 않았습니다. 마감 날짜를 확인해 주세요.'
            ],
            '하위 호환 통합 warnings 배열'
          );
          assertEq(merged.values.title, '새 과제명');
          assertEq(merged.values.course_name, '기존 과목');
          assertEq(merged.values.raw_notice, '원문 유지');
          assertEq(merged.values.status, 'in_progress');
        });

        await runScenario('empty_uncertain_and_all_fields_present_has_no_warnings', async function () {
          var merged = utils.mergeNoticeAnalysis(
            { title: '', course_name: '', due_date: '', due_time: '', requirements: '', raw_notice: 'x', status: 'todo' },
            {
              title: '완전한 과제',
              course_name: '자료구조',
              due_date: '2026-12-10',
              due_time: '23:59',
              requirements: ['소스코드 제출'],
              uncertain_fields: []
            }
          );
          assertEq(merged.aiWarnings, []);
          assertEq(merged.fieldNotices, []);
          assertEq(merged.warnings, []);
        });
        """
        result = _run_task_form_ui_scenarios(main_html, scenarios_js)
        self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
        self.assertEqual(len(result["passed"]), 2)

    def test_02_ui_renders_ai_warnings_scrolls_and_keeps_submit_enabled(self) -> None:
        """단건/복수 AI 경고 구분 표시, 빈 배열 성공 안내, scrollIntoView, 과제 등록 유지 검증."""
        rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
        main_html = _extract_main_html(rendered)

        scenarios_js = """
        var scrollCalls = [];
        var feedbackEl = document.getElementById('analyze-feedback');
        feedbackEl.scrollIntoView = function (opts) {
          scrollCalls.push(opts || null);
        };

        var createdPayloads = [];
        window.TaskPilot.api.createTask = function (payload) {
          createdPayloads.push(payload);
          return new Promise(function () {});
        };
        var nextAnalyzeResponse = null;
        window.TaskPilot.api.analyzeNotice = async function () {
          return nextAnalyzeResponse;
        };

        bootTaskFormScript();

        var rawEl = document.getElementById('raw_notice');
        var analyzeBtn = document.getElementById('analyze-btn');
        var submitBtn = document.getElementById('submit-btn');

        // 1) uncertain_fields 1개 + 필드 누락 안내 구분 및 scrollIntoView 검증
        await runScenario('single_ai_warning_and_field_notice_separated_with_scroll', async function () {
          scrollCalls = [];
          rawEl.value = '공지 원문 테스트 1';
          nextAnalyzeResponse = {
            title: 'ER 다이어그램 설계',
            course_name: null,
            due_date: '2026-12-11',
            due_time: null,
            requirements: ['PDF 제출'],
            uncertain_fields: ['수업 시작 시각이 명시되지 않음']
          };
          analyzeBtn.click();
          await tick();

          assert(!feedbackEl.hidden, '경고 배너가 표시되어야 함');
          assert(feedbackEl.classList.contains('alert-warning'), 'alert-warning 클래스 적용');
          assertEq(scrollCalls.length, 1, '경고 시 scrollIntoView 1회 호출');
          assertEq(scrollCalls[0], { behavior: 'smooth', block: 'nearest' });

          var aiGroup = feedbackEl.querySelector('.analyze-feedback-group-ai');
          var fieldGroup = feedbackEl.querySelector('.analyze-feedback-group-fields');
          assert(aiGroup !== null, 'AI 확인 필요 그룹 존재');
          assert(fieldGroup !== null, '입력 보완 그룹 존재');
          assert(aiGroup.textContent.indexOf('AI 확인 필요') !== -1);
          assert(aiGroup.textContent.indexOf('수업 시작 시각이 명시되지 않음') !== -1);
          assert(fieldGroup.textContent.indexOf('입력 보완') !== -1);
          assert(fieldGroup.textContent.indexOf('수강 과목명') !== -1);
          assert(fieldGroup.textContent.indexOf('마감 시간') !== -1);
          assert(!submitBtn.disabled, '경고가 있어도 등록 버튼은 비활성화되지 않아야 함');
        });

        // 2) 복수 AI 경고(복수 과제 경고 포함) 전체 표시 및 강조 클래스 적용 검증
        await runScenario('multiple_ai_warnings_all_rendered_and_multitask_highlighted', async function () {
          scrollCalls = [];
          rawEl.value = '복수 과제 공지 원문';
          nextAnalyzeResponse = {
            title: '요구사항 명세서 작성',
            course_name: '소프트웨어공학',
            due_date: '2026-12-08',
            due_time: '23:59',
            requirements: ['Word(.docx) 제출'],
            uncertain_fields: [
              '공지 내에 2건의 과제가 존재함(두 번째 과제: UI 프로토타입 2026-12-15 14:00)',
              '제출 파일 용량 제한 확인 필요'
            ]
          };
          analyzeBtn.click();
          await tick();

          assertEq(scrollCalls.length, 1);
          var aiItems = feedbackEl.querySelectorAll('.analyze-feedback-group-ai li');
          assertEq(aiItems.length, 2, 'AI 경고 2건 모두 표시');
          assert(aiItems[0].classList.contains('analyze-feedback-item-priority'), '복수 과제 경고 강조 클래스');
          assert(!aiItems[1].classList.contains('analyze-feedback-item-priority'), '일반 AI 경고는 기본 스타일');
          assert(feedbackEl.querySelector('.analyze-feedback-group-fields') === null, '필드 누락 없으면 입력 보완 그룹 미표시');
        });

        // 3) 빈 배열이고 모든 필드 추출 시 성공 안내 유지 및 불필요한 경고·스크롤 없음
        await runScenario('empty_uncertain_fields_shows_success_without_warning_or_scroll', async function () {
          scrollCalls = [];
          rawEl.value = '완전한 단일 과제 공지';
          nextAnalyzeResponse = {
            title: '단일 과제',
            course_name: '웹프로그래밍',
            due_date: '2026-12-04',
            due_time: '18:00',
            requirements: ['ZIP 제출'],
            uncertain_fields: []
          };
          analyzeBtn.click();
          await tick();

          assert(!feedbackEl.hidden);
          assert(feedbackEl.classList.contains('alert-success'), '성공 안내 유지');
          assert(!feedbackEl.classList.contains('alert-warning'), '경고 클래스 미포함');
          assertEq(scrollCalls.length, 0, '성공 안내 시 scrollIntoView 미호출');
          assert(feedbackEl.querySelector('.analyze-feedback-group') === null, '경고 그룹 미생성');
        });

        // 4) 경고가 있는 상태에서도 기존 과제 등록 흐름 정상 동작 및 uncertain_fields 미전송 검증
        await runScenario('task_submission_works_with_warnings_and_omits_uncertain_fields', async function () {
          rawEl.value = '등록 검증용 공지';
          nextAnalyzeResponse = {
            title: '경고 포함 과제',
            course_name: '운영체제',
            due_date: '2026-12-20',
            due_time: '23:59',
            requirements: ['보고서 제출'],
            uncertain_fields: ['별도 과제 1건 추가 확인 필요']
          };
          analyzeBtn.click();
          await tick();

          assert(feedbackEl.classList.contains('alert-warning'));
          document.getElementById('task-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
          await tick();

          assertEq(createdPayloads.length, 1, '경고가 있어도 createTask 정상 호출');
          assertEq(createdPayloads[0].title, '경고 포함 과제');
          assertEq(createdPayloads[0].course_name, '운영체제');
          assertEq(createdPayloads[0].due_date, '2026-12-20 23:59');
          assert(!('uncertain_fields' in createdPayloads[0]), 'DB 저장 payload에 uncertain_fields 미포함');
        });
        """
        result = _run_task_form_ui_scenarios(main_html, scenarios_js)
        self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
        self.assertEqual(len(result["passed"]), 4)

    def test_03_multitask_warning_highlighting_patterns_and_negatives(self) -> None:
        """복수 과제 경고 강조 긍정 패턴(기존·신규)과 일반 날짜·숫자·단일 과제 비오탐 검증."""
        rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
        main_html = _extract_main_html(rendered)

        scenarios_js = """
        var feedbackEl = document.getElementById('analyze-feedback');
        var scrollCalls = [];
        feedbackEl.scrollIntoView = function (opts) {
          scrollCalls.push(opts || null);
        };

        var nextAnalyzeResponse = null;
        window.TaskPilot.api.analyzeNotice = async function () {
          return nextAnalyzeResponse;
        };

        bootTaskFormScript();

        var rawEl = document.getElementById('raw_notice');
        var analyzeBtn = document.getElementById('analyze-btn');

        var positiveWarnings = [
          '공지 내에 2건의 과제가 존재함',
          '2개 과제 확인 필요',
          '복수 과제가 포함되어 있음',
          '별도 과제 1건 추가 확인 필요',
          '두 번째 과제: PPT 제출',
          '추가 과제가 공지에 있음',
          '나머지 과제는 별도 등록 필요',
          '여러 과제 안내가 함께 있음',
          '여러 개의 과제가 혼합되어 있음',
          '3개 과제 중 1개만 추출됨',
          '4건의 과제가 공지됨',
          '3개 이상의 과제가 포함되어 있음',
          '두 개의 과제가 함께 공지됨'
        ];

        var negativeWarnings = [
          '단일 과제 안내 확인 필요',
          '1건의 과제 마감 시간 확인 필요',
          '2026-12-04 18:00 날짜 및 시간 확인 필요',
          '제출 파일 3개 첨부 여부 확인 필요',
          'A4 5페이지 이내 분량 제한 확인 필요'
        ];

        await runScenario('positive_multitask_patterns_highlighted', async function () {
          scrollCalls = [];
          rawEl.value = '복수 과제 패턴 테스트';
          nextAnalyzeResponse = {
            title: '대표 과제',
            course_name: '소프트웨어공학',
            due_date: '2026-12-10',
            due_time: '23:59',
            requirements: ['PDF 제출'],
            uncertain_fields: positiveWarnings
          };
          analyzeBtn.click();
          await tick();

          assert(!feedbackEl.hidden && feedbackEl.classList.contains('alert-warning'));
          assertEq(scrollCalls.length, 1);
          var items = feedbackEl.querySelectorAll('.analyze-feedback-group-ai li');
          assertEq(items.length, positiveWarnings.length);
          for (var i = 0; i < items.length; i++) {
            assert(
              items[i].classList.contains('analyze-feedback-item-priority'),
              '강조 누락: ' + positiveWarnings[i]
            );
          }
        });

        await runScenario('negative_single_date_number_patterns_not_highlighted', async function () {
          scrollCalls = [];
          rawEl.value = '일반 경고 비오탐 테스트';
          nextAnalyzeResponse = {
            title: '단일 과제',
            course_name: null,
            due_date: '2026-12-10',
            due_time: null,
            requirements: ['PDF 제출'],
            uncertain_fields: ['', '   '].concat(negativeWarnings)
          };
          analyzeBtn.click();
          await tick();

          assert(!feedbackEl.hidden && feedbackEl.classList.contains('alert-warning'));
          assertEq(scrollCalls.length, 1);
          var aiItems = feedbackEl.querySelectorAll('.analyze-feedback-group-ai li');
          assertEq(aiItems.length, negativeWarnings.length, '빈 문자열 제외 일반 AI 경고만 표시');
          for (var i = 0; i < aiItems.length; i++) {
            assert(
              !aiItems[i].classList.contains('analyze-feedback-item-priority'),
              '일반 경고 오탐 강조: ' + negativeWarnings[i]
            );
          }

          var fieldItems = feedbackEl.querySelectorAll('.analyze-feedback-group-fields li');
          assertEq(fieldItems.length, 2, '입력 보완 안내 그룹 분리 유지');
          for (var j = 0; j < fieldItems.length; j++) {
            assert(!fieldItems[j].classList.contains('analyze-feedback-item-priority'));
          }
        });
        """
        result = _run_task_form_ui_scenarios(main_html, scenarios_js)
        self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
        self.assertEqual(len(result["passed"]), 2)

    def test_04_case08_multitask_warning_ui_lifecycle_and_mobile_layout(self) -> None:
        """CASE-08 실제 Gemini 응답 기준 복수 과제 경고 표시·유지·재분석·저장·모바일 레이아웃 검증."""
        rendered = app_module.app.test_client().get("/tasks/new").get_data(as_text=True)
        main_html = _extract_main_html(rendered)
        css_dir = PROJECT_ROOT / "static" / "css"
        css_bundle = "\n".join(
            (css_dir / name).read_text(encoding="utf-8")
            for name in ("tokens.css", "components.css", "layout.css", "pages.css")
        )
        utils_src = UTILS_JS_PATH.read_text(encoding="utf-8")
        api_src = API_JS_PATH.read_text(encoding="utf-8")
        task_form_src = TASK_FORM_JS_PATH.read_text(encoding="utf-8")

        case08_response = {
            "title": "과제 A - 이진 탐색 트리 구현",
            "course_name": "자료구조",
            "due_date": "2026-12-08",
            "due_time": "23:59",
            "requirements": [".cpp 파일 제출"],
            "uncertain_fields": [
                "공지에 서로 다른 과제가 2개 이상 포함되어 있어 대표 과제 1개(과제 A)만 추출하였으며, "
                "누락된 과제(과제 B - 레드블랙 트리 보고서, 마감일시: 2026-12-15 14:00)가 존재합니다."
            ],
        }

        html_doc = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>{css_bundle}</style>
</head>
<body>
{main_html}
<pre id="ui-test-result"></pre>
<script>{utils_src}</script>
<script>{api_src}</script>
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
  function tick() {{
    return new Promise(function (resolve) {{ setTimeout(resolve, 0); }});
  }}

  var case08Response = {json.dumps(case08_response, ensure_ascii=False)};
  var shouldFailCreate = true;
  var createdPayloads = [];

  window.TaskPilot.api.analyzeNotice = async function () {{
    return JSON.parse(JSON.stringify(case08Response));
  }};
  window.TaskPilot.api.createTask = function (payload) {{
    if (shouldFailCreate) {{
      return Promise.reject(new Error('임시 저장 실패 테스트'));
    }}
    createdPayloads.push(payload);
    return new Promise(function () {{}});
  }};

  {task_form_src}

  (async function () {{
    try {{
      var rawEl = document.getElementById('raw_notice');
      var analyzeBtn = document.getElementById('analyze-btn');
      var feedbackEl = document.getElementById('analyze-feedback');
      var formEl = document.getElementById('task-form');

      // 1) CASE-08 분석 반영: 과제 A 필드 및 과제 B 누락 경고 검증
      rawEl.value = '자료구조 과제 A(2026-12-08 23:59) 및 과제 B(2026-12-15 14:00) 공지';
      analyzeBtn.click();
      await tick();

      assertEq(document.getElementById('title').value, '과제 A - 이진 탐색 트리 구현', '과제 A 제목');
      assertEq(document.getElementById('course_name').value, '자료구조', '과목명');
      assertEq(document.getElementById('due_date').value, '2026-12-08', '마감 날짜');
      assertEq(document.getElementById('due_time').value, '23:59', '마감 시간');
      assertEq(document.getElementById('requirements').value, '.cpp 파일 제출', '요구사항');
      assert(!feedbackEl.hidden && feedbackEl.classList.contains('alert-warning'), '경고 배너 표시');

      var aiItems = feedbackEl.querySelectorAll('.analyze-feedback-group-ai li');
      assertEq(aiItems.length, 1, '복수 과제 경고 1건 표시');
      assert(aiItems[0].classList.contains('analyze-feedback-item-priority'), '복수 과제 강조 클래스');
      var warnText = aiItems[0].textContent;
      assert(warnText.indexOf('대표 과제 1개(과제 A)만 추출') !== -1, '대표 과제 1개 추출 안내');
      assert(warnText.indexOf('과제 B - 레드블랙 트리 보고서') !== -1, '과제 B 제목 보존');
      assert(warnText.indexOf('2026-12-15 14:00') !== -1, '과제 B 마감 일시 보존');
      out.passed.push('case08_fields_and_warning_rendered');

      // 2) 모바일 레이아웃 가시성 및 가로 넘침 없음 검증
      var rect = feedbackEl.getBoundingClientRect();
      assert(rect.width > 0 && rect.height > 0, '모바일 경고 영역 가시성');
      assert(rect.left >= 0 && rect.right <= document.documentElement.clientWidth + 0.5, '모바일 경고 영역 좌우 초과 없음: ' + rect.right);
      assert(
        document.documentElement.scrollWidth <= document.documentElement.clientWidth,
        '모바일 가로 넘침 없음: scrollWidth=' + document.documentElement.scrollWidth + ', clientWidth=' + document.documentElement.clientWidth
      );
      out.passed.push('mobile_layout_no_overflow');

      // 3) 수동 입력 수정 시 경고 유지 및 비중복 검증
      var titleEl = document.getElementById('title');
      titleEl.value = '과제 A - 이진 탐색 트리 구현(수정)';
      titleEl.dispatchEvent(new Event('input', {{ bubbles: true }}));
      var reqEl = document.getElementById('requirements');
      reqEl.value = '.cpp 파일 제출\\n테스트 케이스 포함';
      reqEl.dispatchEvent(new Event('input', {{ bubbles: true }}));
      assert(!feedbackEl.hidden, '수동 수정 후에도 경고 유지');
      assertEq(feedbackEl.querySelectorAll('.analyze-feedback-group-ai li').length, 1, '수동 수정 후 경고 비중복');
      out.passed.push('manual_edit_preserves_warning');

      // 4) 재분석 시 경고 비중복 검증
      analyzeBtn.click();
      await tick();
      assertEq(feedbackEl.querySelectorAll('.analyze-feedback-group-ai li').length, 1, '재분석 후에도 경고 1건 유지');
      out.passed.push('reanalyze_no_duplicate_warning');

      // 5) 저장 실패 후에도 경고 유지 + 성공 시 과제 A payload 전송 검증
      formEl.dispatchEvent(new Event('submit', {{ bubbles: true, cancelable: true }}));
      await tick();
      assert(!document.getElementById('form-error').hidden, '저장 실패 배너 표시');
      assert(!feedbackEl.hidden, '저장 실패 시에도 경고 유지');
      assertEq(feedbackEl.querySelectorAll('.analyze-feedback-group-ai li').length, 1, '저장 실패 후 경고 비중복');

      shouldFailCreate = false;
      formEl.dispatchEvent(new Event('submit', {{ bubbles: true, cancelable: true }}));
      await tick();
      assertEq(createdPayloads.length, 1, '과제 A 저장 호출');
      assertEq(createdPayloads[0].title, '과제 A - 이진 탐색 트리 구현');
      assertEq(createdPayloads[0].due_date, '2026-12-08 23:59');
      assert(!('uncertain_fields' in createdPayloads[0]), 'uncertain_fields 미전송');
      out.passed.push('submit_failure_and_success_preserve_consistency');
    }} catch (err) {{
      out.failed.push({{ name: 'case08_ui', error: err && err.message ? err.message : String(err) }});
    }}
    document.getElementById('ui-test-result').textContent = JSON.stringify(out);
  }})();
}})();
</script>
</body>
</html>
"""
        browser = _find_headless_browser()
        with tempfile.TemporaryDirectory(prefix="taskpilot_case08_ui_") as tmp_dir:
            tmp_path = Path(tmp_dir) / "case08_mobile.html"
            profile_dir = Path(tmp_dir) / "profile"
            tmp_path.write_text(html_doc, encoding="utf-8")
            proc = subprocess.run(
                [
                    str(browser),
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--window-size=390,844",
                    f"--user-data-dir={profile_dir}",
                    "--virtual-time-budget=5000",
                    "--dump-dom",
                    tmp_path.as_uri(),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            m = re.search(r'<pre id="ui-test-result">(.*?)</pre>', proc.stdout, re.DOTALL)
            self.assertIsNotNone(m, proc.stdout)
            result = json.loads(html.unescape(m.group(1).strip()))
            self.assertEqual(result["failed"], [], f"실패 케이스: {result['failed']}")
            self.assertEqual(len(result["passed"]), 5)


if __name__ == "__main__":
    unittest.main()
