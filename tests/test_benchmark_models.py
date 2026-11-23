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

    def test_05_supports_explicit_3_6_flash_selection_and_deduplication(self) -> None:
        """gemini-3.6-flash 명시/옵션 선택, 중복 1회 제한, 미지원 모델 및 Gemini 4 차단을 검증."""
        self.assertEqual(
            benchmark_models.select_models(models=["gemini-3.6-flash"]),
            ["gemini-3.6-flash"],
        )
        self.assertEqual(
            benchmark_models.select_models(
                models=["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.6-flash"]
            ),
            ["gemini-3.5-flash-lite", "gemini-3.6-flash"],
        )
        self.assertEqual(
            benchmark_models.select_models(include_3_6_flash=True),
            ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.6-flash"],
        )

        with self.assertRaises(ValueError):
            benchmark_models.select_models(models=["gemini-unknown-model"])

        # --models로 Gemini 4 직접 지정 시에도 --confirm-paid 없으면 차단
        for gemini4_model in ("gemini-4-neon", "gemini-4-hydrogen"):
            with self.subTest(gemini4_model=gemini4_model):
                with self.assertRaises(ValueError):
                    benchmark_models.select_models(models=[gemini4_model])

        # CLI --models 실행 시 각 모델 1회씩만 호출하며 기본 모델 상수/환경변수 미변경
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = _make_interaction(
            VALID_BENCHMARK_RESPONSE
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = benchmark_models.main(
                ["--models", "gemini-3.5-flash-lite", "gemini-3.6-flash", "--json"]
            )

        self.assertEqual(code, 0)
        self.assertEqual(mock_client.interactions.create.call_count, 2)
        called_models = [
            call.kwargs["model"]
            for call in mock_client.interactions.create.call_args_list
        ]
        self.assertEqual(called_models, ["gemini-3.5-flash-lite", "gemini-3.6-flash"])
        self.assertEqual(gemini_service.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")

        parsed = {row["model"]: row for row in json.loads(stdout.getvalue())}
        self.assertEqual(parsed["gemini-3.6-flash"]["verification_status"], "검증 완료")
        self.assertEqual(parsed["gemini-3.5-flash-lite"]["verification_status"], "검증 완료")

    def test_06_dry_run_displays_targets_without_calling_api(self) -> None:
        """Dry-run에서 API 미호출 및 기본/3.6-flash/Gemini 4 보호 동작을 확인."""
        mock_client = MagicMock()

        # 1) 기본 dry-run
        stdout_default = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_default):
            code = benchmark_models.main(["--dry-run", "--json"])
        self.assertEqual(code, 0)
        mock_get_client.assert_not_called()
        mock_client.interactions.create.assert_not_called()

        out_default = stdout_default.getvalue()
        header_line, json_body = out_default.split("\n", 1)
        self.assertEqual(
            header_line.strip(),
            "선택된 호출 대상: gemini-3.8-flash, gemini-3.5-flash-lite",
        )
        by_model_default = {r["model"]: r for r in json.loads(json_body)}
        self.assertEqual(by_model_default["gemini-3.8-flash"]["error_category"], "dry-run(호출 예정)")
        self.assertEqual(by_model_default["gemini-3.5-flash-lite"]["error_category"], "dry-run(호출 예정)")
        self.assertEqual(by_model_default["gemini-4-neon"]["error_category"], "dry-run(미선택)")
        self.assertEqual(by_model_default["gemini-4-hydrogen"]["error_category"], "dry-run(미선택)")

        # 2) gemini-3.6-flash 명시적 dry-run
        stdout_36 = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_36):
            code = benchmark_models.main(
                ["--models", "gemini-3.6-flash", "--dry-run", "--json"]
            )
        self.assertEqual(code, 0)
        mock_get_client.assert_not_called()

        out_36 = stdout_36.getvalue()
        header_36, json_36 = out_36.split("\n", 1)
        self.assertEqual(header_36.strip(), "선택된 호출 대상: gemini-3.6-flash")
        by_model_36 = {r["model"]: r for r in json.loads(json_36)}
        self.assertEqual(by_model_36["gemini-3.6-flash"]["error_category"], "dry-run(호출 예정)")
        self.assertEqual(by_model_36["gemini-3.5-flash-lite"]["error_category"], "dry-run(미선택)")

        # 3) --models로 Gemini 4 dry-run 시에도 --confirm-paid 없으면 차단
        stderr_g4 = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stderr(stderr_g4):
            code = benchmark_models.main(["--models", "gemini-4-neon", "--dry-run"])
        self.assertEqual(code, 2)
        mock_get_client.assert_not_called()
        self.assertIn("--confirm-paid", stderr_g4.getvalue())

    def test_07_thinking_level_passed_only_when_specified_and_omitted_by_default(self) -> None:
        """--thinking-level 지정 시 generation_config 전달, 생략 시 미전달 검증."""
        # 1) 생략 시 generation_config 키 자체를 전달하지 않음
        mock_default = MagicMock()
        mock_default.interactions.create.return_value = _make_interaction(
            VALID_BENCHMARK_RESPONSE
        )
        res_default = benchmark_models.run_benchmark(
            models=["gemini-3.6-flash"], client=mock_default
        )
        self.assertEqual(mock_default.interactions.create.call_count, 1)
        default_kwargs = mock_default.interactions.create.call_args.kwargs
        self.assertNotIn("generation_config", default_kwargs)
        by_model_default = {r["model"]: r for r in res_default}
        self.assertEqual(by_model_default["gemini-3.6-flash"]["thinking_level"], "기본값 사용")

        # 2) 지정 시 generation_config={"thinking_level": ...} 정확히 전달
        mock_minimal = MagicMock()
        mock_minimal.interactions.create.return_value = _make_interaction(
            VALID_BENCHMARK_RESPONSE
        )
        stdout = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_minimal
        ), contextlib.redirect_stdout(stdout):
            code = benchmark_models.main(
                ["--models", "gemini-3.6-flash", "--thinking-level", "minimal", "--json"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(mock_minimal.interactions.create.call_count, 1)
        call_kwargs = mock_minimal.interactions.create.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.6-flash")
        self.assertEqual(call_kwargs["generation_config"], {"thinking_level": "minimal"})

        parsed = {r["model"]: r for r in json.loads(stdout.getvalue())}
        self.assertEqual(parsed["gemini-3.6-flash"]["thinking_level"], "minimal")

    def test_08_thinking_level_model_support_validation_and_dry_run_display(self) -> None:
        """모델별 Thinking 지원 수준 검증(3.8 minimal 차단) 및 Dry-run 표시 검증."""
        # 1) 지원 조합 전부 허용
        for lvl in ("minimal", "low", "medium", "high"):
            self.assertEqual(
                benchmark_models.select_models(
                    models=["gemini-3.5-flash-lite"], thinking_level=lvl
                ),
                ["gemini-3.5-flash-lite"],
            )
            self.assertEqual(
                benchmark_models.select_models(
                    models=["gemini-3.6-flash"], thinking_level=lvl
                ),
                ["gemini-3.6-flash"],
            )
        for lvl in ("low", "medium", "high"):
            self.assertEqual(
                benchmark_models.select_models(
                    models=["gemini-3.8-flash"], thinking_level=lvl
                ),
                ["gemini-3.8-flash"],
            )

        # 2) gemini-3.8-flash + minimal -> API 호출 전 차단 (ValueError / exit code 2)
        with self.assertRaises(ValueError):
            benchmark_models.select_models(
                models=["gemini-3.8-flash"], thinking_level="minimal"
            )
        with self.assertRaises(ValueError):
            # 기본 모델 목록에도 3.8-flash가 포함되므로 minimal 지정 시 사전 차단되어야 함
            benchmark_models.select_models(thinking_level="minimal")

        mock_client = MagicMock()
        stderr = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stderr(stderr):
            code = benchmark_models.main(
                ["--models", "gemini-3.8-flash", "--thinking-level", "minimal", "--dry-run"]
            )
        self.assertEqual(code, 2)
        mock_get_client.assert_not_called()
        mock_client.interactions.create.assert_not_called()
        self.assertIn("gemini-3.8-flash", stderr.getvalue())
        self.assertIn("minimal", stderr.getvalue())

        # 3) Dry-run 표/JSON에서 Thinking 수준, 호출 예정 여부, API 미호출 확인
        stdout_table = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_table):
            code_tbl = benchmark_models.main(
                ["--models", "gemini-3.6-flash", "--thinking-level", "low", "--dry-run"]
            )
        self.assertEqual(code_tbl, 0)
        mock_get_client.assert_not_called()
        table_out = stdout_table.getvalue()
        self.assertIn("선택된 호출 대상: gemini-3.6-flash", table_out)
        self.assertIn("Thinking 설정: low", table_out)
        self.assertIn("dry-run(호출 예정)", table_out)

        stdout_json = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_json):
            code_json = benchmark_models.main(
                ["--models", "gemini-3.6-flash", "--thinking-level", "minimal", "--dry-run", "--json"]
            )
        self.assertEqual(code_json, 0)
        mock_get_client.assert_not_called()
        _, json_part = stdout_json.getvalue().split("\n", 1)
        by_model = {r["model"]: r for r in json.loads(json_part)}
        self.assertEqual(by_model["gemini-3.6-flash"]["thinking_level"], "minimal")
        self.assertTrue(by_model["gemini-3.6-flash"]["will_call"])
        self.assertFalse(by_model["gemini-3.5-flash-lite"]["will_call"])
        self.assertEqual(by_model["gemini-3.5-flash-lite"]["thinking_level"], "-")

        # 4) 기본값 dry-run (생략 시 '기본값 사용')
        stdout_def = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_def):
            code_def = benchmark_models.main(["--dry-run", "--json"])
        self.assertEqual(code_def, 0)
        mock_get_client.assert_not_called()
        _, json_def = stdout_def.getvalue().split("\n", 1)
        by_model_def = {r["model"]: r for r in json.loads(json_def)}
        self.assertEqual(by_model_def["gemini-3.5-flash-lite"]["thinking_level"], "기본값 사용")
        self.assertEqual(by_model_def["gemini-3.8-flash"]["thinking_level"], "기본값 사용")

    def test_09_supports_gemini_3_1_flash_lite_candidate_and_thinking_levels(self) -> None:
        """gemini-3.1-flash-lite 후보 등록, 단독 선택, Thinking 검증, Dry-run 미호출 검증."""
        # 1) 지원 모델 등록 및 기존 기본/3.6 후보 보존 확인
        self.assertIn("gemini-3.1-flash-lite", benchmark_models.OPTIONAL_CANDIDATE_MODELS)
        self.assertIn("gemini-3.1-flash-lite", benchmark_models.ALL_SUPPORTED_MODELS)
        self.assertIn("gemini-3.1-flash-lite", benchmark_models.MODEL_SPECS)
        self.assertIn("gemini-3.6-flash", benchmark_models.ALL_SUPPORTED_MODELS)
        self.assertEqual(
            benchmark_models.DEFAULT_MODELS,
            ("gemini-3.8-flash", "gemini-3.5-flash-lite"),
        )
        self.assertEqual(
            benchmark_models.select_models(),
            ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        )

        # 2) 단독 모델 선택 및 지원하는 Thinking 수준(minimal, low, medium, high) 검증
        self.assertEqual(
            benchmark_models.select_models(models=["gemini-3.1-flash-lite"]),
            ["gemini-3.1-flash-lite"],
        )
        for lvl in ("minimal", "low", "medium", "high"):
            self.assertEqual(
                benchmark_models.select_models(
                    models=["gemini-3.1-flash-lite"], thinking_level=lvl
                ),
                ["gemini-3.1-flash-lite"],
            )

        # 3) 지원하지 않는 Thinking 수준 차단 (API 호출 전 ValueError / argparse exit code 2)
        with self.assertRaises(ValueError):
            benchmark_models.validate_thinking_level(
                ["gemini-3.1-flash-lite"], "invalid-level"
            )
        mock_client = MagicMock()
        stderr = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as cm:
                benchmark_models.main(
                    ["--models", "gemini-3.1-flash-lite", "--thinking-level", "invalid", "--dry-run"]
                )
            self.assertEqual(cm.exception.code, 2)
        mock_get_client.assert_not_called()
        mock_client.interactions.create.assert_not_called()

        # 4) Dry-run에서 모델과 Thinking 설정 표시 및 API 0회 호출 검증
        stdout_def = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_def):
            code_def = benchmark_models.main(
                ["--models", "gemini-3.1-flash-lite", "--dry-run"]
            )
        self.assertEqual(code_def, 0)
        mock_get_client.assert_not_called()
        mock_client.interactions.create.assert_not_called()
        self.assertIn("선택된 호출 대상: gemini-3.1-flash-lite", stdout_def.getvalue())
        self.assertIn("Thinking 설정: 기본값 사용", stdout_def.getvalue())
        self.assertIn("dry-run(호출 예정)", stdout_def.getvalue())

        stdout_low = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, contextlib.redirect_stdout(stdout_low):
            code_low = benchmark_models.main(
                ["--models", "gemini-3.1-flash-lite", "--thinking-level", "low", "--dry-run", "--json"]
            )
        self.assertEqual(code_low, 0)
        mock_get_client.assert_not_called()
        _, json_low = stdout_low.getvalue().split("\n", 1)
        by_model = {r["model"]: r for r in json.loads(json_low)}
        self.assertEqual(by_model["gemini-3.1-flash-lite"]["thinking_level"], "low")
        self.assertTrue(by_model["gemini-3.1-flash-lite"]["will_call"])
        self.assertEqual(by_model["gemini-3.1-flash-lite"]["error_category"], "dry-run(호출 예정)")

        # 5) Mock 실행 시 --thinking-level 생략 vs 지정 검증
        mock_exec = MagicMock()
        mock_exec.interactions.create.return_value = _make_interaction(
            VALID_BENCHMARK_RESPONSE
        )
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_exec
        ), contextlib.redirect_stdout(io.StringIO()):
            code_exec = benchmark_models.main(
                ["--models", "gemini-3.1-flash-lite", "--thinking-level", "minimal", "--json"]
            )
        self.assertEqual(code_exec, 0)
        self.assertEqual(mock_exec.interactions.create.call_count, 1)
        self.assertEqual(
            mock_exec.interactions.create.call_args.kwargs["model"],
            "gemini-3.1-flash-lite",
        )
        self.assertEqual(
            mock_exec.interactions.create.call_args.kwargs["generation_config"],
            {"thinking_level": "minimal"},
        )

    def test_10_outputs_full_extracted_fields_and_usage_metadata(self) -> None:
        """course_name, due_date, due_time, 전체 requirements/uncertain_fields 및 usage 토큰 출력 검증."""
        from google.genai._gaos.types.interactions import Usage

        rich_payload = {
            "title": "운영체제 프로세스 스케줄링 과제",
            "course_name": "운영체제",
            "due_date": "2026-12-18",
            "due_time": "18:00",
            "requirements": [
                "C 언어 시뮬레이터 구현",
                "CPU 이용률 비교 그래프 첨부",
                "README.md 실행 방법 작성",
            ],
            "uncertain_fields": ["지각 제출 감점 비율", "팀원 수 제한"],
        }
        rich_interaction = SimpleNamespace(
            output_text=json.dumps(rich_payload, ensure_ascii=False),
            steps=[],
            usage=Usage(
                total_input_tokens=412,
                total_output_tokens=128,
                total_thought_tokens=24,
                total_tokens=564,
            ),
        )
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = rich_interaction

        # CLI 표 + 상세 출력 확인
        stdout_tbl = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ), contextlib.redirect_stdout(stdout_tbl):
            code_tbl = benchmark_models.main(["--models", "gemini-3.1-flash-lite"])
        self.assertEqual(code_tbl, 0)
        out_tbl = stdout_tbl.getvalue()
        self.assertIn("운영체제 프로세스 스케줄링 과제", out_tbl)
        self.assertIn("운영체제", out_tbl)
        self.assertIn("2026-12-18", out_tbl)
        self.assertIn("18:00", out_tbl)
        self.assertIn("C 언어 시뮬레이터 구현", out_tbl)
        self.assertIn("CPU 이용률 비교 그래프 첨부", out_tbl)
        self.assertIn("README.md 실행 방법 작성", out_tbl)
        self.assertIn("지각 제출 감점 비율", out_tbl)
        self.assertIn("팀원 수 제한", out_tbl)
        self.assertIn("412", out_tbl)
        self.assertIn("128", out_tbl)
        self.assertIn("564", out_tbl)
        self.assertIn("수신", out_tbl)

        # CLI JSON 출력 확인
        stdout_json = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ), contextlib.redirect_stdout(stdout_json):
            code_json = benchmark_models.main(
                ["--models", "gemini-3.1-flash-lite", "--json"]
            )
        self.assertEqual(code_json, 0)
        by_model = {r["model"]: r for r in json.loads(stdout_json.getvalue())}
        item = by_model["gemini-3.1-flash-lite"]
        self.assertEqual(item["title"], "운영체제 프로세스 스케줄링 과제")
        self.assertEqual(item["course_name"], "운영체제")
        self.assertEqual(item["due_date"], "2026-12-18 18:00")
        self.assertEqual(item["due_date_only"], "2026-12-18")
        self.assertEqual(item["due_time"], "18:00")
        self.assertEqual(item["requirements"], rich_payload["requirements"])
        self.assertEqual(item["uncertain_fields"], rich_payload["uncertain_fields"])
        self.assertEqual(item["input_tokens"], 412)
        self.assertEqual(item["output_tokens"], 128)
        self.assertEqual(item["thought_tokens"], 24)
        self.assertEqual(item["total_tokens"], 564)
        self.assertEqual(item["token_usage_status"], "확인됨")
        self.assertTrue(item["response_received"])

    def test_11_missing_usage_shows_unknown_and_failures_do_not_fake_extraction(self) -> None:
        """usage 미제공 시 확인 불가/null 처리, API 실패 시 본문 미수신 및 추출 미평가 검증."""
        import httpx2
        from google.genai._gaos.lib import compat_errors

        # 1) usage가 없고 course_name=null인 정상 응답 (추정 계산 금지)
        no_usage_payload = {
            **VALID_BENCHMARK_RESPONSE,
            "course_name": None,
            "uncertain_fields": ["과목명 미명시"],
        }
        mock_no_usage = MagicMock()
        mock_no_usage.interactions.create.return_value = SimpleNamespace(
            output_text=json.dumps(no_usage_payload, ensure_ascii=False),
            steps=[],
            usage=None,
        )
        stdout_no_usage = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_no_usage
        ), contextlib.redirect_stdout(stdout_no_usage):
            code = benchmark_models.main(["--models", "gemini-3.5-flash-lite"])
        self.assertEqual(code, 0)
        text_out = stdout_no_usage.getvalue()
        self.assertIn("확인 불가", text_out)
        self.assertIn("과목명(course_name): null", text_out)
        self.assertIn("과목명 미명시", text_out)

        res_no_usage = benchmark_models.benchmark_model(
            "gemini-3.5-flash-lite", client=mock_no_usage
        )
        self.assertIsNone(res_no_usage["input_tokens"])
        self.assertIsNone(res_no_usage["output_tokens"])
        self.assertIsNone(res_no_usage["total_tokens"])
        self.assertEqual(res_no_usage["token_usage_status"], "확인 불가")

        # 2) API 타임아웃 실패 시 응답 본문 미수신 및 추출 평가 불가 표시 (성공 위장 금지)
        read_timeout_err = compat_errors._wrap_httpx_error(
            httpx2.ReadTimeout("read timed out")
        )
        mock_fail = MagicMock()
        mock_fail.interactions.create.side_effect = read_timeout_err
        stdout_fail = io.StringIO()
        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_fail
        ), contextlib.redirect_stdout(stdout_fail):
            code_fail = benchmark_models.main(["--models", "gemini-3.6-flash"])
        self.assertEqual(code_fail, 0)
        fail_out = stdout_fail.getvalue()
        self.assertIn("미수신", fail_out)
        self.assertIn("APITimeoutError", fail_out)
        self.assertIn("ReadTimeout", fail_out)
        self.assertIn("평가 불가", fail_out)
        self.assertNotIn("검증 완료", fail_out)

        res_fail = benchmark_models.benchmark_model(
            "gemini-3.6-flash", client=mock_fail
        )
        self.assertFalse(res_fail["api_success"])
        self.assertFalse(res_fail["response_received"])
        self.assertIsNone(res_fail["title"])
        self.assertIsNone(res_fail["course_name"])
        self.assertIsNone(res_fail["due_date"])
        self.assertIsNone(res_fail["due_time"])
        self.assertEqual(res_fail["requirements"], [])
        self.assertEqual(res_fail["uncertain_fields"], [])
        self.assertEqual(res_fail["token_usage_status"], "확인 불가")

    def test_12_internal_client_has_sdk_retry_disabled_so_measurements_exclude_retries(self) -> None:
        """client를 주입하지 않으면 SDK 내부 재시도(attempts=1)를 명시적으로 끈 client를 생성해야 한다.

        SDK 재시도가 켜져 있으면 503/429 재시도와 Retry-After 대기가 duration_ms에 섞여 단일 호출을 측정할 수 없다.
        """
        mock_client = MagicMock()
        mock_client.interactions.create.return_value = _make_interaction(VALID_BENCHMARK_RESPONSE)

        with patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as get_client:
            benchmark_models.benchmark_model("gemini-3.5-flash-lite", client=None)
            self.assertEqual(get_client.call_args.kwargs.get("max_attempts"), 1)

            get_client.reset_mock()
            benchmark_models.run_benchmark(models=["gemini-3.5-flash-lite"])
            self.assertEqual(get_client.call_args.kwargs.get("max_attempts"), 1)

        # 실제 SDK 클라이언트로도 재시도 비활성이 반영되는지 확인 (네트워크 호출 없음)
        real_client = gemini_service.get_gemini_client("dummy_unit_test_key", max_attempts=1)
        try:
            retry_cfg = real_client.interactions.sdk_configuration.retry_config
            self.assertEqual(retry_cfg.max_retries, 0)
        finally:
            real_client.close()


if __name__ == "__main__":
    unittest.main()
