/* 과제 등록 화면: AI 공지 분석 자동 채우기 + 입력 검증 → POST /api/tasks → 대시보드 이동 */
(function () {
  'use strict';

  var utils = window.TaskPilot.utils;
  var api = window.TaskPilot.api;

  var form = document.getElementById('task-form');
  if (!form) return;

  var submitBtn = document.getElementById('submit-btn');
  var submitLabel = document.getElementById('submit-label');
  var analyzeBtn = document.getElementById('analyze-btn');
  var analyzeLabel = document.getElementById('analyze-label');
  var analyzeFeedback = document.getElementById('analyze-feedback');
  var banner = document.getElementById('form-error');
  var counter = document.getElementById('title-counter');
  var requirementsField = document.getElementById('requirements');
  var FIELDS = ['title', 'due_date', 'due_time', 'status'];
  var isSubmitting = false;
  var isAnalyzing = false;
  var analyzeRequestSeq = 0;

  function el(name) { return document.getElementById(name); }

  function selectedStatus() {
    var checked = form.querySelector('input[name="status"]:checked');
    return checked ? checked.value : '';
  }

  function readValues() {
    return {
      title: el('title').value,
      course_name: el('course_name').value,
      due_date: el('due_date').value,
      due_time: el('due_time').value,
      status: selectedStatus(),
      requirements: el('requirements').value,
      raw_notice: el('raw_notice').value
    };
  }

  function clearFieldError(name) {
    var err = el(name + '-error');
    if (err) { err.textContent = ''; err.hidden = true; }
    var input = el(name);
    if (input) { input.classList.remove('is-invalid'); input.removeAttribute('aria-invalid'); }
  }

  function clearErrors() {
    FIELDS.forEach(clearFieldError);
    banner.hidden = true;
    banner.textContent = '';
  }

  function showFieldError(name, message) {
    var err = el(name + '-error');
    if (err) { err.textContent = message; err.hidden = false; }
    var input = el(name);
    if (input) { input.classList.add('is-invalid'); input.setAttribute('aria-invalid', 'true'); }
  }

  function showBanner(message) {
    banner.textContent = message;  // textContent: 서버 오류 메시지도 HTML로 해석하지 않음
    banner.hidden = false;
    banner.scrollIntoView({ block: 'nearest' });
  }

  function updateTitleCounter() {
    var len = el('title').value.length;
    counter.textContent = len + '/' + utils.TITLE_MAX;
    counter.classList.toggle('is-over-limit', len > utils.TITLE_MAX);
  }

  function clearAnalyzeFeedback() {
    if (!analyzeFeedback) return;
    while (analyzeFeedback.firstChild) {
      analyzeFeedback.removeChild(analyzeFeedback.firstChild);
    }
    analyzeFeedback.className = 'alert';
    analyzeFeedback.hidden = true;
  }

  function isMultiTaskWarning(text) {
    var str = typeof text === 'string' ? text : '';
    if (!str) return false;
    return /(?:2건|2개|복수|별도\s*과제|두\s*번째\s*과제|추가\s*과제|나머지\s*과제|여러\s*(?:개의\s*)?과제|다수의\s*과제|또\s*다른\s*과제|(?:^|[^\d])(?:[2-9]|[1-9]\d+)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제|(?:두|세|네)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제)/.test(str);
  }

  function appendFeedbackGroup(groupClass, badgeClass, badgeText, groupTitle, items, highlightMultiTask) {
    if (!Array.isArray(items) || items.length === 0) return;

    var group = document.createElement('div');
    group.className = 'analyze-feedback-group ' + groupClass;

    var titleRow = document.createElement('p');
    titleRow.className = 'analyze-feedback-group-title';

    var badge = document.createElement('span');
    badge.className = 'analyze-feedback-badge ' + badgeClass;
    badge.textContent = badgeText;
    titleRow.appendChild(badge);
    titleRow.appendChild(document.createTextNode(' ' + groupTitle));
    group.appendChild(titleRow);

    var list = document.createElement('ul');
    list.className = 'analyze-feedback-list';
    items.forEach(function (itemText) {
      var li = document.createElement('li');
      li.textContent = itemText;
      if (highlightMultiTask && isMultiTaskWarning(itemText)) {
        li.className = 'analyze-feedback-item-priority';
      }
      list.appendChild(li);
    });
    group.appendChild(list);

    analyzeFeedback.appendChild(group);
  }

  function renderAnalyzeFeedback(variant, titleText, itemsOrGroups) {
    if (!analyzeFeedback) return;
    clearAnalyzeFeedback();
    analyzeFeedback.classList.add('alert-' + variant);
    analyzeFeedback.setAttribute('role', variant === 'error' ? 'alert' : 'status');

    var heading = document.createElement('p');
    heading.className = 'analyze-feedback-title';
    heading.textContent = titleText;
    analyzeFeedback.appendChild(heading);

    if (Array.isArray(itemsOrGroups) && itemsOrGroups.length > 0) {
      var list = document.createElement('ul');
      list.className = 'analyze-feedback-list';
      itemsOrGroups.forEach(function (itemText) {
        var li = document.createElement('li');
        li.textContent = itemText;
        list.appendChild(li);
      });
      analyzeFeedback.appendChild(list);
    } else if (itemsOrGroups && typeof itemsOrGroups === 'object' && !Array.isArray(itemsOrGroups)) {
      appendFeedbackGroup(
        'analyze-feedback-group-ai',
        'analyze-feedback-badge-ai',
        'AI 확인 필요',
        '공지 내용 주의·확인 사항',
        itemsOrGroups.aiWarnings,
        true
      );
      appendFeedbackGroup(
        'analyze-feedback-group-fields',
        'analyze-feedback-badge-field',
        '입력 보완',
        '자동 입력 누락·형식 안내',
        itemsOrGroups.fieldNotices,
        false
      );
    }

    analyzeFeedback.hidden = false;
    if (variant === 'warning' && typeof analyzeFeedback.scrollIntoView === 'function') {
      analyzeFeedback.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function setSubmitting(value) {
    isSubmitting = value;
    submitBtn.disabled = value || isAnalyzing;
    submitBtn.setAttribute('aria-busy', value ? 'true' : 'false');
    submitLabel.textContent = value ? '등록 중...' : '과제 등록하기';
    if (analyzeBtn) {
      analyzeBtn.disabled = value || isAnalyzing;
    }
  }

  function setAnalyzing(value) {
    isAnalyzing = value;
    if (analyzeBtn) {
      analyzeBtn.disabled = value || isSubmitting;
      analyzeBtn.setAttribute('aria-busy', value ? 'true' : 'false');
    }
    if (analyzeLabel) {
      analyzeLabel.textContent = value ? 'AI 분석 중...' : 'AI로 공지 분석';
    }
    submitBtn.disabled = value || isSubmitting;
  }

  function applyAnalysisToForm(data) {
    var merged = utils.mergeNoticeAnalysis(readValues(), data);
    var next = merged.values;

    // 60자 초과 제목도 브라우저 maxlength에 잘리지 않고 그대로 표시되도록 프로퍼티로 대입
    el('title').value = next.title;
    el('course_name').value = next.course_name;
    el('due_date').value = next.due_date;
    el('due_time').value = next.due_time;
    el('requirements').value = next.requirements;

    updateTitleCounter();

    // 새 분석 결과로 유효해진 필드의 기존 검증 오류는 정리하고, 60자 초과 제목은 즉시 표시
    var check = utils.validateTaskForm(readValues());
    FIELDS.forEach(function (name) {
      if (!check.errors[name]) {
        clearFieldError(name);
      }
    });
    if (next.title.trim().length > utils.TITLE_MAX) {
      showFieldError('title', '과제명은 ' + utils.TITLE_MAX + '자 이내로 입력해 주세요.');
    }
    banner.hidden = true;
    banner.textContent = '';

    if (merged.warnings.length > 0) {
      renderAnalyzeFeedback(
        'warning',
        'AI 분석 결과를 반영했습니다. 아래 확인 사항을 살펴본 뒤 필요 시 수정해 주세요.',
        {
          aiWarnings: merged.aiWarnings,
          fieldNotices: merged.fieldNotices
        }
      );
    } else {
      renderAnalyzeFeedback(
        'success',
        'AI 분석 결과가 모두 반영되었습니다. 내용을 확인한 뒤 과제를 등록해 주세요.',
        []
      );
    }
  }

  // 입력 시 해당 필드의 오류를 지우고 글자 수를 갱신합니다.
  FIELDS.forEach(function (name) {
    var input = el(name);
    if (!input) return;
    input.addEventListener('input', function () {
      clearFieldError(name);
    });
  });
  form.querySelectorAll('input[name="status"]').forEach(function (radio) {
    radio.addEventListener('change', function () {
      clearFieldError('status');
    });
  });
  el('title').addEventListener('input', updateTitleCounter);

  // 제출 요구사항 빠른 추가 칩
  document.querySelectorAll('[data-requirement-chip]').forEach(function (chip) {
    chip.addEventListener('click', function () {
      var text = chip.getAttribute('data-requirement-chip');
      var current = requirementsField.value.trim();
      requirementsField.value = current ? current + '\n' + text : text;
      requirementsField.focus();
    });
  });

  // AI 공지 분석 버튼 클릭
  if (analyzeBtn) {
    analyzeBtn.addEventListener('click', async function () {
      if (isAnalyzing || isSubmitting) return;

      var check = utils.validateNoticeInput(el('raw_notice').value);
      if (check.error) {
        renderAnalyzeFeedback('error', check.error, []);
        el('raw_notice').focus();
        return;
      }

      var requestId = ++analyzeRequestSeq;
      var requestedNotice = check.value;
      clearAnalyzeFeedback();
      setAnalyzing(true);
      try {
        var analysisData = await api.analyzeNotice(requestedNotice);
        if (requestId !== analyzeRequestSeq || el('raw_notice').value !== requestedNotice) {
          renderAnalyzeFeedback(
            'warning',
            '분석 중 공지 원문이 변경되어 이전 분석 결과를 반영하지 않았습니다. 변경된 내용으로 다시 분석해 주세요.',
            []
          );
          return;
        }
        applyAnalysisToForm(analysisData);
      } catch (e) {
        if (requestId !== analyzeRequestSeq) return;
        var msg = e && e.message
          ? e.message
          : 'AI 공지 분석에 실패했습니다. 잠시 후 다시 시도해 주세요.';
        renderAnalyzeFeedback('error', msg, []);
      } finally {
        if (requestId === analyzeRequestSeq) {
          setAnalyzing(false);
        }
      }
    });
  }

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (isSubmitting || isAnalyzing) return;  // 중복 제출 및 분석 중 제출 방지

    clearErrors();
    var result = utils.validateTaskForm(readValues());
    var firstInvalid = FIELDS.filter(function (name) { return result.errors[name]; })[0];
    if (firstInvalid) {
      FIELDS.forEach(function (name) {
        if (result.errors[name]) showFieldError(name, result.errors[name]);
      });
      var target = firstInvalid === 'status'
        ? form.querySelector('input[name="status"]')
        : el(firstInvalid);
      if (target) target.focus();
      return;
    }

    setSubmitting(true);
    try {
      await api.createTask(result.payload);
      submitLabel.textContent = '등록 완료!';
      window.location.assign('/?registered=1');  // 성공 시 버튼은 잠근 채 이동
    } catch (e) {
      showBanner(e && e.message ? e.message : '과제를 등록하지 못했습니다.');
      setSubmitting(false);
    }
  });
})();
