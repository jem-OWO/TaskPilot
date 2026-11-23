/* 과제 등록 화면: AI 공지 분석 자동 채우기 + 입력 검증 → POST /api/tasks → 대시보드 이동 */
(function () {
  'use strict';

  var utils = window.TaskPilot.utils;
  var api = window.TaskPilot.api;

  var TASK_CONTENT_FIELDS = ['title', 'course_name', 'due_date', 'due_time', 'requirements'];
  var MULTI_TASK_HIGHLIGHT_RE = /(?:2건|2개|복수|별도\s*과제|두\s*번째\s*과제|추가\s*과제|나머지\s*과제|여러\s*(?:개의\s*)?과제|다수의\s*과제|또\s*다른\s*과제|(?:^|[^\d])(?:[2-9]|[1-9]\d+)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제|(?:두|세|네)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제)/;
  var MULTI_TASK_SPECULATIVE_RE = /(?:가능성|추정)/;
  var CONFLICT_MARKER_RE = /(?:상충|모순|충돌|불일치|엇갈|서로\s*다르(?:게|며|고|다|어))/;
  var CONFLICT_CONTEXT_RE = /(?:제목|본문|상단|세부|마감|날짜|시간|일시|형식|파일|제출|조건|규정|안내)/;
  var CONFLICT_NEGATED_RE = /(?:상충|모순|충돌)(?:이\s*없|은\s*없|하지\s*않|없음)/;

  function isMultiTaskWarning(text) {
    var str = typeof text === 'string' ? text.trim() : '';
    if (!str) return false;
    return MULTI_TASK_HIGHLIGHT_RE.test(str);
  }

  function isImportantMultiTaskWarning(text) {
    var str = typeof text === 'string' ? text.trim() : '';
    if (!str) return false;
    if (MULTI_TASK_SPECULATIVE_RE.test(str) && !/(?:2\s*(?:개|건)\s*이상|대표\s*과제|누락된\s*과제|별도\s*등록)/.test(str)) {
      return false;
    }
    return isMultiTaskWarning(str);
  }

  function isConflictWarning(text) {
    var str = typeof text === 'string' ? text.trim() : '';
    if (!str) return false;
    if (CONFLICT_NEGATED_RE.test(str)) return false;
    return CONFLICT_MARKER_RE.test(str) && CONFLICT_CONTEXT_RE.test(str);
  }

  function isImportantNoticeWarning(text) {
    return isImportantMultiTaskWarning(text) || isConflictWarning(text);
  }

  function classifyNoticeWarnings(aiWarnings, fieldNotices) {
    var aiList = Array.isArray(aiWarnings)
      ? aiWarnings.map(function (v) { return typeof v === 'string' ? v.trim() : ''; }).filter(Boolean)
      : [];
    var fieldList = Array.isArray(fieldNotices)
      ? fieldNotices.map(function (v) { return typeof v === 'string' ? v.trim() : ''; }).filter(Boolean)
      : [];

    var importantWarnings = [];
    var generalWarnings = [];
    aiList.forEach(function (msg) {
      if (isImportantNoticeWarning(msg)) {
        importantWarnings.push(msg);
      } else {
        generalWarnings.push(msg);
      }
    });

    var hasImportant = importantWarnings.length > 0;
    var hasGeneral = generalWarnings.length > 0 || fieldList.length > 0;
    var level = hasImportant ? 'important' : (hasGeneral ? 'general' : 'none');

    return {
      level: level,
      hasImportant: hasImportant,
      hasGeneral: hasGeneral,
      importantWarnings: importantWarnings,
      generalWarnings: generalWarnings,
      fieldNotices: fieldList
    };
  }

  window.TaskPilot = window.TaskPilot || {};
  window.TaskPilot.taskForm = {
    isMultiTaskWarning: isMultiTaskWarning,
    isConflictWarning: isConflictWarning,
    isImportantNoticeWarning: isImportantNoticeWarning,
    classifyNoticeWarnings: classifyNoticeWarnings
  };

  var form = document.getElementById('task-form');
  if (!form) return;

  var submitBtn = document.getElementById('submit-btn');
  var submitLabel = document.getElementById('submit-label');
  var analyzeBtn = document.getElementById('analyze-btn');
  var analyzeLabel = document.getElementById('analyze-label');
  var analyzeFeedback = document.getElementById('analyze-feedback');
  var analyzeProgress = document.getElementById('analyze-progress');
  var analyzeCancelBtn = document.getElementById('analyze-cancel-btn');
  var banner = document.getElementById('form-error');
  var counter = document.getElementById('title-counter');
  var requirementsField = document.getElementById('requirements');
  var submitConfirmBox = document.getElementById('submit-confirm-box');
  var submitConfirmBadge = document.getElementById('submit-confirm-badge');
  var submitConfirmTitle = document.getElementById('submit-confirm-title');
  var submitConfirmDesc = document.getElementById('submit-confirm-desc');
  var submitConfirmList = document.getElementById('submit-confirm-list');
  var submitConfirmCheckWrap = document.getElementById('submit-confirm-check-wrap');
  var submitConfirmCheckbox = document.getElementById('submit-confirm-checkbox');
  var submitConfirmError = document.getElementById('submit-confirm-error');
  var FIELDS = ['title', 'due_date', 'due_time', 'status'];
  var isSubmitting = false;
  var isAnalyzing = false;
  var analyzeRequestSeq = 0;
  var requiresImportantConfirm = false;

  // 진행 중인 분석 1건의 소유권 객체({ id, controller, startedAt, stageIndex, progressTimer }).
  // 요청 완료·취소·대체 시 null이 되며, 이전 요청의 응답/finally는 이 객체와 일치할 때만 UI를 바꿉니다.
  var activeAnalysis = null;
  var isReanalyzeCooldown = false;
  var reanalyzeCooldownTimer = null;

  // 진행 안내: 실제 요청 시작 시각(performance.now) 기준 경과 시간으로 단계를 결정합니다.
  var ANALYZE_PROGRESS_STAGES = [
    { at: 0, key: 'start', text: 'AI가 공지를 분석하고 있습니다. 잠시만 기다려 주세요.' },
    { at: 10000, key: 'slow', text: '분석이 계속 진행 중입니다. 시간이 조금 더 걸릴 수 있어요.' },
    {
      at: 30000,
      key: 'long',
      text: '분석에 시간이 걸리고 있습니다. 서버 응답을 최대 약 45초까지 기다리며, 원하면 \'분석 취소\'로 대기를 멈출 수 있습니다.'
    }
  ];
  var REANALYZE_COOLDOWN_MS = 3000;
  var CANCEL_NOTICE_TITLE = '화면에서의 대기만 취소했습니다. 이미 전송된 요청은 서버에서 최대 45초 안에 종료되며, 그동안 다시 분석하면 API 사용량이 늘 수 있습니다.';
  var CANCEL_NOTICE_COOLDOWN_HINT = '중복 요청을 줄이기 위해 3초 후에 다시 분석할 수 있습니다.';

  function nowMs() {
    return typeof performance !== 'undefined' && performance && typeof performance.now === 'function'
      ? performance.now()
      : Date.now();
  }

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

  function clearSubmitConfirmError() {
    if (submitConfirmError) {
      submitConfirmError.textContent = '';
      submitConfirmError.hidden = true;
    }
    if (submitConfirmCheckbox) {
      submitConfirmCheckbox.removeAttribute('aria-invalid');
    }
  }

  function showSubmitConfirmError(message) {
    if (submitConfirmError) {
      submitConfirmError.textContent = message;
      submitConfirmError.hidden = false;
    }
    if (submitConfirmCheckbox) {
      submitConfirmCheckbox.setAttribute('aria-invalid', 'true');
    }
  }

  function clearSubmitConfirm() {
    requiresImportantConfirm = false;
    clearSubmitConfirmError();
    if (submitConfirmCheckbox) {
      submitConfirmCheckbox.checked = false;
    }
    if (submitConfirmCheckWrap) {
      submitConfirmCheckWrap.hidden = true;
    }
    if (submitConfirmList) {
      while (submitConfirmList.firstChild) {
        submitConfirmList.removeChild(submitConfirmList.firstChild);
      }
      submitConfirmList.hidden = true;
    }
    if (submitConfirmBox) {
      submitConfirmBox.className = 'submit-confirm-box';
      submitConfirmBox.hidden = true;
    }
  }

  function renderSubmitConfirm(classification) {
    if (!submitConfirmBox || !classification || classification.level === 'none') {
      clearSubmitConfirm();
      return;
    }

    clearSubmitConfirm();
    var items = [];
    if (classification.level === 'important') {
      requiresImportantConfirm = true;
      submitConfirmBox.classList.add('is-important');
      if (submitConfirmBadge) submitConfirmBadge.textContent = '중요 확인 필요';
      if (submitConfirmTitle) submitConfirmTitle.textContent = '저장 전 중요 확인이 필요합니다';
      if (submitConfirmDesc) {
        submitConfirmDesc.textContent = '복수 과제 누락 또는 상충 조건이 감지되었습니다. 아래 내용을 검토하고 확인 체크를 완료한 뒤 등록해 주세요.';
      }
      items = classification.importantWarnings;
      if (submitConfirmCheckWrap) submitConfirmCheckWrap.hidden = false;
    } else {
      requiresImportantConfirm = false;
      submitConfirmBox.classList.add('is-general');
      if (submitConfirmBadge) submitConfirmBadge.textContent = '참고 안내';
      if (submitConfirmTitle) submitConfirmTitle.textContent = 'AI 분석 확인 요약';
      var totalGeneral = classification.generalWarnings.length + classification.fieldNotices.length;
      if (submitConfirmDesc) {
        submitConfirmDesc.textContent = '일반 확인 사항 ' + totalGeneral + '건이 있습니다. 위 안내를 참고해 필요 시 수정한 뒤 과제를 등록하세요.';
      }
      items = classification.generalWarnings.concat(classification.fieldNotices);
      if (submitConfirmCheckWrap) submitConfirmCheckWrap.hidden = true;
    }

    if (submitConfirmList && items.length > 0) {
      items.forEach(function (msg) {
        var li = document.createElement('li');
        li.textContent = msg;
        submitConfirmList.appendChild(li);
      });
      submitConfirmList.hidden = false;
    }
    submitConfirmBox.hidden = false;
  }

  function resetConfirmOnFieldEdit() {
    if (!requiresImportantConfirm || !submitConfirmCheckbox) return;
    if (submitConfirmCheckbox.checked) {
      submitConfirmCheckbox.checked = false;
    }
    clearSubmitConfirmError();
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
      if (highlightMultiTask && (isMultiTaskWarning(itemText) || isImportantNoticeWarning(itemText))) {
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

  // 분석/제출/재분석 제한 상태를 버튼·체크박스에 일괄 반영합니다.
  // 재분석 제한(쿨다운)은 disabled 대신 aria-disabled를 써서 키보드 포커스를 잃지 않게 합니다.
  function syncBusyState() {
    var busy = isAnalyzing || isSubmitting;
    submitBtn.disabled = busy;
    if (submitConfirmCheckbox) {
      submitConfirmCheckbox.disabled = busy;
    }
    if (analyzeBtn) {
      analyzeBtn.disabled = busy;
      analyzeBtn.setAttribute('aria-busy', isAnalyzing ? 'true' : 'false');
      if (isReanalyzeCooldown && !busy) {
        analyzeBtn.setAttribute('aria-disabled', 'true');
      } else {
        analyzeBtn.removeAttribute('aria-disabled');
      }
    }
    if (analyzeLabel) {
      analyzeLabel.textContent = isAnalyzing
        ? 'AI 분석 중...'
        : (isReanalyzeCooldown ? '잠시 후 다시 분석 가능' : 'AI로 공지 분석');
    }
    if (analyzeCancelBtn) {
      analyzeCancelBtn.hidden = !isAnalyzing;
    }
  }

  function setSubmitting(value) {
    isSubmitting = value;
    submitBtn.setAttribute('aria-busy', value ? 'true' : 'false');
    submitLabel.textContent = value ? '등록 중...' : '과제 등록하기';
    syncBusyState();
  }

  // 취소 버튼이 숨겨지며 포커스를 잃지 않도록 분석 버튼으로 옮깁니다.
  function setAnalyzing(value) {
    var cancelHadFocus = Boolean(analyzeCancelBtn) && document.activeElement === analyzeCancelBtn;
    isAnalyzing = value;
    syncBusyState();
    if (cancelHadFocus && !value && analyzeBtn && !analyzeBtn.disabled) {
      analyzeBtn.focus();
    }
  }

  function clearAnalyzeProgress() {
    if (!analyzeProgress) return;
    analyzeProgress.textContent = '';
    analyzeProgress.removeAttribute('data-stage');
    analyzeProgress.classList.remove('is-active');
  }

  function clearAnalysisTimers(analysis) {
    if (analysis && analysis.progressTimer !== null) {
      clearTimeout(analysis.progressTimer);
      analysis.progressTimer = null;
    }
  }

  function isCurrentAnalysis(analysis) {
    return Boolean(analysis) && activeAnalysis === analysis && analysis.id === analyzeRequestSeq;
  }

  // 요청 시작 시각 대비 경과 시간으로 안내 단계를 정하고 다음 단계 타이머를 예약합니다.
  // 타이머가 늦게 실행돼도(백그라운드 탭 등) 경과 시간 기준이므로 올바른 단계가 표시됩니다.
  function updateAnalyzeProgress(analysis) {
    if (!isCurrentAnalysis(analysis) || !analyzeProgress) return;
    analysis.progressTimer = null;

    var elapsed = nowMs() - analysis.startedAt;
    var stageIndex = 0;
    for (var i = 0; i < ANALYZE_PROGRESS_STAGES.length; i += 1) {
      if (elapsed >= ANALYZE_PROGRESS_STAGES[i].at) stageIndex = i;
    }
    if (stageIndex !== analysis.stageIndex) {
      analysis.stageIndex = stageIndex;
      var stage = ANALYZE_PROGRESS_STAGES[stageIndex];
      analyzeProgress.textContent = stage.text;
      analyzeProgress.setAttribute('data-stage', stage.key);
      analyzeProgress.classList.add('is-active');
    }

    var next = ANALYZE_PROGRESS_STAGES[stageIndex + 1];
    if (next) {
      analysis.progressTimer = setTimeout(function () {
        updateAnalyzeProgress(analysis);
      }, Math.max(0, Math.ceil(next.at - elapsed)));
    }
  }

  // 요청이 정상 종료(성공·실패·원문 변경)되었을 때: 진행 상태와 타이머를 모두 정리합니다.
  function finishAnalysis(analysis) {
    if (!isCurrentAnalysis(analysis)) return;
    activeAnalysis = null;
    clearAnalysisTimers(analysis);
    clearAnalyzeProgress();
    setAnalyzing(false);
  }

  function endReanalyzeCooldown() {
    if (reanalyzeCooldownTimer !== null) {
      clearTimeout(reanalyzeCooldownTimer);
      reanalyzeCooldownTimer = null;
    }
    if (isReanalyzeCooldown) {
      isReanalyzeCooldown = false;
      syncBusyState();
    }
  }

  function startReanalyzeCooldown() {
    endReanalyzeCooldown();
    isReanalyzeCooldown = true;
    var timer = setTimeout(function () {
      if (reanalyzeCooldownTimer !== timer) return;  // 이미 정리되었거나 다른 제한으로 대체됨
      reanalyzeCooldownTimer = null;
      isReanalyzeCooldown = false;
      syncBusyState();
    }, REANALYZE_COOLDOWN_MS);
    reanalyzeCooldownTimer = timer;
  }

  // 사용자 취소: 브라우저 측 대기만 중단합니다(서버의 Gemini 호출 중단은 보장되지 않음).
  // 시퀀스를 올려 이후 도착하는 이전 응답·finally가 UI에 영향을 주지 못하게 합니다.
  function cancelAnalysis() {
    var analysis = activeAnalysis;
    if (!isCurrentAnalysis(analysis)) return;

    analyzeRequestSeq += 1;
    activeAnalysis = null;
    clearAnalysisTimers(analysis);
    clearAnalyzeProgress();
    clearSubmitConfirm();

    var cancelHadFocus = Boolean(analyzeCancelBtn) && document.activeElement === analyzeCancelBtn;
    isAnalyzing = false;
    startReanalyzeCooldown();
    syncBusyState();
    if (cancelHadFocus && analyzeBtn) {
      analyzeBtn.focus();
    }

    renderAnalyzeFeedback('info', CANCEL_NOTICE_TITLE, [CANCEL_NOTICE_COOLDOWN_HINT]);

    if (analysis.controller) {
      try {
        analysis.controller.abort();
      } catch (e) { /* abort 실패는 화면 상태에 영향 없음 */ }
    }
  }

  function applyAnalysisToForm(data) {
    var merged = utils.mergeNoticeAnalysis(readValues(), data);
    var next = merged.values;
    var classification = classifyNoticeWarnings(merged.aiWarnings, merged.fieldNotices);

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
    renderSubmitConfirm(classification);
  }

  // 입력 시 해당 필드의 오류를 지우고 글자 수·확인 상태를 갱신합니다.
  FIELDS.forEach(function (name) {
    var input = el(name);
    if (!input) return;
    input.addEventListener('input', function () {
      clearFieldError(name);
    });
  });
  TASK_CONTENT_FIELDS.forEach(function (name) {
    var input = el(name);
    if (!input) return;
    input.addEventListener('input', resetConfirmOnFieldEdit);
  });
  if (submitConfirmCheckbox) {
    submitConfirmCheckbox.addEventListener('change', function () {
      if (submitConfirmCheckbox.checked) {
        clearSubmitConfirmError();
      }
    });
  }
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
      resetConfirmOnFieldEdit();
      requirementsField.focus();
    });
  });

  // AI 공지 분석 버튼 클릭
  if (analyzeBtn) {
    analyzeBtn.addEventListener('click', async function () {
      // 재분석 제한(취소 후 3초)은 UI 클릭만 제어하며, 서버에서 실행 중인 이전 요청을 막지는 않습니다.
      if (isAnalyzing || isSubmitting || isReanalyzeCooldown) return;

      var check = utils.validateNoticeInput(el('raw_notice').value);
      if (check.error) {
        renderAnalyzeFeedback('error', check.error, []);
        clearSubmitConfirm();
        el('raw_notice').focus();
        return;
      }

      var requestId = ++analyzeRequestSeq;
      var requestedNotice = check.value;
      var controller = typeof AbortController === 'function' ? new AbortController() : null;
      var analysis = {
        id: requestId,
        controller: controller,
        startedAt: nowMs(),
        stageIndex: -1,
        progressTimer: null
      };
      activeAnalysis = analysis;
      endReanalyzeCooldown();
      clearAnalyzeFeedback();
      clearSubmitConfirm();
      setAnalyzing(true);
      updateAnalyzeProgress(analysis);
      try {
        var analysisData = await api.analyzeNotice(requestedNotice, {
          signal: controller ? controller.signal : undefined
        });
        // 취소되었거나 새 요청으로 대체된 이전 요청의 응답은 UI 변경 없이 조용히 버립니다.
        if (!isCurrentAnalysis(analysis)) return;
        // 이 요청이 여전히 유효하지만 분석 중 원문이 바뀐 경우에만 변경 경고를 표시합니다.
        if (el('raw_notice').value !== requestedNotice) {
          renderAnalyzeFeedback(
            'warning',
            '분석 중 공지 원문이 변경되어 이전 분석 결과를 반영하지 않았습니다. 변경된 내용으로 다시 분석해 주세요.',
            []
          );
          clearSubmitConfirm();
          return;
        }
        applyAnalysisToForm(analysisData);
      } catch (e) {
        if (!isCurrentAnalysis(analysis)) return;
        // 사용자 취소(AbortError)는 네트워크/AI 오류가 아니므로 오류 메시지로 표시하지 않습니다.
        if (api.isAbortError(e)) return;
        var msg = e && e.message
          ? e.message
          : 'AI 공지 분석에 실패했습니다. 잠시 후 다시 시도해 주세요.';
        renderAnalyzeFeedback('error', msg, []);
        clearSubmitConfirm();
      } finally {
        // 내가 소유한 요청일 때만 정리합니다(취소 후 새 요청이 시작됐다면 아무것도 건드리지 않음).
        finishAnalysis(analysis);
      }
    });
  }

  if (analyzeCancelBtn) {
    analyzeCancelBtn.addEventListener('click', cancelAnalysis);
  }

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (isSubmitting || isAnalyzing) return;  // 중복 제출 및 분석 중 제출 방지

    clearErrors();
    clearSubmitConfirmError();
    var result = utils.validateTaskForm(readValues());
    var firstInvalid = FIELDS.filter(function (name) { return result.errors[name]; })[0];
    var missingImportantConfirm = Boolean(
      requiresImportantConfirm && submitConfirmCheckbox && !submitConfirmCheckbox.checked
    );

    if (missingImportantConfirm) {
      showSubmitConfirmError('중요 확인 사항을 검토한 뒤 확인 체크를 완료해야 과제를 등록할 수 있습니다.');
    }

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

    if (missingImportantConfirm) {
      if (submitConfirmBox && typeof submitConfirmBox.scrollIntoView === 'function') {
        submitConfirmBox.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
      submitConfirmCheckbox.focus();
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
