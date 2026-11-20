"""Task Pilot 3단계 테스트 스위트.

1. Gemini 공지 분석 서비스 및 POST /api/ai/analyze-notice Mock 테스트
2. 기존 과제 CRUD API 29개 회귀 테스트
3. 선택적 실제 Gemini API 호출 테스트 (--live 옵션 또는 RUN_LIVE_GEMINI_TEST=1 지정 시 실행)

실행 방법:
  - Mock + 회귀 테스트 (기본):
      python tests/test_gemini_service.py
  - 실제 Gemini API 연동 테스트 (별도 실행):
      python tests/test_gemini_service.py --live
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import db  # noqa: E402

# 실제 database.db를 오염시키지 않도록 app import 전에 임시 DB 경로로 격리
_TMP_DIR = tempfile.TemporaryDirectory()
db.DATABASE_PATH = Path(_TMP_DIR.name) / "test_taskpilot.db"

import app as app_module  # noqa: E402
from services import gemini_service  # noqa: E402


def _make_interaction(payload_dict: dict) -> SimpleNamespace:
    text = json.dumps(payload_dict, ensure_ascii=False)
    return SimpleNamespace(
        output_text=text,
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
    )


SAMPLE_ANALYSIS = {
    "title": "다익스트라 최단 경로 구현 과제",
    "course_name": "컴퓨터알고리즘",
    "due_date": "2026-11-25",
    "due_time": "23:59",
    "requirements": [
        "C++ 소스코드(.cpp) 제출",
        "시간복잡도 분석 보고서 PDF 4페이지 이내",
    ],
    "uncertain_fields": [],
}


class GeminiNoticeAnalysisTest(unittest.TestCase):
    """POST /api/ai/analyze-notice 및 services.gemini_service Mock 단위/통합 테스트."""

    def setUp(self) -> None:
        self.client = app_module.app.test_client()

    def test_01_normal_notice_analysis(self) -> None:
        """정상 공지 분석 결과 반환 및 Interactions API 호출 구조 검증."""
        mock_genai = MagicMock()
        mock_genai.interactions.create.return_value = _make_interaction(SAMPLE_ANALYSIS)

        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_secret_key_value", "GEMINI_MODEL": "gemini-3.8-flash"},
        ), patch("services.gemini_service.get_gemini_client", return_value=mock_genai):
            res = self.client.post(
                "/api/ai/analyze-notice",
                json={
                    "raw_notice": "[컴퓨터알고리즘] 11월 25일 23:59까지 다익스트라 최단 경로 구현 과제를 제출하세요."
                },
            )

        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"], SAMPLE_ANALYSIS)

        kwargs = mock_genai.interactions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "gemini-3.8-flash")
        self.assertEqual(
            kwargs["response_format"],
            {
                "type": "text",
                "mime_type": "application/json",
                "schema": gemini_service.NOTICE_ANALYSIS_SCHEMA,
            },
        )
        # 최신 Interactions API에서 제거된 최상위 response_mime_type은 전달하지 않아야 함
        self.assertNotIn("response_mime_type", kwargs)
        self.assertEqual(kwargs["timeout"], 30)
        self.assertIn("Asia/Seoul", kwargs["system_instruction"])
        self.assertIn("<raw_notice>", kwargs["input"])

        # 분석 결과가 DB에 자동 저장되지 않아야 함
        self.assertEqual(self.client.get("/api/tasks").get_json(), [])

    def test_02_notice_without_due_date(self) -> None:
        """마감일이 없는 공지 분석 시 due_date=null 반환."""
        payload = {
            **SAMPLE_ANALYSIS,
            "due_date": None,
            "due_time": None,
            "uncertain_fields": ["마감 날짜가 공지에 명시되지 않음"],
        }
        mock_genai = MagicMock()
        mock_genai.interactions.create.return_value = _make_interaction(payload)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            res = self.client.post(
                "/api/ai/analyze-notice",
                json={"raw_notice": "알고리즘 과제를 추후 안내될 마감일까지 제출하세요."},
            )

        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertIsNone(data["due_date"])
        self.assertIsNone(data["due_time"])

    def test_03_notice_without_due_time(self) -> None:
        """마감 시간이 없는 공지 분석 시 due_time=null 반환."""
        payload = {
            **SAMPLE_ANALYSIS,
            "due_date": "2026-11-25",
            "due_time": None,
            "uncertain_fields": ["마감 시간이 명시되지 않음"],
        }
        mock_genai = MagicMock()
        mock_genai.interactions.create.return_value = _make_interaction(payload)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            res = self.client.post(
                "/api/ai/analyze-notice",
                json={"raw_notice": "11월 25일까지 알고리즘 과제를 제출하세요."},
            )

        self.assertEqual(res.status_code, 200)
        data = res.get_json()["data"]
        self.assertEqual(data["due_date"], "2026-11-25")
        self.assertIsNone(data["due_time"])

    def test_04_notice_without_course_name(self) -> None:
        """과목명이 없는 공지 분석 시 course_name=null 반환."""
        payload = {**SAMPLE_ANALYSIS, "course_name": None}
        mock_genai = MagicMock()
        mock_genai.interactions.create.return_value = _make_interaction(payload)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            res = self.client.post(
                "/api/ai/analyze-notice",
                json={"raw_notice": "11월 25일 23:59까지 다익스트라 과제를 제출하세요."},
            )

        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.get_json()["data"]["course_name"])

    def test_05_reject_empty_and_invalid_inputs(self) -> None:
        """빈 입력, 타입 불일치, 지원하지 않는 필드 거부 (HTTP 400)."""
        invalid_cases = [
            {"raw_notice": ""},
            {"raw_notice": "   \n\t  "},
            {},
            {"raw_notice": None},
            {"raw_notice": 12345},
            {"raw_notice": ["공지"]},
            {"raw_notice": "정상 공지", "unexpected": "field"},
        ]
        for body in invalid_cases:
            with self.subTest(body=body):
                res = self.client.post("/api/ai/analyze-notice", json=body)
                self.assertEqual(res.status_code, 400)
                self.assertFalse(res.get_json()["success"])

    def test_06_reject_malformed_json(self) -> None:
        """잘못된 JSON 구문 및 비-객체 JSON 거부 (HTTP 400)."""
        r1 = self.client.post(
            "/api/ai/analyze-notice",
            data="{broken json",
            content_type="application/json",
        )
        self.assertEqual(r1.status_code, 400)

        r2 = self.client.post(
            "/api/ai/analyze-notice",
            data="raw_notice=hello",
            content_type="text/plain",
        )
        self.assertEqual(r2.status_code, 400)

        r3 = self.client.post("/api/ai/analyze-notice", json=["array_body"])
        self.assertEqual(r3.status_code, 400)

    def test_07_notice_length_limit_20000(self) -> None:
        """20,000자 이하는 허용하고 20,001자 이상은 거부 (HTTP 400)."""
        mock_genai = MagicMock()
        mock_genai.interactions.create.return_value = _make_interaction(SAMPLE_ANALYSIS)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            ok_res = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "가" * 20000}
            )
            self.assertEqual(ok_res.status_code, 200)

            too_long_res = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "가" * 20001}
            )
            self.assertEqual(too_long_res.status_code, 400)
            self.assertFalse(too_long_res.get_json()["success"])

    def test_08_missing_api_key_returns_503(self) -> None:
        """GEMINI_API_KEY 미설정 시 HTTP 503 반환."""
        with patch.dict(os.environ, {"GEMINI_API_KEY": "   "}):
            res = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "과제 공지 원문"}
            )
        self.assertEqual(res.status_code, 503)
        self.assertFalse(res.get_json()["success"])

    def test_09_gemini_call_failures_and_key_redaction(self) -> None:
        """Gemini 호출 실패 시 429/503/504/502 구분 및 API 키·원본 예외 비노출 검증."""
        mock_genai = MagicMock()

        class FakeRateLimitError(Exception):
            status_code = 429

        class FakeServiceUnavailableError(Exception):
            status_code = 503
            code = "service_unavailable"

        class FakeAPITimeoutError(Exception):
            status_code = None

        class FakeReadTimeout(Exception):
            pass

        secret = "my_super_secret_api_key_99999"

        # 1) HTTP 429 Rate Limit
        mock_genai.interactions.create.side_effect = FakeRateLimitError(
            f"429 RESOURCE_EXHAUSTED for key {secret}"
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            r_429 = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
            )
        self.assertEqual(r_429.status_code, 429)
        self.assertFalse(r_429.get_json()["success"])
        self.assertNotIn(secret, json.dumps(r_429.get_json()))

        # 2) HTTP 503 Service Unavailable (High demand / Overloaded)
        mock_genai.interactions.create.side_effect = FakeServiceUnavailableError(
            f"503 gemini-3.8-flash is currently experiencing high demand (key={secret}, AIzaSyDummyKey1234567890)"
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            r_503 = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
            )
        self.assertEqual(r_503.status_code, 503)
        body_503 = r_503.get_json()
        self.assertFalse(body_503["success"])
        self.assertEqual(
            body_503["error"],
            "AI 서버가 일시적으로 혼잡합니다. 잠시 후 다시 시도해 주세요.",
        )
        self.assertNotIn(secret, json.dumps(body_503))
        self.assertNotIn("AIzaSyDummyKey1234567890", json.dumps(body_503))
        self.assertNotIn("high demand", json.dumps(body_503))

        # 3) Timeout (APITimeoutError / ReadTimeout -> HTTP 504)
        timeout_exc = FakeAPITimeoutError(f"Request timed out with key {secret}")
        timeout_exc.__cause__ = FakeReadTimeout("The read operation timed out")
        mock_genai.interactions.create.side_effect = timeout_exc
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            r_504 = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
            )
        self.assertEqual(r_504.status_code, 504)
        body_504 = r_504.get_json()
        self.assertFalse(body_504["success"])
        self.assertNotIn(secret, json.dumps(body_504))

        # 4) 기타 일반 API 오류 (HTTP 500 / RuntimeError -> HTTP 502)
        mock_genai.interactions.create.side_effect = RuntimeError(
            f"Upstream failure with {secret} and AIzaSyDummyKey1234567890"
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ):
            r_502 = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
            )
        self.assertEqual(r_502.status_code, 502)
        self.assertNotIn(secret, json.dumps(r_502.get_json()))
        self.assertNotIn("AIzaSyDummyKey1234567890", json.dumps(r_502.get_json()))

    def test_10_malformed_analysis_results_return_502(self) -> None:
        """잘못된 모델 응답(비-JSON, 필수 필드 누락, 형식 불일치) 처리 (HTTP 502)."""
        mock_genai = MagicMock()
        bad_interactions = [
            SimpleNamespace(output_text="", steps=[]),
            SimpleNamespace(output_text="not a json object", steps=[]),
            SimpleNamespace(output_text="[1, 2, 3]", steps=[]),
            _make_interaction({"title": "필수 키 누락"}),
            _make_interaction({**SAMPLE_ANALYSIS, "title": "   "}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026/11/25"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-1-5"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-11-5"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-01-5"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-02-30"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-13-01"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_date": "2026-00-10"}),
            _make_interaction({**SAMPLE_ANALYSIS, "due_time": "25:00"}),
            _make_interaction({**SAMPLE_ANALYSIS, "requirements": "not-a-list"}),
            _make_interaction({**SAMPLE_ANALYSIS, "uncertain_fields": [123]}),
            _make_interaction({**SAMPLE_ANALYSIS, "extra_field": "허용되지 않은 키"}),
        ]
        for bad in bad_interactions:
            with self.subTest(bad=bad):
                mock_genai.interactions.create.return_value = bad
                with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ):
                    res = self.client.post(
                        "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
                    )
                self.assertEqual(res.status_code, 502)
                self.assertFalse(res.get_json()["success"])

    def test_11_strict_date_validation(self) -> None:
        """날짜 형식(YYYY-MM-DD 정규식) 오류 및 존재하지 않는 달력 날짜 거부 검증."""
        invalid_dates = [
            "2026-1-5",
            "2026-01-5",
            "2026-1-05",
            "26-01-05",
            "2026/01/05",
            "2026.01.05",
            "20260105",
            "2026-02-29",  # 2026년은 평년
            "2026-02-30",
            "2026-04-31",
            "2026-13-01",
            "2026-00-10",
            "2026-01-00",
            "2026-01-32",
        ]
        for bad_date in invalid_dates:
            with self.subTest(due_date=bad_date):
                raw_json = json.dumps(
                    {**SAMPLE_ANALYSIS, "due_date": bad_date}, ensure_ascii=False
                )
                with self.assertRaises(gemini_service.GeminiResponseError):
                    gemini_service.parse_and_validate_result(raw_json)

        # 정상 날짜(윤년 2028-02-29 포함) 및 null은 통과해야 함
        for valid_date in ("2026-01-05", "2026-11-25", "2028-02-29", None):
            with self.subTest(valid_due_date=valid_date):
                raw_json = json.dumps(
                    {**SAMPLE_ANALYSIS, "due_date": valid_date}, ensure_ascii=False
                )
                parsed = gemini_service.parse_and_validate_result(raw_json)
                self.assertEqual(parsed["due_date"], valid_date)

    def test_12_reject_unexpected_json_keys(self) -> None:
        """정의된 6개 필드 외 예상하지 못한 JSON 키가 포함된 응답 거부 검증."""
        unexpected_payloads = [
            {**SAMPLE_ANALYSIS, "status": "todo"},
            {**SAMPLE_ANALYSIS, "priority": "high"},
            {**SAMPLE_ANALYSIS, "id": 1, "created_at": "2026-11-20"},
        ]
        for payload in unexpected_payloads:
            with self.subTest(keys=list(payload.keys())):
                raw_json = json.dumps(payload, ensure_ascii=False)
                with self.assertRaises(gemini_service.GeminiResponseError):
                    gemini_service.parse_and_validate_result(raw_json)

                mock_genai = MagicMock()
                mock_genai.interactions.create.return_value = _make_interaction(payload)
                with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ):
                    res = self.client.post(
                        "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
                    )
                self.assertEqual(res.status_code, 502)
                self.assertFalse(res.get_json()["success"])

    def test_13_sdk_retry_options_compatibility(self) -> None:
        """설치된 google-genai SDK 공개 API(HttpOptions, HttpRetryOptions) 재시도 설정 호환성 검증."""
        from google.genai import types

        http_options = gemini_service.build_http_options()
        self.assertIsInstance(http_options, types.HttpOptions)
        self.assertIsInstance(http_options.retry_options, types.HttpRetryOptions)
        self.assertEqual(
            http_options.retry_options.attempts,
            gemini_service.GEMINI_MAX_ATTEMPTS,
        )
        self.assertIn(gemini_service.GEMINI_MAX_ATTEMPTS, (2, 3))

        # 실제 SDK Client 초기화 시 오류 없이 생성되고 지수 백오프 및 재시도 횟수가 반영되는지 검증 (네트워크 호출 없음)
        client = gemini_service.get_gemini_client("dummy_unit_test_api_key")
        retry_cfg = client.interactions.sdk_configuration.retry_config
        self.assertEqual(retry_cfg.strategy, "attempt-count-backoff")
        self.assertEqual(retry_cfg.max_retries, gemini_service.GEMINI_MAX_ATTEMPTS - 1)
        self.assertEqual(retry_cfg.backoff.initial_interval, 500)
        self.assertEqual(retry_cfg.backoff.max_interval, 8000)
        self.assertEqual(retry_cfg.backoff.exponent, 2)


class TaskCrudRegressionTest(unittest.TestCase):
    """기존 과제 CRUD API 29개 시나리오 회귀 테스트."""

    def setUp(self) -> None:
        # 매 테스트 시작 전 테이블 비우기
        with db.get_db_context() as conn:
            conn.execute("DELETE FROM tasks;")
        self.client = app_module.app.test_client()

    def test_crud_api_all_29_scenarios(self) -> None:
        c = self.client
        # 1. 빈 목록
        r = c.get("/api/tasks")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), [])

        # 2~3. POST 정상 등록 (전체 필드 & 최소 필드)
        r1 = c.post(
            "/api/tasks",
            json={
                "title": "과제A",
                "course_name": "DB",
                "due_date": "2026-12-01 23:59",
                "requirements": "PDF",
                "raw_notice": "공지",
                "status": "in_progress",
            },
        )
        self.assertEqual(r1.status_code, 201)
        tid1 = r1.get_json()["id"]

        r2 = c.post("/api/tasks", json={"title": "최소"})
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r2.get_json()["status"], "todo")
        tid2 = r2.get_json()["id"]

        # 4. GET 전체 목록 (마감일순)
        r_list = c.get("/api/tasks")
        self.assertEqual([t["id"] for t in r_list.get_json()], [tid1, tid2])

        # 5~6. GET 단건 조회 & 404
        self.assertEqual(c.get(f"/api/tasks/{tid1}").status_code, 200)
        self.assertEqual(c.get("/api/tasks/9999").status_code, 404)

        # 7~13. POST 검증 오류
        self.assertEqual(c.post("/api/tasks", json={"course_name": "x"}).status_code, 400)
        self.assertEqual(c.post("/api/tasks", json={"title": "  "}).status_code, 400)
        self.assertEqual(c.post("/api/tasks", json={"title": "x", "status": "bad"}).status_code, 400)
        self.assertEqual(c.post("/api/tasks", json={"title": "x", "due_date": "2026/12/01"}).status_code, 400)
        self.assertEqual(c.post("/api/tasks", json={"title": "x", "id": 5}).status_code, 400)
        self.assertEqual(c.post("/api/tasks", json={"title": "x", "course_name": ["a"]}).status_code, 400)
        self.assertEqual(len(c.get("/api/tasks").get_json()), 2)

        # 14~20. PUT 수정 및 검증 오류
        r_put = c.put(f"/api/tasks/{tid1}", json={"status": "done", "requirements": "ZIP"})
        self.assertEqual(r_put.status_code, 200)
        self.assertEqual(r_put.get_json()["status"], "done")
        self.assertEqual(c.put(f"/api/tasks/{tid1}", json={}).status_code, 400)
        self.assertEqual(c.put(f"/api/tasks/{tid1}", json={"id": 3}).status_code, 400)
        self.assertEqual(c.put(f"/api/tasks/{tid1}", json={"status": "bad"}).status_code, 400)
        self.assertEqual(c.put(f"/api/tasks/{tid1}", json={"title": ""}).status_code, 400)
        self.assertEqual(c.get(f"/api/tasks/{tid1}").get_json()["status"], "done")
        self.assertEqual(c.put("/api/tasks/9999", json={"title": "x"}).status_code, 404)

        # 21~25. 잘못된 JSON 요청
        self.assertEqual(
            c.post("/api/tasks", data="{bad", content_type="application/json").status_code, 400
        )
        self.assertEqual(
            c.post("/api/tasks", data="title=x", content_type="text/plain").status_code, 400
        )
        self.assertEqual(c.post("/api/tasks", json=["title"]).status_code, 400)
        self.assertEqual(
            c.put(f"/api/tasks/{tid1}", data="{bad", content_type="application/json").status_code,
            400,
        )
        self.assertEqual(c.put(f"/api/tasks/{tid1}", json="str").status_code, 400)

        # 26~28. DELETE 정상 삭제 및 404
        self.assertEqual(c.delete(f"/api/tasks/{tid1}").status_code, 200)
        self.assertEqual(c.get(f"/api/tasks/{tid1}").status_code, 404)
        self.assertEqual(c.delete(f"/api/tasks/{tid1}").status_code, 404)

        # 29. 메인 페이지 및 등록 페이지
        self.assertEqual(c.get("/").status_code, 200)
        self.assertEqual(c.get("/tasks/new").status_code, 200)


def run_live_gemini_test() -> int:
    """실제 .env의 GEMINI_API_KEY를 사용하여 Gemini API 호출을 검증합니다."""
    print("=== 실제 Gemini API 호출 테스트 시작 ===")
    sample_notice = (
        "[데이터베이스설계] 정규화 및 ERD 작성 과제 안내\n"
        "- 마감일: 2026년 11월 30일 23:59까지\n"
        "- 제출 형식: PDF 보고서 1부 (A4 5장 이내), 파일명은 학번_이름_과제2.pdf로 제출\n"
        "- 지각 제출 시 일자별 10% 감점"
    )
    try:
        result = gemini_service.analyze_notice(sample_notice)
    except gemini_service.GeminiServiceError as exc:
        print(f"[LIVE ERROR] status={exc.status_code}, message={exc.message}")
        return 1
    print("[LIVE PASS] 분석 결과:")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if "--live" in sys.argv or os.environ.get("RUN_LIVE_GEMINI_TEST") == "1":
        sys.exit(run_live_gemini_test())
    unittest.main(verbosity=2)
