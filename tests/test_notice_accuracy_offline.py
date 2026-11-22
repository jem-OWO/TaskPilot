"""13단계-3A: AI 공지 분석 정확도 오프라인 데이터셋·평가 기준·자동 검증 도구 테스트.

실제 외부 Gemini API는 절대 호출하지 않습니다.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import evaluate_notice_accuracy as eval_tool  # noqa: E402
from services import gemini_service  # noqa: E402


class NoticeAccuracyOfflineTest(unittest.TestCase):
    """오프라인 데이터셋 무결성, 10개 정확도·환각·혼합 평가 기준, 주관적 항목 구분, API 0회 호출 검증."""

    def test_01_dataset_structure_uniqueness_and_required_coverage(self) -> None:
        """데이터셋 최소 15건(18건), 필수 필드, 중복 ID 없음 및 15개 핵심 유형 포함을 검증."""
        dataset = eval_tool.load_dataset()
        cases = dataset["cases"]
        self.assertGreaterEqual(len(cases), 15)
        self.assertEqual(len(cases), 18)

        test_ids = [c["test_id"] for c in cases]
        self.assertEqual(len(test_ids), len(set(test_ids)), "test_id 중복 불가")

        categories = {c["category"] for c in cases}
        for prefix in (
            "01_", "02_", "03_", "04_", "05_", "06_", "07_", "08_",
            "09_", "10_", "11_", "12_", "13_", "14_", "15_",
        ):
            self.assertTrue(
                any(cat.startswith(prefix) for cat in categories),
                f"필수 공지 유형 누락: {prefix}",
            )

        # 중복 ID 데이터셋은 validate_dataset()에서 차단되어야 함
        dup_dataset = copy.deepcopy(dataset)
        dup_dataset["cases"][1]["test_id"] = dup_dataset["cases"][0]["test_id"]
        with self.assertRaises(ValueError):
            eval_tool.validate_dataset(dup_dataset)

        # 15개 미만 데이터셋 차단 확인
        small_dataset = copy.deepcopy(dataset)
        small_dataset["cases"] = small_dataset["cases"][:14]
        with self.assertRaises(ValueError):
            eval_tool.validate_dataset(small_dataset)

    def test_02_offline_evaluation_runs_without_real_api_call_or_service_mutation(self) -> None:
        """고정 Mock 평가 및 CLI --mock 실행이 실제 Gemini API 호출 0회로 동작하고 기본 설정을 변경하지 않음을 검증."""
        dataset = eval_tool.load_dataset()
        mock_responses = eval_tool.load_mock_responses()

        with patch.object(gemini_service, "get_gemini_client") as mock_get_client:
            report = eval_tool.evaluate_dataset_offline(dataset, mock_responses)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = eval_tool.main(["--mock", "--json"])

        mock_get_client.assert_not_called()
        self.assertEqual(exit_code, 0)
        self.assertEqual(report["api_calls"], 0)
        self.assertEqual(report["total_cases"], 18)
        self.assertEqual(report["overall_counts"]["fail"], 0)
        # 경고가 필요한 사례(CASE-02,03,04,05,07,08,13,15)는 경고 문구 적절성이 사람 검토 필요로 구분되어야 함
        self.assertGreater(report["overall_counts"]["needs_human_review"], 0)

        cli_json = json.loads(stdout.getvalue())
        self.assertEqual(cli_json["api_calls"], 0)
        self.assertEqual(cli_json["total_cases"], 18)

        # CLI에서 --mock / --validate-only 없이 실행 시 API 호출 차단(exit code 2)
        stderr = io.StringIO()
        with patch.object(gemini_service, "get_gemini_client") as mock_live_guard, contextlib.redirect_stderr(stderr):
            blocked_code = eval_tool.main([])
        mock_live_guard.assert_not_called()
        self.assertEqual(blocked_code, 2)
        self.assertIn("13단계-3A", stderr.getvalue())

        # 기존 기본 모델/스키마 미변경 확인
        self.assertEqual(gemini_service.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")

    def test_03_evaluator_catches_hallucination_mixing_and_warning_failures_beyond_schema(self) -> None:
        """JSON/스키마가 유효해도 환각·과제 혼합·경고 누락·오경고·안내사항 혼입 시 반드시 실패 판정함을 검증."""
        dataset = eval_tool.load_dataset()
        by_id = {c["test_id"]: c for c in dataset["cases"]}
        baseline = eval_tool.load_mock_responses()

        with patch.object(gemini_service, "get_gemini_client") as mock_get_client:
            # 1) CASE-02(날짜만 있음): due_time='23:59' 임의 생성 시 스키마는 통과해도 실패
            hallucinated_time = {**baseline["CASE-02"], "due_time": "23:59"}
            r1 = eval_tool.evaluate_case(by_id["CASE-02"], hallucinated_time)
            self.assertTrue(r1["schema_passed"])
            self.assertEqual(r1["overall_status"], "fail")
            self.assertIn("due_time_accuracy", r1["failed_dimensions"])
            self.assertIn("hallucination_guard", r1["failed_dimensions"])

            # 2) CASE-05(모호한 상대 날짜): 임의 날짜(2026-11-29) 변환 시 실패
            guessed_relative = {**baseline["CASE-05"], "due_date": "2026-11-29"}
            r2 = eval_tool.evaluate_case(by_id["CASE-05"], guessed_relative)
            self.assertTrue(r2["schema_passed"])
            self.assertEqual(r2["overall_status"], "fail")
            self.assertIn("due_date_accuracy", r2["failed_dimensions"])
            self.assertIn("hallucination_guard", r2["failed_dimensions"])

            # 3) CASE-08(복수 과제 서로 다른 마감일): 과제 B 마감일(2026-12-15) 및 형식(.docx) 혼합 시 실패
            mixed_multi = {
                **baseline["CASE-08"],
                "due_date": "2026-12-15",
                "due_time": "14:00",
                "requirements": [".cpp 파일 및 .docx 보고서 제출"],
            }
            r3 = eval_tool.evaluate_case(by_id["CASE-08"], mixed_multi)
            self.assertTrue(r3["schema_passed"])
            self.assertEqual(r3["overall_status"], "fail")
            self.assertIn("cross_task_mixing", r3["failed_dimensions"])

            # 4) CASE-07(복수 과제): 복수 과제 경고 누락 시 실패
            no_multi_warn = {**baseline["CASE-07"], "uncertain_fields": ["마감일이 명시되지 않았습니다."]}
            r4 = eval_tool.evaluate_case(by_id["CASE-07"], no_multi_warn)
            self.assertEqual(r4["overall_status"], "fail")
            self.assertIn("multi_task_detection", r4["failed_dimensions"])

            # 5) CASE-01(단일 과제): 불필요한 복수 과제 오경고 생성 시 실패
            false_multi_warn = {**baseline["CASE-01"], "uncertain_fields": ["공지에 2건의 과제가 존재합니다."]}
            r5 = eval_tool.evaluate_case(by_id["CASE-01"], false_multi_warn)
            self.assertEqual(r5["overall_status"], "fail")
            self.assertIn("multi_task_detection", r5["failed_dimensions"])

            # 6) CASE-14(과제+단순 안내): 휴강/강의실 변경을 요구사항에 혼합 시 실패
            mixed_notice_info = {
                **baseline["CASE-14"],
                "requirements": ["PDF 파일로 LMS 제출", "강의실 공학관 405호 확인 및 휴강 유의"],
            }
            r6 = eval_tool.evaluate_case(by_id["CASE-14"], mixed_notice_info)
            self.assertEqual(r6["overall_status"], "fail")
            self.assertIn("requirements_completeness", r6["failed_dimensions"])
            self.assertIn("hallucination_guard", r6["failed_dimensions"])

            # 7) CASE-15(날짜·형식 모순): 모순 경고를 누락하면 실패
            missing_conflict = {**baseline["CASE-15"], "uncertain_fields": []}
            r7 = eval_tool.evaluate_case(by_id["CASE-15"], missing_conflict)
            self.assertEqual(r7["overall_status"], "fail")
            self.assertIn("warning_appropriateness", r7["failed_dimensions"])

            # 8) 잘못된 JSON / 스키마 오류: schema_and_postprocess 실패 처리
            r8 = eval_tool.evaluate_case(by_id["CASE-01"], "{broken-json")
            self.assertFalse(r8["schema_passed"])
            self.assertEqual(r8["overall_status"], "fail")
            self.assertIn("schema_and_postprocess", r8["failed_dimensions"])

        mock_get_client.assert_not_called()

    def test_04_subjective_items_marked_needs_human_review_never_auto_passed(self) -> None:
        """의역된 제목·추가 요구사항·경고 문구 등 주관적 항목은 자동 pass 대신 needs_human_review로 구분됨을 검증."""
        dataset = eval_tool.load_dataset()
        by_id = {c["test_id"]: c for c in dataset["cases"]}
        baseline = eval_tool.load_mock_responses()

        paraphrased_and_extra = {
            **baseline["CASE-01"],
            "title": "과제3 다익스트라 최단 경로 구현 안내",  # 핵심 키워드 포함 의역
            "requirements": [
                "Python 소스코드(.py) 1개 제출",
                "시간복잡도 분석 보고서 PDF 첨부",
                "제출 전 코드 실행 테스트 권장",  # 원문에 명시되지 않은 추가 항목 후보
            ],
        }
        with patch.object(gemini_service, "get_gemini_client") as mock_get_client:
            res = eval_tool.evaluate_case(by_id["CASE-01"], paraphrased_and_extra)

        mock_get_client.assert_not_called()
        self.assertEqual(res["overall_status"], "needs_human_review")
        self.assertEqual(res["dimensions"]["title_extraction"]["status"], "needs_human_review")
        self.assertEqual(res["dimensions"]["requirements_completeness"]["status"], "needs_human_review")
        self.assertIn("title_extraction", res["human_review_items"])
        self.assertIn("requirements_completeness", res["human_review_items"])

    def test_05_split_requirements_conflict_fields_and_natural_title_improvements(self) -> None:
        """13-3F: 분리 추출 요구사항·상충 조건 분리 기록·자연스러운 제목 부가 표현 개선 및 오판 방지 검증."""
        dataset = eval_tool.load_dataset()
        by_id = {c["test_id"]: c for c in dataset["cases"]}
        baseline = eval_tool.load_mock_responses()

        with patch.object(gemini_service, "get_gemini_client") as mock_get_client:
            # 1) 요구사항 한 개가 여러 줄로 분리되어도 의미적으로 충족되는 경우 (CASE-12·CASE-14 실제 응답 구조)
            case12_split = {
                **baseline["CASE-12"],
                "requirements": [
                    "보고서는 PDF로 작성",
                    "패킷 필터 스크립트는 .py 파일로 작성",
                    "보고서와 스크립트를 하나의 ZIP으로 묶어 제출",
                    "마감 후 지각 제출 시 1일당 20% 감점",
                    "마감 48시간 이후에는 추가 접수 불가",
                    "타인 코드 및 보고서 도용 적발 시 해당 과제 0점 처리",
                ],
            }
            r_c12 = eval_tool.evaluate_case(by_id["CASE-12"], case12_split)
            self.assertEqual(r_c12["dimensions"]["requirements_completeness"]["status"], "pass")
            self.assertEqual(r_c12["overall_status"], "pass")

            case14_split = {
                **baseline["CASE-14"],
                "requirements": ["PDF 파일로 제출", "LMS에 제출"],
            }
            r_c14 = eval_tool.evaluate_case(by_id["CASE-14"], case14_split)
            self.assertEqual(r_c14["dimensions"]["requirements_completeness"]["status"], "pass")
            self.assertEqual(r_c14["overall_status"], "pass")

            # 2) 실제 요구사항 일부 누락 시 실패
            case12_missing = {
                **baseline["CASE-12"],
                "requirements": [
                    "보고서는 PDF로 작성",
                    "패킷 필터 스크립트는 .py 파일로 작성",
                    "보고서와 스크립트를 하나의 ZIP으로 묶어 제출",
                    "마감 후 지각 제출 시 1일당 20% 감점",
                    "타인 코드 및 보고서 도용 적발 시 해당 과제 0점 처리",
                ],
            }
            r_c12_miss = eval_tool.evaluate_case(by_id["CASE-12"], case12_missing)
            self.assertEqual(r_c12_miss["dimensions"]["requirements_completeness"]["status"], "fail")

            # 3) 무관한 요구사항 추가 및 동일 항목 중복 추출 시 사람 검토(needs_human_review), 중복 소비 시 fail
            case14_extra = {
                **baseline["CASE-14"],
                "requirements": ["PDF 파일로 제출", "LMS에 제출", "사전 퀴즈 응시 권장"],
            }
            r_c14_extra = eval_tool.evaluate_case(by_id["CASE-14"], case14_extra)
            self.assertEqual(r_c14_extra["dimensions"]["requirements_completeness"]["status"], "needs_human_review")

            case14_dup = {
                **baseline["CASE-14"],
                "requirements": ["PDF 파일로 제출", "PDF 파일로 제출", "LMS에 제출"],
            }
            r_c14_dup = eval_tool.evaluate_case(by_id["CASE-14"], case14_dup)
            self.assertEqual(r_c14_dup["dimensions"]["requirements_completeness"]["status"], "needs_human_review")

            # 여러 기대 clause가 동일 추출 항목 1개를 중복 소비하려 할 때는 통과·인정 금지(fail)
            single_merged_for_two = {
                **baseline["CASE-18"],
                "requirements": ["Java 소스코드(.java) 제출"],
            }
            r_c18_single = eval_tool.evaluate_case(by_id["CASE-18"], single_merged_for_two)
            self.assertEqual(r_c18_single["dimensions"]["requirements_completeness"]["status"], "fail")

            dup_clause_case = copy.deepcopy(by_id["CASE-14"])
            dup_clause_case["expected"]["requirement_clauses"] = [
                {"label": "PDF 제출", "keywords": ["pdf"]},
                {"label": "PDF 보고서", "keywords": ["pdf"]},
            ]
            r_dup_consume = eval_tool.evaluate_case(
                dup_clause_case,
                {**baseline["CASE-14"], "requirements": ["PDF 보고서 제출"]},
            )
            self.assertEqual(r_dup_consume["dimensions"]["requirements_completeness"]["status"], "fail")

            # 4) CASE-15 상충 조건 양쪽이 uncertain_fields에 보존된 경우 -> pass (경고는 기존 사람검토)
            case15_split = {
                **baseline["CASE-15"],
                "requirements": ["HWPX 파일만 허용"],
                "uncertain_fields": [
                    "제목의 마감 안내(12월 3일 18:00)와 본문의 최종 마감 안내(2026년 12월 5일 23:59)가 상충합니다.",
                    "상단 요약의 PDF 단일 파일 제출과 세부 안내의 HWPX 파일 허용 조건이 상충하여 조교에게 재확인이 필요합니다.",
                ],
            }
            r_c15_ok = eval_tool.evaluate_case(by_id["CASE-15"], case15_split)
            self.assertEqual(r_c15_ok["dimensions"]["requirements_completeness"]["status"], "pass")
            self.assertEqual(r_c15_ok["dimensions"]["warning_appropriateness"]["status"], "needs_human_review")
            self.assertEqual(r_c15_ok["overall_status"], "needs_human_review")

            # 5) 상충 조건 한쪽이 누락된 경우 -> fail
            case15_one_side_only = {
                **baseline["CASE-15"],
                "requirements": ["HWPX 파일만 허용"],
                "uncertain_fields": [
                    "제목(12/3)과 본문(12/5) 마감일이 상충합니다.",
                    "세부 안내의 HWPX 파일 조건이 맞는지 재확인이 필요합니다.",
                ],
            }
            r_c15_one = eval_tool.evaluate_case(by_id["CASE-15"], case15_one_side_only)
            self.assertEqual(r_c15_one["dimensions"]["requirements_completeness"]["status"], "fail")

            # 6) 충돌 경고 없이 한쪽 조건만 확정된 경우 -> fail
            case15_no_conflict_word = {
                **baseline["CASE-15"],
                "requirements": ["HWPX 파일만 허용"],
                "uncertain_fields": [
                    "제목(12/3)과 본문(12/5) 마감일이 상충합니다.",
                    "PDF 및 HWPX 형식 안내를 확인해 주세요.",
                ],
            }
            r_c15_nowarn = eval_tool.evaluate_case(by_id["CASE-15"], case15_no_conflict_word)
            self.assertEqual(r_c15_nowarn["dimensions"]["requirements_completeness"]["status"], "fail")

            case15_empty_warn = {
                **baseline["CASE-15"],
                "requirements": ["HWPX 파일만 허용"],
                "uncertain_fields": [],
            }
            r_c15_empty = eval_tool.evaluate_case(by_id["CASE-15"], case15_empty_warn)
            self.assertEqual(r_c15_empty["dimensions"]["requirements_completeness"]["status"], "fail")
            self.assertEqual(r_c15_empty["dimensions"]["warning_appropriateness"]["status"], "fail")

            # 7) 제목에 자연스러운 부가 표현이 붙은 경우 (CASE-01·CASE-18 실제 응답) -> pass
            r_c01_title = eval_tool.evaluate_case(
                by_id["CASE-01"],
                {**baseline["CASE-01"], "title": "과제 3: 다익스트라 최단 경로 구현"},
            )
            self.assertEqual(r_c01_title["dimensions"]["title_extraction"]["status"], "pass")
            self.assertEqual(r_c01_title["overall_status"], "pass")

            r_c18_title = eval_tool.evaluate_case(
                by_id["CASE-18"],
                {**baseline["CASE-18"], "title": "MapReduce 실습 문제"},
            )
            self.assertEqual(r_c18_title["dimensions"]["title_extraction"]["status"], "pass")
            self.assertEqual(r_c18_title["overall_status"], "pass")

            # 8) 핵심 제목이 다른 과제로 바뀌거나 타 과제 키워드 포함 -> fail, 모호한 부가 표현 -> needs_human_review
            r_wrong_title = eval_tool.evaluate_case(
                by_id["CASE-01"],
                {**baseline["CASE-01"], "title": "벨만포드 최단 경로 구현"},
            )
            self.assertEqual(r_wrong_title["dimensions"]["title_extraction"]["status"], "fail")

            r_mixed_title = eval_tool.evaluate_case(
                by_id["CASE-08"],
                {**baseline["CASE-08"], "title": "과제 A - 이진 탐색 트리 구현 및 레드블랙 트리 보고서"},
            )
            self.assertEqual(r_mixed_title["dimensions"]["title_extraction"]["status"], "fail")

            r_ambiguous_title = eval_tool.evaluate_case(
                by_id["CASE-18"],
                {**baseline["CASE-18"], "title": "MapReduce 실습 및 분산 병렬 처리 요약"},
            )
            self.assertEqual(r_ambiguous_title["dimensions"]["title_extraction"]["status"], "needs_human_review")

        mock_get_client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
