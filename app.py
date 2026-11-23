import os

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

from db import (
    create_checklist,
    create_task,
    delete_checklist,
    delete_task,
    get_checklist,
    get_checklists,
    get_task,
    get_tasks,
    init_db,
    is_valid_id,
    update_checklist,
    update_task,
)
from services.gemini_service import (
    GeminiServiceError,
    analyze_notice,
    sanitize_error_message,
)

# 프로젝트 루트의 .env 환경변수 로드
load_dotenv(override=False)

app = Flask(__name__)

# 애플리케이션 시작 시 데이터베이스 초기화 (테이블 생성 및 검증)
init_db()

# API에서 허용하는 과제 필드 (db.py의 수정 가능 필드와 동일)
TASK_FIELDS = (
    "title",
    "course_name",
    "due_date",
    "requirements",
    "raw_notice",
    "status",
)
# title/status는 db.py에서 검증하고, 나머지 선택 텍스트 필드는 문자열 또는 null만 허용
OPTIONAL_TEXT_FIELDS = ("course_name", "requirements", "raw_notice")
CHECKLIST_FIELDS = ("content", "is_done")


def _error(message, status_code):
    return jsonify({"error": message}), status_code


def _parse_task_payload():
    """요청 본문을 JSON 객체로 파싱하고 필드를 검증해 dict로 반환합니다.

    Raises:
        ValueError: JSON이 아니거나, 객체가 아니거나, 지원하지 않는 필드/잘못된 타입인 경우
    """
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValueError("요청 본문은 유효한 JSON이어야 합니다.")
    if not isinstance(payload, dict):
        raise ValueError("요청 본문은 JSON 객체여야 합니다.")

    unsupported = [key for key in payload if key not in TASK_FIELDS]
    if unsupported:
        raise ValueError(f"지원하지 않는 필드입니다: {', '.join(unsupported)}")

    for key in OPTIONAL_TEXT_FIELDS:
        if key in payload and payload[key] is not None and not isinstance(payload[key], str):
            raise ValueError(f"{key}는 문자열 또는 null이어야 합니다.")
    return payload


def _parse_analyze_payload() -> str:
    """공지 분석 요청 본문을 JSON 객체로 파싱하고 raw_notice 값을 반환합니다.

    Raises:
        ValueError: 유효한 JSON 객체가 아니거나 raw_notice 필드가 누락/지원되지 않는 필드가 있는 경우
    """
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValueError("요청 본문은 유효한 JSON이어야 합니다.")
    if not isinstance(payload, dict):
        raise ValueError("요청 본문은 JSON 객체여야 합니다.")

    unsupported = [key for key in payload if key != "raw_notice"]
    if unsupported:
        raise ValueError(f"지원하지 않는 필드입니다: {', '.join(unsupported)}")
    if "raw_notice" not in payload:
        raise ValueError("raw_notice는 필수 항목입니다.")
    return payload["raw_notice"]


def _parse_checklist_create_payload() -> dict:
    """체크리스트 생성 요청 본문을 JSON 객체로 파싱하고 검증합니다."""
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValueError("요청 본문은 유효한 JSON이어야 합니다.")
    if not isinstance(payload, dict):
        raise ValueError("요청 본문은 JSON 객체여야 합니다.")

    unsupported = [key for key in payload if key != "content"]
    if unsupported:
        raise ValueError(f"지원하지 않는 필드입니다: {', '.join(unsupported)}")
    if "content" not in payload:
        raise ValueError("content는 필수 항목입니다.")
    if not isinstance(payload["content"], str) or not payload["content"].strip():
        raise ValueError("content는 비어 있을 수 없습니다.")
    return {"content": payload["content"].strip()}


def _parse_checklist_update_payload() -> dict:
    """체크리스트 수정 요청 본문을 JSON 객체로 파싱하고 검증합니다."""
    payload = request.get_json(silent=True)
    if payload is None:
        raise ValueError("요청 본문은 유효한 JSON이어야 합니다.")
    if not isinstance(payload, dict):
        raise ValueError("요청 본문은 JSON 객체여야 합니다.")

    unsupported = [key for key in payload if key not in CHECKLIST_FIELDS]
    if unsupported:
        raise ValueError(f"지원하지 않는 필드입니다: {', '.join(unsupported)}")
    if not payload:
        raise ValueError("수정할 필드가 지정되지 않았습니다.")

    if "content" in payload:
        if not isinstance(payload["content"], str) or not payload["content"].strip():
            raise ValueError("content는 비어 있을 수 없습니다.")
    if "is_done" in payload:
        if not isinstance(payload["is_done"], bool):
            raise ValueError("is_done은 boolean(true/false)이어야 합니다.")
    return payload


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/tasks")
def tasks():
    return render_template("tasks.html")


@app.route("/tasks/new")
def task_new():
    return render_template("task_form.html")


@app.route("/tasks/<int:task_id>")
def task_detail(task_id):
    return render_template("task_detail.html", task_id=task_id)


