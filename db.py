import sqlite3
from contextlib import contextmanager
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


if __name__ == "__main__":
    init_db()
    print(f"데이터베이스 초기화 완료: {DATABASE_PATH}")
