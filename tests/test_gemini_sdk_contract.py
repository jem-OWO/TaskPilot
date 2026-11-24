"""google-genai SDK 동작 계약 테스트 (로컬 mock 서버, 실제 Gemini API 호출 없음).

서비스 계층 설계가 의존하는 SDK 사실을 고정합니다. SDK 업그레이드로 아래 가정이 깨지면
Deadline/재시도 정책 설계를 다시 검토해야 하므로 이 테스트가 먼저 실패해야 합니다.

  1. SDK 자체 재시도(attempts>=2)는 503·429를 재시도하고, ReadTimeout은 재시도하지 않으며,
     Retry-After를 상한 없이 그대로 대기한다.
  2. SDK가 만든 httpx 클라이언트의 기본 timeout은 None(무제한)이다.
  3. 호출별 `timeout=`은 클라이언트 timeout 설정을 통째로 덮어쓴다(연결 전용 timeout 소실).
  4. `HttpOptions.async_client_args/client_args`의 timeout은 호출별 timeout을 생략했을 때만 적용된다.
  5. 스칼라 timeout은 응답이 조금씩(drip) 도착하면 전체 시간을 제한하지 못한다.
  6. 비동기 호출 취소(wait_for 만료)는 로컬 서버가 감지할 수 있게 실제 연결을 닫는다.
  7. 동기·비동기 경로의 예외 분류 결과가 동일하다(운영 비동기 경로와 benchmark 동기 경로의 분류 일치).
"""

from __future__ import annotations

from pathlib import Path
import sys
import time
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncio  # noqa: E402

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from services import gemini_service as gs  # noqa: E402
from tests.gemini_local_server import LocalGeminiServer  # noqa: E402

FAKE_KEY = "AIzaFAKEFAKEFAKEFAKE0123456"


def _client(url: str, *, attempts: int = 1, timeout_tuple=None) -> genai.Client:
    kwargs: dict = {
        "base_url": url,
        "retry_options": types.HttpRetryOptions(attempts=attempts),
    }
    if timeout_tuple is not None:
        kwargs["client_args"] = {"timeout": timeout_tuple}
        kwargs["async_client_args"] = {"timeout": timeout_tuple}
    return genai.Client(api_key=FAKE_KEY, http_options=types.HttpOptions(**kwargs))


def _sync_call(client: genai.Client, **extra):
    t0 = time.monotonic()
    try:
        client.interactions.create(model="m", input="x", **extra)
        return None, time.monotonic() - t0
    except Exception as exc:  # noqa: BLE001
        return exc, time.monotonic() - t0
    finally:
        client.close()


async def _async_call(client: genai.Client, **extra):
    t0 = time.monotonic()
    try:
        async with client.aio:
            await client.aio.interactions.create(model="m", input="x", **extra)
        return None, time.monotonic() - t0
    except Exception as exc:  # noqa: BLE001
        return exc, time.monotonic() - t0
    finally:
        client.close()


class SdkRetryContractTest(unittest.TestCase):
    def test_01_attempts2_retries_503_once(self) -> None:
        with LocalGeminiServer(["503"]) as srv:
            exc, _ = _sync_call(_client(srv.url, attempts=2), timeout=2)
        self.assertIsNotNone(exc)
        self.assertEqual(srv.calls, 2)

    def test_02_attempts2_also_retries_429_silently(self) -> None:
        with LocalGeminiServer(["429"]) as srv:
            exc, _ = _sync_call(_client(srv.url, attempts=2), timeout=2)
        self.assertIsNotNone(exc)
        self.assertEqual(srv.calls, 2)

    def test_03_attempts1_makes_single_call(self) -> None:
        for status in ("503", "429"):
            with self.subTest(status=status), LocalGeminiServer([status]) as srv:
                exc, _ = _sync_call(_client(srv.url, attempts=1), timeout=2)
                self.assertIsNotNone(exc)
                self.assertEqual(srv.calls, 1)

    def test_04_read_timeout_is_not_retried_by_sdk(self) -> None:
        with LocalGeminiServer(["hang:3"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url, attempts=2), timeout=0.5)
        self.assertEqual(type(exc).__name__, "APITimeoutError")
        self.assertEqual(srv.calls, 1)
        self.assertLess(elapsed, 2.0)

    def test_05_retry_after_is_honored_without_cap_or_timeout_relation(self) -> None:
        with LocalGeminiServer(["503_ra:2"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url, attempts=2), timeout=0.5)
        self.assertEqual(srv.calls, 2)
        self.assertGreaterEqual(elapsed, 1.9)  # timeout=0.5s 인데도 Retry-After 2초를 그대로 대기

    def test_06_retry_after_header_readable_from_exception(self) -> None:
        with LocalGeminiServer(["503_ra:3", "429_ra:7"]) as srv:
            exc503, _ = _sync_call(_client(srv.url), timeout=2)
            exc429, _ = _sync_call(_client(srv.url), timeout=2)
        self.assertEqual(exc503.response.headers.get("retry-after"), "3")
        self.assertEqual(exc429.response.headers.get("retry-after"), "7")