@app.route("/api/tasks", methods=["GET"])
def api_get_tasks():
    return jsonify(get_tasks()), 200


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
def api_get_task(task_id):
    if not is_valid_id(task_id):
        return _error("과제를 찾을 수 없습니다.", 404)
    task = get_task(task_id)
    if task is None:
        return _error("과제를 찾을 수 없습니다.", 404)
    return jsonify(task), 200


@app.route("/api/tasks", methods=["POST"])
def api_create_task():
    try:
        payload = _parse_task_payload()
        if "title" not in payload:
            raise ValueError("title은 필수 항목입니다.")
        task_id = create_task(**payload)
    except ValueError as e:
        return _error(str(e), 400)
    return jsonify(get_task(task_id)), 201


@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
def api_update_task(task_id):
    try:
        payload = _parse_task_payload()
        if not payload:
            raise ValueError("수정할 필드가 지정되지 않았습니다.")
        if not is_valid_id(task_id):
            return _error("과제를 찾을 수 없습니다.", 404)
        updated = update_task(task_id, **payload)
    except ValueError as e:
        return _error(str(e), 400)
    if not updated:
        return _error("과제를 찾을 수 없습니다.", 404)
    return jsonify(get_task(task_id)), 200


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
def api_delete_task(task_id):
    if not is_valid_id(task_id) or not delete_task(task_id):
        return _error("과제를 찾을 수 없습니다.", 404)
    return jsonify({"message": "과제가 삭제되었습니다."}), 200


@app.route("/api/tasks/<int:task_id>/checklists", methods=["GET"])
def api_get_checklists(task_id):
    if not is_valid_id(task_id) or get_task(task_id) is None:
        return _error("과제를 찾을 수 없습니다.", 404)
    return jsonify(get_checklists(task_id)), 200


@app.route("/api/tasks/<int:task_id>/checklists", methods=["POST"])
def api_create_checklist(task_id):
    try:
        payload = _parse_checklist_create_payload()
        if not is_valid_id(task_id):
            return _error("과제를 찾을 수 없습니다.", 404)
        checklist_id = create_checklist(task_id, payload["content"])
    except ValueError as e:
        return _error(str(e), 400)
    except LookupError as e:
        return _error(str(e), 404)
    return jsonify(get_checklist(checklist_id)), 201


@app.route("/api/tasks/<int:task_id>/checklists/<int:checklist_id>", methods=["PUT"])
def api_update_checklist(task_id, checklist_id):
    try:
        payload = _parse_checklist_update_payload()
    except ValueError as e:
        return _error(str(e), 400)

    if not is_valid_id(task_id) or get_task(task_id) is None:
        return _error("과제를 찾을 수 없습니다.", 404)

    if not is_valid_id(checklist_id):
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)

    existing = get_checklist(checklist_id)
    if existing is None or existing["task_id"] != task_id:
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)

    try:
        updated = update_checklist(checklist_id, **payload)
    except ValueError as e:
        return _error(str(e), 400)
    if updated is None:
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)
    return jsonify(updated), 200


@app.route("/api/tasks/<int:task_id>/checklists/<int:checklist_id>", methods=["DELETE"])
def api_delete_checklist(task_id, checklist_id):
    if not is_valid_id(task_id) or get_task(task_id) is None:
        return _error("과제를 찾을 수 없습니다.", 404)

    if not is_valid_id(checklist_id):
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)

    existing = get_checklist(checklist_id)
    if existing is None or existing["task_id"] != task_id:
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)

    if not delete_checklist(checklist_id):
        return _error("체크리스트 항목을 찾을 수 없습니다.", 404)
    return jsonify({"message": "체크리스트 항목이 삭제되었습니다."}), 200


@app.route("/api/ai/analyze-notice", methods=["POST"])
def api_analyze_notice():
    try:
        raw_notice = _parse_analyze_payload()
        result = analyze_notice(raw_notice)
    except ValueError as e:
        return jsonify(
            {"success": False, "error": str(e), "code": "invalid_input", "retryable": False}
        ), 400
    except GeminiServiceError as e:
        safe_msg = sanitize_error_message(
            e.message,
            os.environ.get("GEMINI_API_KEY"),
        )
        # 기존 `error` 문자열·HTTP 상태코드는 유지하고 구조화 필드만 추가합니다.
        # retryable: 사용자가 잠시 후 같은 요청을 다시 제출하면 성공할 가능성이 있는지(자동 재시도 여부와 무관)
        # attempts: 서비스가 Gemini SDK 호출을 시작한 횟수(클라이언트 생성 중 끝난 경우 0)
        body = {
            "success": False,
            "error": safe_msg,
            "code": e.code,
            "retryable": e.retryable,
            "attempts": e.attempts,
            "elapsed_seconds": e.elapsed_seconds,
        }
        if e.retry_after_seconds is not None:
            body["retry_after_seconds"] = e.retry_after_seconds
        return jsonify(body), e.status_code
    return jsonify({"success": True, "data": result}), 200


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
