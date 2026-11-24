"""Task Pilot 체크리스트 DB 및 Flask API 테스트 스위트.

각 테스트는 tests/support.py의 IsolatedDbTestCase를 통해 독립된 임시 DB를 사용합니다.

실행 방법:
  python -m unittest tests.test_checklist_api -v
"""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import db  # noqa: E402
from tests.support import IsolatedDbTestCase, app_module  # noqa: E402


class ChecklistDbTest(IsolatedDbTestCase):
    """db.py 체크리스트 CRUD 및 무결성 단위 테스트."""

    def setUp(self) -> None:
        super().setUp()
        self.task_id = db.create_task(title="테스트 과제")
        self.other_task_id = db.create_task(title="다른 과제")

    def test_01_empty_checklist_list(self) -> None:
        """항목이 없는 과제의 체크리스트 조회 시 빈 리스트 반환."""
        self.assertEqual(db.get_checklists(self.task_id), [])

    def test_02_create_and_boolean_serialization(self) -> None:
        """항목 생성, id ASC 정렬 및 is_done의 실제 bool 직렬화 검증."""
        cid1 = db.create_checklist(self.task_id, "  자료 조사하기  ")
        cid2 = db.create_checklist(self.task_id, "초안 작성하기")

        item = db.get_checklist(cid1)
        self.assertIsNotNone(item)
        self.assertEqual(item["id"], cid1)
        self.assertEqual(item["task_id"], self.task_id)
        self.assertEqual(item["content"], "자료 조사하기")
        self.assertIs(item["is_done"], False)
        self.assertIsInstance(item["is_done"], bool)

        items = db.get_checklists(self.task_id)
        self.assertEqual([x["id"] for x in items], [cid1, cid2])

    def test_03_reject_empty_or_non_str_content(self) -> None:
        """공백/빈 문자열/비문자열 content 생성 거부 (ValueError)."""
        for bad in ("", "   ", "\n\t", None, 123, ["할 일"]):
            with self.subTest(content=bad):
                with self.assertRaises(ValueError):
                    db.create_checklist(self.task_id, bad)

    def test_04_create_with_nonexistent_task_raises_lookup_error(self) -> None:
        """존재하지 않는 task_id로 생성 시 LookupError 발생 (ValueError와 구분)."""
        with self.assertRaises(LookupError):
            db.create_checklist(99999, "존재하지 않는 과제의 할 일")

    def test_05_update_content_and_is_done(self) -> None:
        """content 수정 및 is_done True/False 전환 검증."""
        cid = db.create_checklist(self.task_id, "원래 내용")

        updated_done = db.update_checklist(cid, is_done=True)
        self.assertIsNotNone(updated_done)
        self.assertIs(updated_done["is_done"], True)
        self.assertEqual(updated_done["content"], "원래 내용")

        updated_content = db.update_checklist(cid, content="  수정된 내용  ")
        self.assertIsNotNone(updated_content)
        self.assertEqual(updated_content["content"], "수정된 내용")
        self.assertIs(updated_content["is_done"], True)

        updated_undone = db.update_checklist(cid, is_done=False)
        self.assertIsNotNone(updated_undone)
        self.assertIs(updated_undone["is_done"], False)

    def test_06_reject_non_boolean_is_done_and_invalid_fields(self) -> None:
        """1/0/'true'/'false' 등 비-Boolean is_done 및 미지원 필드 거부."""
        cid = db.create_checklist(self.task_id, "항목")

        for bad_bool in (1, 0, "true", "false", "1", None, []):
            with self.subTest(is_done=bad_bool):
                with self.assertRaises(ValueError):
                    db.update_checklist(cid, is_done=bad_bool)

        with self.assertRaises(ValueError):
            db.update_checklist(cid, task_id=self.other_task_id)
        with self.assertRaises(ValueError):
            db.update_checklist(cid, id=999)
        with self.assertRaises(ValueError):
            db.update_checklist(cid)
        with self.assertRaises(ValueError):
            db.update_checklist(cid, content="   ")

    def test_07_nonexistent_update_and_delete(self) -> None:
        """존재하지 않는 체크리스트 수정 시 None, 삭제 시 False 반환."""
        self.assertIsNone(db.update_checklist(99999, is_done=True))
        self.assertIs(db.delete_checklist(99999), False)

    def test_08_delete_checklist_and_cascade_on_task_delete(self) -> None:
        """단건 삭제 및 과제 삭제 시 연결 체크리스트 Cascade 삭제 검증."""
        cid1 = db.create_checklist(self.task_id, "삭제할 항목")
        cid2 = db.create_checklist(self.task_id, "연쇄 삭제될 항목")
        other_cid = db.create_checklist(self.other_task_id, "다른 과제의 항목")

        self.assertIs(db.delete_checklist(cid1), True)
        self.assertIsNone(db.get_checklist(cid1))
        self.assertEqual([x["id"] for x in db.get_checklists(self.task_id)], [cid2])

        self.assertIs(db.delete_task(self.task_id), True)
        self.assertIsNone(db.get_checklist(cid2))
        self.assertEqual(db.get_checklists(self.task_id), [])
        # 다른 과제의 체크리스트는 보존되어야 함
        self.assertIsNotNone(db.get_checklist(other_cid))

    def test_09_out_of_range_ids_skip_sqlite_queries(self) -> None:
        """SQLite 정수 범위 초과 및 비양수 ID는 SQLite 쿼리 없이 안전하게 처리."""
        for bad_id in (0, -1, -(2**63) - 1, 2**63, True):
            with self.subTest(bad_id=bad_id):
                with patch("db.get_db_context") as mock_ctx:
                    self.assertIsNone(db.get_task(bad_id))
                    self.assertIs(db.update_task(bad_id, title="수정"), False)
                    self.assertIs(db.delete_task(bad_id), False)
                    self.assertEqual(db.get_checklists(bad_id), [])
                    self.assertIsNone(db.get_checklist(bad_id))
                    self.assertIsNone(db.update_checklist(bad_id, is_done=True))
                    self.assertIs(db.delete_checklist(bad_id), False)
                    with self.assertRaises(LookupError):
                        db.create_checklist(bad_id, "항목")
                    mock_ctx.assert_not_called()

        # SQLite 최대 64비트 양의 정수(9223372036854775807)는 OverflowError 없이 정상 처리
        max_id = 2**63 - 1
        self.assertIsNone(db.get_task(max_id))
        self.assertEqual(db.get_checklists(max_id), [])
        self.assertIsNone(db.get_checklist(max_id))


