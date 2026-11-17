/* Task Pilot 공통 유틸 (DOM 비의존 순수 함수 모음 - Node에서도 테스트 가능) */
(function (root) {
  'use strict';

  var TITLE_MAX = 60;
  var WEEKDAYS = ['일', '월', '화', '수', '목', '금', '토'];

  var STATUS_META = {
    todo: { label: '시작 전', badge: 'badge-todo' },
    in_progress: { label: '진행 중', badge: 'badge-in-progress' },
    done: { label: '완료', badge: 'badge-done' }
  };

  function statusMeta(status) {
    return Object.prototype.hasOwnProperty.call(STATUS_META, status)
      ? STATUS_META[status]
      : { label: '알 수 없음', badge: 'badge-todo' };
  }

  /** 'YYYY-MM-DD'가 실제로 존재하는 날짜인지 검사합니다. */
  function isValidDate(value) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
    if (!m) return false;
    var y = +m[1], mo = +m[2], d = +m[3];
    var dt = new Date(y, mo - 1, d);
    return dt.getFullYear() === y && dt.getMonth() === mo - 1 && dt.getDate() === d;
  }

  /** 'HH:MM'(24시간) 형식인지 검사합니다. */
  function isValidTime(value) {
    return /^([01]\d|2[0-3]):([0-5]\d)$/.test(value || '');
  }

  /**
   * 폼 입력값을 검증하고 API 요청 본문(payload)으로 변환합니다.
   * values: { title, course_name, due_date, due_time, status, requirements, raw_notice }
   * 반환: { errors: { 필드명: 메시지 }, payload }
   */
  function validateTaskForm(values) {
    var errors = {};
    var title = String(values.title == null ? '' : values.title).trim();
    var date = String(values.due_date == null ? '' : values.due_date).trim();
    var time = String(values.due_time == null ? '' : values.due_time).trim();
    var status = values.status;

    if (!title) {
      errors.title = '과제명을 입력해 주세요.';
    } else if (title.length > TITLE_MAX) {
      errors.title = '과제명은 ' + TITLE_MAX + '자 이내로 입력해 주세요.';
    }

    if (!Object.prototype.hasOwnProperty.call(STATUS_META, status)) {
      errors.status = '진행 상태를 선택해 주세요.';
    }

    var dueDate = null;
    if (date) {
      if (!isValidDate(date)) {
        errors.due_date = '올바른 마감 날짜를 입력해 주세요.';
      } else if (!time) {
        errors.due_time = '마감 날짜를 입력했다면 마감 시간도 입력해 주세요.';
      } else if (!isValidTime(time)) {
        errors.due_time = '올바른 마감 시간을 입력해 주세요.';
      } else {
        dueDate = date + ' ' + time;
      }
    }
    // 날짜가 없으면 시간은 무시하고 마감일 없음(null)으로 저장합니다.

    function optional(v) {
      var s = String(v == null ? '' : v).trim();
      return s === '' ? null : s;
    }

    return {
      errors: errors,
      payload: {
        title: title,
        course_name: optional(values.course_name),
        due_date: dueDate,
        requirements: optional(values.requirements),
        raw_notice: optional(values.raw_notice),
        status: status
      }
    };
  }

  /** 'YYYY-MM-DD HH:MM' → '11월 2일 (토) 18:00' (올해가 아니면 연도 포함). */
  function formatDue(due, now) {
    var m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})$/.exec(due || '');
    if (!m) return '마감 없음';
    var y = +m[1], mo = +m[2], d = +m[3];
    var weekday = WEEKDAYS[new Date(y, mo - 1, d).getDay()];
    var currentYear = (now || new Date()).getFullYear();
    var prefix = y === currentYear ? '' : y + '년 ';
    return prefix + mo + '월 ' + d + '일 (' + weekday + ') ' + m[4] + ':' + m[5];
  }

  var utils = {
    TITLE_MAX: TITLE_MAX,
    STATUS_META: STATUS_META,
    statusMeta: statusMeta,
    isValidDate: isValidDate,
    isValidTime: isValidTime,
    validateTaskForm: validateTaskForm,
    formatDue: formatDue
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = utils;
  } else {
    root.TaskPilot = root.TaskPilot || {};
    root.TaskPilot.utils = utils;
  }
})(typeof window !== 'undefined' ? window : globalThis);
