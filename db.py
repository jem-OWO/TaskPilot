import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Generator, Optional, Union

# 프로젝트 루트 및 데이터베이스 경로 설정
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATABASE_PATH = BASE_DIR / "database.db"


def _read_env_database_path() -> Optional[Path]:
    """DATABASE_PATH 환경변수에서 비어 있지 않은 DB 파일 경로를 읽어 반환합니다."""
    raw_path = os.environ.get("DATABASE_PATH")
    if raw_path is None:
        return None
    stripped = raw_path.strip()
    return Path(stripped) if stripped else None


_INITIAL_DATABASE_PATH = _read_env_database_path() or DEFAULT_DATABASE_PATH
DATABASE_PATH = _INITIAL_DATABASE_PATH

# 테이블 생성 DDL
CREATE_TASKS_TABLE = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    course_name TEXT,
    due_date TEXT,
    requirements TEXT,
    raw_notice TEXT,
    status TEXT DEFAULT 'todo',
    created_at TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
);
"""

CREATE_CHECKLISTS_TABLE = """
CREATE TABLE IF NOT EXISTS checklists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL,
    content TEXT NOT NULL,
    is_done INTEGER DEFAULT 0,
    FOREIGN KEY (task_id) REFERENCES tasks (id) ON DELETE CASCADE
);
"""


def get_database_path(
    db_path: Optional[Union[str, Path]] = None,
) -> Path:
    """사용할 SQLite 데이터베이스 파일 경로를 결정하여 반환합니다.

    우선순위:
    1. 명시적으로 전달된 `db_path` 인자 (비어 있지 않은 경로)
    2. `DATABASE_PATH` 환경변수 (비어 있지 않은 값)
    3. 테스트 격리 등으로 재지정된 모듈 `DATABASE_PATH`
    4. 기본 경로 (`BASE_DIR / "database.db"`)
    """
    if db_path is not None:
        if isinstance(db_path, str):
            if db_path.strip():
                return Path(db_path)
        else:
            return Path(db_path)

    env_path = _read_env_database_path()
    if env_path is not None:
        return env_path

    if DATABASE_PATH != _INITIAL_DATABASE_PATH:
        return Path(DATABASE_PATH)

    return DEFAULT_DATABASE_PATH


def _ensure_parent_directory(db_file_path: Path) -> None:
    """SQLite 파일 경로의 상위 디렉터리가 없으면 필요한 시점에 생성합니다."""
    path_text = str(db_file_path)
    if path_text == ":memory:" or path_text.startswith("file:"):
        return
    parent_dir = db_file_path.parent
    if parent_dir and str(parent_dir) != ".":
        parent_dir.mkdir(parents=True, exist_ok=True)


def get_db_connection(
    db_path: Optional[Union[str, Path]] = None,
) -> sqlite3.Connection:
    """SQLite 데이터베이스 연결을 생성하고 외래 키 제약 조건을 활성화하여 반환합니다.

    Args:
        db_path: 연결할 데이터베이스 파일 경로
            (미지정 시 `DATABASE_PATH` 환경변수 → 기본값 `BASE_DIR / "database.db"`)

    Returns:
        sqlite3.Connection: 설정이 완료된 SQLite 연결 객체
    """
    target_path = get_database_path(db_path)
    _ensure_parent_directory(target_path)
    conn = sqlite3.connect(str(target_path))
    # 외래 키 제약 조건 활성화 (SQLite는 커넥션마다 개별 활성화 필요)
    conn.execute("PRAGMA foreign_keys = ON;")
    # 컬럼 이름 기반 접근을 위해 row_factory 설정
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def get_db_context(
    db_path: Optional[Union[str, Path]] = None,
) -> Generator[sqlite3.Connection, None, None]:
    """컨텍스트 매니저를 통해 안전하게 데이터베이스 트랜잭션과 연결 종료를 관리합니다.

    오류 없이 완료 시 자동 커밋되며, 예외 발생 시 롤백 후 커넥션을 닫습니다.
    """
    conn = get_db_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Union[str, Path]] = None) -> None:
    """데이터베이스 및 tasks, checklists 테이블을 생성(초기화)합니다.

    이미 테이블이 존재하더라도 IF NOT EXISTS 문으로 오류 없이 안전하게 실행됩니다.

    Args:
        db_path: 초기화할 데이터베이스 파일 경로 (기본값: 프로젝트 루트의 database.db)
    """
    with get_db_context(db_path) as conn:
        conn.execute(CREATE_TASKS_TABLE)
        conn.execute(CREATE_CHECKLISTS_TABLE)


# 과제 CRUD
SQLITE_MIN_INT = -(2**63)
SQLITE_MAX_INT = 2**63 - 1
ALLOWED_STATUSES = ("todo", "in_progress", "done")


def is_valid_id(value) -> bool:
    """SQLite 64비트 정수 범위 내의 유효한 양의 리소스 ID(1 ~ 9223372036854775807)인지 검사합니다."""
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and 1 <= value <= SQLITE_MAX_INT
    )
DUE_DATE_FORMAT = "%Y-%m-%d %H:%M"
UPDATABLE_FIELDS = (
    "title",
    "course_name",
    "due_date",
    "requirements",
    "raw_notice",
    "status",
)


def _validate_title(title) -> str:
    """제목이 비어 있지 않은 문자열인지 검증하고 공백을 제거해 반환합니다."""
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title은 비어 있을 수 없습니다.")
    return title.strip()


def _validate_status(status) -> str:
    """status가 허용된 값(todo / in_progress / done)인지 검증합니다."""
    if status not in ALLOWED_STATUSES:
        raise ValueError(
            f"status는 {', '.join(ALLOWED_STATUSES)} 중 하나여야 합니다: {status!r}"
        )
    return status


def _normalize_due_date(due_date) -> Optional[str]:
    """due_date를 'YYYY-MM-DD HH:MM' 형식으로 검증합니다. None/빈 문자열은 None으로 처리합니다."""
    if due_date is None:
        return None
    if not isinstance(due_date, str):
        raise ValueError("due_date는 'YYYY-MM-DD HH:MM' 형식의 문자열이어야 합니다.")
    due_date = due_date.strip()
    if not due_date:
        return None
    try:
        datetime.strptime(due_date, DUE_DATE_FORMAT)
    except ValueError:
        raise ValueError(
            f"due_date는 'YYYY-MM-DD HH:MM' 형식이어야 합니다: {due_date!r}"
        ) from None
    return due_date


def create_task(
    title,
    course_name=None,
    due_date=None,
    requirements=None,
    raw_notice=None,
    status="todo",
    db_path: Optional[Union[str, Path]] = None,
) -> int:
    """과제를 등록하고 생성된 과제의 ID를 반환합니다.

    Raises:
        ValueError: 제목이 비어 있거나, status/due_date 값이 올바르지 않은 경우
    """
    title = _validate_title(title)
    status = _validate_status(status)
    due_date = _normalize_due_date(due_date)

    with get_db_context(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO tasks (title, course_name, due_date, requirements, raw_notice, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, course_name, due_date, requirements, raw_notice, status),
        )
        return cur.lastrowid


def get_tasks(db_path: Optional[Union[str, Path]] = None) -> list:
    """전체 과제 목록을 마감일 오름차순으로 반환합니다. 마감일이 없는 과제는 뒤쪽에 배치됩니다."""
    with get_db_context(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM tasks ORDER BY due_date IS NULL, due_date ASC, id ASC"
        ).fetchall()
        return [dict(row) for row in rows]


def get_task(task_id, db_path: Optional[Union[str, Path]] = None) -> Optional[dict]:
    """ID에 해당하는 과제 한 건을 dict로 반환합니다. 존재하지 않거나 유효 범위 밖 ID면 None을 반환합니다."""
    if not is_valid_id(task_id):
        return None
    with get_db_context(db_path) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None


def update_task(
    task_id, *, db_path: Optional[Union[str, Path]] = None, **fields
) -> bool:
    """전달된 필드만 수정합니다.

    수정 가능 필드: title, course_name, due_date, requirements, raw_notice, status

    Returns:
        수정 성공 시 True, 존재하지 않는 과제이면 False

    Raises:
        ValueError: 허용되지 않은 필드, 빈 제목, 잘못된 status/due_date, 수정할 필드 없음
    """
    invalid = [name for name in fields if name not in UPDATABLE_FIELDS]
    if invalid:
        raise ValueError(f"수정할 수 없는 필드입니다: {', '.join(invalid)}")
    if not fields:
        raise ValueError("수정할 필드가 지정되지 않았습니다.")

    if "title" in fields:
        fields["title"] = _validate_title(fields["title"])
    if "status" in fields:
        fields["status"] = _validate_status(fields["status"])
    if "due_date" in fields:
        fields["due_date"] = _normalize_due_date(fields["due_date"])

    # 컬럼명은 UPDATABLE_FIELDS 화이트리스트로 검증된 값만 사용하고, 값은 파라미터로 바인딩
    set_clause = ", ".join(f"{name} = ?" for name in fields)
    params = list(fields.values()) + [task_id]

    if not is_valid_id(task_id):
        return False

    with get_db_context(db_path) as conn:
        cur = conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", params)
        return cur.rowcount > 0


def delete_task(task_id, db_path: Optional[Union[str, Path]] = None) -> bool:
    """과제를 삭제합니다. 연결된 checklists는 ON DELETE CASCADE로 함께 삭제됩니다.

    Returns:
        삭제 성공 시 True, 존재하지 않거나 유효 범위 밖 ID이면 False
    """
    if not is_valid_id(task_id):
        return False
    with get_db_context(db_path) as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        return cur.rowcount > 0


# 체크리스트 CRUD
CHECKLIST_UPDATABLE_FIELDS = ("content", "is_done")


def _validate_checklist_content(content) -> str:
    """체크리스트 항목 내용이 비어 있지 않은 문자열인지 검증하고 공백을 제거해 반환합니다."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("content는 비어 있을 수 없습니다.")
    return content.strip()


