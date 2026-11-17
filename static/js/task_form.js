/* 과제 등록 화면: 입력 검증 → POST /api/tasks → 대시보드 이동 */
(function () {
  'use strict';

  var utils = window.TaskPilot.utils;
  var api = window.TaskPilot.api;

  var form = document.getElementById('task-form');
  if (!form) return;

  var submitBtn = document.getElementById('submit-btn');
  var submitLabel = document.getElementById('submit-label');
  var banner = document.getElementById('form-error');
  var counter = document.getElementById('title-counter');
  var requirementsField = document.getElementById('requirements');
  var FIELDS = ['title', 'due_date', 'due_time', 'status'];
  var isSubmitting = false;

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

  function clearErrors() {
    FIELDS.forEach(function (name) {
      var err = el(name + '-error');
      if (err) { err.textContent = ''; err.hidden = true; }
      var input = el(name);
      if (input) { input.classList.remove('is-invalid'); input.removeAttribute('aria-invalid'); }
    });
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

  function setSubmitting(value) {
    isSubmitting = value;
    submitBtn.disabled = value;
    submitBtn.setAttribute('aria-busy', value ? 'true' : 'false');
    submitLabel.textContent = value ? '등록 중...' : '과제 등록하기';
  }

  // 입력 시 해당 필드의 오류를 지우고 글자 수를 갱신합니다.
  FIELDS.forEach(function (name) {
    var input = el(name);
    if (!input) return;
    input.addEventListener('input', function () {
      var err = el(name + '-error');
      if (err) { err.textContent = ''; err.hidden = true; }
      input.classList.remove('is-invalid');
      input.removeAttribute('aria-invalid');
    });
  });
  form.querySelectorAll('input[name="status"]').forEach(function (radio) {
    radio.addEventListener('change', function () {
      var err = el('status-error');
      err.textContent = ''; err.hidden = true;
    });
  });
  el('title').addEventListener('input', function () {
    counter.textContent = el('title').value.length + '/' + utils.TITLE_MAX;
  });

  // 제출 요구사항 빠른 추가 칩
  document.querySelectorAll('[data-requirement-chip]').forEach(function (chip) {
    chip.addEventListener('click', function () {
      var text = chip.getAttribute('data-requirement-chip');
      var current = requirementsField.value.trim();
      requirementsField.value = current ? current + '\n' + text : text;
      requirementsField.focus();
    });
  });

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    if (isSubmitting) return;  // 중복 제출 방지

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
