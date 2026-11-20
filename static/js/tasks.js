/* 전체 과제 화면 데이터 처리 로직: 검색·상태 필터·정렬·상태별 개수 계산 (DOM 비의존 순수 함수) */
(function (root) {
  'use strict';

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

  var tasksModule = {
    parseDueTimestamp: parseDueTimestamp,
    parseCreatedTimestamp: parseCreatedTimestamp,
    searchTasks: searchTasks,
    filterTasksByStatus: filterTasksByStatus,
    sortTasks: sortTasks,
    countTasksByStatus: countTasksByStatus,
    queryTasks: queryTasks
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = tasksModule;
  } else {
    root.TaskPilot = root.TaskPilot || {};
    root.TaskPilot.tasks = tasksModule;
  }
})(typeof window !== 'undefined' ? window : globalThis);
