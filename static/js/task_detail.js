/* 과제 상세 화면: GET /api/tasks/<id> → 상세 정보 렌더링 (모든 사용자 데이터는 textContent로만 삽입) */
(function () {
  'use strict';

  var utils = window.TaskPilot.utils;
  var api = window.TaskPilot.api;

  var page = document.getElementById('task-detail-page');
  var stateBox = document.getElementById('detail-state');
  var contentBox = document.getElementById('detail-content');
  if (!page || !stateBox || !contentBox) return;

  var taskId = page.getAttribute('data-task-id');

  function el(id) { return document.getElementById(id); }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function showLoading() {
    contentBox.hidden = true;
    clear(stateBox);
    var box = make('div', 'state-box', '과제 정보를 불러오는 중...');
    box.setAttribute('role', 'status');
    stateBox.appendChild(box);
  }

  function showNotFound(message) {
    contentBox.hidden = true;
    clear(stateBox);
    var box = make('div', 'state-box state-empty');
    box.setAttribute('role', 'alert');
    box.appendChild(make('p', 'state-title', '과제를 찾을 수 없어요'));
    box.appendChild(make('p', 'state-desc', message || '존재하지 않거나 삭제된 과제입니다.'));
    var backLink = make('a', 'btn btn-primary', '대시보드로 돌아가기');
    backLink.href = '/';
    box.appendChild(backLink);
    stateBox.appendChild(box);
  }

  function showError(message) {
    contentBox.hidden = true;
    clear(stateBox);
    var box = make('div', 'state-box state-error');
    box.setAttribute('role', 'alert');
    box.appendChild(make('p', 'state-title', '과제 정보를 불러오지 못했어요'));
    box.appendChild(make('p', 'state-desc', message));

    var actions = make('div', 'state-actions');
    var retry = make('button', 'btn btn-outline', '다시 시도');
    retry.type = 'button';
    retry.addEventListener('click', load);
    actions.appendChild(retry);

    var backLink = make('a', 'btn btn-outline', '대시보드로 돌아가기');
    backLink.href = '/';
    actions.appendChild(backLink);

    box.appendChild(actions);
    stateBox.appendChild(box);
  }

  function renderTask(task) {
    clear(stateBox);

    var meta = utils.statusMeta(task.status);
    var courseEl = el('detail-course');
    var statusEl = el('detail-status');
    var titleEl = el('detail-title');
    var dueEl = el('detail-due');
    var createdEl = el('detail-created-at');
    var reqEl = el('detail-requirements');
    var noticeSection = el('detail-notice-section');
    var noticeEl = el('detail-raw-notice');

    courseEl.textContent = task.course_name && String(task.course_name).trim()
      ? String(task.course_name).trim()
      : '과목 미지정';
    statusEl.className = 'badge ' + meta.badge;
    statusEl.textContent = meta.label;
    titleEl.textContent = task.title || '';
    dueEl.textContent = utils.formatDue(task.due_date);
    createdEl.textContent = task.created_at && String(task.created_at).trim()
      ? String(task.created_at).trim()
      : '-';

    var hasRequirements = typeof task.requirements === 'string' && task.requirements.trim() !== '';
    reqEl.textContent = hasRequirements
      ? task.requirements
      : '등록된 제출 요구사항이 없습니다.';
    reqEl.classList.toggle('is-empty', !hasRequirements);

    var hasNotice = typeof task.raw_notice === 'string' && task.raw_notice.trim() !== '';
    if (hasNotice) {
      noticeEl.textContent = task.raw_notice;
      noticeSection.hidden = false;
    } else {
      noticeEl.textContent = '';
      noticeSection.hidden = true;
    }

    contentBox.hidden = false;
  }

  async function load() {
    if (!taskId) {
      showNotFound('올바르지 않은 과제 번호입니다.');
      return;
    }
    showLoading();
    try {
      var task = await api.getTask(taskId);
      renderTask(task);
    } catch (e) {
      if (e && e.status === 404) {
        showNotFound(e.message);
        return;
      }
      showError(e && e.message ? e.message : '알 수 없는 오류가 발생했습니다.');
    }
  }

  load();
})();
