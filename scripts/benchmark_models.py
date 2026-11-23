"""Task Pilot Gemini 모델 호환성 및 응답 성능 비교 도구 (운영 서비스와 독립 실행).

주의:
- 기본 실행은 Gemini Developer API 공식 목록 및 google-genai 3.0.0에 등재된
  `gemini-3.8-flash`, `gemini-3.5-flash-lite` 2개 모델만 1회씩 호출합니다.
- Fallback 후보인 `gemini-3.6-flash`는 `--models gemini-3.6-flash` 또는
  `--include-3-6-flash`로 명시 지정 시 각 1회 호출 대상에 포함됩니다.
- `gemini-4-neon`, `gemini-4-hydrogen`은 SDK 3.0.0/로컬 공식 목록 미등재 및
  유료 과금(특히 `gemini-4-neon`은 Paid Tier 전용) 가능성이 있으므로
  `--include-gemini4`(또는 개별 플래그 / `--models` 직접 지정)와 `--confirm-paid`를
  모두 명시한 경우에만 호출합니다.

실행 예시:
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --dry-run
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --models gemini-3.6-flash --dry-run
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --models gemini-3.6-flash --thinking-level minimal --dry-run
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --models gemini-3.5-flash-lite gemini-3.6-flash --dry-run
  .venv\\Scripts\\python.exe scripts/benchmark_models.py --include-3-6-flash --dry-run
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

OPTIONAL_CANDIDATE_MODELS: tuple[str, ...] = (
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
)

EXPERIMENTAL_GEMINI4_MODELS: tuple[str, ...] = (
    "gemini-4-neon",
    "gemini-4-hydrogen",
)

ALL_CANDIDATE_MODELS: tuple[str, ...] = DEFAULT_MODELS + EXPERIMENTAL_GEMINI4_MODELS
ALL_SUPPORTED_MODELS: tuple[str, ...] = (
    DEFAULT_MODELS + OPTIONAL_CANDIDATE_MODELS + EXPERIMENTAL_GEMINI4_MODELS
)
THINKING_LEVEL_CHOICES: tuple[str, ...] = ("minimal", "low", "medium", "high")

MODEL_SPECS: dict[str, dict[str, Any]] = {
    "gemini-3.8-flash": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_thinking_level": "medium",
        "supported_thinking_levels": ("low", "medium", "high"),
        "default_support_label": "공식 지원 (SDK 3.0.0 등재)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-3.5-flash-lite": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_thinking_level": "minimal",
        "supported_thinking_levels": ("minimal", "low", "medium", "high"),
        "default_support_label": "공식 지원 (SDK 3.0.0 등재)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-3.6-flash": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_thinking_level": "medium",
        "supported_thinking_levels": ("minimal", "low", "medium", "high"),
        "default_support_label": "공식 지원 (SDK 3.0.0 등재 · 선택 검증)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-3.1-flash-lite": {
        "official_developer_api_doc": True,
        "sdk_3_0_literal": True,
        "paid_only": False,
        "default_thinking_level": "minimal",
        "supported_thinking_levels": ("minimal", "low", "medium", "high"),
        "default_support_label": "공식 지원 (SDK 3.0.0 등재 · 선택 검증)",
        "billing_warning": "Free Tier 지원 (Paid 프로젝트 키 연결 시 과금)",
    },
    "gemini-4-neon": {
        "official_developer_api_doc": False,
        "sdk_3_0_literal": False,
        "paid_only": True,
        "default_thinking_level": None,
        "supported_thinking_levels": None,
        "default_support_label": "미검증 (SDK 3.0.0/공식 목록 미등재 · Paid 전용)",
        "billing_warning": "Free Tier 없음 (Paid Tier 유료 과금 필수) 및 현재 엔드포인트 미지원 가능성",
    },
    "gemini-4-hydrogen": {
        "official_developer_api_doc": False,
        "sdk_3_0_literal": False,
        "paid_only": False,
        "default_thinking_level": None,
        "supported_thinking_levels": None,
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


def validate_thinking_level(
    models: Sequence[str],
    thinking_level: Optional[str],
) -> Optional[str]:
    """선택된 모델들이 지정된 thinking_level을 지원하는지 검증합니다."""
    if thinking_level is None:
        return None
    normalized = str(thinking_level).strip().lower()
    if normalized not in THINKING_LEVEL_CHOICES:
        allowed = ", ".join(THINKING_LEVEL_CHOICES)
        raise ValueError(
            f"지원되지 않는 Thinking 수준입니다: {thinking_level} (허용: {allowed})"
        )

    for model_name in models:
        spec = MODEL_SPECS.get(model_name, {})
        supported = spec.get("supported_thinking_levels")
        if supported is None:
            raise ValueError(
                f"{model_name} 모델은 Thinking 지원 수준이 확인되지 않아 "
                f"--thinking-level={normalized} 옵션을 사용할 수 없습니다."
            )
        if normalized not in supported:
            raise ValueError(
                f"{model_name} 모델은 thinking_level='{normalized}'을(를) 지원하지 않습니다. "
                f"(지원 수준: {', '.join(supported)})"
            )
    return normalized


def select_models(
    *,
    models: Optional[Sequence[str]] = None,
    include_3_6_flash: bool = False,
    include_gemini4: bool = False,
    include_neon: bool = False,
    include_hydrogen: bool = False,
    confirm_paid: bool = False,
    thinking_level: Optional[str] = None,
) -> list[str]:
    """실행 옵션에 따라 호출 대상 모델 목록을 반환합니다.

    - `models`를 생략하면 기존 `DEFAULT_MODELS`를 사용합니다.
    - `models` 또는 `--include-3-6-flash`로 `gemini-3.6-flash`를 선택할 수 있으며,
      중복 모델은 순서를 유지한 채 1회로 정리합니다.
    - Gemini 4 모델은 `--confirm-paid`가 함께 지정되지 않으면 호출을 차단합니다.
    - `thinking_level`이 지정된 경우 선택된 모든 모델의 지원 여부를 사전 검증합니다.
    """
    wants_neon = include_gemini4 or include_neon
    wants_hydrogen = include_gemini4 or include_hydrogen

    if models is not None:
        selected: list[str] = []
        for raw_entry in models:
            for token in str(raw_entry).split(","):
                name = token.strip()
                if not name:
                    continue
                if name not in MODEL_SPECS:
                    supported = ", ".join(ALL_SUPPORTED_MODELS)
                    raise ValueError(
                        f"지원되지 않는 벤치마크 모델입니다: {name} (지원 모델: {supported})"
                    )
                if name not in selected:
                    selected.append(name)
        if not selected:
            raise ValueError("최소 1개 이상의 유효한 모델 ID를 지정해 주세요.")
    else:
        selected = list(DEFAULT_MODELS)

    if include_3_6_flash and "gemini-3.6-flash" not in selected:
        selected.append("gemini-3.6-flash")
    if wants_neon and "gemini-4-neon" not in selected:
        selected.append("gemini-4-neon")
    if wants_hydrogen and "gemini-4-hydrogen" not in selected:
        selected.append("gemini-4-hydrogen")

    requested_gemini4 = [m for m in selected if m in EXPERIMENTAL_GEMINI4_MODELS]
    if requested_gemini4 and not confirm_paid:
        raise ValueError(
            "Gemini 4 후보 모델("
            + ", ".join(requested_gemini4)
            + ") 호출에는 유료 과금 및 미지원 가능성이 있습니다. "
            "실행을 진행하려면 --confirm-paid 옵션을 함께 지정해 주세요."
        )

    validate_thinking_level(selected, thinking_level)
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


def _format_token_cell(value: Any, *, called: bool) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return "확인 불가" if called else "-"


def _extract_usage_tokens(interaction: Any) -> dict[str, Optional[int]]:
    """SDK Interaction.usage에서 실제 정수형 토큰 사용량만 안전하게 추출합니다 (추정·계산 없음)."""
    empty: dict[str, Optional[int]] = {
        "input_tokens": None,
        "output_tokens": None,
        "thought_tokens": None,
        "total_tokens": None,
    }
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return empty

    def _read_int(field_name: str) -> Optional[int]:
        val = (
            usage.get(field_name)
            if isinstance(usage, dict)
            else getattr(usage, field_name, None)
        )
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            return val
        return None

    return {
        "input_tokens": _read_int("total_input_tokens"),
        "output_tokens": _read_int("total_output_tokens"),
        "thought_tokens": _read_int("total_thought_tokens"),
        "total_tokens": _read_int("total_tokens"),
    }


def _empty_result_record(
    model_name: str,
    *,
    called: bool,
    thinking_level: str,
    will_call: Optional[bool] = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "model": model_name,
        "called": called,
        "thinking_level": thinking_level,
        "api_success": None,
        "http_status": None,
        "response_received": None,
        "duration_ms": None,
        "json_parsed": None,
        "validation_passed": None,
        "input_tokens": None,
        "output_tokens": None,
        "thought_tokens": None,
        "total_tokens": None,
        "token_usage_status": "확인 불가" if called else None,
        "title": None,
        "course_name": None,
        "due_date": None,
        "due_date_only": None,
        "due_time": None,
        "requirements": [],
        "uncertain_fields": [],
        "exception_class": None,
        "error_category": None,
        "support_status": "미검증",
        "verification_status": "미검증",
    }
    if will_call is not None:
        record["will_call"] = will_call
    return record


def build_skipped_record(
    model_name: str,
    *,
    thinking_level: Optional[str] = None,
    scheduled: bool = False,
) -> dict[str, Any]:
    """호출하지 않은 모델(기본 실행 시 Gemini 4 등) 또는 dry-run 대상의 레코드를 생성합니다."""
    spec = MODEL_SPECS.get(model_name, {})
    if scheduled:
        thinking_display = thinking_level if thinking_level is not None else "기본값 사용"
    else:
        thinking_display = "-"
    record = _empty_result_record(
        model_name,
        called=False,
        thinking_level=thinking_display,
        will_call=scheduled,
    )
    record["error_category"] = "호출 생략(기본 제외)"
    record["support_status"] = spec.get("default_support_label", "미검증")
    return record


def benchmark_model(
    model_name: str,
    *,
    client: Optional[Any] = None,
    notice: str = SAMPLE_NOTICE,
    now: Optional[datetime] = None,
    thinking_level: Optional[str] = None,
) -> dict[str, Any]:
    """지정된 모델 1개에 대해 운영 서비스와 동일한 프롬프트·스키마·검증 로직으로 1회 호출합니다."""
    normalized_thinking = validate_thinking_level([model_name], thinking_level)
    thinking_display = normalized_thinking if normalized_thinking is not None else "기본값 사용"

    validated_notice = gemini_service.validate_notice_input(notice)
    system_instruction = gemini_service.build_system_instruction(now)
    analysis_input = gemini_service.build_analysis_input(validated_notice)
    response_format = gemini_service.build_response_format()

    # 운영 설정(GEMINI_MODEL)은 건드리지 않고 client만 안전하게 준비.
    # SDK 내부 재시도는 명시적으로 끈다(max_attempts=1): 켜져 있으면 503/429 재시도와 Retry-After 대기가
    # `duration_ms`에 섞여 단일 호출의 실제 지연·실패를 측정할 수 없다(기존 파일럿 로그의 30초 초과 성공 사례 참고).
    # 이 스크립트는 운영 서비스의 재시도·Deadline 정책 없이 "모델 1회 호출"만 측정하는 원시 측정 경로이며,
    # 호출별 timeout은 스칼라 값이므로 응답이 조금씩 도착하면 전체 시간이 이를 넘을 수 있다.
    active_client = client if client is not None else gemini_service.get_gemini_client(max_attempts=1)

    create_kwargs: dict[str, Any] = {
        "model": model_name,
        "input": analysis_input,
        "system_instruction": system_instruction,
        "response_format": response_format,
        "timeout": gemini_service.GEMINI_TIMEOUT_SECONDS,
    }
    if normalized_thinking is not None:
        create_kwargs["generation_config"] = {"thinking_level": normalized_thinking}

    start_mono = time.monotonic()
    try:
        interaction = active_client.interactions.create(**create_kwargs)
    except Exception as exc:
        duration_ms = round((time.monotonic() - start_mono) * 1000, 1)
        http_status = gemini_service._extract_http_status(exc)
        record = _empty_result_record(
            model_name,
            called=True,
            thinking_level=thinking_display,
        )
        record.update({
            "api_success": False,
            "http_status": http_status,
            "response_received": False,
            "duration_ms": duration_ms,
            "json_parsed": False,
            "validation_passed": False,
            "exception_class": exc.__class__.__name__,
            "error_category": gemini_service.classify_gemini_error(exc, http_status),
            "support_status": _classify_support_from_error(model_name, http_status),
            "verification_status": "검증 실패",
        })
        return record

    duration_ms = round((time.monotonic() - start_mono) * 1000, 1)
    usage_tokens = _extract_usage_tokens(interaction)
    has_usage = any(usage_tokens[k] is not None for k in ("input_tokens", "output_tokens", "total_tokens"))
    response_text = gemini_service._extract_interaction_text(interaction)

    try:
        parsed = gemini_service.parse_and_validate_result(response_text)
    except gemini_service.GeminiResponseError as exc:
        json_ok = bool(response_text.strip()) and not isinstance(
            exc.__cause__, json.JSONDecodeError
        )
        record = _empty_result_record(
            model_name,
            called=True,
            thinking_level=thinking_display,
        )
        record.update({
            **usage_tokens,
            "token_usage_status": "확인됨" if has_usage else "확인 불가",
            "api_success": True,
            "http_status": 200,
            "response_received": bool(response_text.strip()),
            "duration_ms": duration_ms,
            "json_parsed": json_ok,
            "validation_passed": False,
            "exception_class": exc.__class__.__name__,
            "error_category": "JSON 파싱 실패" if not json_ok else "스키마 검증 실패",
            "support_status": "호출 성공(출력 스키마 불일치)",
            "verification_status": "검증 실패",
        })
        return record

    record = _empty_result_record(
        model_name,
        called=True,
        thinking_level=thinking_display,
    )
    record.update({
        **usage_tokens,
        "token_usage_status": "확인됨" if has_usage else "확인 불가",
        "api_success": True,
        "http_status": 200,
        "response_received": True,
        "duration_ms": duration_ms,
        "json_parsed": True,
        "validation_passed": True,
        "title": parsed.get("title"),
        "course_name": parsed.get("course_name"),
        "due_date": _format_due_summary(parsed),
        "due_date_only": parsed.get("due_date"),
        "due_time": parsed.get("due_time"),
        "requirements": list(parsed.get("requirements") or []),
        "uncertain_fields": list(parsed.get("uncertain_fields") or []),
        "support_status": "지원 확인(200)",
        "verification_status": "검증 완료",
    })
    return record


def run_benchmark(
    *,
    models: Optional[Sequence[str]] = None,
    client: Optional[Any] = None,
    notice: str = SAMPLE_NOTICE,
    now: Optional[datetime] = None,
    include_unselected_placeholders: bool = True,
    thinking_level: Optional[str] = None,
) -> list[dict[str, Any]]:
    """선택된 모델들을 순차로 각 1회씩 호출하고 결과를 반환합니다 (모델 간 자동 폴백 재시도 없음)."""
    target_models = list(
        dict.fromkeys(models if models is not None else DEFAULT_MODELS)
    )
    normalized_thinking = validate_thinking_level(target_models, thinking_level)
    shared_client = client
    if shared_client is None and target_models:
        shared_client = gemini_service.get_gemini_client(max_attempts=1)  # 재시도 혼입 방지(위 주석 참고)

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
                thinking_level=normalized_thinking,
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


def _received_mark(val: Optional[bool]) -> str:
    if val is True:
        return "수신"
    if val is False:
        return "미수신"
    return "-"


def format_results_table(results: Sequence[dict[str, Any]]) -> str:
    """민감 정보 없이 모델별 비교 결과를 읽기 쉬운 표 문자열로 포맷합니다."""
    headers = [
        "모델 ID",
        "검증 상태",
        "Thinking",
        "API",
        "HTTP",
        "본문수신",
        "소요(ms)",
        "JSON",
        "스키마검증",
        "추출 제목",
        "추출 과목명",
        "추출 마감일",
        "마감시간",
        "요구사항 수",
        "불확실 수",
        "입력토큰",
        "출력토큰",
        "총토큰",
        "예외/분류",
        "지원 여부",
    ]
    rows: list[list[str]] = []
    for r in results:
        called = bool(r.get("called"))
        validated = bool(r.get("validation_passed"))
        err_parts = [p for p in (r.get("exception_class"), r.get("error_category")) if p]
        err_str = " / ".join(err_parts) if err_parts else "-"
        reqs = r.get("requirements") or []
        uncertains = r.get("uncertain_fields") or []
        req_count = str(len(reqs)) if called else "-"
        uncertain_count = str(len(uncertains)) if validated else "-"
        course_display = (
            (r.get("course_name") or "null") if validated else "-"
        )
        time_display = (
            (r.get("due_time") or "null") if validated else "-"
        )
        rows.append([
            str(r.get("model") or "-"),
            str(r.get("verification_status") or "-"),
            str(r.get("thinking_level") or "-"),
            _bool_mark(r.get("api_success")),
            str(r["http_status"]) if r.get("http_status") is not None else "-",
            _received_mark(r.get("response_received")),
            f"{r['duration_ms']:.1f}" if isinstance(r.get("duration_ms"), (int, float)) else "-",
            _bool_mark(r.get("json_parsed")),
            _bool_mark(r.get("validation_passed")),
            str(r.get("title") or "-"),
            course_display,
            str(r.get("due_date") or "-"),
            time_display,
            req_count,
            uncertain_count,
            _format_token_cell(r.get("input_tokens"), called=called),
            _format_token_cell(r.get("output_tokens"), called=called),
            _format_token_cell(r.get("total_tokens"), called=called),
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


def format_results_details(results: Sequence[dict[str, Any]]) -> str:
    """호출된 모델별 과제 추출 정보, 토큰 사용량, 실패 시 미수신 정보를 상세 포맷합니다."""
    lines: list[str] = []
    for item in results:
        if not item.get("called"):
            continue
        model = item.get("model")
        in_tok = _format_token_cell(item.get("input_tokens"), called=True)
        out_tok = _format_token_cell(item.get("output_tokens"), called=True)
        tot_tok = _format_token_cell(item.get("total_tokens"), called=True)
        token_line = f"입력={in_tok}, 출력={out_tok}, 총={tot_tok}"

        if item.get("validation_passed"):
            reqs = list(item.get("requirements") or [])
            uncertains = list(item.get("uncertain_fields") or [])
            due_date_val = item.get("due_date_only") or "null"
            due_time_val = item.get("due_time") or "null"
            course_val = item.get("course_name") or "null"
            lines.append(f"- {model} [검증 완료]:")
            lines.append(f"  - 과제명(title): {item.get('title')}")
            lines.append(f"  - 과목명(course_name): {course_val}")
            lines.append(f"  - 마감일(due_date): {due_date_val} / 마감시간(due_time): {due_time_val}")
            lines.append(f"  - 요구사항(requirements, {len(reqs)}개): {reqs}")
            lines.append(f"  - 불확실 필드(uncertain_fields, {len(uncertains)}개): {uncertains}")
            lines.append(f"  - 토큰 사용량: {token_line}")
        else:
            http_val = item.get("http_status") if item.get("http_status") is not None else "없음"
            recv_val = (
                "수신 (파싱/스키마 검증 실패)"
                if item.get("response_received")
                else "미수신"
            )
            lines.append(f"- {model} [검증 실패]:")
            lines.append(f"  - 예외 클래스: {item.get('exception_class') or '-'}")
            lines.append(f"  - 오류 분류: {item.get('error_category') or '-'}")
            lines.append(f"  - HTTP 상태 코드: {http_val}")
            lines.append(f"  - 응답 본문 수신 여부: {recv_val}")
            lines.append("  - 추출 결과: 평가 불가 (호출/검증 실패)")
            lines.append(f"  - 토큰 사용량: {token_line}")
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="TaskPilot Gemini 후보 모델 호환성 및 응답 시간 비교 도구",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help=(
            "호출할 모델 ID를 명시적으로 지정 "
            "(예: --models gemini-3.6-flash 또는 --models gemini-3.5-flash-lite gemini-3.6-flash)"
        ),
    )
    parser.add_argument(
        "--include-3-6-flash",
        action="store_true",
        help="기본 모델 목록에 gemini-3.6-flash 후보를 추가로 포함",
    )
    parser.add_argument(
        "--thinking-level",
        choices=THINKING_LEVEL_CHOICES,
        default=None,
        help="벤치마크 전용 Thinking 수준 (미지정 시 모델 기본값 사용, generation_config 미전달)",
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
            models=args.models,
            include_3_6_flash=args.include_3_6_flash,
            include_gemini4=args.include_gemini4,
            include_neon=args.include_neon,
            include_hydrogen=args.include_hydrogen,
            confirm_paid=args.confirm_paid,
            thinking_level=args.thinking_level,
        )
    except ValueError as exc:
        print(f"[차단] {exc}", file=sys.stderr)
        return 2

    warnings = build_gemini4_warning_lines(selected)
    for line in warnings:
        print(line, file=sys.stderr)

    if args.dry_run:
        display_models = list(
            dict.fromkeys(list(selected) + list(ALL_CANDIDATE_MODELS))
        )
        selected_set = set(selected)
        rows = [
            {
                **build_skipped_record(
                    m,
                    thinking_level=args.thinking_level,
                    scheduled=(m in selected_set),
                ),
                "error_category": (
                    "dry-run(호출 예정)" if m in selected_set else "dry-run(미선택)"
                ),
            }
            for m in display_models
        ]
        print("선택된 호출 대상:", ", ".join(selected))
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            thinking_summary = (
                args.thinking_level if args.thinking_level is not None else "기본값 사용"
            )
            print(f"Thinking 설정: {thinking_summary} | 실제 API 호출: 없음 (dry-run)")
            print(format_results_table(rows))
        return 0

    try:
        results = run_benchmark(
            models=selected,
            thinking_level=args.thinking_level,
        )
    except gemini_service.GeminiConfigError as exc:
        print(f"[설정 오류] {exc.message}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(format_results_table(results))
        details = format_results_details(results)
        if details:
            print("\n[모델별 상세 결과]")
            print(details)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
