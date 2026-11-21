"""scripts/benchmark_models.py 호환성 비교 도구 Mock 및 안전장치 단위 테스트.

실제 외부 Gemini API는 절대 호출하지 않습니다.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import benchmark_models  # noqa: E402
from services import gemini_service  # noqa: E402


def _make_interaction(payload: dict) -> SimpleNamespace:
    text = json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(
        output_text=text,
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
    )


VALID_BENCHMARK_RESPONSE = {
    "title": "Python 기초 실습",
    "course_name": "프로그래밍 기초",
    "due_date": "2026-12-10",
    "due_time": "23:59",
    "requirements": [
        "반복문을 활용한 프로그램 작성",
        "소스 코드 제출",
        "실행 결과 스크린샷 첨부",
    ],
    "uncertain_fields": [],
}


class BenchmarkModelsTest(unittest.TestCase):
    """모델 선택 안전장치, Mock 기반 성공/실패 기록, 민감 정보 비노출 검증."""

    def test_01_default_selection_excludes_gemini4_and_blocks_without_confirm_paid(self) -> None:
        """기본 실행은 공식 Gemini 3 두 모델만 선택하고, Gemini 4는 --confirm-paid 없이 차단."""
        default_models = benchmark_models.select_models()
        self.assertEqual(
            default_models,
            ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        )
        self.assertNotIn("gemini-4-neon", default_models)
        self.assertNotIn("gemini-4-hydrogen", default_models)

        for kwargs in (
            {"include_gemini4": True},
            {"include_neon": True},
            {"include_hydrogen": True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    benchmark_models.select_models(**kwargs)

        # CLI main()에서도 --confirm-paid 없이 Gemini 4 옵션 시 API 미호출 및 exit code 2 반환
        mock_client = MagicMock()
        stderr = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ), contextlib.redirect_stderr(stderr):
            code = benchmark_models.main(["--include-gemini4"])
        self.assertEqual(code, 2)
        mock_client.interactions.create.assert_not_called()
        self.assertIn("--confirm-paid", stderr.getvalue())

        # 명시적 확인 시에만 4개 모두 포함
        with_all = benchmark_models.select_models(
            include_gemini4=True, confirm_paid=True
        )
        self.assertEqual(
            with_all,
            [
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
                "gemini-4-neon",
                "gemini-4-hydrogen",
            ],
        )

    def test_02_default_run_calls_only_gemini3_once_and_marks_gemini4_unverified(self) -> None:
        """기본 실행 시 3.8-flash와 3.5-flash-lite만 각 1회 호출, Gemini 4는 미검증 처리."""
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = _make_interaction(
            VALID_BENCHMARK_RESPONSE
        )
        prev_model_env = os.environ.get("GEMINI_MODEL")

        results = benchmark_models.run_benchmark(client=mock_client)

        self.assertEqual(mock_client.interactions.create.call_count, 2)
        called_models = [
            call.kwargs["model"]
            for call in mock_client.interactions.create.call_args_list
        ]
        self.assertEqual(called_models, ["gemini-3.8-flash", "gemini-3.5-flash-lite"])

        # 운영 환경변수 GEMINI_MODEL을 변경하지 않아야 함
        self.assertEqual(os.environ.get("GEMINI_MODEL"), prev_model_env)

        # 동일 프롬프트·스키마·타임아웃 재사용 확인
        for call in mock_client.interactions.create.call_args_list:
            self.assertEqual(call.kwargs["timeout"], gemini_service.GEMINI_TIMEOUT_SECONDS)
            self.assertEqual(
                call.kwargs["response_format"],
                gemini_service.build_response_format(),
            )
            self.assertIn("<raw_notice>", call.kwargs["input"])
            self.assertIn("Python 기초 실습", call.kwargs["input"])

        by_model = {r["model"]: r for r in results}
        self.assertEqual(set(by_model.keys()), set(benchmark_models.ALL_CANDIDATE_MODELS))

        for m in ("gemini-3.8-flash", "gemini-3.5-flash-lite"):
            self.assertTrue(by_model[m]["called"])
            self.assertTrue(by_model[m]["api_success"])
            self.assertEqual(by_model[m]["http_status"], 200)
            self.assertTrue(by_model[m]["json_parsed"])
            self.assertTrue(by_model[m]["validation_passed"])
            self.assertEqual(by_model[m]["title"], "Python 기초 실습")
            self.assertEqual(by_model[m]["due_date"], "2026-12-10 23:59")
            self.assertEqual(len(by_model[m]["requirements"]), 3)
            self.assertEqual(by_model[m]["verification_status"], "검증 완료")

        for g4 in ("gemini-4-neon", "gemini-4-hydrogen"):
            self.assertFalse(by_model[g4]["called"])
            self.assertIsNone(by_model[g4]["api_success"])
            self.assertEqual(by_model[g4]["verification_status"], "미검증")

    def test_03_handles_success_timeout_http_error_and_schema_failure_without_retry_fallback(self) -> None:
        """타임아웃, HTTP 404/503, 잘못된 JSON/스키마 오류를 각 모델별로 정확히 기록하고 자동 폴백 재시도 안 함."""
        import httpx2
        from google.genai._gaos.lib import compat_errors

        read_timeout_err = compat_errors._wrap_httpx_error(
            httpx2.ReadTimeout("read timed out")
        )
        not_found_err = type("NotFoundError", (Exception,), {"status_code": 404})(
            "404 model not found"
        )
        bad_json_interaction = SimpleNamespace(output_text="{invalid json", steps=[])

        mock_client = MagicMock()
        mock_client.interactions.create.side_effect = [
            read_timeout_err,
            _make_interaction(VALID_BENCHMARK_RESPONSE),
            not_found_err,
            bad_json_interaction,
        ]

        results = benchmark_models.run_benchmark(
            models=[
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
                "gemini-4-neon",
                "gemini-4-hydrogen",
            ],
            client=mock_client,
        )
        # 정확히 4회(모델당 1회)만 호출하고 실패 모델을 다른 모델로 자동 재시도하지 않음
        self.assertEqual(mock_client.interactions.create.call_count, 4)

        by_model = {r["model"]: r for r in results}

        r_38 = by_model["gemini-3.8-flash"]
        self.assertFalse(r_38["api_success"])
        self.assertEqual(r_38["error_category"], "ReadTimeout")
        self.assertEqual(r_38["exception_class"], "APITimeoutError")
        self.assertEqual(r_38["verification_status"], "검증 실패")

        r_35 = by_model["gemini-3.5-flash-lite"]
        self.assertTrue(r_35["api_success"])
        self.assertTrue(r_35["validation_passed"])
        self.assertEqual(r_35["verification_status"], "검증 완료")

        r_neon = by_model["gemini-4-neon"]
        self.assertFalse(r_neon["api_success"])
        self.assertEqual(r_neon["http_status"], 404)
        self.assertIn("미지원", r_neon["support_status"])
        self.assertEqual(r_neon["verification_status"], "검증 실패")

        r_h2 = by_model["gemini-4-hydrogen"]
        self.assertTrue(r_h2["api_success"])
        self.assertFalse(r_h2["json_parsed"])
        self.assertFalse(r_h2["validation_passed"])
        self.assertEqual(r_h2["error_category"], "JSON 파싱 실패")
        self.assertEqual(r_h2["verification_status"], "검증 실패")

    def test_04_output_excludes_api_key_auth_header_raw_notice_and_full_response(self) -> None:
        """표 및 JSON 결과에 API 키, Authorization 헤더, 요청 전문, 전체 응답 전문이 포함되지 않음."""
        secret_key = "AIzaSyBenchmarkSecretKey123456789"
        auth_token = "Bearer secret_benchmark_auth_token"
        mock_client = MagicMock()
        mock_client.interactions.create.side_effect = [
            _make_interaction(VALID_BENCHMARK_RESPONSE),
            RuntimeError(f"leak attempt key={secret_key} {auth_token}"),
        ]

        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}), patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = benchmark_models.main(["--json"])

        self.assertEqual(code, 0)
        combined_output = stdout.getvalue() + "\n" + stderr.getvalue()
        parsed_json = json.loads(stdout.getvalue())
        self.assertEqual(len(parsed_json), 4)

        # 민감 정보 및 요청 전문/전체 응답 원문 미포함 확인
        self.assertNotIn(secret_key, combined_output)
        self.assertNotIn(auth_token, combined_output)
        self.assertNotIn("secret_benchmark_auth_token", combined_output)
        self.assertNotIn("<raw_notice>", combined_output)
        self.assertNotIn("반복문을 활용한 프로그램 작성\n- 소스 코드 제출", combined_output)

        table_str = benchmark_models.format_results_table(parsed_json)
        self.assertIn("gemini-3.8-flash", table_str)
        self.assertIn("gemini-3.5-flash-lite", table_str)
        self.assertIn("gemini-4-neon", table_str)
        self.assertIn("gemini-4-hydrogen", table_str)
        self.assertNotIn(secret_key, table_str)


if __name__ == "__main__":
    unittest.main()
