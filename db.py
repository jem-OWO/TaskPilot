import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Generator, Optional, Union

# 프로젝트 루트 및 데이터베이스 경로 설정
BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "database.db"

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


def get_db_connection(
    db_path: Optional[Union[str, Path]] = None,
) -> sqlite3.Connection:
    """SQLite 데이터베이스 연결을 생성하고 외래 키 제약 조건을 활성화하여 반환합니다.

    Args:
        db_path: 연결할 데이터베이스 파일 경로 (기본값: 프로젝트 루트의 database.db)

    Returns:
        sqlite3.Connection: 설정이 완료된 SQLite 연결 객체
    """
    target_path = Path(db_path) if db_path else DATABASE_PATH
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
ALLOWED_STATUSES = ("todo", "in_progress", "done")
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
    """ID에 해당하는 과제 한 건을 dict로 반환합니다. 존재하지 않으면 None을 반환합니다."""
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

    with get_db_context(db_path) as conn:
        cur = conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", params)
        return cur.rowcount > 0


def delete_task(task_id, db_path: Optional[Union[str, Path]] = None) -> bool:
    """과제를 삭제합니다. 연결된 checklists는 ON DELETE CASCADE로 함께 삭제됩니다.

    Returns:
        삭제 성공 시 True, 존재하지 않는 ID이면 False
    """
    with get_db_context(db_path) as conn:
        cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        return cur.rowcount > 0


if __name__ == "__main__":
    init_db()
    print(f"데이터베이스 초기화 완료: {DATABASE_PATH}")
