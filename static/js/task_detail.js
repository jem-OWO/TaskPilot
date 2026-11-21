/* 과제 상세 화면: GET /api/tasks/<id> 조회 및 PUT /api/tasks/<id> 수정 (모든 사용자 데이터는 textContent로만 삽입) */
(function (root) {
  'use strict';

  var RETURN_TARGETS = {
    dashboard: { url: '/', label: '대시보드로 돌아가기', tab: 'dashboard' },
    tasks: { url: '/tasks', label: '전체 과제로 돌아가기', tab: 'tasks' }
  };

  /**
   * URL 쿼리(?from=...)에서 허용된 복귀 경로('dashboard' | 'tasks')만 안전하게 해석합니다.
   * 누락되었거나 알 수 없는 값·외부 URL 형태는 모두 기본 대시보드('/')로 폴백합니다.
   */
  function resolveReturnTarget(searchString) {
    var raw = '';
    try {
      var query = typeof searchString === 'string'
        ? searchString
        : (typeof window !== 'undefined' && window.location ? window.location.search : '');
      raw = new URLSearchParams(query).get('from') || '';
    } catch (e) {
      raw = '';
    }

    var key = Object.prototype.hasOwnProperty.call(RETURN_TARGETS, raw)
      ? raw
      : 'dashboard';
    return RETURN_TARGETS[key];
  }

  root.TaskPilot = root.TaskPilot || {};
  root.TaskPilot.taskDetail = {
    resolveReturnTarget: resolveReturnTarget
  };

  var utils = root.TaskPilot.utils;
  var api = root.TaskPilot.api;

  var page = typeof document !== 'undefined' ? document.getElementById('task-detail-page') : null;
  var stateBox = typeof document !== 'undefined' ? document.getElementById('detail-state') : null;
  var contentBox = typeof document !== 'undefined' ? document.getElementById('detail-content') : null;
  var noticeBox = typeof document !== 'undefined' ? document.getElementById('detail-notice') : null;
  var editForm = typeof document !== 'undefined' ? document.getElementById('detail-edit-form') : null;
  if (!page || !stateBox || !contentBox || !utils || !api) return;

  var taskId = page.getAttribute('data-task-id');
  var returnTarget = resolveReturnTarget();
  var currentTask = null;
  var isSaving = false;
  var isUpdatingStatus = false;
  var isDeleting = false;
  var checklistItems = [];
  var isLoadingChecklists = false;
  var isCreatingChecklist = false;
  var editingChecklistId = null;
  var editingChecklistDraft = '';
  var busyChecklistIds = {};
  var checklistLoadSeq = 0;
  var EDIT_FIELDS = ['title', 'due_date', 'due_time'];

  function el(id) { return document.getElementById(id); }

  var statusGroup = el('detail-status-group');
  var statusRadios = page.querySelectorAll('input[name="detail-status"]');
  var editOpenBtn = el('edit-open-btn');
  var editCancelBtn = el('edit-cancel-btn');
  var editSubmitBtn = el('edit-submit-btn');
  var editSubmitLabel = el('edit-submit-label');
  var editBanner = el('edit-form-error');
  var editTitleCounter = el('edit-title-counter');
  var editRequirementsField = el('edit-requirements');
  var deleteOpenBtn = el('delete-open-btn');
  var deleteModalBackdrop = el('delete-modal-backdrop');
  var deleteModalTaskTitle = el('delete-modal-task-title');
  var deleteModalError = el('delete-modal-error');
  var deleteCancelBtn = el('delete-cancel-btn');
  var deleteConfirmBtn = el('delete-confirm-btn');
  var deleteConfirmLabel = el('delete-confirm-label');
  var checklistDoneCountEl = el('checklist-done-count');
  var checklistTotalCountEl = el('checklist-total-count');
  var checklistPercentEl = el('checklist-percent');
  var checklistProgressEl = el('checklist-progress');
  var checklistProgressBarEl = el('checklist-progress-bar');
  var checklistErrorEl = el('checklist-error');
  var checklistLoadingEl = el('checklist-loading');
  var checklistEmptyEl = el('checklist-empty');
  var checklistListEl = el('checklist-list');
  var checklistItemTemplate = el('checklist-item-template');
  var checklistAddForm = el('checklist-add-form');
  var checklistNewInput = el('checklist-new-input');
  var checklistAddBtn = el('checklist-add-btn');
  var checklistAddLabel = el('checklist-add-label');

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function hideNotice() {
    if (!noticeBox) return;
    noticeBox.hidden = true;
    noticeBox.textContent = '';
    noticeBox.className = 'alert alert-success';
    noticeBox.setAttribute('role', 'status');
  }

  function showNotice(message, variant) {
    if (!noticeBox) return;
    var type = variant === 'error' ? 'error' : 'success';
    noticeBox.className = 'alert alert-' + type;
    noticeBox.setAttribute('role', type === 'error' ? 'alert' : 'status');
    noticeBox.textContent = message;
    noticeBox.hidden = false;
  }

  function syncStatusRadios(status) {
    statusRadios.forEach(function (radio) {
      radio.checked = radio.value === status;
    });
  }

  function showLoading() {
    contentBox.hidden = true;
    if (editForm) editForm.hidden = true;
    hideNotice();
    clear(stateBox);
    var box = make('div', 'state-box', '과제 정보를 불러오는 중...');
    box.setAttribute('role', 'status');
    stateBox.appendChild(box);
  }

  function syncReturnLinks() {
    page.querySelectorAll('[data-back-link]').forEach(function (link) {
      link.setAttribute('href', returnTarget.url);
      if (link.classList.contains('icon-btn')) {
        link.setAttribute('aria-label', returnTarget.label);
      } else {
        link.textContent = returnTarget.label;
      }
    });
  }

  function showNotFound(message) {
    contentBox.hidden = true;
    if (editForm) editForm.hidden = true;
    hideNotice();
    syncReturnLinks();
    clear(stateBox);
    var box = make('div', 'state-box state-empty');
    box.setAttribute('role', 'alert');
    box.appendChild(make('p', 'state-title', '과제를 찾을 수 없어요'));
    box.appendChild(make('p', 'state-desc', message || '존재하지 않거나 삭제된 과제입니다.'));
    var backLink = make('a', 'btn btn-primary', returnTarget.label);
    backLink.href = returnTarget.url;
    box.appendChild(backLink);
    stateBox.appendChild(box);
  }

  function showError(message) {
    contentBox.hidden = true;
    if (editForm) editForm.hidden = true;
    hideNotice();
    syncReturnLinks();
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

    var backLink = make('a', 'btn btn-outline', returnTarget.label);
    backLink.href = returnTarget.url;
    actions.appendChild(backLink);

    box.appendChild(actions);
    stateBox.appendChild(box);
  }

  function renderTask(task) {
    currentTask = task;
    clear(stateBox);
    syncReturnLinks();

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

    syncStatusRadios(task.status);

    if (editForm) editForm.hidden = true;
    contentBox.hidden = false;
  }

  function clearEditFieldError(name) {
    var err = el('edit-' + name + '-error');
    if (err) { err.textContent = ''; err.hidden = true; }
    var input = el('edit-' + name);
    if (input) { input.classList.remove('is-invalid'); input.removeAttribute('aria-invalid'); }
  }

  function clearEditErrors() {
    EDIT_FIELDS.forEach(clearEditFieldError);
    if (editBanner) {
      editBanner.hidden = true;
      editBanner.textContent = '';
    }
  }

  function showEditFieldError(name, message) {
    var err = el('edit-' + name + '-error');
    if (err) { err.textContent = message; err.hidden = false; }
    var input = el('edit-' + name);
    if (input) { input.classList.add('is-invalid'); input.setAttribute('aria-invalid', 'true'); }
  }

  function showEditBanner(message) {
    if (!editBanner) return;
    editBanner.textContent = message;
    editBanner.hidden = false;
    editBanner.scrollIntoView({ block: 'nearest' });
  }

  function updateEditTitleCounter() {
    var titleInput = el('edit-title');
    if (!titleInput || !editTitleCounter) return;
    var len = titleInput.value.length;
    editTitleCounter.textContent = len + '/' + utils.TITLE_MAX;
    editTitleCounter.classList.toggle('is-over-limit', len > utils.TITLE_MAX);
  }

  function populateEditFormFromCurrentTask() {
    if (!currentTask || !editForm) return;
    var dueParts = utils.splitDueDate(currentTask.due_date);
    el('edit-title').value = currentTask.title || '';
    el('edit-course_name').value = currentTask.course_name || '';
    el('edit-due_date').value = dueParts.due_date;
    el('edit-due_time').value = dueParts.due_time;
    el('edit-requirements').value = currentTask.requirements || '';
    updateEditTitleCounter();
  }

  function enterEditMode() {
    if (!currentTask || !editForm || isSaving || isUpdatingStatus || isDeleting) return;
    hideNotice();
    clearEditErrors();
    populateEditFormFromCurrentTask();
    contentBox.hidden = true;
    editForm.hidden = false;
    el('edit-title').focus();
  }

  function exitEditMode() {
    if (!editForm || isSaving || isUpdatingStatus || isDeleting) return;
    clearEditErrors();
    populateEditFormFromCurrentTask();
    editForm.hidden = true;
    contentBox.hidden = false;
  }

  function readEditValues() {
    return {
      title: el('edit-title').value,
      course_name: el('edit-course_name').value,
      due_date: el('edit-due_date').value,
      due_time: el('edit-due_time').value,
      requirements: el('edit-requirements').value,
      status: currentTask && currentTask.status ? currentTask.status : 'todo'
    };
  }

  function syncControlLocks() {
    var anyBusy = isSaving || isUpdatingStatus || isDeleting;
    if (editOpenBtn) {
      editOpenBtn.disabled = anyBusy;
    }
    if (deleteOpenBtn) {
      deleteOpenBtn.disabled = anyBusy;
    }
    statusRadios.forEach(function (radio) {
      radio.disabled = anyBusy;
    });
    if (statusGroup) {
      statusGroup.setAttribute('aria-busy', isUpdatingStatus ? 'true' : 'false');
    }
    if (editSubmitBtn) {
      editSubmitBtn.disabled = isSaving || isDeleting;
      editSubmitBtn.setAttribute('aria-busy', isSaving ? 'true' : 'false');
    }
    if (editSubmitLabel) {
      editSubmitLabel.textContent = isSaving ? '저장 중...' : '저장';
    }
    if (editCancelBtn) {
      editCancelBtn.disabled = isSaving || isDeleting;
    }
    if (deleteConfirmBtn) {
      deleteConfirmBtn.disabled = isDeleting;
      deleteConfirmBtn.setAttribute('aria-busy', isDeleting ? 'true' : 'false');
    }
    if (deleteConfirmLabel) {
      deleteConfirmLabel.textContent = isDeleting ? '삭제 중...' : '과제 삭제';
    }
    if (deleteCancelBtn) {
      deleteCancelBtn.disabled = isDeleting;
    }
    if (checklistNewInput) {
      checklistNewInput.disabled = isDeleting || isCreatingChecklist;
    }
    if (checklistAddBtn) {
      checklistAddBtn.disabled = isDeleting || isCreatingChecklist;
      checklistAddBtn.setAttribute('aria-busy', isCreatingChecklist ? 'true' : 'false');
    }
    if (checklistAddLabel) {
      checklistAddLabel.textContent = isCreatingChecklist ? '추가 중...' : '추가';
    }
    if (checklistListEl) {
      checklistListEl.querySelectorAll('[data-checklist-item]').forEach(function (li) {
        var cid = li.getAttribute('data-checklist-id');
        var itemDisabled = isDeleting || Boolean(cid && busyChecklistIds[cid]);
        li.querySelectorAll('input, button').forEach(function (ctrl) {
          ctrl.disabled = itemDisabled;
        });
      });
    }
  }

  function setSaving(value) {
    isSaving = value;
    syncControlLocks();
  }

  function setUpdatingStatus(value) {
    isUpdatingStatus = value;
    syncControlLocks();
  }

  function setDeleting(value) {
    isDeleting = value;
    syncControlLocks();
  }

  function hideDeleteModalError() {
    if (!deleteModalError) return;
    deleteModalError.textContent = '';
    deleteModalError.hidden = true;
  }

  function showDeleteModalError(message) {
    if (!deleteModalError) return;
    deleteModalError.textContent = message;
    deleteModalError.hidden = false;
  }

  function isDeleteModalOpen() {
    return Boolean(
      deleteModalBackdrop &&
      !deleteModalBackdrop.hidden &&
      deleteModalBackdrop.classList.contains('is-open')
    );
  }

  function openDeleteModal() {
    if (!currentTask || !deleteModalBackdrop || isSaving || isUpdatingStatus || isDeleting) return;
    hideDeleteModalError();
    if (deleteModalTaskTitle) {
      deleteModalTaskTitle.textContent = currentTask.title || '';
    }
    deleteModalBackdrop.hidden = false;
    deleteModalBackdrop.classList.add('is-open');
    if (deleteCancelBtn) {
      deleteCancelBtn.focus();
    }
  }

  function closeDeleteModal() {
    if (!deleteModalBackdrop || isDeleting) return;
    deleteModalBackdrop.classList.remove('is-open');
    deleteModalBackdrop.hidden = true;
    hideDeleteModalError();
    if (deleteOpenBtn) {
      deleteOpenBtn.focus();
    }
  }

  async function handleDeleteConfirm() {
    if (isDeleting || isSaving || isUpdatingStatus || !currentTask) return;
    hideDeleteModalError();
    setDeleting(true);
    try {
      await api.deleteTask(taskId);
      window.location.assign(returnTarget.url);
    } catch (e) {
      showDeleteModalError(
        e && e.message ? e.message : '과제를 삭제하지 못했습니다.'
      );
      setDeleting(false);
    }
  }

  async function handleStatusChange(event) {
    var radio = event.target;
    if (!radio || !radio.checked) return;
    if (isUpdatingStatus || isSaving || isDeleting || !currentTask) {
      if (currentTask) syncStatusRadios(currentTask.status);
      return;
    }
    var nextStatus = radio.value;
    if (nextStatus === currentTask.status) return;

    hideNotice();
    setUpdatingStatus(true);
    try {
      var updatedTask = await api.updateTask(taskId, {
        status: nextStatus
      });
      renderTask(updatedTask);
      var meta = utils.statusMeta(updatedTask.status);
      showNotice("과제 상태가 '" + meta.label + "'(으)로 변경되었습니다.", 'success');
    } catch (e) {
      syncStatusRadios(currentTask.status);
      showNotice(
        e && e.message ? e.message : '과제 상태를 변경하지 못했습니다.',
        'error'
      );
    } finally {
      setUpdatingStatus(false);
    }
  }

  statusRadios.forEach(function (radio) {
    radio.addEventListener('change', handleStatusChange);
  });

  if (deleteOpenBtn) {
    deleteOpenBtn.addEventListener('click', openDeleteModal);
  }
  if (deleteCancelBtn) {
    deleteCancelBtn.addEventListener('click', closeDeleteModal);
  }
  if (deleteConfirmBtn) {
    deleteConfirmBtn.addEventListener('click', handleDeleteConfirm);
  }
  if (deleteModalBackdrop) {
    deleteModalBackdrop.addEventListener('click', function (event) {
      if (event.target === deleteModalBackdrop && !isDeleting) {
        closeDeleteModal();
      }
    });
  }

  document.addEventListener('keydown', function (event) {
    if (!isDeleteModalOpen()) return;

    if (event.key === 'Escape') {
      event.preventDefault();
      if (!isDeleting) {
        closeDeleteModal();
      }
      return;
    }

    if (event.key === 'Tab') {
      var focusable = [deleteCancelBtn, deleteConfirmBtn].filter(function (btn) {
        return btn && !btn.disabled;
      });
      event.preventDefault();
      if (focusable.length === 0) return;
      var idx = focusable.indexOf(document.activeElement);
      if (event.shiftKey) {
        var prevIdx = idx <= 0 ? focusable.length - 1 : idx - 1;
        focusable[prevIdx].focus();
      } else {
        var nextIdx = (idx === -1 || idx >= focusable.length - 1) ? 0 : idx + 1;
        focusable[nextIdx].focus();
      }
    }
  });

  if (editOpenBtn) {
    editOpenBtn.addEventListener('click', enterEditMode);
  }

  if (editCancelBtn) {
    editCancelBtn.addEventListener('click', exitEditMode);
  }

  if (editForm) {
    EDIT_FIELDS.forEach(function (name) {
      var input = el('edit-' + name);
      if (!input) return;
      input.addEventListener('input', function () {
        clearEditFieldError(name);
      });
    });

    var editTitleInput = el('edit-title');
    if (editTitleInput) {
      editTitleInput.addEventListener('input', updateEditTitleCounter);
    }

    editForm.querySelectorAll('[data-requirement-chip]').forEach(function (chip) {
      chip.addEventListener('click', function () {
        if (!editRequirementsField) return;
        var text = chip.getAttribute('data-requirement-chip');
        var current = editRequirementsField.value.trim();
        editRequirementsField.value = current ? current + '\n' + text : text;
        editRequirementsField.focus();
      });
    });

    editForm.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (isSaving || isUpdatingStatus || isDeleting || !currentTask) return;

      clearEditErrors();
      var result = utils.validateTaskForm(readEditValues());
      var firstInvalid = EDIT_FIELDS.filter(function (name) { return result.errors[name]; })[0];
      if (firstInvalid) {
        EDIT_FIELDS.forEach(function (name) {
          if (result.errors[name]) showEditFieldError(name, result.errors[name]);
        });
        var target = el('edit-' + firstInvalid);
        if (target) target.focus();
        return;
      }

      var updatePayload = {
        title: result.payload.title,
        course_name: result.payload.course_name,
        due_date: result.payload.due_date,
        requirements: result.payload.requirements
      };

      setSaving(true);
      try {
        var updatedTask = await api.updateTask(taskId, updatePayload);
        renderTask(updatedTask);
        showNotice('과제 정보가 수정되었습니다.');
      } catch (e) {
        showEditBanner(e && e.message ? e.message : '과제 정보를 수정하지 못했습니다.');
      } finally {
        setSaving(false);
      }
    });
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
      return;
    }
    loadChecklists();
  }

  function hideChecklistError() {
    if (!checklistErrorEl) return;
    checklistErrorEl.textContent = '';
    checklistErrorEl.hidden = true;
  }

  function showChecklistError(message) {
    if (!checklistErrorEl) return;
    checklistErrorEl.textContent = message;
    checklistErrorEl.hidden = false;
  }

  function findChecklistById(id) {
    var target = String(id);
    for (var i = 0; i < checklistItems.length; i += 1) {
      if (String(checklistItems[i].id) === target) {
        return checklistItems[i];
      }
    }
    return null;
  }

  function replaceChecklistItem(updated) {
    var target = String(updated.id);
    checklistItems = checklistItems.map(function (item) {
      return String(item.id) === target ? updated : item;
    });
  }

  function updateChecklistProgress() {
    var totalCount = checklistItems.length;
    var doneCount = checklistItems.filter(function (item) {
      return Boolean(item && item.is_done);
    }).length;
    var percentage = totalCount === 0
      ? 0
      : Math.round((doneCount / totalCount) * 100);

    if (checklistDoneCountEl) checklistDoneCountEl.textContent = String(doneCount);
    if (checklistTotalCountEl) checklistTotalCountEl.textContent = String(totalCount);
    if (checklistPercentEl) checklistPercentEl.textContent = percentage + '%';
    if (checklistProgressEl) {
      checklistProgressEl.setAttribute('aria-valuenow', String(percentage));
    }
    if (checklistProgressBarEl) {
      checklistProgressBarEl.style.width = percentage + '%';
      checklistProgressBarEl.classList.toggle('is-complete', totalCount > 0 && percentage === 100);
    }
  }

  function renderChecklists(focusEditId) {
    updateChecklistProgress();
    if (!checklistListEl) return;
    clear(checklistListEl);

    if (checklistLoadingEl) {
      checklistLoadingEl.hidden = !isLoadingChecklists;
    }

    if (checklistItems.length === 0) {
      if (checklistEmptyEl) checklistEmptyEl.hidden = isLoadingChecklists;
      syncControlLocks();
      return;
    }

    if (checklistEmptyEl) checklistEmptyEl.hidden = true;

    var inputToFocus = null;
    checklistItems.forEach(function (item) {
      var cid = String(item.id);
      var li;
      if (checklistItemTemplate && checklistItemTemplate.content && checklistItemTemplate.content.firstElementChild) {
        li = checklistItemTemplate.content.firstElementChild.cloneNode(true);
      } else {
        li = make('li', 'checklist-item');
      }
      li.setAttribute('data-checklist-id', cid);

      var done = Boolean(item.is_done);
      li.classList.toggle('is-done', done);

      var toggle = li.querySelector('[data-checklist-toggle]');
      var contentSpan = li.querySelector('[data-checklist-content]');
      var mainLabel = li.querySelector('.checklist-item-main');
      var actionsDiv = li.querySelector('.checklist-item-actions');

      if (toggle) toggle.checked = done;
      if (contentSpan) contentSpan.textContent = item.content || '';

      if (editingChecklistId !== null && String(editingChecklistId) === cid) {
        li.classList.add('is-editing');
        if (mainLabel) mainLabel.hidden = true;
        if (actionsDiv) actionsDiv.hidden = true;

        var editRow = make('div', 'checklist-edit-form');
        var editInput = make('input', 'input checklist-edit-input');
        editInput.type = 'text';
        editInput.setAttribute('data-checklist-edit-input', '');
        editInput.setAttribute('aria-label', '체크리스트 항목 수정');
        editInput.value = editingChecklistDraft;

        var saveBtn = make('button', 'btn btn-primary btn-sm checklist-action-btn', '저장');
        saveBtn.type = 'button';
        saveBtn.setAttribute('data-checklist-save', '');

        var cancelBtn = make('button', 'btn btn-outline btn-sm checklist-action-btn', '취소');
        cancelBtn.type = 'button';
        cancelBtn.setAttribute('data-checklist-cancel', '');

        editRow.appendChild(editInput);
        editRow.appendChild(saveBtn);
        editRow.appendChild(cancelBtn);
        li.appendChild(editRow);

        if (focusEditId !== undefined && String(focusEditId) === cid) {
          inputToFocus = editInput;
        }
      }

      checklistListEl.appendChild(li);
    });

    syncControlLocks();
    if (inputToFocus) {
      inputToFocus.focus();
    }
  }

  async function loadChecklists() {
    if (!taskId || !checklistListEl) return;
    var seq = ++checklistLoadSeq;
    hideChecklistError();
    isLoadingChecklists = true;
    renderChecklists();

    try {
      var items = await api.getChecklists(taskId);
      if (seq !== checklistLoadSeq) return;
      checklistItems = Array.isArray(items) ? items : [];
    } catch (e) {
      if (seq !== checklistLoadSeq) return;
      checklistItems = [];
      showChecklistError(
        e && e.message ? e.message : '체크리스트를 불러오지 못했습니다.'
      );
    } finally {
      if (seq === checklistLoadSeq) {
        isLoadingChecklists = false;
        renderChecklists();
      }
    }
  }

  async function handleChecklistAdd(event) {
    event.preventDefault();
    if (isCreatingChecklist || isDeleting || !currentTask || !checklistNewInput) return;

    var content = checklistNewInput.value.trim();
    if (!content) {
      showChecklistError('추가할 체크리스트 내용을 입력해 주세요.');
      checklistNewInput.focus();
      return;
    }

    hideChecklistError();
    isCreatingChecklist = true;
    syncControlLocks();
    try {
      var created = await api.createChecklist(taskId, content);
      if (!created || typeof created !== 'object' || created.id === undefined) {
        throw new api.ApiError('생성된 체크리스트 응답이 올바르지 않습니다.', 502);
      }
      checklistItems = checklistItems.concat([created]);
      checklistNewInput.value = '';
      renderChecklists();
    } catch (e) {
      showChecklistError(
        e && e.message ? e.message : '체크리스트 항목을 추가하지 못했습니다.'
      );
    } finally {
      isCreatingChecklist = false;
      syncControlLocks();
    }
  }

  async function handleChecklistToggle(toggle) {
    var li = toggle.closest('[data-checklist-item]');
    if (!li) return;
    var cid = li.getAttribute('data-checklist-id');
    var item = findChecklistById(cid);
    if (!item) return;

    if (isDeleting || busyChecklistIds[cid]) {
      toggle.checked = Boolean(item.is_done);
      return;
    }

    var nextDone = Boolean(toggle.checked);
    hideChecklistError();
    busyChecklistIds[cid] = true;
    syncControlLocks();
    try {
      var updated = await api.updateChecklist(taskId, cid, { is_done: nextDone });
      replaceChecklistItem(updated);
      renderChecklists();
    } catch (e) {
      toggle.checked = Boolean(item.is_done);
      showChecklistError(
        e && e.message ? e.message : '완료 상태를 변경하지 못했습니다.'
      );
    } finally {
      delete busyChecklistIds[cid];
      syncControlLocks();
    }
  }

  async function handleChecklistEditSave(cid) {
    var item = findChecklistById(cid);
    if (!item || isDeleting || busyChecklistIds[cid]) return;

    var trimmed = editingChecklistDraft.trim();
    if (!trimmed) {
      showChecklistError('체크리스트 내용은 비어 있을 수 없습니다.');
      var input = checklistListEl
        ? checklistListEl.querySelector('[data-checklist-id="' + cid + '"] [data-checklist-edit-input]')
        : null;
      if (input) input.focus();
      return;
    }

    if (trimmed === (item.content || '').trim()) {
      editingChecklistId = null;
      editingChecklistDraft = '';
      hideChecklistError();
      renderChecklists();
      return;
    }

    hideChecklistError();
    busyChecklistIds[cid] = true;
    syncControlLocks();
    try {
      var updated = await api.updateChecklist(taskId, cid, { content: trimmed });
      replaceChecklistItem(updated);
      editingChecklistId = null;
      editingChecklistDraft = '';
      renderChecklists();
    } catch (e) {
      showChecklistError(
        e && e.message ? e.message : '체크리스트 내용을 수정하지 못했습니다.'
      );
    } finally {
      delete busyChecklistIds[cid];
      syncControlLocks();
    }
  }

  async function handleChecklistDelete(cid) {
    var item = findChecklistById(cid);
    if (!item || isDeleting || busyChecklistIds[cid]) return;

    if (typeof window.confirm === 'function') {
      var confirmed = window.confirm("'" + (item.content || '') + "' 항목을 삭제하시겠습니까?");
      if (!confirmed) return;
    }

    hideChecklistError();
    busyChecklistIds[cid] = true;
    syncControlLocks();
    try {
      await api.deleteChecklist(taskId, cid);
      checklistItems = checklistItems.filter(function (x) {
        return String(x.id) !== String(cid);
      });
      if (editingChecklistId !== null && String(editingChecklistId) === String(cid)) {
        editingChecklistId = null;
        editingChecklistDraft = '';
      }
      renderChecklists();
    } catch (e) {
      showChecklistError(
        e && e.message ? e.message : '체크리스트 항목을 삭제하지 못했습니다.'
      );
    } finally {
      delete busyChecklistIds[cid];
      syncControlLocks();
    }
  }

  if (checklistAddForm) {
    checklistAddForm.addEventListener('submit', handleChecklistAdd);
  }

  if (checklistListEl) {
    checklistListEl.addEventListener('change', function (event) {
      if (event.target && event.target.matches('[data-checklist-toggle]')) {
        handleChecklistToggle(event.target);
      }
    });

    checklistListEl.addEventListener('input', function (event) {
      if (event.target && event.target.matches('[data-checklist-edit-input]')) {
        editingChecklistDraft = event.target.value;
      }
    });

    checklistListEl.addEventListener('keydown', function (event) {
      if (!event.target || !event.target.matches('[data-checklist-edit-input]')) return;
      var li = event.target.closest('[data-checklist-item]');
      if (!li) return;
      var cid = li.getAttribute('data-checklist-id');
      if (event.key === 'Enter') {
        event.preventDefault();
        handleChecklistEditSave(cid);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        if (busyChecklistIds[cid]) return;
        editingChecklistId = null;
        editingChecklistDraft = '';
        hideChecklistError();
        renderChecklists();
      }
    });

    checklistListEl.addEventListener('click', function (event) {
      var target = event.target;
      if (!target || !target.closest) return;
      var li = target.closest('[data-checklist-item]');
      if (!li) return;
      var cid = li.getAttribute('data-checklist-id');
      if (!cid) return;

      if (target.closest('[data-checklist-edit]')) {
        if (isDeleting || busyChecklistIds[cid]) return;
        var item = findChecklistById(cid);
        if (!item) return;
        editingChecklistId = item.id;
        editingChecklistDraft = item.content || '';
        hideChecklistError();
        renderChecklists(cid);
        return;
      }

      if (target.closest('[data-checklist-cancel]')) {
        if (busyChecklistIds[cid]) return;
        editingChecklistId = null;
        editingChecklistDraft = '';
        hideChecklistError();
        renderChecklists();
        return;
      }

      if (target.closest('[data-checklist-save]')) {
        handleChecklistEditSave(cid);
        return;
      }

      if (target.closest('[data-checklist-delete]')) {
        handleChecklistDelete(cid);
      }
    });
  }

  syncReturnLinks();
  load();
})(typeof window !== 'undefined' ? window : globalThis);