class SdkTimeoutContractTest(unittest.TestCase):
    def test_01_sdk_built_httpx_clients_have_no_default_timeout(self) -> None:
        client = genai.Client(api_key=FAKE_KEY)
        try:
            sync_t = client._api_client._httpx_client.timeout
            async_t = client._api_client._async_httpx_client.timeout
            for t in (sync_t, async_t):
                self.assertEqual((t.connect, t.read, t.write, t.pool), (None, None, None, None))
        finally:
            client.close()

    def test_02_client_args_timeout_applies_when_call_timeout_omitted(self) -> None:
        with LocalGeminiServer(["slow_ok:2"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url, timeout_tuple=(5, 0.5, 5, 5)))
        self.assertEqual(type(exc).__name__, "APITimeoutError")
        self.assertEqual(type(exc.__cause__).__name__, "ReadTimeout")
        self.assertLess(elapsed, 1.5)

    def test_03_call_timeout_overrides_client_timeout_entirely(self) -> None:
        with LocalGeminiServer(["slow_ok:1.2"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url, timeout_tuple=(5, 0.3, 5, 5)), timeout=5)
        self.assertIsNone(exc)  # client read=0.3s 가 무시되고 5초 스칼라가 적용됨
        self.assertGreaterEqual(elapsed, 1.1)

    def test_04_no_timeout_anywhere_means_unbounded_wait(self) -> None:
        with LocalGeminiServer(["slow_ok:1.2"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url))
        self.assertIsNone(exc)
        self.assertGreaterEqual(elapsed, 1.1)

    def test_05_scalar_timeout_does_not_bound_total_time_for_drip_response(self) -> None:
        with LocalGeminiServer(["drip:2.4:0.3"]) as srv:
            exc, elapsed = _sync_call(_client(srv.url), timeout=0.8)
        self.assertIsNone(exc)
        self.assertGreaterEqual(elapsed, 1.8)  # 0.8초 timeout을 크게 넘겨 성공

    def test_06_connect_timeout_is_separable_via_client_args(self) -> None:
        # 비라우팅 주소(RFC 5737 TEST-NET-1)로의 연결: 환경에 따라 즉시 실패할 수 있어 두 경우 모두 허용하되
        # 연결 시도가 read/write 값(30초)이 아니라 connect 값(0.5초) 이내에 종결되어야 한다.
        client = _client("http://192.0.2.1:81", timeout_tuple=(0.5, 30, 30, 30))
        exc, elapsed = _sync_call(client)
        self.assertIsNotNone(exc)
        self.assertLess(elapsed, 5.0)

    def test_07_production_http_options_preserve_5s_connect_and_40s_read(self) -> None:
        client = genai.Client(api_key=FAKE_KEY, http_options=gs.build_http_options())
        try:
            for httpx_client in (
                client._api_client._httpx_client,
                client._api_client._async_httpx_client,
            ):
                t = httpx_client.timeout
                self.assertEqual((t.connect, t.read, t.write, t.pool), (5.0, 40.0, 40.0, 40.0))
            self.assertIsNone(client.aio.interactions.sdk_configuration.timeout_ms)
            self.assertEqual(client.aio.interactions.sdk_configuration.retry_config.max_retries, 0)
        finally:
            client.close()


