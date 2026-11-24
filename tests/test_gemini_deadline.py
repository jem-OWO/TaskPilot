"""서비스 계층 Deadline·재시도·Fallback·클라이언트 수명주기 테스트.

- 정책 순수 로직: 가짜 클라이언트/가짜 시계 (빠름)
- Deadline·연결 종료·리소스 정리: **실제 SDK + 로컬 소켓 mock 서버** (실제 Gemini API 호출 없음)
  실시간 대기를 줄이기 위해 시간 상수를 작은 값으로 패치합니다(예산 3초, 개별 호출 1.5초 등).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import gc
import json
import logging
import os
from pathlib import Path
import re
import socket
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import warnings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import httpx2  # noqa: E402
from google import genai  # noqa: E402

from services import gemini_service as gs  # noqa: E402
from tests.gemini_local_server import LocalGeminiServer  # noqa: E402
from tests.support import (  # noqa: E402
    IsolatedDbTestCase,
    app_module,
    fake_async_client,
    fake_async_stream,
)

FAKE_KEY = "AIzaFAKEFAKEFAKEFAKE0123456"
SAMPLE = {
    "title": "다익스트라 구현",
    "course_name": "알고리즘",
    "due_date": "2026-11-25",
    "due_time": "23:59",
    "requirements": ["C++ 소스 제출"],
    "uncertain_fields": [],
}
SAMPLE_TEXT = json.dumps(SAMPLE, ensure_ascii=False)
BASE_ENV = {"GEMINI_API_KEY": FAKE_KEY, "GEMINI_MODEL": "gemini-3.5-flash-lite"}
FALLBACK_ENV = {
    **BASE_ENV,
    "GEMINI_FALLBACK_ENABLED": "true",
    "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite",
}

# 시간 상수를 줄인 정책(실제 상수 대비 비율 유지): 예산 3초, 개별 호출 1.5초(+0.3 grace), 연결 1초, 최소 시도시간 1초
FAST_POLICY = dict(
    GEMINI_REQUEST_BUDGET_SECONDS=3.0,
    GEMINI_TIMEOUT_SECONDS=1.5,
    GEMINI_CONNECT_TIMEOUT_SECONDS=1.0,
    GEMINI_ATTEMPT_HARD_LIMIT_GRACE_SECONDS=0.3,
    GEMINI_MIN_ATTEMPT_REMAINING_SECONDS=1.0,
    GEMINI_RETRY_BACKOFF_SECONDS=(0.05, 0.1),
)


class LocalServerCase(unittest.TestCase):
    """로컬 서버·실제 SDK 클라이언트를 `get_gemini_client` 자리에 주입하는 공통 도우미."""

    def setUp(self) -> None:
        super().setUp()
        self.created_clients: list = []

    def run_service(
        self,
        script: list[str],
        *,
        env: dict | None = None,
        policy: dict | None = None,
        build_delay: float = 0.0,
        mock_transport_handler=None,
    ):
        """analyze_notice를 로컬 서버에 대해 실행하고 (결과 또는 예외, 서버, 걸린 시간, 로그 문자열)을 반환합니다."""
        import logging

        created = self.created_clients
        policy_values = {**FAST_POLICY, **(policy or {})}

        with LocalGeminiServer(script, ok_text=SAMPLE_TEXT) as srv:
            def factory(api_key=None, *, max_attempts=gs.GEMINI_MAX_ATTEMPTS):
                if build_delay:
                    time.sleep(build_delay)  # 느린(블로킹) 클라이언트 생성 시뮬레이션
                options = gs.build_http_options(max_attempts)
                options.base_url = srv.url
                if mock_transport_handler is not None:
                    options.httpx_async_client = httpx2.AsyncClient(
                        transport=httpx2.MockTransport(mock_transport_handler)
                    )
                client = genai.Client(api_key=FAKE_KEY, http_options=options)
                created.append(client)
                return client

            with patch.dict(os.environ, env or BASE_ENV, clear=True), patch.multiple(
                gs, **policy_values
            ), patch.object(gs, "get_gemini_client", side_effect=factory), self.assertLogs(
                "services.gemini_service", level=logging.INFO
            ) as logs:
                t0 = time.monotonic()
                try:
                    outcome = gs.analyze_notice("과제 공지")
                except gs.GeminiServiceError as exc:
                    outcome = exc
                elapsed = time.monotonic() - t0
        return outcome, srv, elapsed, "\n".join(logs.output)


class DeadlineLocalServerTest(LocalServerCase):
    def test_01_fast_success_single_call_and_clients_closed(self) -> None:
        outcome, srv, elapsed, log = self.run_service(["ok"])
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(srv.calls, 1)
        self.assertIn("attempts_total=1", log)
        self.assertEqual(len(self.created_clients), 1)
        client = self.created_clients[0]
        self.assertTrue(client._api_client._async_httpx_client.is_closed)
        self.assertTrue(client._api_client._httpx_client.is_closed)

    def test_02_slow_but_in_budget_success(self) -> None:
        outcome, srv, elapsed, _ = self.run_service(["slow_ok:1.0"])
        self.assertEqual(outcome, SAMPLE)
        self.assertGreaterEqual(elapsed, 1.0)
        self.assertLess(elapsed, 3.0)

    def test_03_503_then_success_is_retried_once_on_same_model(self) -> None:
        outcome, srv, _, log = self.run_service(["503", "ok"])
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(srv.calls, 2)
        self.assertEqual(srv.models, ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"])
        self.assertIn("retry_triggered=True", log)
        self.assertIn("kind=retry", log)

    def test_04_503_twice_gives_up_after_two_calls(self) -> None:
        outcome, srv, _, _ = self.run_service(["503"])
        self.assertIsInstance(outcome, gs.GeminiServiceUnavailableError)
        self.assertEqual(srv.calls, 2)
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(outcome.code, "upstream_unavailable")
        self.assertTrue(outcome.retryable)

    def test_05_429_is_never_retried(self) -> None:
        outcome, srv, elapsed, log = self.run_service(["429"])
        self.assertIsInstance(outcome, gs.GeminiRateLimitError)
        self.assertEqual(srv.calls, 1)
        self.assertEqual(outcome.attempts, 1)
        self.assertEqual(outcome.code, "rate_limited")
        self.assertIn("retry_decision=http_429_blocked", log)
        self.assertLess(elapsed, 1.0)

    def test_06_read_timeout_is_not_retried_and_connection_is_closed(self) -> None:
        outcome, srv, elapsed, _ = self.run_service(["hang:10"])
        self.assertIsInstance(outcome, gs.GeminiTimeoutError)
        self.assertEqual(outcome.code, "read_timeout")
        self.assertEqual(srv.calls, 1)
        self.assertGreaterEqual(elapsed, 1.4)
        self.assertLess(elapsed, 2.6)
        time.sleep(0.2)
        self.assertIn(1, srv.disconnect_after)  # 서버가 클라이언트 연결 종료를 감지(10초 대기 전)
        self.assertLess(srv.disconnect_after[1], 4.0)

    def test_07_drip_response_is_cut_by_attempt_hard_limit(self) -> None:
        """응답이 조금씩 도착해 httpx read timeout(1.5초)에 걸리지 않아도 하드 컷(1.8초)에서 끊긴다."""
        outcome, srv, elapsed, log = self.run_service(["drip:8:0.4"])
        self.assertIsInstance(outcome, gs.GeminiTimeoutError)
        self.assertEqual(outcome.code, "read_timeout")
        self.assertEqual(srv.calls, 1)
        self.assertIn("original_exception=AttemptHardLimitReadTimeout", log)
        self.assertGreaterEqual(elapsed, 1.7)
        self.assertLess(elapsed, 2.8)

    def test_08_budget_exceeded_when_retry_cannot_finish(self) -> None:
        """1차 503이 0.8초 뒤 도착 → 잔여 ≥ 최소 1.0초이므로 재시도하지만, 재시도가 hang이면 3초 예산에서 중단.

        (클라이언트 생성 0.2~0.9초도 예산에 포함되므로 지연값을 보수적으로 잡아 타이밍 의존을 줄임)"""
        policy = {"GEMINI_TIMEOUT_SECONDS": 2.5}  # 하드 컷(2.8초)이 남은 예산(1.8초)보다 길어 Deadline 백스톱이 담당
        outcome, srv, elapsed, log = self.run_service(["slow_503:0.8", "hang:10"], policy=policy)
        self.assertIsInstance(outcome, gs.GeminiBudgetExceededError)
        self.assertEqual(outcome.code, "budget_exceeded")
        self.assertEqual(outcome.status_code, 504)
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(srv.calls, 2)
        self.assertAlmostEqual(outcome.elapsed_seconds, 3.0, delta=0.4)
        # 애플리케이션 대기가 실제로 종료됨: 예산(3초) + 정리 시간 이내에 반환
        self.assertGreaterEqual(elapsed, 2.9)
        self.assertLess(elapsed, 3.6)
        self.assertIn("error_category=BudgetExceeded", log)
        time.sleep(0.2)
        self.assertIn(2, srv.disconnect_after)  # 취소된 호출의 연결이 닫힘(서버 측 대기 10초 이전)
        self.assertLess(srv.disconnect_after[2], 4.0)
        client = self.created_clients[0]
        self.assertTrue(client._api_client._async_httpx_client.is_closed)
        self.assertTrue(client._api_client._httpx_client.is_closed)

    def test_09_retry_not_started_when_remaining_budget_too_small(self) -> None:
        """1차 503이 예산 소진 직전(약 2~2.8초)에 도착 → 잔여 < 최소 1.3초이므로 재시도를 시작하지 않는다."""
        policy = {"GEMINI_TIMEOUT_SECONDS": 2.6, "GEMINI_MIN_ATTEMPT_REMAINING_SECONDS": 1.3}  # 상한 2.9초 > 응답 지연
        outcome, srv, _, log = self.run_service(["slow_503:1.9", "ok"], policy=policy)
        self.assertIsInstance(outcome, gs.GeminiServiceUnavailableError)
        self.assertEqual(srv.calls, 1)
        self.assertIn("retry_decision=budget_exhausted", log)

    def test_10_retry_after_too_long_fails_fast_with_hint(self) -> None:
        outcome, srv, elapsed, log = self.run_service(["503_ra:30", "ok"])
        self.assertIsInstance(outcome, gs.GeminiServiceUnavailableError)
        self.assertEqual(srv.calls, 1)
        self.assertEqual(outcome.retry_after_seconds, 30.0)
        self.assertIn("retry_decision=retry_after_too_long", log)
        self.assertLess(elapsed, 1.0)  # Retry-After 30초를 기다리지 않음

    def test_11_short_retry_after_is_honored_within_budget(self) -> None:
        outcome, srv, elapsed, _ = self.run_service(["503_ra:1", "ok"])
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(srv.calls, 2)
        self.assertGreaterEqual(elapsed, 1.0)
        self.assertLess(elapsed, 2.5)

    def test_12_fallback_enabled_calls_fallback_model_once(self) -> None:
        outcome, srv, _, log = self.run_service(["503", "ok"], env=FALLBACK_ENV)
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(srv.models, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
        self.assertIn("fallback_triggered=True", log)

        outcome2, srv2, _, _ = self.run_service(["503"], env=FALLBACK_ENV)
        self.assertIsInstance(outcome2, gs.GeminiServiceUnavailableError)
        self.assertEqual(srv2.calls, 2)  # 재시도+Fallback 중첩 없이 최대 2회
        self.assertEqual(srv2.models, ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])

    def test_13_fallback_disabled_by_default_even_with_model_configured(self) -> None:
        env = {**BASE_ENV, "GEMINI_FALLBACK_MODEL": "gemini-3.1-flash-lite"}  # ENABLED 미지정 → 비활성
        outcome, srv, _, _ = self.run_service(["503"], env=env)
        self.assertIsInstance(outcome, gs.GeminiServiceUnavailableError)
        self.assertEqual(srv.models, ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"])

    def test_14_connect_and_read_timeout_via_transport_exceptions(self) -> None:
        calls = {"n": 0}

        def connect_timeout(request: httpx2.Request) -> httpx2.Response:
            calls["n"] += 1
            raise httpx2.ConnectTimeout("connect timed out", request=request)

        outcome, _, _, _ = self.run_service(["ok"], mock_transport_handler=connect_timeout)
        self.assertIsInstance(outcome, gs.GeminiTimeoutError)
        self.assertEqual(outcome.code, "connect_timeout")
        self.assertEqual(calls["n"], 2)  # 연결 수립 실패는 1회 재시도 허용
        self.assertEqual(outcome.attempts, 2)

        calls["n"] = 0

        def read_timeout(request: httpx2.Request) -> httpx2.Response:
            calls["n"] += 1
            raise httpx2.ReadTimeout("read timed out", request=request)

        outcome2, _, _, _ = self.run_service(["ok"], mock_transport_handler=read_timeout)
        self.assertIsInstance(outcome2, gs.GeminiTimeoutError)
        self.assertEqual(outcome2.code, "read_timeout")
        self.assertEqual(calls["n"], 1)  # ReadTimeout은 재시도하지 않음

    def test_15_client_creation_counts_toward_budget(self) -> None:
        outcome, srv, elapsed, log = self.run_service(["ok"], build_delay=1.2)
        self.assertEqual(outcome, SAMPLE)
        remaining = float(re.findall(r"remaining_before_s=([0-9.]+)", log)[0])
        self.assertAlmostEqual(remaining, 3.0, delta=0.05)  # 첫 시도 시작 시점의 잔여 값(생성 전)
        # 생성은 첫 시도 내부에서 일어나므로 해당 시도 소요시간에 포함되고 전체 elapsed에도 반영됨
        self.assertGreaterEqual(elapsed, 1.2)
        duration_ms = float(re.findall(r"duration_ms=([0-9.]+)", log)[0])
        self.assertGreaterEqual(duration_ms, 1200.0)

    def test_16_client_creation_exceeding_budget_makes_no_api_call(self) -> None:
        outcome, srv, elapsed, _ = self.run_service(["ok"], build_delay=3.3)
        self.assertIsInstance(outcome, gs.GeminiBudgetExceededError)
        self.assertEqual(srv.calls, 0)
        # attempts = SDK create() 호출을 시작한 횟수: 생성 중 예산이 소진되어 호출을 시작하지 않았으므로 0
        self.assertEqual(outcome.attempts, 0)
        self.assertEqual(outcome.code, "budget_exceeded")
        self.assertLess(elapsed, 4.5)

    def test_17_no_resource_leak_after_cancellation(self) -> None:
        """예산 만료 취소 후 ResourceWarning/미처리 예외/스레드 누수가 없고 모든 httpx 클라이언트가 닫힌다."""
        threads_before = {t.ident for t in threading.enumerate()}
        unraisable: list = []
        old_hook = sys.unraisablehook
        sys.unraisablehook = lambda u: unraisable.append(u)
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                for _ in range(3):
                    outcome, _, _, _ = self.run_service(
                        ["slow_503:0.8", "hang:10"], policy={"GEMINI_TIMEOUT_SECONDS": 2.5}
                    )
                    self.assertIsInstance(outcome, gs.GeminiBudgetExceededError)
                self.created_clients.clear()
                gc.collect()
        finally:
            sys.unraisablehook = old_hook
        resource_warnings = [str(w.message) for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(resource_warnings, [])
        self.assertEqual([u.exc_type.__name__ for u in unraisable], [])
        time.sleep(0.3)
        leaked = [
            t.name for t in threading.enumerate() if t.ident not in threads_before and not t.daemon
        ]
        self.assertEqual(leaked, [])

    def test_18_concurrent_requests_are_isolated(self) -> None:
        results: list = []
        lock = threading.Lock()
        with LocalGeminiServer(["ok"], ok_text=SAMPLE_TEXT) as srv:
            def factory(api_key=None, *, max_attempts=gs.GEMINI_MAX_ATTEMPTS):
                options = gs.build_http_options(max_attempts)
                options.base_url = srv.url
                return genai.Client(api_key=FAKE_KEY, http_options=options)

            def worker() -> None:
                try:
                    out = gs.analyze_notice("과제 공지")
                except Exception as exc:  # noqa: BLE001
                    out = exc
                with lock:
                    results.append(out)

            with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
                gs, "get_gemini_client", side_effect=factory
            ):
                threads = [threading.Thread(target=worker) for _ in range(6)]
                [t.start() for t in threads]
                [t.join(timeout=30) for t in threads]
        self.assertEqual(results, [SAMPLE] * 6)
        self.assertEqual(srv.calls, 6)

    def test_19_works_when_called_from_a_thread_with_running_event_loop(self) -> None:
        with LocalGeminiServer(["ok"], ok_text=SAMPLE_TEXT) as srv:
            def factory(api_key=None, *, max_attempts=gs.GEMINI_MAX_ATTEMPTS):
                options = gs.build_http_options(max_attempts)
                options.base_url = srv.url
                return genai.Client(api_key=FAKE_KEY, http_options=options)

            async def caller():
                return gs.analyze_notice("과제 공지")  # 실행 중인 루프 안에서 동기 호출

            with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
                gs, "get_gemini_client", side_effect=factory
            ):
                self.assertEqual(asyncio.run(caller()), SAMPLE)

    def test_20_sse_stream_thought_and_split_deltas_succeed(self) -> None:
        outcome, srv, _, log = self.run_service(["sse_thought"])
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(srv.calls, 1)
        self.assertEqual(srv.stream_flags, [True])
        self.assertIn("stream_used=True", log)
        self.assertIn("completed_event_received=True", log)
        self.assertIn("text_delta_count=", log)

    def test_21_sse_error_incomplete_and_no_completed_fail_cleanly(self) -> None:
        outcome_503, srv_503, _, _ = self.run_service(["sse_error:unavailable", "ok"])
        self.assertEqual(outcome_503, SAMPLE)
        self.assertEqual(srv_503.calls, 2)

        outcome_429, srv_429, _, _ = self.run_service(["sse_error:resource_exhausted", "ok"])
        self.assertIsInstance(outcome_429, gs.GeminiRateLimitError)
        self.assertEqual(srv_429.calls, 1)

        for action in ("sse_incomplete:failed", "sse_incomplete:incomplete", "sse_incomplete:cancelled", "sse_no_completed"):
            with self.subTest(action=action):
                outcome, srv, _, _ = self.run_service([action])
                self.assertIsInstance(outcome, gs.GeminiResponseError)
                self.assertEqual(srv.calls, 1)


class DeadlineClockTest(unittest.TestCase):
    def test_01_deadline_clock_is_loop_clock_shared_with_timeout_at(self) -> None:
        async def go():
            loop = asyncio.get_running_loop()
            clock = gs._make_clock(loop)
            self.assertIs(clock.__self__, loop)  # 운영 Deadline 시계는 loop.time 자체
            self.assertLess(abs(loop.time() - time.monotonic()), 0.05)  # loop.time == time.monotonic 기준
            deadline = gs.Deadline(0.4, clock)
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                async with asyncio.timeout_at(deadline.at()):
                    await asyncio.sleep(5)
            return time.monotonic() - t0, deadline.remaining()

        elapsed, remaining = asyncio.run(go())
        self.assertAlmostEqual(elapsed, 0.4, delta=0.15)
        self.assertLessEqual(remaining, 0.0)


def _strict_json(text: str):
    """NaN/Infinity/-Infinity 같은 비표준 JSON 상수를 거부하는 파서(브라우저 `JSON.parse`와 동일한 엄격함)."""

    def reject(constant: str):
        raise ValueError(f"비표준 JSON 상수: {constant}")

    return json.loads(text, parse_constant=reject)


class _Headers(dict):
    def get(self, key, default=None):  # httpx 헤더처럼 대소문자 무시
        return super().get(key.lower(), default)


def _http_error(status: int, headers: dict | None = None) -> Exception:
    err = type(f"Err{status}", (Exception,), {"status_code": status})(f"{status} error")
    err.response = SimpleNamespace(status_code=status, headers=_Headers({k.lower(): v for k, v in (headers or {}).items()}))
    return err


class PolicyDecisionTest(unittest.TestCase):
    """재시도·Fallback 판정(순수 함수)."""

    def decide(self, exc, *, attempt_no=1, models=("a",), remaining=40.0, cfg=None, status=None, category=None):
        status = status if status is not None else gs._extract_http_status(exc)
        category = category or gs.classify_gemini_error(exc, status)
        return gs._decide_next_attempt(
            exc,
            http_status=status,
            error_category=category,
            attempt_no=attempt_no,
            current_model=models[attempt_no - 1 if attempt_no <= len(models) else 0],
            models=list(models),
            fallback_cfg=cfg or gs.get_gemini_fallback_config("a"),
            remaining=remaining,
        )

    def test_01_retry_eligible_statuses(self) -> None:
        for status in (500, 502, 503, 504):
            with self.subTest(status=status):
                d = self.decide(_http_error(status))
                self.assertEqual((d.kind, d.model), ("retry", "a"))
                self.assertTrue(0.5 <= d.delay <= 1.0)

    def test_02_not_retried(self) -> None:
        for status in (400, 401, 403, 404, 429, 408):
            with self.subTest(status=status):
                self.assertEqual(self.decide(_http_error(status)).kind, "none")

    def test_03_max_two_calls(self) -> None:
        d = self.decide(_http_error(503), attempt_no=2)
        self.assertEqual((d.kind, d.retry_decision), ("none", "max_calls_reached"))

    def test_04_retry_after_forms(self) -> None:
        self.assertEqual(gs._extract_retry_after_seconds(_http_error(503, {"Retry-After": "3"})), 3.0)
        self.assertEqual(gs._extract_retry_after_seconds(_http_error(503, {"retry-after-ms": "1500"})), 1.5)
        self.assertEqual(
            gs._extract_retry_after_seconds(_http_error(503, {"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"})),
            0.0,
        )  # 과거 날짜 → 즉시(0초)
        self.assertIsNone(gs._extract_retry_after_seconds(_http_error(503, {"retry-after": "soon"})))
        self.assertIsNone(gs._extract_retry_after_seconds(RuntimeError("no response")))

    def test_05_retry_after_cap_and_budget(self) -> None:
        d = self.decide(_http_error(503, {"Retry-After": "3"}))
        self.assertEqual((d.kind, d.delay), ("retry", 3.0))
        d = self.decide(_http_error(503, {"Retry-After": "6"}))
        self.assertEqual((d.kind, d.retry_decision, d.retry_after), ("none", "retry_after_too_long", 6.0))
        d = self.decide(_http_error(503, {"Retry-After": "3"}), remaining=12.0)  # 12 - 3 < 10
        self.assertEqual((d.kind, d.retry_decision), ("none", "budget_exhausted"))
        d = self.decide(_http_error(503), remaining=10.4)  # 백오프 최소 0.5 → 9.9 < 10
        self.assertEqual((d.kind, d.retry_decision), ("none", "budget_exhausted"))

    def test_06_429_retry_after_is_reported_but_never_waited(self) -> None:
        d = self.decide(_http_error(429, {"Retry-After": "2"}))
        self.assertEqual((d.kind, d.retry_after), ("none", 2.0))

    def test_07_fallback_configured_never_retries_same_model(self) -> None:
        cfg = {
            **gs.get_gemini_fallback_config("a"),
            "enabled": True,
            "fallback_model": "b",
            "skip_reason": None,
        }
        d = self.decide(_http_error(503), models=("a", "b"), cfg=cfg)
        self.assertEqual((d.kind, d.model, d.delay), ("fallback", "b", 0.0))
        d = self.decide(_http_error(503), models=("a", "b"), cfg=cfg, attempt_no=2)
        self.assertEqual((d.kind, d.fallback_decision), ("none", "fallback_already_attempted"))
        d = self.decide(_http_error(429), models=("a", "b"), cfg=cfg)
        self.assertEqual((d.kind, d.fallback_decision), ("none", "http_429_blocked"))
        d = self.decide(_http_error(503), models=("a", "b"), cfg=cfg, remaining=9.0)
        self.assertEqual((d.kind, d.fallback_decision), ("none", "budget_exhausted"))

    # --- Retry-After 파싱 보완(P3-2/P3-3) -----------------------------------------------------
    def test_08_non_finite_or_malformed_retry_after_is_rejected(self) -> None:
        for value in ("NaN", "nan", "Infinity", "-Infinity", "inf", "-inf", "1e999", "-1", "-0.5", "soon", "", "  "):
            with self.subTest(retry_after=value):
                self.assertIsNone(gs._extract_retry_after_seconds(_http_error(503, {"retry-after": value})))
        for bad in (float("nan"), float("inf"), float("-inf"), True, None, [3], {"a": 1}):
            with self.subTest(non_string_value=repr(bad)):
                self.assertIsNone(gs._extract_retry_after_seconds(_http_error(503, {"retry-after": bad})))
                self.assertIsNone(gs._extract_retry_after_seconds(_http_error(503, {"retry-after-ms": bad})))

    def test_09_bad_retry_after_ms_falls_through_to_valid_retry_after(self) -> None:
        for bad_ms in ("nan", "inf", "-inf", "abc", "-5", "", "1e999"):
            with self.subTest(retry_after_ms=bad_ms):
                headers = {"retry-after-ms": bad_ms, "retry-after": "4"}
                self.assertEqual(gs._extract_retry_after_seconds(_http_error(503, headers)), 4.0)
        # 둘 다 비정상이면 None
        self.assertIsNone(
            gs._extract_retry_after_seconds(_http_error(503, {"retry-after-ms": "abc", "retry-after": "nan"}))
        )

    def test_10_valid_retry_after_forms_are_preserved(self) -> None:
        for headers, expected in (
            ({"retry-after": "3"}, 3.0),
            ({"retry-after": "0"}, 0.0),
            ({"retry-after": "2.5"}, 2.5),
            ({"retry-after": " 3 "}, 3.0),
            ({"retry-after": 7}, 7.0),
            ({"retry-after-ms": "1500"}, 1.5),
            ({"retry-after-ms": "0"}, 0.0),
            ({"retry-after-ms": "1500", "retry-after": "9"}, 1.5),  # ms 우선
        ):
            with self.subTest(headers=headers):
                self.assertEqual(gs._extract_retry_after_seconds(_http_error(503, headers)), expected)
        future = datetime.now(timezone.utc) + timedelta(seconds=30)
        http_date = future.strftime("%a, %d %b %Y %H:%M:%S GMT")
        parsed = gs._extract_retry_after_seconds(_http_error(503, {"retry-after": http_date}))
        self.assertTrue(25.0 <= parsed <= 31.0, parsed)  # HTTP-date는 초 단위 절삭이 있어 범위로 확인

    def test_11_non_finite_retry_after_uses_default_backoff_and_keeps_cap(self) -> None:
        for value in ("NaN", "Infinity", "-Infinity", "abc"):
            with self.subTest(retry_after=value):
                d = self.decide(_http_error(503, {"Retry-After": value}))
                self.assertEqual(d.kind, "retry")
                self.assertIsNone(d.retry_after)
                self.assertTrue(0.5 <= d.delay <= 1.0)
        cap = gs.GEMINI_RETRY_AFTER_MAX_SECONDS  # 5초 상한 정책 유지
        d = self.decide(_http_error(503, {"Retry-After": str(cap)}))
        self.assertEqual((d.kind, d.delay), ("retry", cap))
        d = self.decide(_http_error(503, {"Retry-After": str(cap + 0.001)}))
        self.assertEqual((d.kind, d.retry_decision), ("none", "retry_after_too_long"))

    # --- 운영 상수 기준 정책 경계값(시간 의존 없음) ---------------------------------------------
    def test_12_retry_boundary_at_exactly_min_remaining_budget(self) -> None:
        minimum = gs.GEMINI_MIN_ATTEMPT_REMAINING_SECONDS
        # Retry-After 3초: 잔여 − 3 == 최소(정확히 10초)이면 허용, 그보다 조금이라도 모자라면 거부
        d = self.decide(_http_error(503, {"Retry-After": "3"}), remaining=minimum + 3.0)
        self.assertEqual((d.kind, d.delay), ("retry", 3.0))
        d = self.decide(_http_error(503, {"Retry-After": "3"}), remaining=minimum + 3.0 - 0.001)
        self.assertEqual((d.kind, d.retry_decision), ("none", "budget_exhausted"))
        # 기본 백오프(고정 0.5초): 잔여 − 0.5 == 최소이면 허용
        with patch.object(gs.random, "uniform", return_value=0.5):
            d = self.decide(_http_error(503), remaining=minimum + 0.5)
            self.assertEqual((d.kind, d.delay), ("retry", 0.5))
            d = self.decide(_http_error(503), remaining=minimum + 0.5 - 0.001)
            self.assertEqual((d.kind, d.retry_decision), ("none", "budget_exhausted"))

    def test_13_fallback_boundary_at_exactly_min_remaining_budget(self) -> None:
        minimum = gs.GEMINI_MIN_ATTEMPT_REMAINING_SECONDS
        cfg = {**gs.get_gemini_fallback_config("a"), "enabled": True, "fallback_model": "b", "skip_reason": None}
        d = self.decide(_http_error(503), models=("a", "b"), cfg=cfg, remaining=minimum)
        self.assertEqual((d.kind, d.model, d.delay), ("fallback", "b", 0.0))
        d = self.decide(_http_error(503), models=("a", "b"), cfg=cfg, remaining=minimum - 0.001)
        self.assertEqual((d.kind, d.fallback_decision), ("none", "budget_exhausted"))

    def test_14_attempt_hard_limit_boundaries_use_production_constants(self) -> None:
        limit = float(gs.GEMINI_TIMEOUT_SECONDS) + float(gs.GEMINI_ATTEMPT_HARD_LIMIT_GRACE_SECONDS)
        self.assertEqual(limit, 41.0)
        self.assertEqual(gs._attempt_hard_limit(gs.GEMINI_REQUEST_BUDGET_SECONDS), limit)
        self.assertEqual(gs._attempt_hard_limit(limit + 0.001), limit)
        self.assertIsNone(gs._attempt_hard_limit(limit))  # 남은 예산이 같으면 전체 Deadline 백스톱이 담당
        self.assertIsNone(gs._attempt_hard_limit(limit - 0.001))
        self.assertIsNone(gs._attempt_hard_limit(1.0))


class ProductionPolicyConstantsTest(unittest.TestCase):
    """운영 상수를 고정하고, 가짜 시계로 운영 상수 그대로 재시도 시작 조건을 서비스 계층에서 확인합니다(실시간 대기 없음)."""

    def test_01_production_constants_are_pinned(self) -> None:
        self.assertEqual(gs.GEMINI_REQUEST_BUDGET_SECONDS, 45.0)
        self.assertEqual(gs.GEMINI_TIMEOUT_SECONDS, 40)
        self.assertEqual(gs.GEMINI_CONNECT_TIMEOUT_SECONDS, 5)
        self.assertEqual(gs.GEMINI_ATTEMPT_HARD_LIMIT_GRACE_SECONDS, 1.0)
        self.assertEqual(gs._attempt_hard_limit(gs.GEMINI_REQUEST_BUDGET_SECONDS), 41.0)
        self.assertEqual(
            gs.build_http_options().async_client_args,
            {"timeout": (5.0, 40.0, 40.0, 40.0)},
        )
        self.assertEqual(gs.GEMINI_MIN_ATTEMPT_REMAINING_SECONDS, 10.0)
        self.assertEqual(gs.GEMINI_MAX_CALLS_PER_REQUEST, 2)
        self.assertEqual(gs.GEMINI_RETRY_BACKOFF_SECONDS, (0.5, 1.0))
        self.assertEqual(gs.GEMINI_RETRY_AFTER_MAX_SECONDS, 5.0)
        self.assertEqual(gs.GEMINI_CLIENT_CLOSE_TIMEOUT_SECONDS, 2.0)
        self.assertEqual(gs.GEMINI_MAX_ATTEMPTS, 1)  # SDK 내부 재시도 비활성
        self.assertEqual(gs.MIN_PYTHON_VERSION, (3, 11))
        with patch.dict(os.environ, BASE_ENV, clear=True):
            cfg = gs.get_gemini_fallback_config("gemini-3.5-flash-lite")
        self.assertFalse(cfg["enabled"])  # Fallback 기본 비활성

    def _run_with_first_call_elapsed(self, elapsed: float):
        clock = SimpleNamespace(offset=0.0)
        calls = {"n": 0}

        def make_clock(loop):
            return lambda: loop.time() + clock.offset

        async def create(**kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                clock.offset += elapsed  # 1차 호출이 elapsed초 걸린 뒤 503으로 실패
                raise _http_error(503)
            return fake_async_stream(SAMPLE_TEXT)

        client = fake_async_client()
        client.aio.interactions.create.side_effect = create
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ), patch.object(gs, "_make_clock", new=make_clock), patch.object(
            gs, "_async_sleep", new=AsyncMock()
        ), patch.object(gs.random, "uniform", return_value=1.0):
            try:
                outcome = gs.analyze_notice("공지")
            except gs.GeminiServiceError as exc:
                outcome = exc
        return outcome, calls["n"]

    def test_02_retry_starts_when_enough_of_45s_budget_remains(self) -> None:
        # 33초 뒤 503: 잔여 약 12초 − 백오프 1초 ≥ 10초 → 같은 모델 재시도 후 성공
        outcome, calls = self._run_with_first_call_elapsed(33.0)
        self.assertEqual(outcome, SAMPLE)
        self.assertEqual(calls, 2)

    def test_03_retry_not_started_when_less_than_min_budget_remains(self) -> None:
        # 34.5초 뒤 503: 잔여 약 10.5초 − 백오프 1초 < 10초 → 재시도 없이 503으로 종료
        outcome, calls = self._run_with_first_call_elapsed(34.5)
        self.assertIsInstance(outcome, gs.GeminiServiceUnavailableError)
        self.assertEqual(calls, 1)
        self.assertEqual(outcome.attempts, 1)

    def test_04_read_timeout_at_40s_remains_blocked_and_classified_with_41s_hard_limit(self) -> None:
        from google.genai._gaos.lib import compat_errors

        clock = SimpleNamespace(offset=0.0)

        def make_clock(loop):
            return lambda: loop.time() + clock.offset

        async def read_timeout_after_40s(**kwargs):
            clock.offset += 40.3
            raise compat_errors._wrap_httpx_error(httpx2.ReadTimeout("read timed out"))

        client = fake_async_client()
        client.aio.interactions.create.side_effect = read_timeout_after_40s
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ), patch.object(gs, "_make_clock", new=make_clock), self.assertLogs(
            "services.gemini_service", level=logging.WARNING
        ) as logs:
            with self.assertRaises(gs.GeminiTimeoutError) as ctx:
                gs.analyze_notice("공지")

        self.assertNotIsInstance(ctx.exception, gs.GeminiBudgetExceededError)
        self.assertEqual(ctx.exception.code, "read_timeout")
        self.assertEqual(ctx.exception.attempts, 1)
        self.assertEqual(client.aio.interactions.create.call_count, 1)
        log_text = "\n".join(logs.output)
        self.assertIn("attempt_limit_s=41.0", log_text)
        self.assertIn("error_category=ReadTimeout", log_text)
        self.assertIn("retry_decision=read_timeout_blocked", log_text)

        # 2차 재시도 진입 시(예: 10초 뒤 503) 잔여 예산 35초 <= 41초이므로 attempt_limit_s=none으로 45초 예산이 우선한다.
        clock.offset = 0.0
        retry_calls = {"n": 0}

        async def retry_then_ok(**kwargs):
            retry_calls["n"] += 1
            if retry_calls["n"] == 1:
                clock.offset += 10.0
                raise _http_error(503)
            return fake_async_stream(SAMPLE_TEXT)

        retry_client = fake_async_client()
        retry_client.aio.interactions.create.side_effect = retry_then_ok
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=retry_client
        ), patch.object(gs, "_make_clock", new=make_clock), patch.object(
            gs, "_async_sleep", new=AsyncMock()
        ), self.assertLogs("services.gemini_service", level=logging.INFO) as retry_logs:
            self.assertEqual(gs.analyze_notice("공지"), SAMPLE)

        retry_log_text = "\n".join(retry_logs.output)
        self.assertIn("attempt_limit_s=41.0", retry_log_text)
        self.assertIn("attempt_limit_s=none", retry_log_text)


class PythonVersionGuardTest(unittest.TestCase):
    """P2-2: 지원하지 않는 Python에서 모호한 AttributeError 대신 명확한 RuntimeError."""

    def test_01_old_python_raises_clear_error(self) -> None:
        for version in ((3, 10, 14), (3, 9, 0), (3, 8)):
            with self.subTest(version=version), self.assertRaises(RuntimeError) as ctx:
                gs._ensure_supported_python(version)
            message = str(ctx.exception)
            self.assertIn("3.11", message)
            self.assertIn(".".join(str(p) for p in version), message)

    def test_02_supported_python_passes(self) -> None:
        for version in ((3, 11, 0), (3, 12, 6), (3, 13, 1), (4, 0, 0)):
            with self.subTest(version=version):
                gs._ensure_supported_python(version)  # 예외 없음
        gs._ensure_supported_python()  # 현재 인터프리터

    def test_03_asyncio_timeout_apis_exist_in_current_interpreter(self) -> None:
        for name in ("timeout", "timeout_at"):
            self.assertTrue(hasattr(asyncio, name), name)


class FreshLoopRunnerTest(unittest.TestCase):
    """`asyncio.run()` 대체 실행기(P2-1)의 기본 동작과 정리."""

    @staticmethod
    def _exec_threads() -> list[str]:
        return [t.name for t in threading.enumerate() if t.name.startswith(gs.GEMINI_EXECUTOR_THREAD_PREFIX)]

    def _wait_no_exec_threads(self, timeout: float = 3.0) -> list[str]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self._exec_threads():
            time.sleep(0.02)
        return self._exec_threads()

    def test_01_returns_result_closes_loop_and_resets_current_loop(self) -> None:
        seen: dict = {}

        async def work():
            seen["loop"] = asyncio.get_running_loop()
            return await asyncio.get_running_loop().run_in_executor(None, lambda: 42)

        self.assertEqual(gs._run_blocking(lambda: work()), 42)
        self.assertTrue(seen["loop"].is_closed())
        self.assertEqual(self._wait_no_exec_threads(), [])  # 정상 완료 시 executor 스레드가 남지 않음

    def test_02_exceptions_propagate_and_loop_is_closed(self) -> None:
        seen: dict = {}

        async def boom():
            seen["loop"] = asyncio.get_running_loop()
            raise KeyError("boom")

        with self.assertRaises(KeyError):
            gs._run_blocking(lambda: boom())
        self.assertTrue(seen["loop"].is_closed())

    def test_03_leftover_tasks_are_cancelled_without_waiting(self) -> None:
        seen: dict = {}

        async def work():
            seen["leftover"] = asyncio.ensure_future(asyncio.sleep(30))
            return "done"

        t0 = time.monotonic()
        self.assertEqual(gs._run_blocking(lambda: work()), "done")
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertTrue(seen["leftover"].cancelled())


class HungDnsTeardownTest(unittest.TestCase):
    """P2-1: DNS 조회(`getaddrinfo`)가 멈춰도 함수 반환이 Deadline 이후로 지연되지 않는지 검증합니다.

    호스트명 조회를 `socket.getaddrinfo` 패치로 막아(해제 이벤트 전까지 최대 15초) 실제 SDK·anyio 경로를 탑니다.
    `asyncio.run()`을 쓰던 이전 구현에서는 반환이 막힌 조회가 끝날 때까지(약 15초) 지연되어 이 테스트가 실패합니다."""

    HOST = "hung-dns.invalid"

    def test_01_return_is_not_delayed_by_hung_lookup_and_thread_exits_after_release(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        real_getaddrinfo = socket.getaddrinfo
        # 첫 클라이언트 생성(SSL 컨텍스트 로딩)은 콜드 스타트에서 수 초가 걸릴 수 있어 예산을 먼저 소모하면
        # DNS 경로에 도달하기 전에 budget_exceeded로 끝나 테스트가 불안정해집니다. 미리 한 번 워밍업합니다.
        genai.Client(api_key=FAKE_KEY).close()
        policy = {
            **FAST_POLICY,
            "GEMINI_REQUEST_BUDGET_SECONDS": 6.0,
            "GEMINI_TIMEOUT_SECONDS": 2.0,
            "GEMINI_CONNECT_TIMEOUT_SECONDS": 1.0,
        }

        def fake_getaddrinfo(host, *args, **kwargs):
            name = host.decode("ascii", "ignore") if isinstance(host, bytes) else host  # anyio는 IDNA 인코딩된 bytes로 넘김
            if name == self.HOST:
                entered.set()
                release.wait(timeout=15)
                raise socket.gaierror("released")
            return real_getaddrinfo(host, *args, **kwargs)

        def factory(api_key=None, *, max_attempts=gs.GEMINI_MAX_ATTEMPTS):
            options = gs.build_http_options(max_attempts)
            options.base_url = f"http://{self.HOST}:8080"
            return genai.Client(api_key=FAKE_KEY, http_options=options)

        with patch.dict(os.environ, BASE_ENV, clear=True), patch.multiple(gs, **policy), patch.object(
            gs, "get_gemini_client", side_effect=factory
        ), patch.object(socket, "getaddrinfo", side_effect=fake_getaddrinfo):
            t0 = time.monotonic()
            try:
                outcome = gs.analyze_notice("과제 공지")
            except gs.GeminiServiceError as exc:
                outcome = exc
            elapsed = time.monotonic() - t0

        self.assertTrue(entered.is_set(), "DNS 조회 경로(getaddrinfo)를 실제로 통과해야 의미 있는 검증입니다")
        self.assertIsInstance(outcome, gs.GeminiTimeoutError)  # connect_timeout 또는 (느린 CI에서) budget_exceeded
        # 정상 경로: connect timeout(1초) → 1회 재시도 → 약 2.5초. 막힌 조회(15초)에 끌려가면 이 상한을 넘는다.
        self.assertLess(elapsed, 8.0, f"막힌 DNS 조회(15초)에 반환이 끌려가면 안 됩니다: {elapsed:.1f}s")

        # 솔직한 잔여 위험 확인: 취소할 수 없는 조회 스레드는 아직 남아 있다(수명은 조회 완료에 달림)…
        self.assertTrue(FreshLoopRunnerTest._exec_threads(), "막힌 조회 스레드가 남아 있어야 시나리오가 성립합니다")
        # …하지만 조회가 끝나면 스레드는 스스로 종료한다(무기한 잔류 아님, 요청 간 공유·누적 없음).
        release.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and FreshLoopRunnerTest._exec_threads():
            time.sleep(0.02)
        self.assertEqual(FreshLoopRunnerTest._exec_threads(), [])


class ErrorMappingTest(IsolatedDbTestCase):
    """오류 → HTTP 상태코드/code/retryable 매핑과 응답 JSON 호환성."""

    CASES = [
        # (설명, 예외 팩토리, 기대 HTTP, 기대 code, retryable, 기대 SDK 호출 수)
        ("400", lambda: _http_error(400), 502, "upstream_rejected", False, 1),
        ("401", lambda: _http_error(401), 502, "upstream_auth", False, 1),
        ("403", lambda: _http_error(403), 502, "upstream_auth", False, 1),
        ("404", lambda: _http_error(404), 502, "upstream_not_found", False, 1),
        ("429", lambda: _http_error(429), 429, "rate_limited", True, 1),
        ("500", lambda: _http_error(500), 502, "upstream_error", True, 2),
        ("502", lambda: _http_error(502), 502, "upstream_error", True, 2),
        ("503", lambda: _http_error(503), 503, "upstream_unavailable", True, 2),
        ("504", lambda: _http_error(504), 504, "upstream_timeout", True, 2),
        ("408", lambda: _http_error(408), 504, "upstream_timeout", True, 1),
    ]

    def setUp(self) -> None:
        super().setUp()
        self.web = app_module.app.test_client()
        sleep_patch = patch.object(gs, "_async_sleep", new=AsyncMock())
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def _post(self, side_effect):
        client = fake_async_client()
        client.aio.interactions.create.side_effect = side_effect
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ):
            return self.web.post("/api/ai/analyze-notice", json={"raw_notice": "공지"}), client

    def test_01_http_status_mapping_and_error_codes(self) -> None:
        for label, make_exc, http, code, retryable, calls in self.CASES:
            with self.subTest(case=label):
                res, client = self._post(make_exc())
                body = res.get_json()
                self.assertEqual(res.status_code, http)
                self.assertFalse(body["success"])
                self.assertEqual(body["code"], code)
                self.assertIs(body["retryable"], retryable)
                self.assertEqual(client.aio.interactions.create.call_count, calls)
                self.assertEqual(body["attempts"], calls)
                self.assertIsInstance(body["elapsed_seconds"], float)
                self.assertTrue(body["error"])  # 기존 error 문자열 유지

    def test_02_transport_timeouts_codes(self) -> None:
        from google.genai._gaos.lib import compat_errors

        for label, exc, code, calls in (
            ("ConnectTimeout", compat_errors._wrap_httpx_error(httpx2.ConnectTimeout("c")), "connect_timeout", 2),
            ("ReadTimeout", compat_errors._wrap_httpx_error(httpx2.ReadTimeout("r")), "read_timeout", 1),
            ("WriteTimeout", compat_errors._wrap_httpx_error(httpx2.WriteTimeout("w")), "upstream_timeout", 1),
            ("PoolTimeout", compat_errors._wrap_httpx_error(httpx2.PoolTimeout("p")), "upstream_timeout", 1),
        ):
            with self.subTest(case=label):
                res, client = self._post(exc)
                body = res.get_json()
                self.assertEqual(res.status_code, 504)
                self.assertEqual(body["code"], code)
                self.assertTrue(body["retryable"])
                self.assertEqual(client.aio.interactions.create.call_count, calls)

    def test_03_existing_messages_preserved(self) -> None:
        res, _ = self._post(_http_error(429))
        self.assertEqual(res.get_json()["error"], "AI 분석 서비스 사용량 한도를 초과했습니다. 잠시 후 다시 시도해 주세요.")
        res, _ = self._post(_http_error(503))
        self.assertEqual(res.get_json()["error"], "AI 서버가 일시적으로 혼잡합니다. 잠시 후 다시 시도해 주세요.")
        res, _ = self._post(_http_error(403))
        self.assertEqual(
            res.get_json()["error"], "AI 공지 분석 서비스 호출 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "  "}, clear=True):
            res = self.web.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        body = res.get_json()
        self.assertEqual(res.status_code, 503)
        self.assertEqual(body["error"], "GEMINI_API_KEY가 설정되지 않았습니다. 서버 환경 설정(.env)을 확인해 주세요.")
        self.assertEqual((body["code"], body["retryable"], body["attempts"]), ("config_error", False, 0))

    def test_04_429_retry_after_hint_and_invalid_input_code(self) -> None:
        res, _ = self._post(_http_error(429, {"Retry-After": "12"}))
        self.assertEqual(res.get_json()["retry_after_seconds"], 12.0)
        res, _ = self._post(_http_error(503))
        self.assertNotIn("retry_after_seconds", res.get_json())
        res = self.web.post("/api/ai/analyze-notice", json={"raw_notice": ""})
        body = res.get_json()
        self.assertEqual(res.status_code, 400)
        self.assertEqual((body["code"], body["retryable"]), ("invalid_input", False))

    def test_05_retry_not_started_when_budget_nearly_spent_returns_last_error_json(self) -> None:
        """(이전 이름 `..._budget_exceeded_response_json`은 내용과 달랐음) 1차가 43.5초 뒤 503 → 재시도 불가 → 503 JSON.

        실제 `budget_exceeded` 응답은 `test_07`이 검증합니다."""
        clock = SimpleNamespace(offset=0.0)

        def make_clock(loop):
            return lambda: loop.time() + clock.offset

        async def slow_503(**kwargs):
            clock.offset += 43.5
            raise _http_error(503)

        client = fake_async_client()
        client.aio.interactions.create.side_effect = slow_503
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ), patch.object(gs, "_make_clock", new=make_clock):
            res = self.web.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        body = res.get_json()
        # 재시도 시작 조건(잔여 ≥ 10초) 미충족 → 직전 실패(503) 코드로 종료, 호출 1회
        self.assertEqual(res.status_code, 503)
        self.assertEqual((body["code"], body["attempts"]), ("upstream_unavailable", 1))
        self.assertAlmostEqual(body["elapsed_seconds"], 43.5, delta=0.6)

    def test_06_success_response_unchanged(self) -> None:
        client = fake_async_client()
        client.aio.interactions.create.return_value = fake_async_stream(SAMPLE_TEXT)
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ):
            res = self.web.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"success": True, "data": SAMPLE})

    def test_07_budget_exceeded_flask_response_is_504_with_code(self) -> None:
        """실제 Deadline 백스톱 만료 → Flask 응답이 HTTP 504 + code=budget_exceeded 인지 검증합니다.

        예산만 0.3초로 줄이고(호출이 영원히 멈춤) 나머지 정책은 운영 값입니다. 시간 단언은 넉넉한 상한만 둡니다."""
        async def hang(**kwargs):
            await asyncio.sleep(30)

        client = fake_async_client()
        client.aio.interactions.create.side_effect = hang
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ), patch.object(gs, "GEMINI_REQUEST_BUDGET_SECONDS", 0.3):
            t0 = time.monotonic()
            res = self.web.post("/api/ai/analyze-notice", json={"raw_notice": "공지"})
            elapsed = time.monotonic() - t0
        body = _strict_json(res.get_data(as_text=True))
        self.assertEqual(res.status_code, 504)
        self.assertIs(body["success"], False)
        self.assertEqual(body["code"], "budget_exceeded")
        self.assertIs(body["retryable"], True)
        self.assertEqual(body["attempts"], 1)  # create() 호출을 시작한 뒤 예산 만료로 취소됨
        self.assertIsInstance(body["elapsed_seconds"], float)
        self.assertIn("제한 시간", body["error"])
        self.assertNotIn("retry_after_seconds", body)
        self.assertLess(elapsed, 5.0)
        client.aio.aclose.assert_awaited_once()  # 취소 후에도 내부 클라이언트는 정리됨

    def test_08_non_finite_retry_after_never_reaches_json_body(self) -> None:
        """Retry-After가 NaN/Infinity여도 응답 JSON은 표준 JSON이고 `retry_after_seconds`가 없어야 합니다."""
        for label, value in (
            ("Infinity", "Infinity"),
            ("-Infinity", "-Infinity"),
            ("NaN", "NaN"),
            ("inf", "inf"),
            ("overflow", "1e999"),
        ):
            with self.subTest(retry_after=label):
                res, _ = self._post(_http_error(429, {"Retry-After": value}))
                body = _strict_json(res.get_data(as_text=True))  # NaN/Infinity가 있으면 ValueError
                self.assertEqual(res.status_code, 429)
                self.assertEqual(body["code"], "rate_limited")
                self.assertNotIn("retry_after_seconds", body)
        # 정상 값은 그대로 전달
        res, _ = self._post(_http_error(429, {"Retry-After": "12"}))
        self.assertEqual(_strict_json(res.get_data(as_text=True))["retry_after_seconds"], 12.0)


class ClientLifecycleTest(unittest.TestCase):
    """내부 생성 client는 항상 종료하고, 호출자 소유(주입) client는 종료하지 않는다."""

    def _run(self, client, **kwargs):
        with patch.dict(os.environ, BASE_ENV, clear=True), patch.object(
            gs, "get_gemini_client", return_value=client
        ), patch.object(gs, "_async_sleep", new=AsyncMock()):
            return gs.analyze_notice("공지", **kwargs)

    def test_01_internal_client_closed_on_success_and_failure(self) -> None:
        ok = fake_async_client()
        ok.aio.interactions.create.return_value = fake_async_stream(SAMPLE_TEXT)
        self.assertEqual(self._run(ok), SAMPLE)
        ok.aio.aclose.assert_awaited_once()
        ok.close.assert_called_once()

        bad = fake_async_client()
        bad.aio.interactions.create.side_effect = _http_error(403)
        with self.assertRaises(gs.GeminiAPIError):
            self._run(bad)
        bad.aio.aclose.assert_awaited_once()
        bad.close.assert_called_once()

    def test_02_close_failures_do_not_affect_result(self) -> None:
        ok = fake_async_client()
        ok.aio.interactions.create.return_value = fake_async_stream(SAMPLE_TEXT)
        ok.aio.aclose.side_effect = RuntimeError("aclose boom")
        ok.close.side_effect = RuntimeError("close boom")
        self.assertEqual(self._run(ok), SAMPLE)

    def test_03_injected_client_is_not_closed(self) -> None:
        injected = fake_async_client()
        injected.aio.interactions.create.return_value = fake_async_stream(SAMPLE_TEXT)
        with patch.dict(os.environ, BASE_ENV, clear=True):
            self.assertEqual(gs.analyze_notice("공지", client=injected), SAMPLE)
        injected.aio.aclose.assert_not_awaited()
        injected.close.assert_not_called()

    def test_04_slow_aclose_is_bounded(self) -> None:
        ok = fake_async_client()
        ok.aio.interactions.create.return_value = fake_async_stream(SAMPLE_TEXT)

        async def hung_aclose():
            await asyncio.sleep(30)

        ok.aio.aclose.side_effect = hung_aclose
        with patch.object(gs, "GEMINI_CLIENT_CLOSE_TIMEOUT_SECONDS", 0.3):
            t0 = time.monotonic()
            self.assertEqual(self._run(ok), SAMPLE)
        self.assertLess(time.monotonic() - t0, 2.0)
        ok.close.assert_called_once()  # 비동기 종료가 지연돼도 동기 종료는 진행

    def test_05_stream_closed_on_hard_limit_and_budget_cancel(self) -> None:
        # 1) 개별 호출 하드 제한(hard_limit) 초과 시 stream.close() 호출 및 원래 예외 보존
        slow_stream = fake_async_stream(
            chunks=[SAMPLE_TEXT[:10], SAMPLE_TEXT[10:]],
            step_delay=0.35,
            close_error=RuntimeError("close boom"),
        )
        c1 = fake_async_client()
        c1.aio.interactions.create.return_value = slow_stream
        with patch.object(gs, "GEMINI_TIMEOUT_SECONDS", 0.2), patch.object(
            gs, "GEMINI_ATTEMPT_HARD_LIMIT_GRACE_SECONDS", 0.1
        ):
            with self.assertRaises(gs.GeminiTimeoutError) as ctx1:
                self._run(c1)
        self.assertEqual(ctx1.exception.code, "read_timeout")
        self.assertTrue(slow_stream.closed)

        # 2) 전체 예산(Deadline) 초과 취소 시에도 stream.close() 호출 및 budget_exceeded 반환
        budget_stream = fake_async_stream(
            chunks=[SAMPLE_TEXT[:10], SAMPLE_TEXT[10:]],
            step_delay=0.35,
            close_error=RuntimeError("close boom"),
        )
        c2 = fake_async_client()
        c2.aio.interactions.create.return_value = budget_stream
        with patch.object(gs, "GEMINI_REQUEST_BUDGET_SECONDS", 0.25):
            with self.assertRaises(gs.GeminiBudgetExceededError) as ctx2:
                self._run(c2)
        self.assertEqual(ctx2.exception.code, "budget_exceeded")
        self.assertTrue(budget_stream.closed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
