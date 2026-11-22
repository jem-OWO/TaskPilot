/* Task Pilot API 클라이언트: 기존 /api/tasks* 엔드포인트를 그대로 호출하는 fetch 래퍼 */
(function (root) {
  'use strict';

  function ApiError(message, status) {
    this.name = 'ApiError';
    this.message = message;
    this.status = status;
  }
  ApiError.prototype = Object.create(Error.prototype);
  ApiError.prototype.constructor = ApiError;

  async function request(method, url, body) {
    var options = { method: method, headers: { Accept: 'application/json' } };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }

    var response;
    try {
      response = await fetch(url, options);
    } catch (e) {
      throw new ApiError('서버에 연결할 수 없습니다. 네트워크 상태를 확인한 뒤 다시 시도해 주세요.', 0);
    }

    // JSON이 아닌 응답(HTML 오류 페이지 등)도 안전하게 처리합니다.
    var data = null;
    var contentType = response.headers.get('Content-Type') || '';
    if (contentType.indexOf('application/json') !== -1) {
      try { data = await response.json(); } catch (e) { data = null; }
    }

    if (!response.ok) {
      var message = data && typeof data.error === 'string'
        ? data.error
        : '요청을 처리하지 못했습니다. (오류 코드 ' + response.status + ')';
      throw new ApiError(message, response.status);
    }
    if (data === null) {
      throw new ApiError('서버 응답을 해석할 수 없습니다.', response.status);
    }
    return data;
  }

  function ensureObjectResponse(data, fallbackMessage) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw new ApiError(fallbackMessage, 502);
    }
    return data;
  }

  var api = {
    ApiError: ApiError,
    getTasks: async function () {
      var data = await request('GET', '/api/tasks');
      if (!Array.isArray(data)) {
        throw new ApiError('과제 목록을 해석할 수 없습니다.', 502);
      }
      return data;
    },
    getTask: function (id) { return request('GET', '/api/tasks/' + encodeURIComponent(id)); },
    createTask: function (payload) { return request('POST', '/api/tasks', payload); },
    updateTask: function (id, payload) { return request('PUT', '/api/tasks/' + encodeURIComponent(id), payload); },
    deleteTask: function (id) { return request('DELETE', '/api/tasks/' + encodeURIComponent(id)); },
    getChecklists: async function (taskId) {
      var data = await request('GET', '/api/tasks/' + encodeURIComponent(taskId) + '/checklists');
      if (!Array.isArray(data)) {
        throw new ApiError('체크리스트 목록을 해석할 수 없습니다.', 502);
      }
      return data;
    },
    createChecklist: async function (taskId, content) {
      var data = await request(
        'POST',
        '/api/tasks/' + encodeURIComponent(taskId) + '/checklists',
        { content: content }
      );
      return ensureObjectResponse(data, '생성된 체크리스트 응답을 해석할 수 없습니다.');
    },
    updateChecklist: async function (taskId, checklistId, fields) {
      var data = await request(
        'PUT',
        '/api/tasks/' + encodeURIComponent(taskId) + '/checklists/' + encodeURIComponent(checklistId),
        fields
      );
      return ensureObjectResponse(data, '수정된 체크리스트 응답을 해석할 수 없습니다.');
    },
    deleteChecklist: async function (taskId, checklistId) {
      var data = await request(
        'DELETE',
        '/api/tasks/' + encodeURIComponent(taskId) + '/checklists/' + encodeURIComponent(checklistId)
      );
      return ensureObjectResponse(data, '체크리스트 삭제 응답을 해석할 수 없습니다.');
    },
    analyzeNotice: async function (rawNotice) {
      var body = await request('POST', '/api/ai/analyze-notice', { raw_notice: rawNotice });
      if (
        !body ||
        typeof body !== 'object' ||
        body.success !== true ||
        !body.data ||
        typeof body.data !== 'object' ||
        Array.isArray(body.data)
      ) {
        var message = body && typeof body.error === 'string' && body.error.trim()
          ? body.error
          : 'AI 분석 결과를 해석할 수 없습니다.';
        throw new ApiError(message, 502);
      }
      return body.data;
    }
  };

  root.TaskPilot = root.TaskPilot || {};
  root.TaskPilot.api = api;
})(window);
