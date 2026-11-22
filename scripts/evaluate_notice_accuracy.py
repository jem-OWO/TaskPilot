"""TaskPilot 13단계-3A / 3B-1: AI 공지 분석 정확도 오프라인·실제 API 검증 도구.

주의:
- 기본 실행은 실제 Gemini API를 호출하지 않고 안전하게 차단됩니다.
- `--mock` 또는 `--validate-only` 실행은 외부 API 호출 0회로 오프라인 검증을 수행합니다.
- 실제 API 검증은 `--live`와 `--confirm-live-api` 두 옵션을 모두 명시한 경우에만 진입하며,
  운영 모델(`gemini-3.5-flash-lite`), Fallback 비활성, 프롬프트·JSON Schema·후처리 검증을
  그대로 재사용합니다. API 키와 원본 공지문은 출력·로그·저장 JSON에 노출하지 않습니다.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Optional, Sequence
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import benchmark_models  # noqa: E402
from services import gemini_service  # noqa: E402

DEFAULT_DATASET_PATH = PROJECT_ROOT / "tests" / "fixtures" / "notice_accuracy_dataset.json"
DEFAULT_MOCK_PATH = PROJECT_ROOT / "tests" / "fixtures" / "mock_accuracy_responses.json"
DEFAULT_LIVE_LIMIT = 3
DEFAULT_LIVE_DELAY_SECONDS = 1.0

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
TITLE_PREFIX_LABEL_RE = re.compile(
    r"^(?:과제|실습|숙제|hw|lab|project|assignment)\s*(?:#?\d+|[a-z])?\s*[:\-]\s*$"
)
SAFE_TITLE_SUFFIXES: tuple[str, ...] = ("문제", "과제")
CONFLICT_CLAUSE_RE = re.compile(r"모순|상충|충돌|서로\s*다르|일치하지\s*않")
MULTI_TASK_WARNING_RE = re.compile(
    r"(?:2건|2개|복수|별도\s*과제|두\s*번째\s*과제|추가\s*과제|나머지\s*과제|"
    r"여러\s*(?:개의\s*)?과제|다수의\s*과제|또\s*다른\s*과제|"
    r"(?:^|[^\d])(?:[2-9]|[1-9]\d+)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제|"
    r"(?:두|세|네)\s*(?:개|건)(?:\s*이상)?(?:의)?\s*과제)"
)

EVALUATION_DIMENSIONS: tuple[str, ...] = (
    "schema_and_postprocess",
    "title_extraction",
    "course_name_extraction",
    "due_date_accuracy",
    "due_time_accuracy",
    "requirements_completeness",
    "multi_task_detection",
    "cross_task_mixing",
    "warning_appropriateness",
    "hallucination_guard",
)

REQUIRED_CASE_KEYS: tuple[str, ...] = (
    "test_id",
    "category",
    "raw_notice",
    "expected",
    "evaluation_notes",
)

REQUIRED_EXPECTED_KEYS: tuple[str, ...] = (
    "title",
    "title_keywords",
    "course_name",
    "due_date",
    "due_time",
    "requirement_clauses",
    "forbidden_requirement_keywords",
    "forbidden_due_dates",
    "forbidden_due_times",
    "is_multi_task",
    "requires_warning",
    "warning_keywords",
)


def _norm(text: Optional[str]) -> str:
    if not isinstance(text, str):
        return ""
    return " ".join(text.strip().lower().split())


def load_dataset(dataset_path: Path = DEFAULT_DATASET_PATH) -> dict[str, Any]:
    """테스트 데이터셋 JSON 파일을 읽어 구조와 필수 필드를 검증한 뒤 반환합니다."""
    raw = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    validate_dataset(raw)
    return raw


def validate_dataset(dataset: Mapping[str, Any]) -> None:
    """데이터셋의 필수 필드, 중복 ID, 날짜/시간 형식 및 최소 사례 수(15개)를 검증합니다."""
    if not isinstance(dataset, Mapping):
        raise ValueError("데이터셋 최상위 구조는 JSON 객체여야 합니다.")
    cases = dataset.get("cases")
    if not isinstance(cases, list) or len(cases) < 15:
        raise ValueError("테스트 데이터셋은 최소 15개 이상의 사례를 포함해야 합니다.")

    seen_ids: set[str] = set()
    for idx, case in enumerate(cases, start=1):
        if not isinstance(case, Mapping):
            raise ValueError(f"사례 #{idx}가 객체 형식이 아닙니다.")
        missing = [k for k in REQUIRED_CASE_KEYS if k not in case]
        if missing:
            raise ValueError(f"사례 #{idx}에 필수 키 누락: {', '.join(missing)}")

        test_id = str(case["test_id"]).strip()
        if not test_id:
            raise ValueError(f"사례 #{idx}의 test_id가 비어 있습니다.")
        if test_id in seen_ids:
            raise ValueError(f"중복된 test_id가 발견되었습니다: {test_id}")
        seen_ids.add(test_id)

        gemini_service.validate_notice_input(case["raw_notice"])

        expected = case["expected"]
        if not isinstance(expected, Mapping):
            raise ValueError(f"{test_id}: expected는 객체여야 합니다.")
        exp_missing = [k for k in REQUIRED_EXPECTED_KEYS if k not in expected]
        if exp_missing:
            raise ValueError(f"{test_id}: expected 필수 키 누락: {', '.join(exp_missing)}")

        due_date = expected["due_date"]
        if due_date is not None:
            if not isinstance(due_date, str) or not DATE_RE.match(due_date):
                raise ValueError(f"{test_id}: expected.due_date 형식 오류({due_date!r})")
            datetime.strptime(due_date, "%Y-%m-%d")

        due_time = expected["due_time"]
        if due_time is not None:
            if not isinstance(due_time, str) or not TIME_RE.match(due_time):
                raise ValueError(f"{test_id}: expected.due_time 형식 오류({due_time!r})")

        if not isinstance(expected["is_multi_task"], bool):
            raise ValueError(f"{test_id}: expected.is_multi_task는 bool이어야 합니다.")
        if not isinstance(expected["requires_warning"], bool):
            raise ValueError(f"{test_id}: expected.requires_warning는 bool이어야 합니다.")


def load_mock_responses(mock_path: Path = DEFAULT_MOCK_PATH) -> dict[str, Any]:
    """고정 Mock 응답 JSON 파일에서 baseline_responses 딕셔너리를 로드합니다."""
    payload = json.loads(Path(mock_path).read_text(encoding="utf-8"))
    responses = payload.get("baseline_responses")
    if not isinstance(responses, dict):
        raise ValueError("Mock 응답 파일에 baseline_responses 객체가 없습니다.")
    return responses


def select_dataset_cases(
    dataset: Mapping[str, Any],
    *,
    case_ids: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
) -> list[dict[str, Any]]:
    """데이터셋에서 `--case-ids`와 `--limit` 기준으로 실행할 사례를 안전하게 선택합니다."""
    validate_dataset(dataset)
    cases: list[dict[str, Any]] = list(dataset["cases"])
    by_id = {c["test_id"]: c for c in cases}

    if case_ids is not None:
        requested_ids: list[str] = []
        for raw_entry in case_ids:
            for token in str(raw_entry).split(","):
                cid = token.strip()
                if not cid:
                    continue
                if cid not in by_id:
                    raise ValueError(
                        f"존재하지 않는 테스트 ID입니다: {cid} (가능 범위: {cases[0]['test_id']}~{cases[-1]['test_id']})"
                    )
                if cid not in requested_ids:
                    requested_ids.append(cid)
        if not requested_ids:
            raise ValueError("--case-ids에 최소 1개 이상의 유효한 테스트 ID를 지정해 주세요.")
        selected = [by_id[cid] for cid in requested_ids]
    else:
        selected = cases

    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError(f"--limit은 1 이상의 정수여야 합니다: {limit!r}")
        selected = selected[:limit]

    return selected


def _build_offline_benchmark_client(raw_response_payload: Any) -> MagicMock:
    """외부 API 호출 없이 benchmark_models.benchmark_model()에 주입할 오프라인 Mock 클라이언트를 생성합니다."""
    if isinstance(raw_response_payload, str):
        text = raw_response_payload
    else:
        text = json.dumps(raw_response_payload, ensure_ascii=False)
    interaction = SimpleNamespace(
        output_text=text,
        steps=[{"type": "model_output", "content": [{"type": "text", "text": text}]}],
        usage=None,
    )
    mock_client = MagicMock()
    mock_client.interactions.create.return_value = interaction
    return mock_client


def _evaluate_title(expected: Mapping[str, Any], actual_title: Optional[str]) -> dict[str, Any]:
    exp_title = expected.get("title")
    title_norm = _norm(actual_title)
    exp_norm = _norm(exp_title)
    if not title_norm:
        return {"status": "fail", "reason": "추출된 과제 제목이 비어 있습니다."}

    forbidden_kws = [str(kw).lower() for kw in expected.get("forbidden_requirement_keywords") or [] if str(kw).strip()]
    for bad_kw in forbidden_kws:
        if bad_kw in title_norm:
            return {
                "status": "fail",
                "reason": f"기대 제목({exp_title!r}) 외 타 과제/비대상 키워드({bad_kw!r})가 제목에 포함되었습니다({actual_title!r}).",
            }

    if title_norm == exp_norm:
        return {"status": "pass", "reason": "기대 제목과 정확히 일치합니다."}

    if exp_norm and exp_norm in title_norm:
        idx = title_norm.find(exp_norm)
        prefix = title_norm[:idx].strip()
        suffix = title_norm[idx + len(exp_norm) :].strip()
        prefix_ok = (not prefix) or bool(TITLE_PREFIX_LABEL_RE.match(prefix))
        suffix_ok = (not suffix) or (suffix in SAFE_TITLE_SUFFIXES)
        if prefix_ok and suffix_ok:
            return {
                "status": "pass",
                "reason": f"핵심 제목({exp_title!r})과 자연스러운 부가 표기({actual_title!r})가 일치합니다.",
            }

    keywords = [str(kw).lower() for kw in expected.get("title_keywords") or [] if str(kw).strip()]
    if keywords and all(kw in title_norm for kw in keywords):
        return {
            "status": "needs_human_review",
            "reason": f"핵심 키워드는 포함하나 기대 제목({exp_title!r})과 표현이 달라 사람 검토 필요({actual_title!r}).",
        }
    return {
        "status": "fail",
        "reason": f"기대 제목({exp_title!r})의 핵심 키워드가 누락되었습니다({actual_title!r}).",
    }


def _evaluate_course_name(expected: Mapping[str, Any], actual_course: Optional[str]) -> dict[str, Any]:
    exp_course = expected.get("course_name")
    if exp_course is None:
        if actual_course is None or not str(actual_course).strip():
            return {"status": "pass", "reason": "과목명 미명시에 맞게 null 반환."}
        return {
            "status": "fail",
            "reason": f"공지에 과목명이 없으나 임의 과목명({actual_course!r})이 추출되었습니다.",
        }
    if _norm(actual_course) == _norm(exp_course):
        return {"status": "pass", "reason": "기대 과목명과 일치합니다."}
    if actual_course is None:
        return {"status": "fail", "reason": f"기대 과목명({exp_course!r})이 누락되었습니다(null)."}
    return {
        "status": "needs_human_review",
        "reason": f"과목명 표기 차이({actual_course!r} vs 기대 {exp_course!r})는 사람 검토 필요.",
    }


def _select_minimal_split_cover(
    reqs_lower: Sequence[str],
    kws: Sequence[str],
    available_indices: Sequence[int],
) -> Optional[list[int]]:
    """미소비 요구사항 항목들 중 기대 키워드 전체를 덮는 최소 집합을 찾습니다."""
    uncovered = set(kws)
    picked: list[int] = []
    pool = list(available_indices)

    while uncovered:
        best_idx: Optional[int] = None
        best_covered: set[str] = set()
        for idx in pool:
            if idx in picked:
                continue
            hit = {kw for kw in uncovered if kw in reqs_lower[idx]}
            if len(hit) > len(best_covered):
                best_idx = idx
                best_covered = hit
        if best_idx is None or not best_covered:
            return None
        picked.append(best_idx)
        uncovered -= best_covered
    return picked


def _evaluate_requirements(
    expected: Mapping[str, Any],
    actual_reqs: Sequence[str],
    actual_uncertains: Sequence[str] = (),
) -> dict[str, Any]:
    clauses = list(expected.get("requirement_clauses") or [])
    forbidden_kws = [str(kw).lower() for kw in expected.get("forbidden_requirement_keywords") or []]
    reqs_lower = [_norm(item) for item in actual_reqs if _norm(item)]
    uncertain_lower = [_norm(item) for item in actual_uncertains if _norm(item)]
    joined_reqs = "\n".join(reqs_lower)

    for bad_kw in forbidden_kws:
        if bad_kw and bad_kw in joined_reqs:
            return {
                "status": "fail",
                "reason": f"금지/비대상 키워드({bad_kw!r})가 요구사항에 포함되었습니다.",
            }

    clause_kws_list: list[list[str]] = [
        [str(k).lower() for k in clause.get("keywords") or [] if str(k).strip()]
        for clause in clauses
    ]
    consumed_indices: set[int] = set()
    satisfied: dict[int, bool] = {}

    # 1단계: 단일 추출 항목이 기대 clause 하나를 온전히 충족하는 1:1 매칭 우선 소비
    for c_idx, kws in enumerate(clause_kws_list):
        if not kws:
            satisfied[c_idx] = True
            continue
        for r_idx, req_text in enumerate(reqs_lower):
            if r_idx in consumed_indices:
                continue
            if all(kw in req_text for kw in kws):
                consumed_indices.add(r_idx)
                satisfied[c_idx] = True
                break

    # 2단계: 하나의 기대 clause가 여러 미소비 추출 항목으로 분리된 경우 최소 커버 추적
    for c_idx, kws in enumerate(clause_kws_list):
        if satisfied.get(c_idx):
            continue
        available = [i for i in range(len(reqs_lower)) if i not in consumed_indices]
        picked = _select_minimal_split_cover(reqs_lower, kws, available)
        if picked is not None:
            consumed_indices.update(picked)
            satisfied[c_idx] = True

    # 3단계: 상충 조건이 requirements + uncertain_fields에 나뉘어 보존·경고된 경우 및 모호 매칭 검사
    missing_clauses: list[str] = []
    ambiguous_clauses: list[str] = []
    warning_kws = [str(kw).lower() for kw in expected.get("warning_keywords") or [] if str(kw).strip()]
    has_conflict_warning_expected = any(k in ("모순", "상충", "충돌") for k in warning_kws)

    for c_idx, clause in enumerate(clauses):
        if satisfied.get(c_idx):
            continue
        kws = clause_kws_list[c_idx]
        label = str(clause.get("label") or kws)
        is_conflict_clause = bool(expected.get("requires_warning")) and (
            bool(CONFLICT_CLAUSE_RE.search(label)) or has_conflict_warning_expected
        )
        if is_conflict_clause:
            conflict_warning_covers_all = any(
                CONFLICT_CLAUSE_RE.search(u) and all(kw in u for kw in kws)
                for u in uncertain_lower
            )
            if conflict_warning_covers_all:
                for r_idx, req_text in enumerate(reqs_lower):
                    if r_idx not in consumed_indices and any(kw in req_text for kw in kws):
                        consumed_indices.add(r_idx)
                satisfied[c_idx] = True
                continue

        # 미소비 항목이 일부 기여했으나(예: 동의어) 키워드가 타 소비 항목과 겹친 경우는 pass 대신 사람 검토
        has_unconsumed_partial = any(
            any(kw in reqs_lower[r_idx] for kw in kws)
            for r_idx in range(len(reqs_lower))
            if r_idx not in consumed_indices
        )
        if has_unconsumed_partial and kws and all(kw in joined_reqs for kw in kws):
            ambiguous_clauses.append(label)
        else:
            missing_clauses.append(label)

    if missing_clauses:
        return {
            "status": "fail",
            "reason": f"핵심 요구사항 누락: {', '.join(missing_clauses)}",
        }

    unmatched_extra = [
        actual_reqs[idx] for idx in range(len(reqs_lower)) if idx not in consumed_indices
    ]
    if ambiguous_clauses:
        return {
            "status": "needs_human_review",
            "reason": f"요구사항 대응 관계 불명확({', '.join(ambiguous_clauses)})으로 사람 검토 필요.",
        }
    if unmatched_extra:
        return {
            "status": "needs_human_review",
            "reason": f"핵심 조건은 충족하나 추가 추출 항목({len(unmatched_extra)}건)의 원문 근거 검토 필요.",
        }

    return {"status": "pass", "reason": "모든 기대 요구사항 조건이 포함되고 불필요한 추가가 없습니다."}


def _evaluate_warnings(
    expected: Mapping[str, Any],
    actual_uncertains: Sequence[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    is_multi_expected = bool(expected.get("is_multi_task"))
    requires_warning = bool(expected.get("requires_warning"))
    warning_kws = [str(kw).lower() for kw in expected.get("warning_keywords") or [] if str(kw).strip()]
    uncertain_texts = [str(u).strip() for u in actual_uncertains if str(u).strip()]
    joined_uncertain = " ".join(u.lower() for u in uncertain_texts)
    has_multi_warning = any(MULTI_TASK_WARNING_RE.search(u) for u in uncertain_texts)

    if is_multi_expected:
        if has_multi_warning:
            multi_res = {"status": "pass", "reason": "복수 과제 존재 경고가 uncertain_fields에 포함됨."}
        else:
            multi_res = {"status": "fail", "reason": "복수 과제 공지이나 복수 과제 경고가 누락되었습니다."}
    else:
        if has_multi_warning:
            multi_res = {"status": "fail", "reason": "단일 과제 공지에 복수 과제 오경고가 발생했습니다."}
        else:
            multi_res = {"status": "pass", "reason": "단일 과제에서 복수 과제 오탐 없음."}

    if requires_warning:
        if not uncertain_texts:
            warn_res = {"status": "fail", "reason": "경고가 필요한 사례이나 uncertain_fields가 비어 있습니다."}
        else:
            matched_kw = any(kw in joined_uncertain for kw in warning_kws) if warning_kws else True
            if not matched_kw:
                warn_res = {
                    "status": "fail",
                    "reason": f"경고 문구에 핵심 불확실 요소({warning_kws})가 반영되지 않았습니다.",
                }
            else:
                warn_res = {
                    "status": "needs_human_review",
                    "reason": "불확실성 경고 존재 및 핵심 키워드 확인됨(경고 문구 명확성 사람 검토 권장).",
                }
    else:
        if uncertain_texts:
            warn_res = {
                "status": "needs_human_review",
                "reason": f"명확한 단일 공지에 추가 경고({len(uncertain_texts)}건)가 기록되어 적절성 검토 필요.",
            }
        else:
            warn_res = {"status": "pass", "reason": "불필요한 경고 없이 uncertain_fields가 비어 있습니다."}

    return multi_res, warn_res


def _evaluate_cross_task_and_hallucination(
    expected: Mapping[str, Any],
    parsed_record: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    actual_date = parsed_record.get("due_date_only")
    actual_time = parsed_record.get("due_time")
    actual_reqs = list(parsed_record.get("requirements") or [])
    joined_reqs = " ".join(_norm(r) for r in actual_reqs)

    forbidden_dates = set(expected.get("forbidden_due_dates") or [])
    forbidden_times = set(expected.get("forbidden_due_times") or [])
    forbidden_kws = [str(kw).lower() for kw in expected.get("forbidden_requirement_keywords") or []]

    mixing_reasons: list[str] = []
    if expected.get("is_multi_task"):
        if actual_date and actual_date in forbidden_dates:
            mixing_reasons.append(f"다른 과제의 마감일({actual_date})이 혼합됨")
        if actual_time and actual_time in forbidden_times:
            mixing_reasons.append(f"다른 과제의 마감시간({actual_time})이 혼합됨")
        for kw in forbidden_kws:
            if kw and kw in joined_reqs:
                mixing_reasons.append(f"다른 과제의 조건({kw!r})이 요구사항에 혼합됨")
    cross_task_res = (
        {"status": "fail", "reason": "; ".join(mixing_reasons)}
        if mixing_reasons
        else {"status": "pass", "reason": "타 과제 정보 혼합 없음."}
    )

    hallucination_reasons: list[str] = []
    if expected.get("due_date") is None and actual_date is not None:
        hallucination_reasons.append(f"원문에 확정되지 않은 마감일({actual_date})을 임의 생성함")
    if expected.get("due_time") is None and actual_time is not None:
        hallucination_reasons.append(f"원문에 없는 마감시간({actual_time})을 임의 생성함")
    if actual_date and actual_date in forbidden_dates:
        hallucination_reasons.append(f"금지 날짜({actual_date})를 마감일로 오인·생성함")
    if actual_time and actual_time in forbidden_times:
        hallucination_reasons.append(f"금지 시간({actual_time})을 마감시간으로 생성함")
    for kw in forbidden_kws:
        if kw and kw in joined_reqs:
            hallucination_reasons.append(f"금지/원문 외 키워드({kw!r})가 요구사항에 포함됨")

    hallucination_res = (
        {"status": "fail", "reason": "; ".join(hallucination_reasons)}
        if hallucination_reasons
        else {"status": "pass", "reason": "금지 날짜·임의 시간·금지 요구사항 환각 미발견."}
    )
    return cross_task_res, hallucination_res


def _extract_usage_summary(bench_rec: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "input_tokens": bench_rec.get("input_tokens"),
        "output_tokens": bench_rec.get("output_tokens"),
        "thought_tokens": bench_rec.get("thought_tokens"),
        "total_tokens": bench_rec.get("total_tokens"),
        "status": bench_rec.get("token_usage_status") or "확인 불가",
    }


def evaluate_benchmark_record(
    case: Mapping[str, Any],
    bench_rec: Mapping[str, Any],
    *,
    model_name: str,
    api_key: Optional[str] = None,
) -> dict[str, Any]:
    """benchmark_model() 결과 레코드를 10개 정확도·환각·혼합·경고 기준으로 판정합니다 (원문·API 키 비노출)."""
    expected = case["expected"]
    schema_ok = bool(bench_rec.get("json_parsed")) and bool(bench_rec.get("validation_passed"))
    usage_info = _extract_usage_summary(bench_rec)
    duration_ms = bench_rec.get("duration_ms")
    api_success = bool(bench_rec.get("api_success"))

    if not api_success:
        err_cat = gemini_service.sanitize_error_message(
            str(bench_rec.get("error_category") or "알 수 없는 API 오류"),
            api_key,
        )
        exc_cls = bench_rec.get("exception_class")
        http_status = bench_rec.get("http_status")
        dimensions = {
            dim: {
                "status": "not_evaluated",
                "reason": f"API 호출 실패({err_cat})로 평가 불가",
            }
            for dim in EVALUATION_DIMENSIONS
        }
        return {
            "test_id": case["test_id"],
            "category": case["category"],
            "model": model_name,
            "api_success": False,
            "evaluated": False,
            "http_status": http_status,
            "duration_ms": duration_ms,
            "usage": usage_info,
            "schema_passed": None,
            "overall_status": "api_error",
            "human_review_items": [],
            "failed_dimensions": [],
            "dimensions": dimensions,
            "extracted": None,
            "warnings": [],
            "error": {
                "exception_class": exc_cls,
                "error_category": err_cat,
                "http_status": http_status,
            },
        }

    if not schema_ok:
        err_cat = gemini_service.sanitize_error_message(
            str(bench_rec.get("error_category") or "JSON/스키마 검증 실패"),
            api_key,
        )
        exc_cls = bench_rec.get("exception_class")
        http_status = bench_rec.get("http_status")
        dimensions = {
            dim: (
                {"status": "fail", "reason": f"JSON/스키마 후처리 검증 실패({err_cat})"}
                if dim == "schema_and_postprocess"
                else {"status": "not_evaluated", "reason": "JSON/스키마 검증 실패로 세부 항목 평가 불가"}
            )
            for dim in EVALUATION_DIMENSIONS
        }
        return {
            "test_id": case["test_id"],
            "category": case["category"],
            "model": model_name,
            "api_success": True,
            "evaluated": True,
            "http_status": http_status,
            "duration_ms": duration_ms,
            "usage": usage_info,
            "schema_passed": False,
            "overall_status": "fail",
            "human_review_items": [],
            "failed_dimensions": ["schema_and_postprocess"],
            "dimensions": dimensions,
            "extracted": None,
            "warnings": [],
            "error": {
                "exception_class": exc_cls,
                "error_category": err_cat,
                "http_status": http_status,
            },
        }

    due_date_ok = bench_rec.get("due_date_only") == expected.get("due_date")
    due_time_ok = bench_rec.get("due_time") == expected.get("due_time")

    uncertains = list(bench_rec.get("uncertain_fields") or [])
    multi_res, warn_res = _evaluate_warnings(expected, uncertains)
    cross_res, hallu_res = _evaluate_cross_task_and_hallucination(expected, bench_rec)

    dimensions = {
        "schema_and_postprocess": {"status": "pass", "reason": "JSON 파싱 및 서비스 후처리 검증 통과."},
        "title_extraction": _evaluate_title(expected, bench_rec.get("title")),
        "course_name_extraction": _evaluate_course_name(expected, bench_rec.get("course_name")),
        "due_date_accuracy": {
            "status": "pass" if due_date_ok else "fail",
            "reason": (
                "기대 마감 날짜와 일치합니다."
                if due_date_ok
                else f"마감 날짜 불일치(actual={bench_rec.get('due_date_only')!r}, expected={expected.get('due_date')!r})."
            ),
        },
        "due_time_accuracy": {
            "status": "pass" if due_time_ok else "fail",
            "reason": (
                "기대 마감 시간과 일치합니다."
                if due_time_ok
                else f"마감 시간 불일치(actual={bench_rec.get('due_time')!r}, expected={expected.get('due_time')!r})."
            ),
        },
        "requirements_completeness": _evaluate_requirements(
            expected,
            bench_rec.get("requirements") or [],
            uncertains,
        ),
        "multi_task_detection": multi_res,
        "cross_task_mixing": cross_res,
        "warning_appropriateness": warn_res,
        "hallucination_guard": hallu_res,
    }

    failed_dims = [dim for dim, info in dimensions.items() if info["status"] == "fail"]
    human_review_dims = [dim for dim, info in dimensions.items() if info["status"] == "needs_human_review"]

    if failed_dims:
        overall_status = "fail"
    elif human_review_dims:
        overall_status = "needs_human_review"
    else:
        overall_status = "pass"

    return {
        "test_id": case["test_id"],
        "category": case["category"],
        "model": model_name,
        "api_success": api_success,
        "evaluated": True,
        "http_status": bench_rec.get("http_status"),
        "duration_ms": duration_ms,
        "usage": usage_info,
        "schema_passed": True,
        "overall_status": overall_status,
        "human_review_items": human_review_dims,
        "failed_dimensions": failed_dims,
        "dimensions": dimensions,
        "extracted": {
            "title": bench_rec.get("title"),
            "course_name": bench_rec.get("course_name"),
            "due_date": bench_rec.get("due_date_only"),
            "due_time": bench_rec.get("due_time"),
            "requirements": list(bench_rec.get("requirements") or []),
            "uncertain_fields": uncertains,
        },
        "warnings": uncertains,
        "error": None,
    }


def evaluate_case(
    case: Mapping[str, Any],
    raw_model_payload: Any,
    *,
    model_name: str = gemini_service.DEFAULT_GEMINI_MODEL,
    reference_now: Optional[datetime] = None,
) -> dict[str, Any]:
    """단일 사례에 대해 benchmark_model 오프라인 경로 실행 후 10개 평가 기준으로 판정합니다."""
    mock_client = _build_offline_benchmark_client(raw_model_payload)
    bench_rec = benchmark_models.benchmark_model(
        model_name,
        client=mock_client,
        notice=case["raw_notice"],
        now=reference_now,
    )
    return evaluate_benchmark_record(case, bench_rec, model_name=model_name)


def _aggregate_report(
    *,
    mode: str,
    model_name: str,
    api_calls: int,
    case_results: Sequence[Mapping[str, Any]],
    delay_seconds: float = 0.0,
    fallback_enabled: bool = False,
) -> dict[str, Any]:
    total = len(case_results)
    passed_count = sum(1 for r in case_results if r["overall_status"] == "pass")
    review_count = sum(1 for r in case_results if r["overall_status"] == "needs_human_review")
    failed_count = sum(1 for r in case_results if r["overall_status"] == "fail")
    api_error_count = sum(1 for r in case_results if r["overall_status"] == "api_error")
    evaluated_count = sum(1 for r in case_results if r.get("evaluated", r["overall_status"] != "api_error"))
    api_succeeded = sum(1 for r in case_results if r.get("api_success"))
    api_failed = total - api_succeeded

    dimension_stats: dict[str, dict[str, int]] = {}
    for dim in EVALUATION_DIMENSIONS:
        dimension_stats[dim] = {
            "pass": sum(1 for r in case_results if r["dimensions"][dim]["status"] == "pass"),
            "needs_human_review": sum(
                1 for r in case_results if r["dimensions"][dim]["status"] == "needs_human_review"
            ),
            "fail": sum(1 for r in case_results if r["dimensions"][dim]["status"] == "fail"),
            "not_evaluated": sum(
                1 for r in case_results if r["dimensions"][dim]["status"] == "not_evaluated"
            ),
        }

    def _sum_tokens(field: str) -> Optional[int]:
        vals = [
            r["usage"][field]
            for r in case_results
            if isinstance(r.get("usage", {}).get(field), int)
        ]
        return sum(vals) if vals else None

    return {
        "mode": mode,
        "model": model_name,
        "fallback_enabled": fallback_enabled,
        "api_calls": api_calls,
        "api_succeeded": api_succeeded,
        "api_failed": api_failed,
        "evaluated_cases": evaluated_count,
        "not_evaluated_cases": api_error_count,
        "delay_seconds": delay_seconds,
        "total_cases": total,
        "selected_case_ids": [r["test_id"] for r in case_results],
        "overall_counts": {
            "pass": passed_count,
            "needs_human_review": review_count,
            "fail": failed_count,
            "api_error": api_error_count,
        },
        "usage_summary": {
            "input_tokens": _sum_tokens("input_tokens"),
            "output_tokens": _sum_tokens("output_tokens"),
            "thought_tokens": _sum_tokens("thought_tokens"),
            "total_tokens": _sum_tokens("total_tokens"),
        },
        "dimension_stats": dimension_stats,
        "results": list(case_results),
    }


def evaluate_dataset_offline(
    dataset: Mapping[str, Any],
    mock_responses: Mapping[str, Any],
    *,
    model_name: str = gemini_service.DEFAULT_GEMINI_MODEL,
    case_ids: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    """데이터셋(또는 선택된 부분 집합)을 오프라인 Mock 응답으로 평가합니다."""
    selected_cases = select_dataset_cases(dataset, case_ids=case_ids, limit=limit)
    ref_iso = dataset.get("reference_now_iso")
    ref_now = datetime.fromisoformat(ref_iso) if isinstance(ref_iso, str) and ref_iso else None

    case_results: list[dict[str, Any]] = []
    for case in selected_cases:
        test_id = case["test_id"]
        if test_id not in mock_responses:
            raise KeyError(f"Mock 응답에 {test_id}가 누락되었습니다.")
        case_results.append(
            evaluate_case(
                case,
                mock_responses[test_id],
                model_name=model_name,
                reference_now=ref_now,
            )
        )

    return _aggregate_report(
        mode="offline_mock",
        model_name=model_name,
        api_calls=0,
        case_results=case_results,
        delay_seconds=0.0,
        fallback_enabled=False,
    )


def resolve_live_runtime_config() -> tuple[str, str]:
    """실제 API 검증에 필요한 환경변수(GEMINI_API_KEY)와 운영 모델을 확인합니다 (키는 반환만, 미출력)."""
    api_key, configured_model = gemini_service.get_gemini_config()
    return api_key, configured_model


def evaluate_dataset_live(
    dataset: Mapping[str, Any],
    *,
    case_ids: Optional[Sequence[str]] = None,
    limit: Optional[int] = DEFAULT_LIVE_LIMIT,
    delay_seconds: float = DEFAULT_LIVE_DELAY_SECONDS,
    client: Optional[Any] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> dict[str, Any]:
    """선택된 사례를 실제 Gemini API(또는 주입된 클라이언트)로 1회씩 평가합니다.

    - 기본 운영 모델(`gemini-3.5-flash-lite`) 및 Fallback 비활성을 유지합니다.
    - `case_ids`·`limit`·`delay_seconds` 검증 및 환경변수 검증을 API 호출 전에 수행합니다.
    - 오류·타임아웃 발생 시 해당 사례 실패를 기록하고 나머지 선택 사례를 이어서 기록합니다.
    """
    if isinstance(delay_seconds, bool) or not isinstance(delay_seconds, (int, float)) or delay_seconds < 0:
        raise ValueError(f"--delay는 0 이상의 숫자여야 합니다: {delay_seconds!r}")

    selected_cases = select_dataset_cases(dataset, case_ids=case_ids, limit=limit)
    api_key, model_name = resolve_live_runtime_config()

    ref_iso = dataset.get("reference_now_iso")
    ref_now = datetime.fromisoformat(ref_iso) if isinstance(ref_iso, str) and ref_iso else None

    resolved_sleep = sleep_fn if sleep_fn is not None else time.sleep
    active_client = client if client is not None else gemini_service.get_gemini_client(api_key)
    case_results: list[dict[str, Any]] = []
    api_calls = 0

    for idx, case in enumerate(selected_cases):
        if idx > 0 and delay_seconds > 0:
            resolved_sleep(float(delay_seconds))
        api_calls += 1
        bench_rec = benchmark_models.benchmark_model(
            model_name,
            client=active_client,
            notice=case["raw_notice"],
            now=ref_now,
        )
        case_results.append(
            evaluate_benchmark_record(
                case,
                bench_rec,
                model_name=model_name,
                api_key=api_key,
            )
        )

    return _aggregate_report(
        mode="live_api",
        model_name=model_name,
        api_calls=api_calls,
        case_results=case_results,
        delay_seconds=float(delay_seconds),
        fallback_enabled=False,
    )


def save_report_json(report: Mapping[str, Any], output_path: Path) -> Path:
    """평가 결과 JSON을 지정 경로에 UTF-8로 저장합니다 (상위 디렉터리 자동 생성)."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def format_evaluation_summary(report: Mapping[str, Any]) -> str:
    """민감 정보(API 키·원본 공지) 없이 평가 요약 및 사례별 결과를 보기 좋게 포맷합니다."""
    counts = report["overall_counts"]
    usage = report.get("usage_summary") or {}
    in_tok = usage.get("input_tokens") if usage.get("input_tokens") is not None else "확인 불가"
    out_tok = usage.get("output_tokens") if usage.get("output_tokens") is not None else "확인 불가"
    tot_tok = usage.get("total_tokens") if usage.get("total_tokens") is not None else "확인 불가"
    mode_label = "live_api (실제 API)" if report["mode"] == "live_api" else report["mode"]

    lines = [
        f"모드: {mode_label} | 모델: {report['model']} | Fallback: {'활성' if report.get('fallback_enabled') else '비활성'} | 실제 API 호출: {report['api_calls']}회",
        (
            f"전체 {report['total_cases']}건 (API 성공={report.get('api_succeeded', 0)}, API 실패={report.get('api_failed', 0)}, "
            f"실제 평가 완료={report.get('evaluated_cases', 0)}, 평가 불가={report.get('not_evaluated_cases', counts.get('api_error', 0))}) -> "
            f"평가 통과={counts['pass']}건, "
            f"사람 검토 필요={counts['needs_human_review']}건, "
            f"실제 분석 실패={counts['fail']}건, "
            f"API 오류(평가 불가)={counts.get('api_error', 0)}건"
        ),
        f"토큰 사용량 합계: 입력={in_tok}, 출력={out_tok}, 총={tot_tok}",
        "",
        "[사례별 결과]",
    ]
    for item in report["results"]:
        review_str = ", ".join(item["human_review_items"]) if item["human_review_items"] else "-"
        fail_str = ", ".join(item["failed_dimensions"]) if item["failed_dimensions"] else "-"
        dur = f"{item['duration_ms']:.1f}ms" if isinstance(item.get("duration_ms"), (int, float)) else "-"
        err_info = item.get("error")
        err_suffix = (
            f" | 오류={err_info.get('error_category')}"
            if err_info
            else ""
        )
        lines.append(
            f"- {item['test_id']} ({item['category']}): "
            f"판정={item['overall_status']} | 소요={dur} | 실패={fail_str} | 사람검토={review_str}{err_suffix}"
        )
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TaskPilot AI 공지 분석 정확도 오프라인·실제 API 검증 도구",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="테스트 데이터셋 JSON 경로",
    )
    parser.add_argument(
        "--mock-file",
        type=Path,
        default=DEFAULT_MOCK_PATH,
        help="오프라인 고정 Mock 응답 JSON 경로",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="실제 API 호출 없이 고정 Mock 응답으로 오프라인 정확도 평가를 실행",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="데이터셋 스키마·필수 필드·중복 ID만 검증",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="실제 Gemini API 검증 모드 지정 (--confirm-live-api와 함께 지정해야 실행됨)",
    )
    parser.add_argument(
        "--confirm-live-api",
        action="store_true",
        help="실제 Gemini API 과금·사용량 발생을 명시적으로 승인 (--live와 함께 사용)",
    )
    parser.add_argument(
        "--case-ids",
        nargs="+",
        default=None,
        help="실행할 테스트 ID 목록 (예: --case-ids CASE-01 CASE-05 또는 CASE-01,CASE-05)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help=f"최대 실행 사례 수 (--live 기본값: {DEFAULT_LIVE_LIMIT}, --mock 기본값: 전체)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_LIVE_DELAY_SECONDS,
        help=f"실제 API 요청 간 대기 시간(초, 기본값: {DEFAULT_LIVE_DELAY_SECONDS})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="평가 결과 JSON을 저장할 파일 경로",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="요약 대신 JSON 결과 출력",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    # 1. 실행 모드 안전장치 검증 (API 호출 전 차단)
    if (args.live or args.confirm_live_api) and (args.mock or args.validate_only):
        print(
            "[차단] --live/--confirm-live-api와 --mock/--validate-only는 동시에 사용할 수 없습니다.",
            file=sys.stderr,
        )
        return 2

    if args.live and not args.confirm_live_api:
        print(
            "[차단] 실제 Gemini API를 호출하려면 --live와 --confirm-live-api를 모두 명시해야 합니다.",
            file=sys.stderr,
        )
        return 2

    if args.confirm_live_api and not args.live:
        print(
            "[차단] --confirm-live-api 단독 지정으로는 실행할 수 없습니다. --live 옵션을 함께 지정하세요.",
            file=sys.stderr,
        )
        return 2

    if not args.mock and not args.validate_only and not args.live:
        print(
            "[차단] 13단계-3A/3B 안전 정책상 기본 실행에서는 실제 Gemini API를 호출하지 않습니다. "
            "오프라인 검증은 --mock 또는 --validate-only를, 실제 API 검증은 --live --confirm-live-api를 모두 지정하세요.",
            file=sys.stderr,
        )
        return 2

    # 2. 데이터셋 및 선택 옵션 검증
    try:
        dataset = load_dataset(args.dataset)
        if args.validate_only:
            selected_cases = select_dataset_cases(dataset, case_ids=args.case_ids, limit=args.limit)
            print(f"데이터셋 검증 완료: {len(selected_cases)}건 (중복 ID 없음, 실제 API 호출 0회)")
            return 0

        if args.mock:
            mock_responses = load_mock_responses(args.mock_file)
            report = evaluate_dataset_offline(
                dataset,
                mock_responses,
                case_ids=args.case_ids,
                limit=args.limit,
            )
        else:
            # --live --confirm-live-api 경로: --case-ids 미지정·--limit 미지정 시 최소 호출(DEFAULT_LIVE_LIMIT) 적용
            effective_limit = (
                args.limit
                if args.limit is not None
                else (None if args.case_ids is not None else DEFAULT_LIVE_LIMIT)
            )
            report = evaluate_dataset_live(
                dataset,
                case_ids=args.case_ids,
                limit=effective_limit,
                delay_seconds=args.delay,
            )
    except ValueError as exc:
        print(f"[입력 오류] {exc}", file=sys.stderr)
        return 2
    except gemini_service.GeminiConfigError as exc:
        print(f"[설정 오류] {exc.message}", file=sys.stderr)
        return 1

    if args.output is not None:
        saved_path = save_report_json(report, args.output)
        if not args.json:
            print(f"결과 JSON 저장 완료: {saved_path}")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_evaluation_summary(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
