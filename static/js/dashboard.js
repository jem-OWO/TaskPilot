/* 대시보드: GET /api/tasks → 과제 목록 표시 (모든 사용자 입력은 textContent로만 삽입) */
(function () {
  'use strict';

  var utils = window.TaskPilot.utils;
  var api = window.TaskPilot.api;

  var list = document.getElementById('task-list');
  var stateBox = document.getElementById('task-state');
  var countEl = document.getElementById('task-count');
  var notice = document.getElementById('notice');
  if (!list || !stateBox) return;

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function renderCard(task) {
    var meta = utils.statusMeta(task.status);
    var urgency = utils.getDueUrgency(task);
    var item = make('li');
    var hasValidId = task && task.id !== undefined && task.id !== null && String(task.id).trim() !== '';
    var cardClass = hasValidId ? 'task-item card card-interactive' : 'task-item card';
    if (urgency && urgency.kind === 'overdue') {
      cardClass += ' is-overdue';
    } else if (urgency && urgency.kind === 'soon') {
      cardClass += ' is-due-soon';
    }
    var card = hasValidId
      ? make('a', cardClass)
      : make('div', cardClass);
    if (hasValidId) {
      card.href = '/tasks/' + encodeURIComponent(String(task.id).trim());
    }

    var head = make('div', 'task-head');
    head.appendChild(make('span', 'task-course', task.course_name || '과목 미지정'));

    var badges = make('div', 'task-badges');
    if (urgency) {
      var urgencyBadge = make('span', 'badge ' + urgency.badgeClass, urgency.label);
      urgencyBadge.setAttribute('data-urgency-badge', urgency.kind);
      badges.appendChild(urgencyBadge);
    }
    badges.appendChild(make('span', 'badge ' + meta.badge, meta.label));
    head.appendChild(badges);
    card.appendChild(head);

    card.appendChild(make('h3', 'task-title', task.title));
    var dueClass = urgency && urgency.kind === 'overdue' ? 'task-due is-overdue' : 'task-due';
    card.appendChild(make('p', dueClass, '마감 ' + utils.formatDue(task.due_date)));
    item.appendChild(card);
    return item;
  }

  function showLoading() {
    clear(list);
    clear(stateBox);
    var box = make('div', 'state-box', '과제를 불러오는 중...');
    box.setAttribute('role', 'status');
    stateBox.appendChild(box);
    countEl.textContent = '';
  }

  function showEmpty() {
    clear(stateBox);
    var box = make('div', 'state-box state-empty');
    box.appendChild(make('p', 'state-title', '아직 등록된 과제가 없어요'));
    box.appendChild(make('p', 'state-desc', '첫 과제를 등록하고 마감일을 관리해 보세요.'));
    var link = make('a', 'btn btn-primary', '새 과제 등록');
    link.href = '/tasks/new';
    box.appendChild(link);
    stateBox.appendChild(box);
  }

  function showError(message) {
    clear(list);
    clear(stateBox);
    countEl.textContent = '';
    var box = make('div', 'state-box state-error');
    box.setAttribute('role', 'alert');
    box.appendChild(make('p', 'state-title', '과제를 불러오지 못했어요'));
    box.appendChild(make('p', 'state-desc', message));
    var retry = make('button', 'btn btn-outline', '다시 시도');
    retry.type = 'button';
    retry.addEventListener('click', load);
    box.appendChild(retry);
    stateBox.appendChild(box);
  }

  function renderTasks(tasks) {
    clear(list);
    clear(stateBox);
    if (!Array.isArray(tasks) || tasks.length === 0) {
      countEl.textContent = '';
      showEmpty();
      return;
    }
    countEl.textContent = '총 ' + tasks.length + '건';
    tasks.forEach(function (task) { list.appendChild(renderCard(task)); });
  }

  async function load() {
    showLoading();
    try {
      renderTasks(await api.getTasks());
    } catch (e) {
      showError(e && e.message ? e.message : '알 수 없는 오류가 발생했습니다.');
    }
  }

  // 등록 직후 이동해 온 경우 성공 안내를 한 번만 보여줍니다.
  if (notice && new URLSearchParams(window.location.search).get('registered') === '1') {
    notice.hidden = false;
    window.history.replaceState(null, '', window.location.pathname);
  }

  load();
})();
