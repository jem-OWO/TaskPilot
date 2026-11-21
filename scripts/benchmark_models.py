"""Task Pilot Gemini 모델 호환성 및 응답 성능 비교 도구 (운영 서비스와 독립 실행).

주의:
- 기본 실행은 Gemini Developer API 공식 목록 및 google-genai 3.0.0에 등재된
  `gemini-3.8-flash`, `gemini-3.5-flash-lite` 2개 모델만 1회씩 호출합니다.
- `gemini-4-neon`, `gemini-4-hydrogen`은 SDK 3.0.0/로컬 공식 목록 미등재 및
  유료 과금(특히 `gemini-4-neon`은 Paid Tier 전용) 가능성이 있으므로
  `--include-gemini4`(또는 개별 플래그)와 `--confirm-paid`를 모두 명시한 경우에만 호출합니다.

실행 예시:
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --dry-run
  .venv\\Scripts\\python.exe scripts/benchmark_models.py
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --include-gemini4 --confirm-paid
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services import gemini_service  # noqa: E402

DEFAULT_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
)

EXPERIMENTAL_GEMINI4_MODELS: tuple[str, ...] = (
    "gemini-4-neon",
    "gemini-4-hydrogen",
)

ALL_CANDIDATE_MODELS: tuple[str, ...] = DEFAULT_MODELS + EXPERIMENTAL_GEMINI4_MODELS

MODEL_SPECS: dict[str, dict[str, Any]] = {
    "gemini-3.8-flash": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_support_label": "공식 지원 (SDK 3.0.0 등재)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-3.5-flash-lite": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_support_label": "공식 지원 (SDK 3.0.0 등재)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-4-neon": {
        "official_developer_api_doc": False,
        "sdk_3_0_literal": False,
        "paid_only": True,
        "default_support_label": "미검증 (SDK 3.0.0/공식 목록 미등재 · Paid 전용)",
        "billing_warning": "Free Tier 없음 (Paid Tier 유료 과금 필수) 및 현재 엔드포인트 미지원 가능성",
    },
    "gemini-4-hydrogen": {
        "official_developer_api_doc": False,
        "sdk_3_0_literal": False,
        "paid_only": False,
        "default_support_label": "미검증 (SDK 3.0.0/공식 목록 미등재)",
        "billing_warning": "계정 티어에 따른 유료 과금 가능성 및 현재 엔드포인트 미지원 가능성",
    },
}

SAMPLE_NOTICE = (
    "[프로그래밍 기초 과제]\n\n"
    "과제명: Python 기초 실습\n"
    "제출 기한: 2026년 12월 10일 23:59\n"
    "요구사항:\n"
    "- 반복문을 활용한 프로그램 작성\n"
    "- 소스 코드 제출\n"
    "- 실행 결과 스크린샷 첨부"
)


def select_models(
    *,
    include_gemini4: bool = False,
    include_neon: bool = False,
    include_hydrogen: bool = False,
    confirm_paid: bool = False,
) -> list[str]:
    """실행 옵션에 따라 호출 대상 모델 목록을 반환합니다.

    Gemini 4 모델은 별도 opt-in 플래그와 `--confirm-paid`가 모두 지정되지 않으면
    호출을 차단하거나 기본 모델 목록에서만 선택합니다.
    """
    wants_neon = include_gemini4 or include_neon
    wants_hydrogen = include_gemini4 or include_hydrogen

    if (wants_neon or wants_hydrogen) and not confirm_paid:
        requested = []
        if wants_neon:
            requested.append("gemini-4-neon")
        if wants_hydrogen:
            requested.append("gemini-4-hydrogen")
        raise ValueError(
            "Gemini 4 후보 모델("
            + ", ".join(requested)
            + ") 호출에는 유료 과금 및 미지원 가능성이 있습니다. "
            "실행을 진행하려면 --confirm-paid 옵션을 함께 지정해 주세요."
        )

    selected = list(DEFAULT_MODELS)
    if wants_neon:
        selected.append("gemini-4-neon")
    if wants_hydrogen:
        selected.append("gemini-4-hydrogen")
    return selected


def build_gemini4_warning_lines(models: Sequence[str]) -> list[str]:
    """선택된 모델 중 Gemini 4 후보에 대한 사전 안내 문구 목록을 생성합니다."""
    lines: list[str] = []
    for model_name in models:
        if model_name in EXPERIMENTAL_GEMINI4_MODELS:
            spec = MODEL_SPECS[model_name]
            lines.append(
                f"[주의] {model_name}: {spec['billing_warning']}"
            )
    return lines


def _format_due_summary(parsed: dict[str, Any]) -> Optional[str]:
    due_date = parsed.get("due_date")
    due_time = parsed.get("due_time")
    if due_date and due_time:
        return f"{due_date} {due_time}"
    if due_date:
        return str(due_date)
    return None


def _classify_support_from_error(model_name: str, http_status: Optional[int]) -> str:
    spec = MODEL_SPECS.get(model_name, {})
    is_official = bool(spec.get("official_developer_api_doc"))
    if http_status == 404:
        return "미지원 (HTTP 404)"
    if http_status == 403:
        return "권한/결제 필요 (HTTP 403)"
    if http_status == 400:
        return "요청/모델 미지원 가능 (HTTP 400)"
    if is_official:
        return "공식 지원 (일시 오류/지연)"
    return "미검증 (호출 실패)"


def build_skipped_record(model_name: str) -> dict[str, Any]:
    """호출하지 않은 모델(기본 실행 시 Gemini 4 등)의 미검증 결과 레코드를 생성합니다."""
    spec = MODEL_SPECS.get(model_name, {})
    return {
        "model": model_name,
        "called": False,
        "api_success": None,
        "http_status": None,
        "duration_ms": None,
        "json_parsed": None,
        "validation_passed": None,
        "title": None,
        "due_date": None,
        "requirements": [],
        "exception_class": None,
        "error_category": "호출 생략(기본 제외)",
        "support_status": spec.get("default_support_label", "미검증"),
        "verification_status": "미검증",
    }


def benchmark_model(
    model_name: str,
    *,
    client: Optional[Any] = None,
    notice: str = SAMPLE_NOTICE,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """지정된 모델 1개에 대해 운영 서비스와 동일한 프롬프트·스키마·검증 로직으로 1회 호출합니다."""
    validated_notice = gemini_service.validate_notice_input(notice)
    system_instruction = gemini_service.build_system_instruction(now)
    analysis_input = gemini_service.build_analysis_input(validated_notice)
    response_format = gemini_service.build_response_format()

    # 운영 설정(GEMINI_MODEL)은 건드리지 않고 client만 안전하게 준비
    active_client = client if client is not None else gemini_service.get_gemini_client()

    start_mono = time.monotonic()
    try:
        interaction = active_client.interactions.create(
            model=model_name,
            input=analysis_input,
            system_instruction=system_instruction,
            response_format=response_format,
            timeout=gemini_service.GEMINI_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        duration_ms = round((time.monotonic() - start_mono) * 1000, 1)
        http_status = gemini_service._extract_http_status(exc)
        return {
            "model": model_name,
            "called": True,
            "api_success": False,
            "http_status": http_status,
            "duration_ms": duration_ms,
            "json_parsed": False,
            "validation_passed": False,
            "title": None,
            "due_date": None,
            "requirements": [],
            "exception_class": exc.__class__.__name__,
            "error_category": gemini_service.classify_gemini_error(exc, http_status),
            "support_status": _classify_support_from_error(model_name, http_status),
            "verification_status": "검증 실패",
        }

    duration_ms = round((time.monotonic() - start_mono) * 1000, 1)
    response_text = gemini_service._extract_interaction_text(interaction)

    try:
        parsed = gemini_service.parse_and_validate_result(response_text)
    except gemini_service.GeminiResponseError as exc:
        json_ok = bool(response_text.strip()) and not isinstance(
            exc.__cause__, json.JSONDecodeError
        )
        return {
            "model": model_name,
            "called": True,
            "api_success": True,
            "http_status": 200,
            "duration_ms": duration_ms,
            "json_parsed": json_ok,
            "validation_passed": False,
            "title": None,
            "due_date": None,
            "requirements": [],
            "exception_class": exc.__class__.__name__,
            "error_category": "JSON 파싱 실패" if not json_ok else "스키마 검증 실패",
            "support_status": "호출 성공(출력 스키마 불일치)",
            "verification_status": "검증 실패",
        }

    return {
        "model": model_name,
        "called": True,
        "api_success": True,
        "http_status": 200,
        "duration_ms": duration_ms,
        "json_parsed": True,
        "validation_passed": True,
        "title": parsed.get("title"),
        "due_date": _format_due_summary(parsed),
        "requirements": list(parsed.get("requirements") or []),
        "exception_class": None,
        "error_category": None,
        "support_status": "지원 확인(200)",
        "verification_status": "검증 완료",
    }


def run_benchmark(
    *,
    models: Optional[Sequence[str]] = None,
    client: Optional[Any] = None,
    notice: str = SAMPLE_NOTICE,
    now: Optional[datetime] = None,
    include_unselected_placeholders: bool = True,
) -> list[dict[str, Any]]:
    """선택된 모델들을 순차로 각 1회씩 호출하고 결과를 반환합니다 (모델 간 자동 폴백 재시도 없음)."""
    target_models = list(models) if models is not None else list(DEFAULT_MODELS)
    shared_client = client
    if shared_client is None and target_models:
        shared_client = gemini_service.get_gemini_client()

    results: list[dict[str, Any]] = []
    called_set: set[str] = set()
    for model_name in target_models:
        called_set.add(model_name)
        results.append(
            benchmark_model(
                model_name,
                client=shared_client,
                notice=notice,
                now=now,
            )
        )

    if include_unselected_placeholders:
        for candidate in ALL_CANDIDATE_MODELS:
            if candidate not in called_set:
                results.append(build_skipped_record(candidate))

    return results


def _bool_mark(val: Optional[bool]) -> str:
    if val is True:
        return "성공"
    if val is False:
        return "실패"
    return "-"


def format_results_table(results: Sequence[dict[str, Any]]) -> str:
    """민감 정보 없이 모델별 비교 결과를 읽기 쉬운 표 문자열로 포맷합니다."""
    headers = [
        "모델 ID",
        "검증 상태",
        "API",
        "HTTP",
        "소요(ms)",
        "JSON",
        "스키마검증",
        "추출 제목",
        "추출 마감일",
        "요구사항 수",
        "예외/분류",
        "지원 여부",
    ]
    rows: list[list[str]] = []
    for r in results:
        err_parts = [p for p in (r.get("exception_class"), r.get("error_category")) if p]
        err_str = " / ".join(err_parts) if err_parts else "-"
        reqs = r.get("requirements") or []
        req_count = str(len(reqs)) if r.get("called") else "-"
        rows.append([
            str(r.get("model") or "-"),
            str(r.get("verification_status") or "-"),
            _bool_mark(r.get("api_success")),
            str(r["http_status"]) if r.get("http_status") is not None else "-",
            f"{r['duration_ms']:.1f}" if isinstance(r.get("duration_ms"), (int, float)) else "-",
            _bool_mark(r.get("json_parsed")),
            _bool_mark(r.get("validation_passed")),
            str(r.get("title") or "-"),
            str(r.get("due_date") or "-"),
            req_count,
            err_str,
            str(r.get("support_status") or "-"),
        ])

    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            if len(cell) > widths[idx]:
                widths[idx] = len(cell)

    def _fmt_row(cols: Sequence[str]) -> str:
        return "| " + " | ".join(col.ljust(widths[i]) for i, col in enumerate(cols)) + " |"

    sep = "|-" + "-|-".join("-" * w for w in widths) + "-|"
    lines = [_fmt_row(headers), sep]
    for row in rows:
        lines.append(_fmt_row(row))
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TaskPilot Gemini 후보 모델 호환성 및 응답 시간 비교 도구",
    )
    parser.add_argument(
        "--include-gemini4",
        action="store_true",
        help="gemini-4-neon 및 gemini-4-hydrogen을 테스트 대상에 포함 (--confirm-paid 필수)",
    )
    parser.add_argument(
        "--include-neon",
        action="store_true",
        help="gemini-4-neon을 테스트 대상에 포함 (--confirm-paid 필수, Paid 전용)",
    )
    parser.add_argument(
        "--include-hydrogen",
        action="store_true",
        help="gemini-4-hydrogen을 테스트 대상에 포함 (--confirm-paid 필수)",
    )
    parser.add_argument(
        "--confirm-paid",
        action="store_true",
        help="Gemini 4 모델의 유료 과금 가능성과 미지원 위험을 확인하고 호출을 승인",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="실제 API를 호출하지 않고 선택된 모델 및 안전 경고만 출력",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="표 출력 대신 민감 정보가 제거된 JSON 요약 출력",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        selected = select_models(
            include_gemini4=args.include_gemini4,
            include_neon=args.include_neon,
            include_hydrogen=args.include_hydrogen,
            confirm_paid=args.confirm_paid,
        )
    except ValueError as exc:
        print(f"[차단] {exc}", file=sys.stderr)
        return 2

    warnings = build_gemini4_warning_lines(selected)
    for line in warnings:
        print(line, file=sys.stderr)

    if args.dry_run:
        rows = [
            {
                **build_skipped_record(m),
                "error_category": "dry-run(미호출)",
            }
            for m in ALL_CANDIDATE_MODELS
        ]
        print("선택된 호출 대상:", ", ".join(selected))
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(format_results_table(rows))
        return 0

    try:
        results = run_benchmark(models=selected)
    except gemini_service.GeminiConfigError as exc:
        print(f"[설정 오류] {exc.message}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(format_results_table(results))
        print("\n[추출된 요구사항 상세]")
        for item in results:
            if item.get("called") and item.get("validation_passed"):
                print(f"- {item['model']}: {item['requirements']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
