/* 전체 과제 화면: 순수 데이터 처리(검색·필터·정렬·집계·긴급도) + /tasks UI 연동 */
(function (root) {
  'use strict';

  var DAY_MS = 24 * 60 * 60 * 1000;

  var KNOWN_STATUSES = {
    todo: true,
    in_progress: true,
    done: true
  };

  function toTaskArray(tasks) {
    return Array.isArray(tasks) ? tasks.slice() : [];
  }

  function isValidCalendarDate(year, month, day) {
    if (month < 1 || month > 12 || day < 1 || day > 31) return false;
    var dt = new Date(year, month - 1, day);
    return (
      dt.getFullYear() === year &&
      dt.getMonth() === month - 1 &&
      dt.getDate() === day
    );
  }

  function isValidClockTime(hour, minute, second) {
    return (
      hour >= 0 && hour <= 23 &&
      minute >= 0 && minute <= 59 &&
      second >= 0 && second <= 59
    );
  }

  /**
   * 마감일 문자열('YYYY-MM-DD HH:MM')을 타임스탬프(ms)로 변환합니다.
   * null, 빈 문자열, 잘못된 날짜/형식이면 null을 반환하며 예외를 발생시키지 않습니다.
   */
  function parseDueTimestamp(dueDate) {
    if (typeof dueDate !== 'string') return null;
    var trimmed = dueDate.trim();
    if (!trimmed) return null;

    var m = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):(\d{2}))?$/.exec(trimmed);
    if (!m) return null;

    var year = +m[1];
    var month = +m[2];
    var day = +m[3];
    var hour = m[4] !== undefined ? +m[4] : 23;
    var minute = m[5] !== undefined ? +m[5] : 59;

    if (!isValidCalendarDate(year, month, day) || !isValidClockTime(hour, minute, 0)) {
      return null;
    }
    return new Date(year, month - 1, day, hour, minute, 0, 0).getTime();
  }

  /**
   * 등록일 문자열(SQLite 'YYYY-MM-DD HH:MM:SS' 등)을 타임스탬프(ms)로 변환합니다.
   * null, 빈 문자열, 잘못된 형식이면 null을 반환합니다.
   */
  function parseCreatedTimestamp(createdAt) {
    if (typeof createdAt !== 'string') return null;
    var trimmed = createdAt.trim();
    if (!trimmed) return null;

    var localMatch = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?$/.exec(trimmed);
    if (localMatch) {
      var year = +localMatch[1];
      var month = +localMatch[2];
      var day = +localMatch[3];
      var hour = localMatch[4] !== undefined ? +localMatch[4] : 0;
      var minute = localMatch[5] !== undefined ? +localMatch[5] : 0;
      var second = localMatch[6] !== undefined ? +localMatch[6] : 0;

      if (!isValidCalendarDate(year, month, day) || !isValidClockTime(hour, minute, second)) {
        return null;
      }
      return new Date(year, month - 1, day, hour, minute, second, 0).getTime();
    }

    var isoMatch = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.exec(trimmed);
    if (isoMatch) {
      if (
        !isValidCalendarDate(+isoMatch[1], +isoMatch[2], +isoMatch[3]) ||
        !isValidClockTime(+isoMatch[4], +isoMatch[5], +isoMatch[6])
      ) {
        return null;
      }
      var parsed = Date.parse(trimmed);
      return Number.isNaN(parsed) ? null : parsed;
    }

    return null;
  }

  /**
   * 과제 제목(title)과 강의명(course_name)을 대상으로 대소문자를 무시해 검색합니다.
   * 앞뒤 공백을 제거한 검색어가 비어 있으면 원본 배열의 얕은 복사본을 반환합니다.
   */
  function searchTasks(tasks, query) {
    var list = toTaskArray(tasks);
    var normalized = typeof query === 'string' ? query.trim().toLowerCase() : '';
    if (!normalized) return list;

    return list.filter(function (task) {
      if (!task || typeof task !== 'object') return false;
      var title = typeof task.title === 'string' ? task.title.toLowerCase() : '';
      var course = typeof task.course_name === 'string' ? task.course_name.toLowerCase() : '';
      return title.indexOf(normalized) !== -1 || course.indexOf(normalized) !== -1;
    });
  }

  /**
   * 선택된 상태('all' | 'todo' | 'in_progress' | 'done')로 과제를 필터링합니다.
   * 알 수 없는 status 값을 가진 과제의 속성은 임의로 변환하지 않고 그대로 유지합니다.
   */
  function filterTasksByStatus(tasks, status) {
    var list = toTaskArray(tasks);
    if (status === undefined || status === null || status === '' || status === 'all') {
      return list;
    }

    return list.filter(function (task) {
      return Boolean(task && typeof task === 'object' && task.status === status);
    });
  }

  /**
   * 과제를 지정된 기준으로 정렬한 새 배열을 반환합니다. 원본 배열은 변경하지 않습니다.
   * - 'due_asc': 마감 임박순 (마감일 없음/오류는 마지막)
   * - 'due_desc': 마감 늦은 순 (마감일 없음/오류는 마지막)
   * - 'created_desc': 최신 등록순 (created_at 없음/오류는 마지막)
   */
  function sortTasks(tasks, sortBy) {
    var list = toTaskArray(tasks);
    var mode = sortBy || 'due_asc';

    var decorated = list.map(function (task, index) {
      var hasObj = Boolean(task && typeof task === 'object');
      return {
        task: task,
        index: index,
        dueTs: hasObj ? parseDueTimestamp(task.due_date) : null,
        createdTs: hasObj ? parseCreatedTimestamp(task.created_at) : null,
        idNum: hasObj && typeof task.id === 'number' && Number.isFinite(task.id) ? task.id : null
      };
    });

    decorated.sort(function (a, b) {
      if (mode === 'due_desc') {
        if (a.dueTs === null && b.dueTs === null) return a.index - b.index;
        if (a.dueTs === null) return 1;
        if (b.dueTs === null) return -1;
        if (a.dueTs !== b.dueTs) return b.dueTs - a.dueTs;
        return a.index - b.index;
      }

      if (mode === 'created_desc') {
        if (a.createdTs === null && b.createdTs === null) return a.index - b.index;
        if (a.createdTs === null) return 1;
        if (b.createdTs === null) return -1;
        if (a.createdTs !== b.createdTs) return b.createdTs - a.createdTs;
        if (a.idNum !== null && b.idNum !== null && a.idNum !== b.idNum) {
          return b.idNum - a.idNum;
        }
        return a.index - b.index;
      }

      // 기본값: 'due_asc' (마감 임박순)
      if (a.dueTs === null && b.dueTs === null) return a.index - b.index;
      if (a.dueTs === null) return 1;
      if (b.dueTs === null) return -1;
      if (a.dueTs !== b.dueTs) return a.dueTs - b.dueTs;
      return a.index - b.index;
    });

    return decorated.map(function (entry) {
      return entry.task;
    });
  }

  /**
   * 검색어가 적용된 목록을 기준으로 전체/할 일/진행 중/완료 개수를 계산합니다.
   * 선택된 상태 필터는 개수 집계에 적용하지 않으며, 알 수 없는 상태값은 변환하지 않습니다.
   */
  function countTasksByStatus(tasks, query) {
    var searched = typeof query === 'string' && query.trim() !== ''
      ? searchTasks(tasks, query)
      : toTaskArray(tasks);

    var counts = {
      all: searched.length,
      todo: 0,
      in_progress: 0,
      done: 0
    };

    searched.forEach(function (task) {
      if (!task || typeof task !== 'object') return;
      if (Object.prototype.hasOwnProperty.call(KNOWN_STATUSES, task.status)) {
        counts[task.status] += 1;
      }
    });

    return counts;
  }

  /**
   * 검색·상태 필터·정렬 및 상태별 개수 집계를 한 번에 수행하는 조합 함수입니다.
   * options: { query?: string, status?: string, sortBy?: string }
   */
  function queryTasks(tasks, options) {
    var opts = options && typeof options === 'object' ? options : {};
    var searched = searchTasks(tasks, opts.query);
    var counts = countTasksByStatus(searched);
    var filtered = filterTasksByStatus(searched, opts.status);
    var items = sortTasks(filtered, opts.sortBy);

    return {
      items: items,
      counts: counts
    };
  }

  /**
   * 마감 긴급도를 판별합니다 (브라우저 현재 시각 기준).
   * - 완료('done') 과제 또는 마감일이 없는(null/빈 값/오류) 과제: null 반환
   * - 마감 지남(dueTs < now): { kind: 'overdue', label: '마감 지남', badgeClass: 'badge-urgent' }
   * - 24시간 이내(0 <= dueTs - now <= 24h): { kind: 'soon', label: '마감 임박', badgeClass: 'badge-warning' }
   * - 그 외 여유 있음: null 반환
   */
  function getDueUrgency(task, now) {
    if (!task || typeof task !== 'object') return null;
    if (task.status === 'done') return null;

    var dueTs = parseDueTimestamp(task.due_date);
    if (dueTs === null) return null;

    var nowMs = now instanceof Date
      ? now.getTime()
      : (typeof now === 'number' && Number.isFinite(now) ? now : Date.now());
    var diff = dueTs - nowMs;

    if (diff < 0) {
      return { kind: 'overdue', label: '마감 지남', badgeClass: 'badge-urgent' };
    }
    if (diff <= DAY_MS) {
      return { kind: 'soon', label: '마감 임박', badgeClass: 'badge-warning' };
    }
    return null;
  }

  /* ── /tasks 화면 UI 컨트롤러 ───────────────────────────── */
  function initTasksPage() {
    if (typeof document === 'undefined') return;

    var listEl = document.getElementById('tasks-list');
    var stateEl = document.getElementById('tasks-state');
    if (!listEl || !stateEl) return;

    var api = root.TaskPilot && root.TaskPilot.api;
    var utils = root.TaskPilot && root.TaskPilot.utils;
    if (!api || !utils) return;

    var countEl = document.getElementById('tasks-count');
    var searchInput = document.getElementById('tasks-search');
    var searchClearBtn = document.getElementById('tasks-search-clear');
    var sortSelect = document.getElementById('tasks-sort');
    var filterButtons = Array.prototype.slice.call(
      document.querySelectorAll('[data-status-filter]')
    );
    var filterCountMap = {};
    document.querySelectorAll('[data-filter-count]').forEach(function (el) {
      filterCountMap[el.getAttribute('data-filter-count')] = el;
    });

    var allTasks = [];
    var hasLoaded = false;
    var currentQuery = '';
    var currentStatus = 'all';
    var currentSort = sortSelect && sortSelect.value ? sortSelect.value : 'due_asc';

    function make(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = text;
      return node;
    }

    function clear(node) {
      while (node.firstChild) node.removeChild(node.firstChild);
    }

    function syncClearButton() {
      if (!searchClearBtn || !searchInput) return;
      searchClearBtn.hidden = searchInput.value.length === 0;
    }

    function updateFilterUI(counts) {
      var safeCounts = counts || { all: 0, todo: 0, in_progress: 0, done: 0 };
      Object.keys(filterCountMap).forEach(function (key) {
        var countNode = filterCountMap[key];
        if (countNode) {
          countNode.textContent = String(
            Object.prototype.hasOwnProperty.call(safeCounts, key) ? safeCounts[key] : 0
          );
        }
      });

      filterButtons.forEach(function (btn) {
        var status = btn.getAttribute('data-status-filter') || 'all';
        var active = status === currentStatus;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    }

    function showLoading() {
      clear(listEl);
      clear(stateEl);
      if (countEl) countEl.textContent = '';
      var box = make('div', 'state-box', '과제를 불러오는 중...');
      box.setAttribute('role', 'status');
      stateEl.appendChild(box);
    }

    function showNoTasksEmpty() {
      clear(stateEl);
      var box = make('div', 'state-box state-empty');
      box.appendChild(make('p', 'state-title', '아직 등록된 과제가 없어요'));
      box.appendChild(make('p', 'state-desc', '첫 과제를 등록하고 한곳에서 관리해 보세요.'));
      var link = make('a', 'btn btn-primary', '새 과제 등록');
      link.href = '/tasks/new';
      box.appendChild(link);
      stateEl.appendChild(box);
    }

    function showFilteredEmpty() {
      clear(stateEl);
      var box = make('div', 'state-box state-empty state-filtered-empty');
      box.appendChild(make('p', 'state-title', '조건에 맞는 과제가 없어요'));
      box.appendChild(make('p', 'state-desc', '검색어나 상태 필터를 바꾸거나 초기화해 보세요.'));
      var resetBtn = make('button', 'btn btn-outline', '필터 초기화');
      resetBtn.type = 'button';
      resetBtn.id = 'tasks-reset-btn';
      resetBtn.addEventListener('click', resetFilters);
      box.appendChild(resetBtn);
      stateEl.appendChild(box);
    }

    function showError(message) {
      clear(listEl);
      clear(stateEl);
      if (countEl) countEl.textContent = '';
      updateFilterUI({ all: 0, todo: 0, in_progress: 0, done: 0 });

      var box = make('div', 'state-box state-error');
      box.setAttribute('role', 'alert');
      box.appendChild(make('p', 'state-title', '과제를 불러오지 못했어요'));
      box.appendChild(make('p', 'state-desc', message));
      var retry = make('button', 'btn btn-outline', '다시 시도');
      retry.type = 'button';
      retry.addEventListener('click', load);
      box.appendChild(retry);
      stateEl.appendChild(box);
    }

    function renderCard(task) {
      var meta = utils.statusMeta(task.status);
      var urgency = getDueUrgency(task);
      var item = make('li');
      var hasValidId = (
        task &&
        task.id !== undefined &&
        task.id !== null &&
        String(task.id).trim() !== ''
      );

      var cardClass = hasValidId ? 'task-item card card-interactive' : 'task-item card';
      if (urgency && urgency.kind === 'overdue') {
        cardClass += ' is-overdue';
      } else if (urgency && urgency.kind === 'soon') {
        cardClass += ' is-due-soon';
      }

      var card = make(hasValidId ? 'a' : 'div', cardClass);
      if (hasValidId) {
        card.href = '/tasks/' + encodeURIComponent(String(task.id).trim()) + '?from=tasks';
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

    function renderView() {
      var result = queryTasks(allTasks, {
        query: currentQuery,
        status: currentStatus,
        sortBy: currentSort
      });

      updateFilterUI(result.counts);
      clear(listEl);
      clear(stateEl);

      if (allTasks.length === 0) {
        if (countEl) countEl.textContent = '';
        showNoTasksEmpty();
        return;
      }

      if (result.items.length === 0) {
        if (countEl) countEl.textContent = '0 / 전체 ' + allTasks.length + '건';
        showFilteredEmpty();
        return;
      }

      if (countEl) {
        countEl.textContent = result.items.length === allTasks.length
          ? '총 ' + result.items.length + '건'
          : result.items.length + ' / 전체 ' + allTasks.length + '건';
      }
      result.items.forEach(function (task) {
        listEl.appendChild(renderCard(task));
      });
    }

    function resetFilters() {
      currentQuery = '';
      currentStatus = 'all';
      if (searchInput) searchInput.value = '';
      syncClearButton();
      if (hasLoaded) renderView();
      if (searchInput) searchInput.focus();
    }

    async function load() {
      showLoading();
      try {
        var data = await api.getTasks();
        allTasks = Array.isArray(data) ? data : [];
        hasLoaded = true;
        renderView();
      } catch (e) {
        hasLoaded = false;
        showError(e && e.message ? e.message : '알 수 없는 오류가 발생했습니다.');
      }
    }

    if (searchInput) {
      searchInput.addEventListener('input', function () {
        currentQuery = searchInput.value;
        syncClearButton();
        if (hasLoaded) renderView();
      });
    }

    if (searchClearBtn) {
      searchClearBtn.addEventListener('click', function () {
        currentQuery = '';
        if (searchInput) searchInput.value = '';
        syncClearButton();
        if (hasLoaded) renderView();
        if (searchInput) searchInput.focus();
      });
    }

    if (sortSelect) {
      sortSelect.addEventListener('change', function () {
        currentSort = sortSelect.value || 'due_asc';
        if (hasLoaded) renderView();
      });
    }

    filterButtons.forEach(function (btn) {
      btn.addEventListener('click', function () {
        currentStatus = btn.getAttribute('data-status-filter') || 'all';
        if (hasLoaded) renderView();
      });
    });

    syncClearButton();
    load();
  }

  var tasksModule = {
    parseDueTimestamp: parseDueTimestamp,
    parseCreatedTimestamp: parseCreatedTimestamp,
    searchTasks: searchTasks,
    filterTasksByStatus: filterTasksByStatus,
    sortTasks: sortTasks,
    countTasksByStatus: countTasksByStatus,
    queryTasks: queryTasks,
    getDueUrgency: getDueUrgency
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = tasksModule;
  } else {
    root.TaskPilot = root.TaskPilot || {};
    root.TaskPilot.tasks = tasksModule;
    initTasksPage();
  }
})(typeof window !== 'undefined' ? window : globalThis);