class SdkCancellationContractTest(unittest.TestCase):
    def test_01_async_cancel_closes_connection_server_side(self) -> None:
        with LocalGeminiServer(["hang:6"]) as srv:
            async def go() -> float:
                client = _client(srv.url)
                t0 = time.monotonic()
                try:
                    async with client.aio:
                        await asyncio.wait_for(
                            client.aio.interactions.create(model="m", input="x"), timeout=0.5
                        )
                except asyncio.TimeoutError:
                    pass
                finally:
                    client.close()
                elapsed = time.monotonic() - t0
                await asyncio.sleep(0.5)
                return elapsed

            elapsed = asyncio.run(go())
        self.assertLess(elapsed, 2.0)
        self.assertIn(1, srv.disconnect_after)
        self.assertLess(srv.disconnect_after[1], 1.5)  # 6초 대기 전에 연결 종료를 감지


class SdkSyncAsyncClassificationParityTest(unittest.TestCase):
    """benchmark(동기)와 운영(비동기) 경로가 같은 분류 결과를 내는지 고정합니다."""

    @staticmethod
    def _describe(exc: BaseException) -> tuple:
        mapped = gs._map_gemini_exception(exc)
        return (
            type(exc).__name__,
            gs._extract_http_status(exc),
            gs.classify_gemini_error(exc),
            type(mapped).__name__,
        )

    def test_01_http_errors_and_read_timeout_are_identical(self) -> None:
        scenarios = ["503", "429", "400", "401", "403", "404", "500", "502", "504", "hang:2"]
        for action in scenarios:
            with self.subTest(action=action), LocalGeminiServer([action]) as srv:
                tuple_t = (2, 0.4, 2, 2)
                sync_exc, _ = _sync_call(_client(srv.url, timeout_tuple=tuple_t))
                async_exc, _ = asyncio.run(_async_call(_client(srv.url, timeout_tuple=tuple_t)))
                self.assertIsNotNone(sync_exc)
                self.assertIsNotNone(async_exc)
                self.assertEqual(self._describe(sync_exc), self._describe(async_exc))


class SdkStreamingContractTest(unittest.TestCase):
    """google-genai AsyncStream + SSE 이벤트(step.delta / interaction.completed / error) 계약을 고정합니다."""

    def test_01_async_stream_parses_thought_text_deltas_and_completed(self) -> None:
        payload = '{"title":"과제","course_name":null,"due_date":null,"due_time":null,"requirements":[],"uncertain_fields":[]}'
        with LocalGeminiServer(["sse_thought"], ok_text=payload) as srv:
            async def go():
                client = _client(srv.url)
                events = []
                try:
                    async with client.aio:
                        stream = await client.aio.interactions.create(
                            model="m",
                            input="x",
                            response_format=gs.build_response_format(),
                            stream=True,
                        )
                        try:
                            async for ev in stream:
                                events.append(ev)
                        finally:
                            await stream.close()
                finally:
                    client.close()
                return events

            events = asyncio.run(go())
        self.assertEqual(srv.stream_flags, [True])
        event_types = [getattr(ev, "event_type", None) for ev in events]
        self.assertIn("interaction.created", event_types)
        self.assertIn("step.start", event_types)
        self.assertIn("step.delta", event_types)
        self.assertIn("step.stop", event_types)
        self.assertIn("interaction.completed", event_types)

    def test_02_async_stream_parses_sse_error_event(self) -> None:
        with LocalGeminiServer(["sse_error:gateway_timeout"]) as srv:
            async def go():
                client = _client(srv.url)
                events = []
                try:
                    async with client.aio:
                        stream = await client.aio.interactions.create(
                            model="m", input="x", stream=True
                        )
                        try:
                            async for ev in stream:
                                events.append(ev)
                        finally:
                            await stream.close()
                finally:
                    client.close()
                return events

            events = asyncio.run(go())
        err_events = [ev for ev in events if getattr(ev, "event_type", None) == "error"]
        self.assertEqual(len(err_events), 1)
        self.assertEqual(getattr(getattr(err_events[0], "error", None), "code", None), "gateway_timeout")


if __name__ == "__main__":
    unittest.main(verbosity=2)
