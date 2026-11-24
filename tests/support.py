"""테스트 공용 DB 격리 헬퍼.

여러 테스트 모듈을 같은 Python 프로세스에서 실행하거나 실행 순서를 바꾸더라도
테스트 간 DB 상태가 공유되지 않도록 격리합니다.

- `app` 모듈은 import 시점에 `init_db()`를 실행하고 Python import 캐시에 남습니다.
  따라서 실제 `database.db`가 아닌 임시 부트스트랩 DB 경로로 먼저 전환한 뒤 `app`을 import 합니다.
- `IsolatedDbTestCase`는 각 테스트 메서드마다 새 임시 DB 파일과 테이블 스키마를 생성하고,
  테스트 종료 시(성공/실패 무관) `addCleanup()`(LIFO)으로 `db.DATABASE_PATH`를 복원한 뒤
  임시 DB 디렉터리를 삭제합니다.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import db  # noqa: E402

REAL_DATABASE_PATH = (PROJECT_ROOT / "database.db").resolve()

# app import 시 자동 실행되는 init_db()가 실제 database.db나 외부 DATABASE_PATH에 닿지 않도록 임시 경로로 격리
_BOOTSTRAP_DIR = tempfile.TemporaryDirectory(prefix="taskpilot_test_boot_")
atexit.register(_BOOTSTRAP_DIR.cleanup)
_HAD_BOOTSTRAP_ENV_DB_PATH = "DATABASE_PATH" in os.environ
_BOOTSTRAP_ENV_DB_PATH = os.environ.pop("DATABASE_PATH", None)
try:
    db.DATABASE_PATH = Path(_BOOTSTRAP_DIR.name) / "bootstrap.db"
    import app as app_module  # noqa: E402,F401
finally:
    if _HAD_BOOTSTRAP_ENV_DB_PATH and _BOOTSTRAP_ENV_DB_PATH is not None:
        os.environ["DATABASE_PATH"] = _BOOTSTRAP_ENV_DB_PATH


class IsolatedDbTestCase(unittest.TestCase):
    """각 테스트 메서드마다 독립된 임시 SQLite DB를 제공하는 베이스 클래스."""

    def setUp(self) -> None:
        super().setUp()
        previous_path = db.DATABASE_PATH
        had_env_path = "DATABASE_PATH" in os.environ
        previous_env_path = os.environ.pop("DATABASE_PATH", None)
        tmp_dir = tempfile.TemporaryDirectory(prefix="taskpilot_test_")

        # addCleanup은 LIFO로 실행됨:
        # (1) os.environ["DATABASE_PATH"] 복원 → (2) db.DATABASE_PATH 복원 → (3) 임시 디렉터리 삭제
        self.addCleanup(tmp_dir.cleanup)
        self.addCleanup(setattr, db, "DATABASE_PATH", previous_path)
        if had_env_path and previous_env_path is not None:
            self.addCleanup(os.environ.__setitem__, "DATABASE_PATH", previous_env_path)
        else:
            self.addCleanup(os.environ.pop, "DATABASE_PATH", None)

        test_db_path = Path(tmp_dir.name) / "test_taskpilot.db"
        if test_db_path.resolve() == REAL_DATABASE_PATH:
            raise RuntimeError("테스트가 실제 database.db를 사용하려고 합니다.")

        db.DATABASE_PATH = test_db_path
        db.init_db()
        self.db_path = test_db_path


def fake_async_client() -> MagicMock:
    """운영 경로(`client.aio.interactions.create`, 비동기)와 같은 계층의 Gemini 가짜 클라이언트.

    운영 코드는 비동기 SDK 호출만 사용하므로 가짜도 같은 지점(AsyncMock)에 둡니다. 사용 예:
        client = fake_async_client()
        client.aio.interactions.create.return_value = interaction   # 또는 side_effect = [...]
    클라이언트 종료 확인용으로 `client.aio.aclose`(AsyncMock)와 `client.close`(MagicMock)도 제공합니다.
    """
    client = MagicMock(name="fake_async_gemini_client")
    client.aio.interactions.create = AsyncMock(name="aio.interactions.create")
    client.aio.aclose = AsyncMock(name="aio.aclose")
    client.close = MagicMock(name="close")
    return client


class FakeAsyncStream:
    """Interactions API `AsyncStream`을 모사하는 비동기 스트림 테스트 헬퍼."""

    def __init__(
        self,
        events: list,
        *,
        step_delay: float = 0.0,
        close_error: Exception | None = None,
        on_event=None,
    ) -> None:
        self._events = list(events)
        self._index = 0
        self._step_delay = step_delay
        self._close_error = close_error
        self._on_event = on_event
        self.closed = False
        self.close_calls = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.closed or self._index >= len(self._events):
            raise StopAsyncIteration
        if self._step_delay > 0:
            await asyncio.sleep(self._step_delay)
        item = self._events[self._index]
        self._index += 1
        if self._on_event is not None:
            self._on_event(item)
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True
        self.close_calls += 1
        if self._close_error is not None:
            raise self._close_error


def fake_sse_events(
    text_or_payload,
    *,
    chunks: list[str] | None = None,
    include_thought: bool = False,
    status: str = "completed",
    include_completed: bool = True,
) -> list[SimpleNamespace]:
    """정상 또는 변형된 Interactions SSE 이벤트 시퀀스를 생성합니다."""
    if chunks is not None:
        text_chunks = list(chunks)
    elif isinstance(text_or_payload, dict):
        text_chunks = [json.dumps(text_or_payload, ensure_ascii=False)]
    elif isinstance(text_or_payload, str):
        text_chunks = [text_or_payload] if text_or_payload != "" else []
    else:
        text_chunks = []

    events: list[SimpleNamespace] = [
        SimpleNamespace(
            event_type="interaction.created",
            interaction=SimpleNamespace(id="fake-interaction", status="in_progress"),
        )
    ]
    step_idx = 0
    if include_thought:
        events.extend(
            [
                SimpleNamespace(
                    event_type="step.start",
                    index=step_idx,
                    step=SimpleNamespace(type="thought"),
                ),
                SimpleNamespace(
                    event_type="step.delta",
                    index=step_idx,
                    delta=SimpleNamespace(
                        type="thought_summary",
                        content=SimpleNamespace(type="text", text="내부 추론 요약"),
                    ),
                ),
                SimpleNamespace(event_type="step.stop", index=step_idx),
            ]
        )
        step_idx += 1

    events.append(
        SimpleNamespace(
            event_type="step.start",
            index=step_idx,
            step=SimpleNamespace(type="model_output"),
        )
    )
    for chunk in text_chunks:
        events.append(
            SimpleNamespace(
                event_type="step.delta",
                index=step_idx,
                delta=SimpleNamespace(type="text", text=chunk),
            )
        )
    events.append(SimpleNamespace(event_type="step.stop", index=step_idx))

    if include_completed:
        events.append(
            SimpleNamespace(
                event_type="interaction.completed",
                interaction=SimpleNamespace(id="fake-interaction", status=status),
            )
        )
    return events


def fake_async_stream(
    text_or_payload=None,
    *,
    events: list | None = None,
    chunks: list[str] | None = None,
    include_thought: bool = False,
    status: str = "completed",
    include_completed: bool = True,
    step_delay: float = 0.0,
    close_error: Exception | None = None,
    on_event=None,
) -> FakeAsyncStream:
    """`client.aio.interactions.create(..., stream=True)`의 가짜 비동기 스트림을 반환합니다."""
    resolved_events = (
        list(events)
        if events is not None
        else fake_sse_events(
            text_or_payload,
            chunks=chunks,
            include_thought=include_thought,
            status=status,
            include_completed=include_completed,
        )
    )
    return FakeAsyncStream(
        resolved_events,
        step_delay=step_delay,
        close_error=close_error,
        on_event=on_event,
    )
