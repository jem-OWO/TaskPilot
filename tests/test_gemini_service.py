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
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services import gemini_service  # noqa: E402
from tests.support import (  # noqa: E402
    IsolatedDbTestCase,
    app_module,
    fake_async_client,
    fake_async_stream,
)


def _make_interaction(payload_dict: dict):
    return fake_async_stream(payload_dict)


class OffsetClock:
    """`loop.time()`에 오프셋을 더한 가짜 Deadline 시계. 실제로 기다리지 않고 경과 시간을 시뮬레이션합니다.

    `services.gemini_service._make_clock`을 이 객체로 교체해 사용합니다(운영에서는 `loop.time` 그대로).
    """

    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self, loop):
        return lambda: loop.time() + self.offset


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


class GeminiNoticeAnalysisTest(IsolatedDbTestCase):
    """POST /api/ai/analyze-notice 및 services.gemini_service Mock 단위/통합 테스트."""

    def setUp(self) -> None:
        super().setUp()
        self.client = app_module.app.test_client()
        # 서비스 정책의 재시도 백오프 대기를 실제로 기다리지 않고 호출 인자만 기록
        sleep_patch = patch("services.gemini_service._async_sleep", new=AsyncMock())
        self.sleep_mock = sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def test_01_normal_notice_analysis(self) -> None:
        """정상 공지 분석 결과 반환 및 Interactions API 호출 구조 검증."""
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.side_effect = lambda **kwargs: _make_interaction(
            SAMPLE_ANALYSIS
        )

        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_secret_key_value", "GEMINI_MODEL": "gemini-3.5-flash-lite"},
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

        kwargs = mock_genai.aio.interactions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "gemini-3.5-flash-lite")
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
        # 호출별 timeout 인자는 클라이언트의 connect/read 설정을 통째로 덮어쓰므로 전달하지 않아야 함
        # (timeout은 build_http_options()의 client_args로만 지정)
        self.assertNotIn("timeout", kwargs)
        self.assertIs(kwargs["stream"], True)
        self.assertNotIn("store", kwargs)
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
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.return_value = _make_interaction(payload)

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
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.return_value = _make_interaction(payload)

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
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.return_value = _make_interaction(payload)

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
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.side_effect = lambda **kwargs: _make_interaction(
            SAMPLE_ANALYSIS
        )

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
        mock_genai = fake_async_client()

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
        mock_genai.aio.interactions.create.side_effect = FakeRateLimitError(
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
        mock_genai.aio.interactions.create.side_effect = FakeServiceUnavailableError(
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
        mock_genai.aio.interactions.create.side_effect = timeout_exc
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
        mock_genai.aio.interactions.create.side_effect = RuntimeError(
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
        mock_genai = fake_async_client()
        bad_interactions = [
            fake_async_stream(""),
            fake_async_stream("not a json object"),
            fake_async_stream("[1, 2, 3]"),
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
                mock_genai.aio.interactions.create.return_value = bad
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

                mock_genai = fake_async_client()
                mock_genai.aio.interactions.create.return_value = _make_interaction(payload)
                with patch.dict(os.environ, {"GEMINI_API_KEY": "test_key"}), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ):
                    res = self.client.post(
                        "/api/ai/analyze-notice", json={"raw_notice": "과제 공지"}
                    )
                self.assertEqual(res.status_code, 502)
                self.assertFalse(res.get_json()["success"])

    def test_13_sdk_retry_options_compatibility(self) -> None:
        """SDK 내부 재시도 비활성(attempts=1)과 httpx timeout 설정(동기·비동기 모두) 검증 (네트워크 호출 없음)."""
        from google.genai import types

        self.assertEqual(gemini_service.GEMINI_MAX_ATTEMPTS, 1)
        http_options = gemini_service.build_http_options()
        self.assertIsInstance(http_options, types.HttpOptions)
        self.assertIsInstance(http_options.retry_options, types.HttpRetryOptions)
        self.assertEqual(http_options.retry_options.attempts, 1)
        expected_timeout = (
            float(gemini_service.GEMINI_CONNECT_TIMEOUT_SECONDS),
            float(gemini_service.GEMINI_TIMEOUT_SECONDS),
            float(gemini_service.GEMINI_TIMEOUT_SECONDS),
            float(gemini_service.GEMINI_TIMEOUT_SECONDS),
        )
        self.assertEqual(http_options.client_args, {"timeout": expected_timeout})
        self.assertEqual(http_options.async_client_args, {"timeout": expected_timeout})

        # 실제 SDK Client 초기화 시 SDK 재시도가 꺼지고 httpx 클라이언트에 timeout이 실제 반영되는지 검증
        client = gemini_service.get_gemini_client("dummy_unit_test_api_key")
        try:
            retry_cfg = client.aio.interactions.sdk_configuration.retry_config
            self.assertEqual(retry_cfg.strategy, "attempt-count-backoff")
            self.assertEqual(retry_cfg.max_retries, 0)
            # SDK가 만든 httpx 클라이언트의 기본 timeout은 None(무제한)이므로 명시 설정이 반드시 적용되어야 함
            for httpx_client in (client._api_client._httpx_client, client._api_client._async_httpx_client):
                t = httpx_client.timeout
                self.assertEqual((t.connect, t.read, t.write, t.pool), expected_timeout)
        finally:
            client.close()

    def test_14_diagnostic_logging_timeout_classifications_and_sanitization(self) -> None:
        """ConnectTimeout/ReadTimeout/WriteTimeout/PoolTimeout/408/429/503/기타 오류 진단 로그 및 민감정보 비노출 검증."""
        import logging
        import httpx2
        from google.genai._gaos.lib import compat_errors

        secret_key = "AIzaSySecretDiagnosticTestKey9999"
        secret_notice = "민감한 개인 학번 202612345 및 공지 원문 비밀 텍스트"
        auth_header = "Bearer super_secret_token_value"

        cases = [
            (
                "ConnectTimeout",
                compat_errors._wrap_httpx_error(
                    httpx2.ConnectTimeout(f"connect failed key={secret_key} {auth_header}")
                ),
                504,
                "GeminiTimeoutError",
                "APITimeoutError",
                "ConnectTimeout",
                "none",
            ),
            (
                "ReadTimeout",
                compat_errors._wrap_httpx_error(
                    httpx2.ReadTimeout(f"read timed out notice={secret_notice}")
                ),
                504,
                "GeminiTimeoutError",
                "APITimeoutError",
                "ReadTimeout",
                "none",
            ),
            (
                "WriteTimeout",
                compat_errors._wrap_httpx_error(httpx2.WriteTimeout("write timed out")),
                504,
                "GeminiTimeoutError",
                "APITimeoutError",
                "WriteTimeout",
                "none",
            ),
            (
                "PoolTimeout",
                compat_errors._wrap_httpx_error(httpx2.PoolTimeout("pool timed out")),
                504,
                "GeminiTimeoutError",
                "APITimeoutError",
                "PoolTimeout",
                "none",
            ),
            (
                "HTTP 408",
                type("RequestTimeoutErr", (Exception,), {"status_code": 408})("408 Request Timeout"),
                504,
                "GeminiTimeoutError",
                "RequestTimeoutErr",
                "none",
                "408",
            ),
            (
                "HTTP 429",
                type("RateLimitError", (Exception,), {"status_code": 429})(
                    f"429 quota exceeded key={secret_key}"
                ),
                429,
                "GeminiRateLimitError",
                "RateLimitError",
                "none",
                "429",
            ),
            (
                "HTTP 5xx",
                type("ServiceUnavailableError", (Exception,), {"status_code": 503})(
                    f"503 high demand {auth_header}"
                ),
                503,
                "GeminiServiceUnavailableError",
                "ServiceUnavailableError",
                "none",
                "503",
            ),
            (
                "기타 API 오류",
                type("PermissionDeniedError", (Exception,), {"status_code": 403})(
                    f"403 denied {secret_key} {secret_notice}"
                ),
                502,
                "GeminiAPIError",
                "PermissionDeniedError",
                "none",
                "403",
            ),
        ]

        for (
            expected_cat,
            exc,
            expected_http,
            expected_final_cls,
            expected_orig_cls,
            expected_cause_cls,
            expected_status_str,
        ) in cases:
            with self.subTest(category=expected_cat):
                mock_genai = fake_async_client()
                mock_genai.aio.interactions.create.side_effect = exc

                with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ), self.assertLogs("services.gemini_service", level=logging.INFO) as captured:
                    res = self.client.post(
                        "/api/ai/analyze-notice", json={"raw_notice": secret_notice}
                    )

                self.assertEqual(res.status_code, expected_http)
                self.assertFalse(res.get_json()["success"])
                log_output = "\n".join(captured.output)

                self.assertIn(f"error_category={expected_cat}", log_output)
                self.assertIn(f"final_exception={expected_final_cls}", log_output)
                self.assertIn(f"original_exception={expected_orig_cls}", log_output)
                self.assertIn(f"cause_exception={expected_cause_cls}", log_output)
                self.assertIn(f"http_status={expected_status_str}", log_output)
                self.assertIn("started_at=", log_output)
                self.assertIn("ended_at=", log_output)
                self.assertIn("duration_ms=", log_output)
                self.assertIn("max_attempts=1", log_output)

                # API 키, Authorization 토큰, 공지 원문이 로그에 절대 남지 않아야 함
                self.assertNotIn(secret_key, log_output)
                self.assertNotIn(secret_notice, log_output)
                self.assertNotIn("202612345", log_output)
                self.assertNotIn(auth_header, log_output)
                self.assertNotIn("super_secret_token_value", log_output)

    def test_15_diagnostic_logging_success_duration_and_log_failure_resilience(self) -> None:
        """정상 응답 시 소요 시간 기록 및 로거 실패 시에도 API 응답이 정상 반환되는지 검증."""
        import logging

        secret_key = "AIzaSySuccessSecretKey987654321"
        secret_notice = "2026년 컴퓨터알고리즘 비밀 공지 원문"
        mock_genai = fake_async_client()
        mock_genai.aio.interactions.create.side_effect = lambda **kwargs: _make_interaction(
            SAMPLE_ANALYSIS
        )

        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as captured:
            res = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": secret_notice}
            )

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()["success"])
        log_output = "\n".join(captured.output)
        self.assertIn("status=success", log_output)
        self.assertIn("started_at=", log_output)
        self.assertIn("ended_at=", log_output)
        self.assertIn("duration_ms=", log_output)
        self.assertIn("max_attempts=1", log_output)
        self.assertNotIn(secret_key, log_output)
        self.assertNotIn(secret_notice, log_output)
        self.assertNotIn(SAMPLE_ANALYSIS["title"], log_output)

        # 로깅 자체가 예외를 던져도 API 요청 결과에 영향을 주지 않아야 함
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ), patch("services.gemini_service.logger.log", side_effect=RuntimeError("broken logger")):
            res_broken_log = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": secret_notice}
            )
        self.assertEqual(res_broken_log.status_code, 200)
        self.assertEqual(res_broken_log.get_json()["data"], SAMPLE_ANALYSIS)

        # 예외 경로에서도 원본 예외 체인(__cause__)이 보존되고 로깅 실패가 응답 변환을 막지 않아야 함
        mock_genai.aio.interactions.create.side_effect = RuntimeError("raw upstream detail")
        with self.assertRaises(gemini_service.GeminiAPIError) as cm:
            with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch(
                "services.gemini_service.get_gemini_client", return_value=mock_genai
            ), patch("services.gemini_service.logger.log", side_effect=RuntimeError("broken logger")):
                gemini_service.analyze_notice(secret_notice)
        self.assertIsNotNone(cm.exception.__cause__)
        self.assertEqual(cm.exception.__cause__.__class__.__name__, "RuntimeError")

        # 스키마/JSON 검증 실패(GeminiResponseError)는 외부 HTTP 5xx로 오분류되지 않아야 함
        mock_genai.aio.interactions.create.side_effect = None
        mock_genai.aio.interactions.create.return_value = fake_async_stream("not-json")
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_genai
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as resp_err_logs:
            with self.assertRaises(gemini_service.GeminiResponseError):
                gemini_service.analyze_notice(secret_notice)
        resp_log_out = "\n".join(resp_err_logs.output)
        self.assertIn("final_exception=GeminiResponseError", resp_log_out)
        self.assertIn("http_status=none", resp_log_out)
        self.assertIn("error_category=기타 API 오류", resp_log_out)

    def test_16_default_model_and_env_precedence(self) -> None:
        """기본 모델 상수(gemini-3.5-flash-lite) 및 환경변수 우선순위/폴백 검증."""
        self.assertEqual(gemini_service.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")

        # 1) GEMINI_MODEL 미설정 또는 공백이면 DEFAULT_GEMINI_MODEL 폴백
        clean_env = {"GEMINI_API_KEY": "test_key"}
        with patch.dict(os.environ, clean_env, clear=True):
            key, model = gemini_service.get_gemini_config()
            self.assertEqual(key, "test_key")
            self.assertEqual(model, "gemini-3.5-flash-lite")

        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_key", "GEMINI_MODEL": "   "},
            clear=True,
        ):
            _, blank_fallback_model = gemini_service.get_gemini_config()
            self.assertEqual(blank_fallback_model, "gemini-3.5-flash-lite")

        # 2) OS/환경변수가 설정된 경우 기본 상수보다 우선 적용되고 override=False로 유지됨
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "test_key", "GEMINI_MODEL": "  gemini-3.8-flash  "},
            clear=True,
        ):
            _, override_model = gemini_service.get_gemini_config()
            self.assertEqual(override_model, "gemini-3.8-flash")

    def test_17_prompt_multi_task_detection_and_requirement_rules(self) -> None:
        """복수 과제 감지·비혼합·경고·단일 과제 비오탐·제출 제한 규칙 및 스키마 유지 검증."""
        instruction = gemini_service.build_system_instruction()

        # 1) 복수 과제 감지 및 혼합 금지 지침
        self.assertIn("서로 다른 과제가 2개 이상", instruction)
        self.assertIn("섞지 말고", instruction)
        self.assertIn("대표 과제 1개만 추출", instruction)

        # 2) 추가 과제 존재 시 uncertain_fields 경고 및 빈 배열 금지 지침
        self.assertIn("uncertain_fields", instruction)
        self.assertIn("나머지 과제가 존재한다는 경고", instruction)
        self.assertIn("빈 배열로 두지 않습니다", instruction)

        # 3) 단일 과제 공지에 불필요한 경고 추가 금지 지침
        self.assertIn("과제가 1개뿐인 공지에는 복수 과제 관련 경고를 추가하지 않습니다", instruction)

        # 4) 제출 제한 및 추가 접수 제한 조건 포함 + 없는 조건 생성 금지
        self.assertIn("제출 기한 관련 제한", instruction)
        self.assertIn("추가 접수 제한/불가 조건", instruction)
        self.assertIn("제출 장소·플랫폼 및 방식", instruction)
        self.assertIn("공지에 없는 조건은 만들어내지 않습니다", instruction)

        # 5) 기존 JSON Schema와 6개 필수 필드 유지 확인
        expected_required = (
            "title",
            "course_name",
            "due_date",
            "due_time",
            "requirements",
            "uncertain_fields",
        )
        self.assertEqual(gemini_service.REQUIRED_RESULT_KEYS, expected_required)
        self.assertEqual(
            list(gemini_service.NOTICE_ANALYSIS_SCHEMA["required"]),
            list(expected_required),
        )
        self.assertFalse(gemini_service.NOTICE_ANALYSIS_SCHEMA["additionalProperties"])

    def test_18_fallback_disabled_default_and_same_model_guard(self) -> None:
        """Fallback 기본 비활성화(같은 모델 재시도 1회), Primary 성공 시 미실행, 동일 모델 Fallback 차단, client attempts=1 검증."""
        import logging

        # 1) 기본 비활성화(Fallback 미구성) 상태에서 503 발생 시 서비스 정책이 같은 모델로 1회만 재시도(총 2회)
        mock_genai = fake_async_client()
        err_503 = type("ServiceUnavailableError", (Exception,), {"status_code": 503})(
            "503 unavailable"
        )
        mock_genai.aio.interactions.create.side_effect = err_503
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "test_key",
                "GEMINI_MODEL": "gemini-3.5-flash-lite",
                "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
            },
            clear=True,
        ), patch("services.gemini_service.get_gemini_client", return_value=mock_genai):
            res = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(mock_genai.aio.interactions.create.call_count, 2)
        called_models = [c.kwargs["model"] for c in mock_genai.aio.interactions.create.call_args_list]
        self.assertEqual(called_models, ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"])  # Fallback 모델 미사용
        self.sleep_mock.assert_awaited_once()  # 재시도 전 백오프 1회
        self.assertTrue(0.5 <= self.sleep_mock.await_args.args[0] <= 1.0)

        # 2) Fallback 활성화 상태에서 Primary 성공 시 Fallback 미실행 (1회만 호출)
        mock_ok = fake_async_client()
        mock_ok.aio.interactions.create.return_value = _make_interaction(SAMPLE_ANALYSIS)
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "test_key",
                "GEMINI_MODEL": "gemini-3.5-flash-lite",
                "GEMINI_FALLBACK_ENABLED": "true",
                "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
            },
            clear=True,
        ), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_ok
        ) as mock_get_client, self.assertLogs("services.gemini_service", level=logging.INFO) as logs:
            out = gemini_service.analyze_notice("과제 공지")
        self.assertEqual(out, SAMPLE_ANALYSIS)
        self.assertEqual(mock_ok.aio.interactions.create.call_count, 1)
        self.assertEqual(mock_ok.aio.interactions.create.call_args.kwargs["model"], "gemini-3.5-flash-lite")
        self.assertEqual(mock_get_client.call_args.kwargs["max_attempts"], 1)
        log_str = "\n".join(logs.output)
        self.assertIn("attempt_index=1", log_str)
        self.assertIn("is_fallback=False", log_str)
        self.assertIn("fallback_from=none", log_str)

        # 3) Primary == Fallback 동일 모델 설정 시 중복 호출 방지 (1회만 호출)
        mock_same = fake_async_client()
        mock_same.aio.interactions.create.side_effect = err_503
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "test_key",
                "GEMINI_MODEL": "gemini-3.5-flash-lite",
                "GEMINI_FALLBACK_ENABLED": "true",
                "GEMINI_FALLBACK_MODEL": "gemini-3.5-flash-lite",
            },
            clear=True,
        ), patch("services.gemini_service.get_gemini_client", return_value=mock_same) as mock_get_same:
            with self.assertRaises(gemini_service.GeminiServiceUnavailableError):
                gemini_service.analyze_notice("과제 공지")
        # Fallback 후보가 없으므로(동일 모델) 같은 모델 재시도 1회만 수행(총 2회), SDK 내부 재시도는 항상 비활성
        self.assertEqual(mock_same.aio.interactions.create.call_count, 2)
        self.assertEqual(mock_get_same.call_args.kwargs["max_attempts"], 1)

    def test_19_fallback_allowed_and_blocked_errors(self) -> None:
        """허용 오류 시 Fallback 성공 및 400/401/403/404/429/ReadTimeout/JSON오류 차단 검증."""
        import logging
        import httpx2
        from google.genai._gaos.lib import compat_errors

        enabled_env = {
            "GEMINI_API_KEY": "test_key",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_FALLBACK_ENABLED": "true",
            "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
        }

        # 1) 허용 오류: 일시 연결 오류, ConnectTimeout, HTTP 500/502/503/504
        allowed_errors = [
            ("ConnectError", compat_errors._wrap_httpx_error(httpx2.ConnectError("connect error"))),
            ("ConnectTimeout", compat_errors._wrap_httpx_error(httpx2.ConnectTimeout("connect timeout"))),
            ("HTTP 500", type("InternalErr", (Exception,), {"status_code": 500})("500 internal")),
            ("HTTP 502", type("BadGatewayErr", (Exception,), {"status_code": 502})("502 bad gateway")),
            ("HTTP 503", type("ServiceUnavailableErr", (Exception,), {"status_code": 503})("503 overloaded")),
            ("HTTP 504", type("GatewayTimeoutErr", (Exception,), {"status_code": 504})("504 gateway timeout")),
        ]
        for label, primary_exc in allowed_errors:
            with self.subTest(allowed=label):
                mock_genai = fake_async_client()
                mock_genai.aio.interactions.create.side_effect = [
                    primary_exc,
                    _make_interaction(SAMPLE_ANALYSIS),
                ]
                with patch.dict(os.environ, enabled_env, clear=True), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs:
                    res = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "과제 공지"})

                self.assertEqual(res.status_code, 200)
                self.assertEqual(res.get_json()["data"], SAMPLE_ANALYSIS)
                self.assertEqual(mock_genai.aio.interactions.create.call_count, 2)
                called_models = [c.kwargs["model"] for c in mock_genai.aio.interactions.create.call_args_list]
                self.assertEqual(called_models, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])

                log_str = "\n".join(logs.output)
                self.assertIn("attempt_index=1", log_str)
                self.assertIn("fallback_triggered=True", log_str)
                self.assertIn("attempt_index=2", log_str)
                self.assertIn("is_fallback=True", log_str)
                self.assertIn("fallback_from=gemini-3.5-flash-lite", log_str)
                self.assertIn("status=success", log_str)

        # 2) 차단 오류: 400 / 401 / 403 / 404 / 429 / ReadTimeout / JSON 파싱·Schema 실패
        blocked_errors = [
            ("400", type("BadReqErr", (Exception,), {"status_code": 400})("400 bad request"), 502),
            ("401", type("UnauthErr", (Exception,), {"status_code": 401})("401 unauthorized"), 502),
            ("403", type("ForbiddenErr", (Exception,), {"status_code": 403})("403 forbidden"), 502),
            ("404", type("NotFoundErr", (Exception,), {"status_code": 404})("404 not found"), 502),
            ("429", type("RateLimitErr", (Exception,), {"status_code": 429})("429 RESOURCE_EXHAUSTED"), 429),
            ("ReadTimeout", compat_errors._wrap_httpx_error(httpx2.ReadTimeout("read timed out")), 504),
        ]
        for label, exc, expected_http in blocked_errors:
            with self.subTest(blocked=label):
                mock_genai = fake_async_client()
                mock_genai.aio.interactions.create.side_effect = exc
                with patch.dict(os.environ, enabled_env, clear=True), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs:
                    res = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "과제 공지"})

                self.assertEqual(res.status_code, expected_http)
                self.assertFalse(res.get_json()["success"])
                self.assertEqual(mock_genai.aio.interactions.create.call_count, 1)
                self.assertIn("fallback_triggered=False", "\n".join(logs.output))

        # JSON 파싱/Schema 실패(GeminiResponseError) 역시 기본 차단 (1회만 호출)
        mock_bad_json = fake_async_client()
        mock_bad_json.aio.interactions.create.return_value = fake_async_stream("{bad json")
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_bad_json
        ):
            res_json_err = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "과제 공지"})
        self.assertEqual(res_json_err.status_code, 502)
        self.assertEqual(mock_bad_json.aio.interactions.create.call_count, 1)

    def test_20_fallback_failure_max_two_calls_budget_and_redaction(self) -> None:
        """Fallback 실패 시 재귀 금지(최대 2회), 시간 예산 초과 차단, 민감정보 비노출 검증."""
        import logging
        import httpx2
        from google.genai._gaos.lib import compat_errors

        secret_key = "AIzaSyFallbackSecretKey12345678"
        secret_notice = "비밀 학번 202699999 포함 공지"
        auth_header = "Bearer secret_fallback_token"
        enabled_env = {
            "GEMINI_API_KEY": secret_key,
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_FALLBACK_ENABLED": "true",
            "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
        }

        # 1) Primary 503 -> Fallback ReadTimeout 실패 시 최대 2회만 호출하고 안전 오류 및 마스킹 유지
        primary_503 = type("ServiceUnavailableErr", (Exception,), {"status_code": 503})(
            f"503 primary fail key={secret_key} {auth_header}"
        )
        fallback_timeout = compat_errors._wrap_httpx_error(
            httpx2.ReadTimeout(f"fallback timeout notice={secret_notice}")
        )
        mock_both_fail = fake_async_client()
        mock_both_fail.aio.interactions.create.side_effect = [
            primary_503,
            fallback_timeout,
            _make_interaction(SAMPLE_ANALYSIS),  # 절대 도달하면 안 됨
        ]
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_both_fail
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs:
            res = self.client.post("/api/ai/analyze-notice", json={"raw_notice": secret_notice})

        self.assertEqual(res.status_code, 504)
        self.assertEqual(mock_both_fail.aio.interactions.create.call_count, 2)
        log_str = "\n".join(logs.output)
        self.assertIn("attempt_index=1", log_str)
        self.assertIn("attempt_index=2", log_str)
        self.assertIn("is_fallback=True", log_str)
        self.assertIn("fallback_triggered=False", log_str)
        self.assertNotIn(secret_key, log_str)
        self.assertNotIn(secret_notice, log_str)
        self.assertNotIn(auth_header, log_str)
        self.assertNotIn(secret_key, json.dumps(res.get_json()))

        # 2) 시간 예산 소진 시 Fallback 호출 생략 (budget_exhausted): 1차가 43초 뒤 503 → 잔여 2초 < 최소 10초
        clock = OffsetClock()
        mock_budget = fake_async_client()

        async def slow_503(**kwargs):
            clock.offset += 43.0
            raise primary_503

        mock_budget.aio.interactions.create.side_effect = slow_503
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_budget
        ), patch("services.gemini_service._make_clock", new=clock), self.assertLogs(
            "services.gemini_service", level=logging.INFO
        ) as budget_logs:
            with self.assertRaises(gemini_service.GeminiServiceUnavailableError) as budget_ctx:
                gemini_service.analyze_notice("과제 공지")
        self.assertEqual(mock_budget.aio.interactions.create.call_count, 1)
        self.assertIn("fallback_decision=budget_exhausted", "\n".join(budget_logs.output))
        self.assertEqual(budget_ctx.exception.attempts, 1)
        self.assertAlmostEqual(budget_ctx.exception.elapsed_seconds, 43.0, delta=0.6)

    def test_21_connection_and_rate_limit_classification_refinements(self) -> None:
        """APIConnectionError 원인별 분류 및 HTTP 429/RESOURCE_EXHAUSTED 정밀 분류 검증."""
        import logging
        import httpx2
        from google.genai._gaos.lib import compat_errors

        enabled_env = {
            "GEMINI_API_KEY": "test_key",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_FALLBACK_ENABLED": "true",
            "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
        }

        # 1) ReadError / WriteError / 원인 불명 APIConnectionError 는 차단, ConnectError 는 허용
        blocked_conn_cases = [
            (
                "APIConnectionError(ReadError)",
                compat_errors._wrap_httpx_error(httpx2.ReadError("read failed mid-body")),
            ),
            (
                "APIConnectionError(WriteError)",
                compat_errors._wrap_httpx_error(httpx2.WriteError("write failed")),
            ),
            (
                "APIConnectionError(no_cause)",
                compat_errors.APIConnectionError(message="Connection error.", request=None),
            ),
        ]
        for label, exc in blocked_conn_cases:
            with self.subTest(blocked_connection=label):
                mock_genai = fake_async_client()
                mock_genai.aio.interactions.create.side_effect = exc
                with patch.dict(os.environ, enabled_env, clear=True), patch(
                    "services.gemini_service.get_gemini_client", return_value=mock_genai
                ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs:
                    res = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
                self.assertEqual(res.status_code, 502)
                self.assertEqual(mock_genai.aio.interactions.create.call_count, 1)
                self.assertIn("fallback_decision=non_fallback_error", "\n".join(logs.output))

        # 2) HTTP 429 가 다른 예외로 감싸져 있어도 정확히 429로 분류 및 Fallback 차단
        wrapped_429_inner = type("RateLimitError", (Exception,), {"status_code": 429})(
            "upstream 429"
        )
        wrapped_429 = RuntimeError("wrapper failure")
        wrapped_429.__cause__ = wrapped_429_inner

        mock_wrapped_429 = fake_async_client()
        mock_wrapped_429.aio.interactions.create.side_effect = wrapped_429
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_wrapped_429
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as wrapped_logs:
            res_w429 = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res_w429.status_code, 429)
        self.assertEqual(mock_wrapped_429.aio.interactions.create.call_count, 1)
        self.assertIn("fallback_decision=http_429_blocked", "\n".join(wrapped_logs.output))

        # 3) 단순 메시지에 숫자 "429"만 포함된 일반 오류는 Rate Limit으로 오분류하지 않고 opt-in에도 차단
        ambiguous_429_msg = RuntimeError("connection dropped near request id 4290 (port 429)")
        mock_ambiguous = fake_async_client()
        mock_ambiguous.aio.interactions.create.side_effect = ambiguous_429_msg
        opt_in_env = {**enabled_env, "GEMINI_FALLBACK_ON_RATE_LIMIT": "true"}
        with patch.dict(os.environ, opt_in_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_ambiguous
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as amb_logs:
            res_amb = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res_amb.status_code, 502)
        self.assertEqual(mock_ambiguous.aio.interactions.create.call_count, 1)
        amb_log_str = "\n".join(amb_logs.output)
        self.assertIn("error_category=기타 API 오류", amb_log_str)
        self.assertIn("fallback_decision=non_fallback_error", amb_log_str)

        # 4) 구조화된 RESOURCE_EXHAUSTED 분류 및 opt-in 정책 (기본 차단 / on_rate_limit=true 시 허용)
        structured_re_err = type(
            "QuotaErr",
            (Exception,),
            {"body": {"error": {"status": "RESOURCE_EXHAUSTED"}}},
        )("quota exhausted")
        wrapped_re_err = RuntimeError("wrapped resource exhausted")
        wrapped_re_err.__cause__ = structured_re_err

        mock_re_blocked = fake_async_client()
        mock_re_blocked.aio.interactions.create.side_effect = wrapped_re_err
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_re_blocked
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as re_blocked_logs:
            res_re_blocked = self.client.post(
                "/api/ai/analyze-notice", json={"raw_notice": "공지"}
            )
        self.assertEqual(res_re_blocked.status_code, 429)
        self.assertEqual(mock_re_blocked.aio.interactions.create.call_count, 1)
        re_blocked_str = "\n".join(re_blocked_logs.output)
        self.assertIn("error_category=HTTP 429", re_blocked_str)
        self.assertIn("fallback_decision=http_429_blocked", re_blocked_str)

        mock_re_opt_in = fake_async_client()
        mock_re_opt_in.aio.interactions.create.side_effect = [
            wrapped_re_err,
            _make_interaction(SAMPLE_ANALYSIS),
        ]
        with patch.dict(os.environ, opt_in_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_re_opt_in
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as re_opt_logs:
            res_re_opt = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res_re_opt.status_code, 200)
        self.assertEqual(mock_re_opt_in.aio.interactions.create.call_count, 2)
        self.assertIn("fallback_decision=http_429_opt_in", "\n".join(re_opt_logs.output))

    def test_22_schema_vs_http_502_budget_and_external_client_paths(self) -> None:
        """Schema 실패 vs 실제 HTTP 502 로그 구분, 2차 호출 잔여 timeout, 외부 client 경로 검증."""
        import logging
        import httpx2
        from google import genai
        from google.genai._gaos.lib import compat_errors

        enabled_env = {
            "GEMINI_API_KEY": "test_key",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
            "GEMINI_FALLBACK_ENABLED": "true",
            "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
        }

        # 1) 실제 SDK HTTP 502 vs 유효 JSON이지만 Schema 검증 실패 로그 및 동작 구분
        req = httpx2.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions")
        resp_502 = httpx2.Response(502, request=req)
        sdk_502 = compat_errors.APIError.generate(502, {"error": {"message": "bad gateway"}}, None, resp_502)

        mock_502 = fake_async_client()
        mock_502.aio.interactions.create.side_effect = [sdk_502, _make_interaction(SAMPLE_ANALYSIS)]
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_502
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs_502:
            res_502 = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res_502.status_code, 200)
        self.assertEqual(mock_502.aio.interactions.create.call_count, 2)
        log_502_str = "\n".join(logs_502.output)
        self.assertIn("http_status=502", log_502_str)
        self.assertIn("error_category=HTTP 5xx", log_502_str)
        self.assertIn("fallback_triggered=True", log_502_str)
        self.assertIn("fallback_decision=http_502", log_502_str)
        self.assertIn("max_attempts=1", log_502_str)

        schema_invalid_payload = {**SAMPLE_ANALYSIS, "due_date": "2026-99-99"}
        mock_schema_err = fake_async_client()
        mock_schema_err.aio.interactions.create.return_value = _make_interaction(schema_invalid_payload)
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_schema_err
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as logs_schema:
            res_schema = self.client.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res_schema.status_code, 502)
        self.assertEqual(mock_schema_err.aio.interactions.create.call_count, 1)
        log_schema_str = "\n".join(logs_schema.output)
        self.assertIn("http_status=none", log_schema_str)
        self.assertIn("error_category=기타 API 오류", log_schema_str)
        self.assertIn("fallback_triggered=False", log_schema_str)
        self.assertIn("fallback_decision=response_error_blocked", log_schema_str)
        self.assertIn("final_exception=GeminiResponseError", log_schema_str)

        # 2) 1차 호출에 20초 소요 후 실패 → 잔여 25초 ≥ 10초이므로 Fallback 호출 수행.
        #    SDK 호출별 timeout 인자는 전달하지 않고(클라이언트 설정 덮어쓰기 방지), 로그에 개별 호출 상한만 기록
        clock = OffsetClock()
        mock_budget_calc = fake_async_client()

        async def slow_502_then_ok(**kwargs):
            if mock_budget_calc.aio.interactions.create.call_count == 1:
                clock.offset += 20.0
                raise sdk_502
            return _make_interaction(SAMPLE_ANALYSIS)

        mock_budget_calc.aio.interactions.create.side_effect = slow_502_then_ok
        with patch.dict(os.environ, enabled_env, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=mock_budget_calc
        ), patch("services.gemini_service._make_clock", new=clock), self.assertLogs(
            "services.gemini_service", level=logging.INFO
        ) as budget_calc_logs:
            out = gemini_service.analyze_notice("과제 공지")
        self.assertEqual(out, SAMPLE_ANALYSIS)
        calls = mock_budget_calc.aio.interactions.create.call_args_list
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertNotIn("timeout", call.kwargs)
        import re

        remaining_values = [
            float(v)
            for v in re.findall(r"remaining_before_s=([0-9.]+)", "\n".join(budget_calc_logs.output))
        ]
        self.assertEqual(len(remaining_values), 2)
        self.assertAlmostEqual(remaining_values[0], 45.0, delta=0.5)
        self.assertAlmostEqual(remaining_values[1], 25.0, delta=0.5)
        log_calc = "\n".join(budget_calc_logs.output)
        self.assertIn("attempt_limit_s=41.0", log_calc)  # 1차: 40초 + 1초 grace 하드 컷
        self.assertIn("attempt_limit_s=none", log_calc)  # 2차: 남은 예산(25초)이 하드 컷보다 짧아 Deadline 백스톱이 담당

        # 개별 호출 하드 컷 계산 단위 검증 (남은 예산이 41초보다 길 때만 별도 하드 컷 적용)
        self.assertEqual(gemini_service._attempt_hard_limit(45.0), 41.0)
        self.assertIsNone(gemini_service._attempt_hard_limit(41.0))
        self.assertIsNone(gemini_service._attempt_hard_limit(31.0))
        self.assertIsNone(gemini_service._attempt_hard_limit(12.5))

        # 3) 외부 client 주입: SDK 재시도 설정 관측 로그, 재시도 중첩 위험 표기, 호출자 소유 client는 종료하지 않음
        disabled_env = {
            "GEMINI_API_KEY": "test_key",
            "GEMINI_MODEL": "gemini-3.5-flash-lite",
        }
        default_sdk_client = genai.Client(api_key="dummy_unit_key")  # SDK 기본 attempts=5 (최초 1 + 재시도 4)
        try:
            with patch.dict(os.environ, disabled_env, clear=True), patch.object(
                default_sdk_client.aio.interactions,
                "create",
                new=AsyncMock(return_value=_make_interaction(SAMPLE_ANALYSIS)),
            ), patch.object(default_sdk_client, "close") as injected_close, self.assertLogs(
                "services.gemini_service", level=logging.INFO
            ) as ext_default_logs:
                gemini_service.analyze_notice("과제 공지", client=default_sdk_client)
            ext_default_str = "\n".join(ext_default_logs.output)
            self.assertIn("max_attempts=5", ext_default_str)
            self.assertIn("retry_nesting_risk=True", ext_default_str)
            injected_close.assert_not_called()
        finally:
            default_sdk_client.close()

        fallback_ready_client = gemini_service.get_gemini_client("dummy_unit_key", max_attempts=1)
        try:
            with patch.dict(os.environ, enabled_env, clear=True), patch.object(
                fallback_ready_client.aio.interactions,
                "create",
                new=AsyncMock(return_value=_make_interaction(SAMPLE_ANALYSIS)),
            ), self.assertLogs("services.gemini_service", level=logging.INFO) as ext_one_logs:
                gemini_service.analyze_notice("과제 공지", client=fallback_ready_client)
            ext_one_str = "\n".join(ext_one_logs.output)
            self.assertIn("max_attempts=1", ext_one_str)
            self.assertIn("retry_nesting_risk=False", ext_one_str)
        finally:
            fallback_ready_client.close()

        unreadable_stub = fake_async_client()
        unreadable_stub.aio.interactions.create.return_value = _make_interaction(SAMPLE_ANALYSIS)
        with patch.dict(os.environ, enabled_env, clear=True), self.assertLogs(
            "services.gemini_service", level=logging.INFO
        ) as ext_unknown_logs:
            gemini_service.analyze_notice("과제 공지", client=unreadable_stub)
        self.assertIn("max_attempts=unknown", "\n".join(ext_unknown_logs.output))
        unreadable_stub.aio.aclose.assert_not_awaited()  # 주입된 client는 호출자 소유
        unreadable_stub.close.assert_not_called()

    def test_23_streaming_events_edge_cases_logging_and_cleanup(self) -> None:
        """SSE 스트리밍 누적, thought 제외, continuation, 오류/미완료/순서오류 차단, 로그 및 close() 보장 검증."""
        import logging

        full_json = json.dumps(SAMPLE_ANALYSIS, ensure_ascii=False)
        part1, part2, part3 = full_json[:20], full_json[20:65], full_json[65:]
        secret_key = "AIzaSySecretStreamKey9999999"
        secret_notice = "민감한 원문 공지 데이터 SECRET_NOTICE_TOKEN"

        # 1) 분할된 step.delta + thought/타 step 델타 제외 + 안전한 진단 로그 + stream.close()
        mixed_events = [
            SimpleNamespace(
                event_type="interaction.created",
                interaction=SimpleNamespace(id="i1", status="in_progress"),
            ),
            SimpleNamespace(
                event_type="interaction.status_update",
                interaction_id="i1",
                status="in_progress",
            ),
            SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="thought")),
            SimpleNamespace(
                event_type="step.delta",
                index=0,
                delta=SimpleNamespace(
                    type="thought_summary",
                    content=SimpleNamespace(type="text", text="생각 중 JSON 아님"),
                ),
            ),
            SimpleNamespace(
                event_type="step.delta",
                index=0,
                delta=SimpleNamespace(type="text", text="thought에 섞이면 안되는 텍스트"),
            ),
            SimpleNamespace(event_type="step.stop", index=0),
            SimpleNamespace(event_type="step.start", index=1, step=SimpleNamespace(type="model_output")),
            SimpleNamespace(event_type="step.delta", index=1, delta=SimpleNamespace(type="text", text=part1)),
            SimpleNamespace(event_type="step.delta", index=1, delta=SimpleNamespace(type="text", text=part2)),
            SimpleNamespace(event_type="step.delta", index=1, delta=SimpleNamespace(type="text", text=part3)),
            SimpleNamespace(event_type="step.stop", index=1),
            SimpleNamespace(
                event_type="interaction.completed",
                interaction=SimpleNamespace(id="i1", status="completed"),
            ),
        ]
        stream_ok = fake_async_stream(events=mixed_events)
        client_ok = fake_async_client()
        client_ok.aio.interactions.create.return_value = stream_ok
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=client_ok
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as ok_logs:
            out = gemini_service.analyze_notice(secret_notice)
        self.assertEqual(out, SAMPLE_ANALYSIS)
        self.assertTrue(stream_ok.closed)
        self.assertEqual(stream_ok.close_calls, 1)
        ok_log_text = "\n".join(ok_logs.output)
        self.assertIn("stream_used=True", ok_log_text)
        self.assertIn("text_delta_count=3", ok_log_text)
        self.assertIn("completed_event_received=True", ok_log_text)
        self.assertIn("first_event_ms=", ok_log_text)
        self.assertIn("stream_completed_ms=", ok_log_text)
        self.assertNotIn(secret_key, ok_log_text)
        self.assertNotIn("SECRET_NOTICE_TOKEN", ok_log_text)
        self.assertNotIn(SAMPLE_ANALYSIS["title"], ok_log_text)

        # 2) requires_continuation 중간 hop 이후 다음 hop 텍스트 정상 결합
        cont_events = [
            SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="model_output")),
            SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text=part1)),
            SimpleNamespace(event_type="step.stop", index=0),
            SimpleNamespace(
                event_type="interaction.completed",
                interaction=SimpleNamespace(id="hop1", status="requires_continuation"),
            ),
            SimpleNamespace(
                event_type="interaction.created",
                interaction=SimpleNamespace(id="hop2", status="in_progress"),
            ),
            SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="model_output")),
            SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text=part2 + part3)),
            SimpleNamespace(event_type="step.stop", index=0),
            SimpleNamespace(
                event_type="interaction.completed",
                interaction=SimpleNamespace(id="hop2", status="completed"),
            ),
        ]
        cont_stream = fake_async_stream(events=cont_events)
        client_cont = fake_async_client()
        client_cont.aio.interactions.create.return_value = cont_stream
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch(
            "services.gemini_service.get_gemini_client", return_value=client_cont
        ):
            self.assertEqual(gemini_service.analyze_notice("공지"), SAMPLE_ANALYSIS)
        self.assertTrue(cont_stream.closed)

        # 3) error 이벤트 → 기존 예외 분류 및 재시도 정책 호환 (close 오류에도 원래 예외 보존)
        for err_code, expected_cls, expected_calls in (
            ("resource_exhausted", gemini_service.GeminiRateLimitError, 1),
            ("unavailable", gemini_service.GeminiServiceUnavailableError, 2),
            ("gateway_timeout", gemini_service.GeminiTimeoutError, 2),
            ("invalid_argument", gemini_service.GeminiAPIError, 1),
            ("unknown_code", gemini_service.GeminiAPIError, 1),
        ):
            with self.subTest(sse_error_code=err_code):
                streams = []

                def make_err_stream(**kwargs):
                    s = fake_async_stream(
                        events=[
                            SimpleNamespace(
                                event_type="error",
                                error=SimpleNamespace(code=err_code, message="err"),
                            )
                        ],
                        close_error=RuntimeError("close boom"),
                    )
                    streams.append(s)
                    return s

                client_err = fake_async_client()
                client_err.aio.interactions.create.side_effect = make_err_stream
                with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch(
                    "services.gemini_service.get_gemini_client", return_value=client_err
                ):
                    with self.assertRaises(expected_cls):
                        gemini_service.analyze_notice("공지")
                self.assertEqual(client_err.aio.interactions.create.call_count, expected_calls)
                self.assertTrue(all(s.closed for s in streams))

        # 4) 비정상 완료 상태 / 완료 이벤트 누락 / 부분 JSON / 잘못된 이벤트 순서 / 빈 텍스트 델타
        invalid_streams = [
            ("no_completed", fake_async_stream(SAMPLE_ANALYSIS, include_completed=False)),
            ("status_failed", fake_async_stream(SAMPLE_ANALYSIS, status="failed")),
            ("status_incomplete", fake_async_stream(SAMPLE_ANALYSIS, status="incomplete")),
            ("status_cancelled", fake_async_stream(SAMPLE_ANALYSIS, status="cancelled")),
            ("truncated_json_completed", fake_async_stream(part1)),
            ("truncated_json_no_completed", fake_async_stream(part1, include_completed=False)),
            ("empty_text_deltas", fake_async_stream(chunks=[])),
            (
                "delta_before_start",
                fake_async_stream(
                    events=[
                        SimpleNamespace(
                            event_type="step.delta",
                            index=0,
                            delta=SimpleNamespace(type="text", text=full_json),
                        )
                    ]
                ),
            ),
            (
                "stop_without_start",
                fake_async_stream(events=[SimpleNamespace(event_type="step.stop", index=0)]),
            ),
            (
                "completed_with_open_step",
                fake_async_stream(
                    events=[
                        SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="model_output")),
                        SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text=full_json)),
                        SimpleNamespace(
                            event_type="interaction.completed",
                            interaction=SimpleNamespace(id="i2", status="completed"),
                        ),
                    ]
                ),
            ),
            (
                "delta_after_completed",
                fake_async_stream(
                    events=[
                        SimpleNamespace(event_type="step.start", index=0, step=SimpleNamespace(type="model_output")),
                        SimpleNamespace(event_type="step.delta", index=0, delta=SimpleNamespace(type="text", text=full_json)),
                        SimpleNamespace(event_type="step.stop", index=0),
                        SimpleNamespace(
                            event_type="interaction.completed",
                            interaction=SimpleNamespace(id="i3", status="completed"),
                        ),
                        SimpleNamespace(event_type="step.start", index=1, step=SimpleNamespace(type="model_output")),
                    ]
                ),
            ),
        ]
        for label, bad_stream in invalid_streams:
            with self.subTest(invalid_stream=label):
                client_bad = fake_async_client()
                client_bad.aio.interactions.create.return_value = bad_stream
                with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch(
                    "services.gemini_service.get_gemini_client", return_value=client_bad
                ):
                    with self.assertRaises(gemini_service.GeminiResponseError):
                        gemini_service.analyze_notice("공지")
                self.assertTrue(bad_stream.closed)
                self.assertEqual(client_bad.aio.interactions.create.call_count, 1)


class TaskCrudRegressionTest(IsolatedDbTestCase):
    """기존 과제 CRUD API 29개 시나리오 회귀 테스트."""

    def setUp(self) -> None:
        super().setUp()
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