def _validate_checklist_is_done(is_done) -> bool:
    """is_done이 실제 Boolean(True/False)인지 엄격하게 검증합니다."""
    if not isinstance(is_done, bool):
        raise ValueError("is_done은 boolean(true/false)이어야 합니다.")
    return is_done


def _serialize_checklist(row: sqlite3.Row) -> dict:
    """SQLite checklists 행을 API 응답용 딕셔너리(is_done은 bool)로 변환합니다."""
    return {
        "id": int(row["id"]),
        "task_id": int(row["task_id"]),
        "content": row["content"],
        "is_done": bool(row["is_done"]),
    }


def get_checklists(task_id, db_path: Optional[Union[str, Path]] = None) -> list:
    """특정 과제의 체크리스트 항목 목록을 id 오름차순으로 반환합니다."""
    if not is_valid_id(task_id):
        return []
    with get_db_context(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM checklists WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        ).fetchall()
        return [_serialize_checklist(row) for row in rows]


def get_checklist(
    checklist_id, db_path: Optional[Union[str, Path]] = None
) -> Optional[dict]:
    """ID에 해당하는 체크리스트 항목 한 건을 반환합니다. 존재하지 않거나 유효 범위 밖 ID면 None을 반환합니다."""
    if not is_valid_id(checklist_id):
        return None
    with get_db_context(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM checklists WHERE id = ?",
            (checklist_id,),
        ).fetchone()
        return _serialize_checklist(row) if row else None


