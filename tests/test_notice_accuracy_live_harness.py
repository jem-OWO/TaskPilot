"""13단계-3B-1: 실제 Gemini API 정확도 검증 실행 환경 및 안전장치 단위 테스트.

실제 외부 Gemini API는 절대 호출하지 않으며 Mock 클라이언트로만 검증합니다.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import evaluate_notice_accuracy as eval_tool  # noqa: E402
from services import gemini_service  # noqa: E402


def _make_live_style_interaction(payload: dict, *, in_tok: int = 120, out_tok: int = 45) -> SimpleNamespace:
    from google.genai._gaos.types.interactions import Usage

    text = json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(
        output_text=text,
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
        usage=Usage(
            total_input_tokens=in_tok,
            total_output_tokens=out_tok,
            total_thought_tokens=0,
            total_tokens=in_tok + out_tok,
        ),
    )


class NoticeAccuracyLiveHarnessTest(unittest.TestCase):
    """--live 안전장치, 범위 제한(--case-ids/--limit/--delay), 오류 기록 및 JSON 저장 검증."""

    def test_01_blocks_live_without_confirm_and_confirm_without_live_and_default_run(self) -> None:
        """1·2·3: --live 단독, --confirm-live-api 단독, 무옵션 기본 실행, 충돌 옵션 모두 API 0회 차단 검증."""
        for argv in (
            ["--live"],
            ["--confirm-live-api"],
            [],
            ["--mock", "--live", "--confirm-live-api"],
            ["--validate-only", "--live", "--confirm-live-api"],
        ):
            with self.subTest(argv=argv):
                stderr = io.StringIO()
                with patch.object(gemini_service, "get_gemini_client") as mock_get_client, contextlib.redirect_stderr(stderr):
                    code = eval_tool.main(argv)
                self.assertEqual(code, 2, stderr.getvalue())
                mock_get_client.assert_not_called()

    def test_02_mock_and_validate_only_run_with_zero_api_calls(self) -> None:
        """4·5: --mock 및 --validate-only 실행 시 실제 API 클라이언트가 전혀 호출되지 않음을 검증."""
        with patch.object(gemini_service, "get_gemini_client") as mock_get_client:
            out_val = io.StringIO()
            with contextlib.redirect_stdout(out_val):
                c_val = eval_tool.main(["--validate-only"])
            self.assertEqual(c_val, 0)
            self.assertIn("18건", out_val.getvalue())

            out_mock = io.StringIO()
            with contextlib.redirect_stdout(out_mock):
                c_mock = eval_tool.main(["--mock", "--json"])
            self.assertEqual(c_mock, 0)
            parsed = json.loads(out_mock.getvalue())
            self.assertEqual(parsed["api_calls"], 0)
            self.assertEqual(parsed["total_cases"], 18)

        mock_get_client.assert_not_called()

    def test_03_case_ids_selection_limit_default_minimization_and_invalid_inputs(self) -> None:
        """6·7·8: --case-ids 선택, --limit 제한, 기본 최소 호출(3건), 잘못된 ID/옵션/키 누락 차단 검증."""
        mock_responses = eval_tool.load_mock_responses()
        mock_client = MagicMock()
        mock_client.interactions.create.side_effect = lambda **kw: _make_live_style_interaction(
            mock_responses["CASE-01"]
        )
        secret_key = "AIzaSyDummyTestKeyForLiveHarnessOnly123"

        # A) --live --confirm-live-api 기본 실행(--case-ids/--limit 미지정) -> 기본 최소 3건만 호출
        sleep_calls: list[float] = []
        stdout_def = io.StringIO()
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": secret_key, "GEMINI_MODEL": "gemini-3.5-flash-lite"},
            clear=True,
        ), patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client
        ) as mock_get_client, patch(
            "scripts.evaluate_notice_accuracy.time.sleep",
            side_effect=sleep_calls.append,
        ), contextlib.redirect_stdout(stdout_def):
            code = eval_tool.main(["--live", "--confirm-live-api", "--json"])

        self.assertEqual(code, 0)
        self.assertEqual(mock_get_client.call_count, 1)
        self.assertEqual(mock_client.interactions.create.call_count, 3)
        self.assertEqual(sleep_calls, [1.0, 1.0])
        rep = json.loads(stdout_def.getvalue())
        self.assertEqual(rep["mode"], "live_api")
        self.assertEqual(rep["model"], "gemini-3.5-flash-lite")
        self.assertFalse(rep["fallback_enabled"])
        self.assertEqual(rep["api_calls"], 3)
        self.assertEqual(rep["selected_case_ids"], ["CASE-01", "CASE-02", "CASE-03"])
        self.assertEqual(rep["usage_summary"]["input_tokens"], 360)
        self.assertNotIn(secret_key, stdout_def.getvalue())

        # B) --case-ids (쉼표·공백·중복 포함) + --limit + --delay
        mock_client_sel = MagicMock()
        mock_client_sel.interactions.create.return_value = _make_live_style_interaction(
            mock_responses["CASE-06"]
        )
        sel_sleeps: list[float] = []
        stdout_sel = io.StringIO()
        with patch.dict(
            os.environ,
            {"GEMINI_API_KEY": secret_key},
            clear=True,
        ), patch.object(
            gemini_service, "get_gemini_client", return_value=mock_client_sel
        ), patch(
            "scripts.evaluate_notice_accuracy.time.sleep",
            side_effect=sel_sleeps.append,
        ), contextlib.redirect_stdout(stdout_sel):
            code_sel = eval_tool.main(
                [
                    "--live",
                    "--confirm-live-api",
                    "--case-ids",
                    "CASE-06,CASE-10",
                    "CASE-06",
                    "CASE-14",
                    "--limit",
                    "2",
                    "--delay",
                    "0.25",
                    "--json",
                ]
            )
        self.assertEqual(code_sel, 0)
        self.assertEqual(mock_client_sel.interactions.create.call_count, 2)
        self.assertEqual(sel_sleeps, [0.25])
        rep_sel = json.loads(stdout_sel.getvalue())
        self.assertEqual(rep_sel["selected_case_ids"], ["CASE-06", "CASE-10"])

        # C) 잘못된 테스트 ID / 잘못된 --limit / 음수 --delay / API 키 누락 -> API 0회 호출 차단
        for bad_argv, expected_code in (
            (["--live", "--confirm-live-api", "--case-ids", "CASE-999"], 2),
            (["--live", "--confirm-live-api", "--case-ids", " , "], 2),
            (["--live", "--confirm-live-api", "--limit", "0"], 2),
            (["--live", "--confirm-live-api", "--delay", "-1"], 2),
        ):
            with self.subTest(bad_argv=bad_argv):
                err = io.StringIO()
                with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch.object(
                    gemini_service, "get_gemini_client"
                ) as mock_gc, contextlib.redirect_stderr(err):
                    bad_code = eval_tool.main(bad_argv)
                self.assertEqual(bad_code, expected_code)
                mock_gc.assert_not_called()

        # GEMINI_API_KEY 누락 시 설정 오류(1) 반환 및 API 미호출
        err_key = io.StringIO()
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=True), patch.object(
            gemini_service, "get_gemini_client"
        ) as mock_gc_nokey, contextlib.redirect_stderr(err_key):
            nokey_code = eval_tool.main(["--live", "--confirm-live-api", "--case-ids", "CASE-01"])
        self.assertEqual(nokey_code, 1)
        mock_gc_nokey.assert_not_called()

    def test_04_records_api_errors_timeouts_and_saves_reloaded_json_without_secrets(self) -> None:
        """9·10: API 503·ReadTimeout 오류 기록, --output JSON 저장/재조회, 키·원본 공지 비노출 검증."""
        import httpx2
        from google.genai._gaos.lib import compat_errors

        read_timeout_err = compat_errors._wrap_httpx_error(httpx2.ReadTimeout("timed out"))
        err_503 = type("ServiceUnavailableError", (Exception,), {"status_code": 503})(
            "503 UNAVAILABLE key=AIzaSySecretInsideError99999"
        )
        ok_payload = eval_tool.load_mock_responses()["CASE-01"]

        mock_client = MagicMock()
        mock_client.interactions.create.side_effect = [
            read_timeout_err,
            err_503,
            _make_live_style_interaction(ok_payload, in_tok=210, out_tok=55),
        ]
        secret_key = "AIzaSyLiveTestSecretKeyValue123456"

        with tempfile.TemporaryDirectory(prefix="taskpilot_eval_out_") as td:
            out_file = Path(td) / "nested" / "live_report.json"
            stdout = io.StringIO()
            with patch.dict(os.environ, {"GEMINI_API_KEY": secret_key}, clear=True), patch.object(
                gemini_service, "get_gemini_client", return_value=mock_client
            ), patch("scripts.evaluate_notice_accuracy.time.sleep"), contextlib.redirect_stdout(stdout):
                code = eval_tool.main(
                    [
                        "--live",
                        "--confirm-live-api",
                        "--case-ids",
                        "CASE-02",
                        "CASE-03",
                        "CASE-01",
                        "--delay",
                        "0",
                        "--output",
                        str(out_file),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertTrue(out_file.is_file())
            reloaded = json.loads(out_file.read_text(encoding="utf-8"))
            raw_json_str = out_file.read_text(encoding="utf-8")
            console_out = stdout.getvalue()

            # API 키 및 원본 공지문 비노출 확인
            self.assertNotIn(secret_key, raw_json_str)
            self.assertNotIn(secret_key, console_out)
            self.assertNotIn("4주차 정규화 연습 과제 안내", raw_json_str)
            self.assertNotIn("다익스트라 최단 경로 구현", console_out.split("[사례별 결과]")[0])

            self.assertEqual(reloaded["api_calls"], 3)
            self.assertEqual(reloaded["api_succeeded"], 1)
            self.assertEqual(reloaded["api_failed"], 2)
            self.assertEqual(reloaded["evaluated_cases"], 1)
            self.assertEqual(reloaded["not_evaluated_cases"], 2)
            self.assertEqual(
                reloaded["overall_counts"],
                {"pass": 1, "needs_human_review": 0, "fail": 0, "api_error": 2},
            )
            self.assertEqual(reloaded["dimension_stats"]["due_date_accuracy"]["not_evaluated"], 2)

            by_id = {r["test_id"]: r for r in reloaded["results"]}
            self.assertFalse(by_id["CASE-02"]["api_success"])
            self.assertFalse(by_id["CASE-02"]["evaluated"])
            self.assertEqual(by_id["CASE-02"]["overall_status"], "api_error")
            self.assertEqual(by_id["CASE-02"]["failed_dimensions"], [])
            self.assertTrue(all(v["status"] == "not_evaluated" for v in by_id["CASE-02"]["dimensions"].values()))
            self.assertEqual(by_id["CASE-02"]["error"]["error_category"], "ReadTimeout")
            self.assertIsNotNone(by_id["CASE-02"]["duration_ms"])

            self.assertFalse(by_id["CASE-03"]["api_success"])
            self.assertFalse(by_id["CASE-03"]["evaluated"])
            self.assertEqual(by_id["CASE-03"]["overall_status"], "api_error")
            self.assertEqual(by_id["CASE-03"]["failed_dimensions"], [])
            self.assertTrue(all(v["status"] == "not_evaluated" for v in by_id["CASE-03"]["dimensions"].values()))
            self.assertEqual(by_id["CASE-03"]["http_status"], 503)
            self.assertEqual(by_id["CASE-03"]["error"]["error_category"], "HTTP 5xx")

            self.assertTrue(by_id["CASE-01"]["api_success"])
            self.assertTrue(by_id["CASE-01"]["evaluated"])
            self.assertEqual(by_id["CASE-01"]["overall_status"], "pass")
            self.assertEqual(by_id["CASE-01"]["usage"]["total_tokens"], 265)
            self.assertEqual(by_id["CASE-01"]["extracted"]["title"], "다익스트라 최단 경로 구현")

    def test_05_separates_api_errors_from_analysis_quality_failures(self) -> None:
        """13단계-3B-2A: 503/429/Timeout API 실패와 JSON 파싱·환각 등 실제 분석 실패 분리 회귀 테스트."""
        import httpx2
        from google.genai._gaos.lib import compat_errors
        from google.genai._gaos.types.interactions import Usage

        err_503 = type("ServiceUnavailableError", (Exception,), {"status_code": 503})("503 UNAVAILABLE")
        err_429 = type("TooManyRequestsError", (Exception,), {"status_code": 429})("429 RESOURCE_EXHAUSTED")
        read_timeout_err = compat_errors._wrap_httpx_error(httpx2.ReadTimeout("timed out"))

        broken_json_interaction = SimpleNamespace(
            output_text="{broken-json",
            steps=[{"type": "model_output", "content": [{"type": "text", "text": "{broken-json"}]}],
            usage=Usage(total_input_tokens=100, total_output_tokens=10, total_thought_tokens=0, total_tokens=110),
        )
        hallucinated_payload = dict(eval_tool.load_mock_responses()["CASE-05"])
        hallucinated_payload["due_date"] = "2026-11-29"
        hallucinated_interaction = _make_live_style_interaction(hallucinated_payload, in_tok=130, out_tok=50)

        mock_client = MagicMock()
        mock_client.interactions.create.side_effect = [
            err_503,
            err_429,
            read_timeout_err,
            broken_json_interaction,
            hallucinated_interaction,
        ]

        with tempfile.TemporaryDirectory(prefix="taskpilot_eval_sep_") as td:
            out_file = Path(td) / "separated_report.json"
            stdout = io.StringIO()
            with patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaSyDummyTestKey123456"}, clear=True), patch.object(
                gemini_service, "get_gemini_client", return_value=mock_client
            ), patch("scripts.evaluate_notice_accuracy.time.sleep"), contextlib.redirect_stdout(stdout):
                code = eval_tool.main(
                    [
                        "--live",
                        "--confirm-live-api",
                        "--case-ids",
                        "CASE-01",
                        "CASE-02",
                        "CASE-03",
                        "CASE-04",
                        "CASE-05",
                        "--delay",
                        "0",
                        "--output",
                        str(out_file),
                    ]
                )

            self.assertEqual(code, 0)
            reloaded = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(reloaded["api_succeeded"], 2)
            self.assertEqual(reloaded["api_failed"], 3)
            self.assertEqual(reloaded["evaluated_cases"], 2)
            self.assertEqual(reloaded["not_evaluated_cases"], 3)
            self.assertEqual(
                reloaded["overall_counts"],
                {"pass": 0, "needs_human_review": 0, "fail": 2, "api_error": 3},
            )
            self.assertEqual(reloaded["dimension_stats"]["schema_and_postprocess"]["not_evaluated"], 3)
            self.assertEqual(reloaded["dimension_stats"]["schema_and_postprocess"]["fail"], 1)
            self.assertEqual(reloaded["dimension_stats"]["hallucination_guard"]["not_evaluated"], 4)
            self.assertEqual(reloaded["dimension_stats"]["hallucination_guard"]["fail"], 1)

            by_id = {r["test_id"]: r for r in reloaded["results"]}
            for cid in ("CASE-01", "CASE-02", "CASE-03"):
                self.assertFalse(by_id[cid]["api_success"])
                self.assertFalse(by_id[cid]["evaluated"])
                self.assertEqual(by_id[cid]["overall_status"], "api_error")
                self.assertEqual(by_id[cid]["failed_dimensions"], [])
                self.assertEqual(len(by_id[cid]["dimensions"]), 10)
                self.assertTrue(all(v["status"] == "not_evaluated" for v in by_id[cid]["dimensions"].values()))

            self.assertTrue(by_id["CASE-04"]["api_success"])
            self.assertTrue(by_id["CASE-04"]["evaluated"])
            self.assertEqual(by_id["CASE-04"]["overall_status"], "fail")
            self.assertEqual(by_id["CASE-04"]["dimensions"]["schema_and_postprocess"]["status"], "fail")
            self.assertEqual(by_id["CASE-04"]["failed_dimensions"], ["schema_and_postprocess"])

            self.assertTrue(by_id["CASE-05"]["api_success"])
            self.assertTrue(by_id["CASE-05"]["evaluated"])
            self.assertEqual(by_id["CASE-05"]["overall_status"], "fail")
            self.assertEqual(by_id["CASE-05"]["dimensions"]["hallucination_guard"]["status"], "fail")
            self.assertIn("hallucination_guard", by_id["CASE-05"]["failed_dimensions"])

        # --mock 오프라인 모드 통계 유지 확인
        mock_out = io.StringIO()
        with contextlib.redirect_stdout(mock_out):
            mock_code = eval_tool.main(["--mock", "--json"])
        self.assertEqual(mock_code, 0)
        mock_rep = json.loads(mock_out.getvalue())
        self.assertEqual(mock_rep["evaluated_cases"], 18)
        self.assertEqual(mock_rep["not_evaluated_cases"], 0)
        self.assertEqual(mock_rep["overall_counts"]["api_error"], 0)
        self.assertEqual(mock_rep["overall_counts"]["fail"], 0)
        self.assertEqual(mock_rep["overall_counts"]["pass"], 9)
        self.assertEqual(mock_rep["overall_counts"]["needs_human_review"], 9)


if __name__ == "__main__":
    unittest.main()