class ChecklistApiTest(IsolatedDbTestCase):
    """Flask 체크리스트 REST API 통합 및 회귀 테스트."""

    def setUp(self) -> None:
        super().setUp()
        self.client = app_module.app.test_client()
        self.task_id = self.client.post("/api/tasks", json={"title": "과제 1"}).get_json()["id"]
        self.other_task_id = self.client.post("/api/tasks", json={"title": "과제 2"}).get_json()["id"]

    def test_01_get_empty_and_nonexistent_task(self) -> None:
        """GET 정상 빈 배열 반환 및 미존재 task_id 404 처리."""
        res = self.client.get(f"/api/tasks/{self.task_id}/checklists")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), [])

        res_404 = self.client.get("/api/tasks/99999/checklists")
        self.assertEqual(res_404.status_code, 404)

    def test_02_post_create_checklist_and_validation(self) -> None:
        """POST 정상 생성(201), 잘못된 JSON/공백/미지원 필드(400), 미존재 과제(404)."""
        res = self.client.post(
            f"/api/tasks/{self.task_id}/checklists",
            json={"content": "  요구사항 확인하기  "},
        )
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        self.assertEqual(body["task_id"], self.task_id)
        self.assertEqual(body["content"], "요구사항 확인하기")
        self.assertIs(body["is_done"], False)

        # GET 목록에 반영 확인
        listed = self.client.get(f"/api/tasks/{self.task_id}/checklists").get_json()
        self.assertEqual(listed, [body])

        # 잘못된 입력 거부 (400)
        for bad_payload in ({}, {"content": ""}, {"content": "   "}, {"content": 123}, {"content": "x", "is_done": True}):
            with self.subTest(payload=bad_payload):
                r = self.client.post(f"/api/tasks/{self.task_id}/checklists", json=bad_payload)
                self.assertEqual(r.status_code, 400)

        self.assertEqual(
            self.client.post(
                f"/api/tasks/{self.task_id}/checklists",
                data="{bad json",
                content_type="application/json",
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(f"/api/tasks/{self.task_id}/checklists", json=["list"]).status_code,
            400,
        )

        # 존재하지 않는 과제 (404)
        self.assertEqual(
            self.client.post("/api/tasks/99999/checklists", json={"content": "할 일"}).status_code,
            404,
        )

    def test_03_put_update_content_and_is_done(self) -> None:
        """PUT content 수정, is_done 변경, 잘못된 입력(400) 및 미존재/소속 불일치(404)."""
        item = self.client.post(
            f"/api/tasks/{self.task_id}/checklists", json={"content": "초기 항목"}
        ).get_json()
        cid = item["id"]

        # content 수정
        r1 = self.client.put(
            f"/api/tasks/{self.task_id}/checklists/{cid}",
            json={"content": "  수정된 항목  "},
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["content"], "수정된 항목")
        self.assertIs(r1.get_json()["is_done"], False)

        # is_done 변경
        r2 = self.client.put(
            f"/api/tasks/{self.task_id}/checklists/{cid}",
            json={"is_done": True},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIs(r2.get_json()["is_done"], True)

        r3 = self.client.put(
            f"/api/tasks/{self.task_id}/checklists/{cid}",
            json={"is_done": False},
        )
        self.assertEqual(r3.status_code, 200)
        self.assertIs(r3.get_json()["is_done"], False)

        # 잘못된 JSON 및 입력 거부 (400)
        for bad in (
            {},
            {"content": "   "},
            {"is_done": 1},
            {"is_done": 0},
            {"is_done": "true"},
            {"task_id": self.other_task_id},
            {"id": 999},
        ):
            with self.subTest(bad=bad):
                r_bad = self.client.put(
                    f"/api/tasks/{self.task_id}/checklists/{cid}", json=bad
                )
                self.assertEqual(r_bad.status_code, 400)

        self.assertEqual(
            self.client.put(
                f"/api/tasks/{self.task_id}/checklists/{cid}",
                data="{bad",
                content_type="application/json",
            ).status_code,
            400,
        )

        # 존재하지 않는 task_id / checklist_id (404)
        self.assertEqual(
            self.client.put(
                f"/api/tasks/99999/checklists/{cid}", json={"is_done": True}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.put(
                f"/api/tasks/{self.task_id}/checklists/99999", json={"is_done": True}
            ).status_code,
            404,
        )

        # 다른 과제에 속한 checklist_id 수정 차단 (404)
        r_cross = self.client.put(
            f"/api/tasks/{self.other_task_id}/checklists/{cid}",
            json={"is_done": True},
        )
        self.assertEqual(r_cross.status_code, 404)
        # 원래 항목이 변하지 않았는지 확인
        self.assertIs(db.get_checklist(cid)["is_done"], False)

    def test_04_delete_checklist_and_cross_task_isolation(self) -> None:
        """DELETE 정상 삭제, 미존재/타 과제 소속 접근 차단(404), 과제 삭제 시 Cascade 확인."""
        item = self.client.post(
            f"/api/tasks/{self.task_id}/checklists", json={"content": "삭제 대상"}
        ).get_json()
        cid = item["id"]

        # 다른 과제 경로로 삭제 시도 차단 (404)
        r_cross = self.client.delete(f"/api/tasks/{self.other_task_id}/checklists/{cid}")
        self.assertEqual(r_cross.status_code, 404)
        self.assertIsNotNone(db.get_checklist(cid))

        # 존재하지 않는 과제/체크리스트 (404)
        self.assertEqual(
            self.client.delete(f"/api/tasks/99999/checklists/{cid}").status_code, 404
        )
        self.assertEqual(
            self.client.delete(f"/api/tasks/{self.task_id}/checklists/99999").status_code,
            404,
        )

        # 정상 삭제 (200)
        r_del = self.client.delete(f"/api/tasks/{self.task_id}/checklists/{cid}")
        self.assertEqual(r_del.status_code, 200)
        self.assertEqual(r_del.get_json()["message"], "체크리스트 항목이 삭제되었습니다.")
        self.assertEqual(self.client.get(f"/api/tasks/{self.task_id}/checklists").get_json(), [])

        # 과제 삭제 시 Cascade 삭제 확인
        item2 = self.client.post(
            f"/api/tasks/{self.task_id}/checklists", json={"content": "함께 삭제될 항목"}
        ).get_json()
        self.assertEqual(self.client.delete(f"/api/tasks/{self.task_id}").status_code, 200)
        self.assertIsNone(db.get_checklist(item2["id"]))

    def test_05_large_and_zero_ids_return_404_without_overflow(self) -> None:
        """9223372036854775808 등 대용량/비양수 ID에서 500 없이 SQLite 쿼리 차단 및 404 반환."""
        overflow_id = 9223372036854775808  # SQLITE_MAX_INT + 1 (2**63)
        item = self.client.post(
            f"/api/tasks/{self.task_id}/checklists", json={"content": "정상 항목"}
        ).get_json()
        cid = item["id"]

        for bad_id in (overflow_id, 0):
            with self.subTest(bad_id=bad_id):
                with patch("db.get_db_context") as mock_ctx:
                    r_task_get = self.client.get(f"/api/tasks/{bad_id}")
                    r_task_put = self.client.put(f"/api/tasks/{bad_id}", json={"title": "수정"})
                    r_task_del = self.client.delete(f"/api/tasks/{bad_id}")
                    r_cl_get = self.client.get(f"/api/tasks/{bad_id}/checklists")
                    r_cl_post = self.client.post(
                        f"/api/tasks/{bad_id}/checklists", json={"content": "항목"}
                    )
                    r_cl_put_t = self.client.put(
                        f"/api/tasks/{bad_id}/checklists/{cid}", json={"is_done": True}
                    )
                    r_cl_del_t = self.client.delete(
                        f"/api/tasks/{bad_id}/checklists/{cid}"
                    )

                    for res in (
                        r_task_get,
                        r_task_put,
                        r_task_del,
                        r_cl_get,
                        r_cl_post,
                        r_cl_put_t,
                        r_cl_del_t,
                    ):
                        self.assertEqual(res.status_code, 404)
                        self.assertIsInstance(res.get_json().get("error"), str)

                    mock_ctx.assert_not_called()

                # 유효한 task_id + 범위 초과 checklist_id: checklists 테이블 쿼리 없이 404 반환
                with patch("app.get_checklist") as mock_get_cl, patch(
                    "app.update_checklist"
                ) as mock_upd_cl, patch("app.delete_checklist") as mock_del_cl:
                    r_cl_put_c = self.client.put(
                        f"/api/tasks/{self.task_id}/checklists/{bad_id}",
                        json={"is_done": True},
                    )
                    r_cl_del_c = self.client.delete(
                        f"/api/tasks/{self.task_id}/checklists/{bad_id}"
                    )
                    self.assertEqual(r_cl_put_c.status_code, 404)
                    self.assertEqual(r_cl_del_c.status_code, 404)
                    mock_get_cl.assert_not_called()
                    mock_upd_cl.assert_not_called()
                    mock_del_cl.assert_not_called()

        # SQLite 최대 64비트 양의 정수(9223372036854775807) 경계값에서도 500 없이 404 반환
        max_id = 9223372036854775807
        self.assertEqual(self.client.get(f"/api/tasks/{max_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/tasks/{max_id}/checklists").status_code, 404)
        self.assertEqual(
            self.client.put(
                f"/api/tasks/{self.task_id}/checklists/{max_id}", json={"is_done": True}
            ).status_code,
            404,
        )


class DatabasePathConfigTest(unittest.TestCase):
    """db.py의 DATABASE_PATH 환경변수·상위 디렉터리 자동 생성·우선순위 단위 테스트."""

    def _clean_env_without_database_path(self) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("DATABASE_PATH", None)
        return env

    def test_01_default_path_when_env_unset(self) -> None:
        """DATABASE_PATH 환경변수가 없으면 기존 기본 경로(BASE_DIR / database.db)를 사용한다."""
        expected_default = db.BASE_DIR / "database.db"
        self.assertEqual(db.DEFAULT_DATABASE_PATH, expected_default)

        # 실제 프로젝트 DB 파일을 건드리지 않고 연결 대상 경로와 인자를 검증
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DATABASE_PATH", None)
            with patch.object(db, "DATABASE_PATH", db.DEFAULT_DATABASE_PATH):
                self.assertEqual(db.get_database_path(), expected_default)
                fake_conn = MagicMock(spec=sqlite3.Connection)
                with patch("db.sqlite3.connect", return_value=fake_conn) as mock_connect:
                    conn = db.get_db_connection()
                self.assertIs(conn, fake_conn)
                mock_connect.assert_called_once_with(str(expected_default))

        # tests.support 격리 이전의 순수 모듈 import 기준에서도 기본 경로 일치 확인
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import db; print(db.DATABASE_PATH); print(db.get_database_path())",
            ],
            cwd=str(PROJECT_ROOT),
            env=self._clean_env_without_database_path(),
            capture_output=True,
            text=True,
            check=True,
        )
        lines = proc.stdout.strip().splitlines()
        self.assertEqual(lines, [str(expected_default), str(expected_default)])

    def test_02_uses_env_database_path_for_init_and_crud(self) -> None:
        """DATABASE_PATH 환경변수가 지정되면 해당 경로에 DB를 초기화하고 CRUD를 수행한다."""
        with tempfile.TemporaryDirectory(prefix="taskpilot_db_env_") as tmp_dir:
            env_db = Path(tmp_dir) / "env_taskpilot.db"
            with patch.dict(os.environ, {"DATABASE_PATH": str(env_db)}):
                self.assertEqual(db.get_database_path(), env_db)
                db.init_db()
                self.assertTrue(env_db.is_file())

                task_id = db.create_task(
                    title="Railway 볼륨 테스트 과제",
                    course_name="클라우드배포",
                    due_date="2026-12-01 23:59",
                )
                checklist_id = db.create_checklist(task_id, "볼륨 마운트 확인")

                task = db.get_task(task_id)
                self.assertIsNotNone(task)
                self.assertEqual(task["title"], "Railway 볼륨 테스트 과제")
                checklists = db.get_checklists(task_id)
                self.assertEqual([c["id"] for c in checklists], [checklist_id])

                # 명시적 db_path로 열어도 동일한 환경변수 DB에 데이터가 저장되었는지 교차 검증
                tasks_direct = db.get_tasks(db_path=env_db)
                self.assertEqual([t["id"] for t in tasks_direct], [task_id])

    def test_03_empty_or_whitespace_env_falls_back_to_default_path(self) -> None:
        """DATABASE_PATH 환경변수가 빈 문자열 또는 공백이면 기본 경로를 사용한다."""
        expected_default = db.BASE_DIR / "database.db"
        for empty_value in ("", "   "):
            with self.subTest(empty_value=empty_value):
                with patch.dict(os.environ, {"DATABASE_PATH": empty_value}):
                    with patch.object(db, "DATABASE_PATH", db.DEFAULT_DATABASE_PATH):
                        self.assertEqual(db.get_database_path(), expected_default)
                        fake_conn = MagicMock(spec=sqlite3.Connection)
                        with patch(
                            "db.sqlite3.connect", return_value=fake_conn
                        ) as mock_connect:
                            db.get_db_connection()
                        mock_connect.assert_called_once_with(str(expected_default))

                env = self._clean_env_without_database_path()
                env["DATABASE_PATH"] = empty_value
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        "import db; print(db.DATABASE_PATH); print(db.get_database_path())",
                    ],
                    cwd=str(PROJECT_ROOT),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=True,
                )
                lines = proc.stdout.strip().splitlines()
                self.assertEqual(lines, [str(expected_default), str(expected_default)])

    def test_04_auto_creates_missing_parent_directory_only_on_connect(self) -> None:
        """import 시에는 디렉터리·파일을 만들지 않고 get_db_connection() 시 상위 디렉터리를 자동 생성한다."""
        with tempfile.TemporaryDirectory(prefix="taskpilot_db_mkdir_") as tmp_dir:
            missing_parent = Path(tmp_dir) / "app" / "data"
            nested_db = missing_parent / "database.db"

            # 1) 순수 import만으로는 상위 디렉터리와 DB 파일이 생성되지 않아야 함
            env = self._clean_env_without_database_path()
            env["DATABASE_PATH"] = str(nested_db)
            subprocess.run(
                [sys.executable, "-c", "import db"],
                cwd=str(PROJECT_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertFalse(missing_parent.exists())
            self.assertFalse(nested_db.exists())

            # 2) 실제 연결(get_db_connection / init_db) 시점에만 상위 디렉터리 및 DB 파일 생성
            with patch.dict(os.environ, {"DATABASE_PATH": str(nested_db)}):
                conn = db.get_db_connection()
                conn.close()
                self.assertTrue(missing_parent.is_dir())
                self.assertTrue(nested_db.is_file())

                db.init_db()
                task_id = db.create_task(title="자동 생성 디렉터리 과제")
                self.assertEqual(db.get_task(task_id)["title"], "자동 생성 디렉터리 과제")

    def test_05_explicit_db_path_overrides_env_variable(self) -> None:
        """명시적 db_path 인자는 DATABASE_PATH 환경변수보다 항상 우선한다."""
        with tempfile.TemporaryDirectory(prefix="taskpilot_db_override_") as tmp_dir:
            env_db = Path(tmp_dir) / "env_ignored" / "env.db"
            explicit_db = Path(tmp_dir) / "explicit_dir" / "custom.db"

            with patch.dict(os.environ, {"DATABASE_PATH": str(env_db)}):
                self.assertEqual(db.get_database_path(explicit_db), explicit_db)
                db.init_db(explicit_db)
                task_id = db.create_task(title="명시 경로 과제", db_path=explicit_db)

                self.assertTrue(explicit_db.is_file())
                self.assertFalse(env_db.exists())
                self.assertFalse(env_db.parent.exists())

                with db.get_db_context(explicit_db) as conn:
                    row = conn.execute(
                        "SELECT title FROM tasks WHERE id = ?", (task_id,)
                    ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["title"], "명시 경로 과제")

                # 문자열 경로 인자도 동일하게 우선 적용되는지 확인
                explicit_str_db = str(Path(tmp_dir) / "explicit_str" / "custom2.db")
                conn2 = db.get_db_connection(explicit_str_db)
                conn2.close()
                self.assertTrue(Path(explicit_str_db).is_file())
                self.assertFalse(env_db.exists())

    def test_06_env_isolation_leaves_no_cross_test_pollution(self) -> None:
        """환경변수 테스트 이후에도 os.environ과 기존 db.DATABASE_PATH 상태가 오염되지 않는다."""
        before_env = os.environ.get("DATABASE_PATH")
        before_attr = db.DATABASE_PATH

        with tempfile.TemporaryDirectory(prefix="taskpilot_db_iso_") as tmp_dir:
            temp_db = Path(tmp_dir) / "sub" / "isolated.db"
            with patch.dict(os.environ, {"DATABASE_PATH": str(temp_db)}):
                db.init_db()
                db.create_task(title="일시 환경변수 과제")
                self.assertTrue(temp_db.is_file())

        self.assertEqual(os.environ.get("DATABASE_PATH"), before_env)
        self.assertEqual(db.DATABASE_PATH, before_attr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