def create_checklist(
    task_id,
    content,
    db_path: Optional[Union[str, Path]] = None,
) -> int:
    """특정 과제에 새 체크리스트 항목을 추가하고 생성된 ID를 반환합니다.

    Raises:
        ValueError: content가 비어 있거나 문자열이 아닌 경우
        LookupError: task_id에 해당하는 과제가 존재하지 않거나 유효 범위 밖 ID인 경우
    """
    content = _validate_checklist_content(content)
    if not is_valid_id(task_id):
        raise LookupError("과제를 찾을 수 없습니다.")

    with get_db_context(db_path) as conn:
        task_exists = conn.execute(
            "SELECT 1 FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if task_exists is None:
            raise LookupError("과제를 찾을 수 없습니다.")

        cur = conn.execute(
            "INSERT INTO checklists (task_id, content, is_done) VALUES (?, ?, 0)",
            (task_id, content),
        )
        return cur.lastrowid


def update_checklist(
    checklist_id, *, db_path: Optional[Union[str, Path]] = None, **fields
) -> Optional[dict]:
    """체크리스트 항목의 전달된 필드(content, is_done)만 수정하고 최신 객체를 반환합니다.

    Returns:
        수정 성공 시 최신 체크리스트 dict, 대상 항목이 없으면 None

    Raises:
        ValueError: 허용되지 않은 필드, 빈 content, Boolean이 아닌 is_done, 수정 필드 없음
    """
    invalid = [name for name in fields if name not in CHECKLIST_UPDATABLE_FIELDS]
    if invalid:
        raise ValueError(f"수정할 수 없는 필드입니다: {', '.join(invalid)}")
    if not fields:
        raise ValueError("수정할 필드가 지정되지 않았습니다.")

    db_fields = {}
    if "content" in fields:
        db_fields["content"] = _validate_checklist_content(fields["content"])
    if "is_done" in fields:
        db_fields["is_done"] = 1 if _validate_checklist_is_done(fields["is_done"]) else 0

    # 컬럼명은 CHECKLIST_UPDATABLE_FIELDS 화이트리스트 검증 후 파라미터 바인딩
    set_clause = ", ".join(f"{name} = ?" for name in db_fields)
    params = list(db_fields.values()) + [checklist_id]

    if not is_valid_id(checklist_id):
        return None

    with get_db_context(db_path) as conn:
        cur = conn.execute(
            f"UPDATE checklists SET {set_clause} WHERE id = ?",
            params,
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM checklists WHERE id = ?",
            (checklist_id,),
        ).fetchone()
        return _serialize_checklist(row) if row else None


def delete_checklist(
    checklist_id, db_path: Optional[Union[str, Path]] = None
) -> bool:
    """체크리스트 항목을 삭제합니다.

    Returns:
        삭제 성공 시 True, 존재하지 않거나 유효 범위 밖 ID이면 False
    """
    if not is_valid_id(checklist_id):
        return False
    with get_db_context(db_path) as conn:
        cur = conn.execute("DELETE FROM checklists WHERE id = ?", (checklist_id,))
        return cur.rowcount > 0


if __name__ == "__main__":
    init_db()
    print(f"데이터베이스 초기화 완료: {get_database_path()}")
