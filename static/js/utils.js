/* Task Pilot 공통 유틸 (DOM 비의존 순수 함수 모음 - Node에서도 테스트 가능) */
(function (root) {
  'use strict';

  var TITLE_MAX = 60;
  var NOTICE_MAX = 20000;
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

  /**
   * DB 마감 일시('YYYY-MM-DD HH:MM')를 날짜와 시간으로 분리합니다.
   * null/빈 문자열이거나 형식이 유효하지 않으면 { due_date: '', due_time: '23:59' }를 반환합니다.
   */
  function splitDueDate(due) {
    var fallback = { due_date: '', due_time: '23:59' };
    if (typeof due !== 'string') return fallback;
    var m = /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})$/.exec(due.trim());
    if (!m) return fallback;
    if (!isValidDate(m[1]) || !isValidTime(m[2])) return fallback;
    return { due_date: m[1], due_time: m[2] };
  }

  /** 공지 원문 분석 요청 전 클라이언트 입력값을 검증합니다. */
  function validateNoticeInput(rawNotice) {
    var text = typeof rawNotice === 'string' ? rawNotice : '';
    if (!text.trim()) {
      return { error: '분석할 강의 공지 원문을 먼저 입력해 주세요.', value: '' };
    }
    if (text.length > NOTICE_MAX) {
      return {
        error: '공지 원문은 최대 ' + NOTICE_MAX.toLocaleString() + '자까지 입력할 수 있습니다.',
        value: text
      };
    }
    return { error: null, value: text };
  }

  /**
   * AI 공지 분석 결과(data)를 현재 폼 입력값과 병합하고 확인 필요 안내 목록을 반환합니다.
   * - 유효한 문자열만 반영하고 null/빈 값은 기존 사용자 입력을 보존합니다.
   * - 단, 날짜(due_date)가 추출되었으나 시간(due_time)이 null이면 기존 시간을 비웁니다.
   * - raw_notice와 status는 변경하지 않습니다.
   */
  function mergeNoticeAnalysis(currentValues, data) {
    var cur = currentValues || {};
    var src = data && typeof data === 'object' ? data : {};

    function cleanStr(v) {
      return typeof v === 'string' ? v.trim() : '';
    }

    var extractedTitle = cleanStr(src.title);
    var extractedCourse = cleanStr(src.course_name);
    var extractedDate = cleanStr(src.due_date);
    var extractedTime = cleanStr(src.due_time);

    var reqItems = Array.isArray(src.requirements)
      ? src.requirements.map(cleanStr).filter(Boolean)
      : [];

    var nextTitle = extractedTitle ? extractedTitle : String(cur.title == null ? '' : cur.title);
    var nextCourse = extractedCourse ? extractedCourse : String(cur.course_name == null ? '' : cur.course_name);
    var nextDate = String(cur.due_date == null ? '' : cur.due_date);
    var nextTime = String(cur.due_time == null ? '' : cur.due_time);

    if (extractedDate) {
      nextDate = extractedDate;
      nextTime = extractedTime ? extractedTime : '';
    }

    var nextRequirements = reqItems.length > 0
      ? reqItems.join('\n')
      : String(cur.requirements == null ? '' : cur.requirements);

    var aiWarnings = [];
    var fieldNotices = [];
    var warnings = [];

    function pushUnique(target, msg) {
      if (msg && target.indexOf(msg) === -1) target.push(msg);
    }
    function addAiWarning(msg) {
      if (!msg) return;
      pushUnique(aiWarnings, msg);
      pushUnique(warnings, msg);
    }
    function addFieldNotice(msg) {
      if (!msg) return;
      if (aiWarnings.indexOf(msg) === -1) {
        pushUnique(fieldNotices, msg);
      }
      pushUnique(warnings, msg);
    }

    if (Array.isArray(src.uncertain_fields)) {
      src.uncertain_fields.map(cleanStr).filter(Boolean).forEach(addAiWarning);
    }
    if (!extractedCourse) {
      addFieldNotice('수강 과목명이 추출되지 않았습니다. 과목명을 확인해 주세요.');
    }
    if (!extractedDate) {
      addFieldNotice('마감일이 추출되지 않았습니다. 마감 날짜를 확인해 주세요.');
    } else if (!extractedTime) {
      addFieldNotice('마감일은 있으나 마감 시간이 추출되지 않아 비워 두었습니다. 마감 시간을 직접 입력해 주세요.');
    }
    if (nextTitle.trim().length > TITLE_MAX) {
      addFieldNotice('추출된 과제명이 ' + TITLE_MAX + '자를 초과합니다(' + nextTitle.trim().length + '자). ' + TITLE_MAX + '자 이내로 수정해 주세요.');
    }

    return {
      values: {
        title: nextTitle,
        course_name: nextCourse,
        due_date: nextDate,
        due_time: nextTime,
        requirements: nextRequirements,
        raw_notice: cur.raw_notice,
        status: cur.status
      },
      warnings: warnings,
      aiWarnings: aiWarnings,
      fieldNotices: fieldNotices
    };
  }

  var DAY_MS = 24 * 60 * 60 * 1000;

  /**
   * 마감일 문자열('YYYY-MM-DD HH:MM' 또는 'YYYY-MM-DD')을 타임스탬프(ms)로 변환합니다.
   * null, 빈 문자열, 잘못된 날짜/형식이면 null을 반환하며 예외를 발생시키지 않습니다.
   */
  function parseDueTimestamp(dueDate) {
    if (typeof dueDate !== 'string') return null;
    var trimmed = dueDate.trim();
    if (!trimmed) return null;

    var m = /^(\d{4}-\d{2}-\d{2})(?: (\d{2}:\d{2}))?$/.exec(trimmed);
    if (!m) return null;
    if (!isValidDate(m[1])) return null;
    if (m[2] !== undefined && !isValidTime(m[2])) return null;

    var dateParts = m[1].split('-');
    var timeParts = m[2] ? m[2].split(':') : ['23', '59'];
    return new Date(
      +dateParts[0],
      +dateParts[1] - 1,
      +dateParts[2],
      +timeParts[0],
      +timeParts[1],
      0,
      0
    ).getTime();
  }

  /**
   * 마감 긴급도를 판별합니다 (브라우저 현재 시각 기준).
   * - 완료('done') 과제 또는 마감일이 없거나 잘못된 과제: null 반환
   * - 마감 지남(dueTs < now): { kind: 'overdue', label: '마감 지남', badgeClass: 'badge-urgent' }
   * - 24시간 이내(0 <= dueTs - now <= 24h): { kind: 'soon', label: '마감 임박', badgeClass: 'badge-warning' }
   * - 그 외 여유 있음(24시간 초과): null 반환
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

  var utils = {
    TITLE_MAX: TITLE_MAX,
    NOTICE_MAX: NOTICE_MAX,
    STATUS_META: STATUS_META,
    statusMeta: statusMeta,
    isValidDate: isValidDate,
    isValidTime: isValidTime,
    validateTaskForm: validateTaskForm,
    validateNoticeInput: validateNoticeInput,
    mergeNoticeAnalysis: mergeNoticeAnalysis,
    splitDueDate: splitDueDate,
    formatDue: formatDue,
    parseDueTimestamp: parseDueTimestamp,
    getDueUrgency: getDueUrgency
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = utils;
  } else {
    root.TaskPilot = root.TaskPilot || {};
    root.TaskPilot.utils = utils;
  }
})(typeof window !== 'undefined' ? window : globalThis);
