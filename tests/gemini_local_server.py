"""로컬 Gemini 호환 mock HTTP 서버 (실제 Gemini API 호출 없음).

`POST /<version>/interactions` 요청에 스크립트된 동작으로 응답합니다. MockTransport와 달리 **실제 소켓**을 쓰므로
httpx의 connect/read timeout, 느린(drip) 응답, 클라이언트 연결 종료 감지를 현실적으로 검증할 수 있습니다.

동작 스크립트(요청 순서대로 소비, 마지막 항목은 이후 요청에 반복 적용):
  - ``"ok"``                : 200 + 유효한 Interaction JSON (``ok_text``)
  - ``"503"`` ``"429"`` ``"500"`` ``"502"`` ``"504"`` ``"400"`` ``"401"`` ``"403"`` ``"404"``: 해당 HTTP 오류
  - ``"503_ra:<초>"`` / ``"429_ra:<초>"`` : ``Retry-After`` 헤더가 붙은 오류
  - ``"slow_503:<초>"``     : 지정 시간 대기 후 503
  - ``"hang:<초>"``         : 응답 없이 대기(클라이언트 종료 감지), 이후 연결 종료
  - ``"slow_ok:<초>"``      : 지정 시간 대기 후 200
  - ``"drip:<총초>:<간격>"``: 200 헤더 전송 후 body를 간격마다 조금씩 전송(총 시간 동안)
"""

from __future__ import annotations

import json
import select
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional


def interaction_body(text: str) -> bytes:
    return json.dumps(
        {
            "id": "local-interaction",
            "status": "completed",
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": text}]}],
        }
    ).encode("utf-8")


def _sse_frame(event_type: str, payload: dict) -> bytes:
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")


def sse_interaction_frames(
    text: str,
    *,
    chunk_count: int = 2,
    include_thought: bool = False,
    status: str = "completed",
    include_completed: bool = True,
) -> list[bytes]:
    frames: list[bytes] = [
        _sse_frame(
            "interaction.created",
            {
                "event_type": "interaction.created",
                "interaction": {"id": "local-interaction", "status": "in_progress"},
            },
        )
    ]
    step_index = 0
    if include_thought:
        frames.append(
            _sse_frame(
                "step.start",
                {"event_type": "step.start", "index": step_index, "step": {"type": "thought"}},
            )
        )
        frames.append(
            _sse_frame(
                "step.delta",
                {
                    "event_type": "step.delta",
                    "index": step_index,
                    "delta": {
                        "type": "thought_summary",
                        "content": {"type": "text", "text": "thinking..."},
                    },
                },
            )
        )
        frames.append(
            _sse_frame("step.stop", {"event_type": "step.stop", "index": step_index})
        )
        step_index += 1

    frames.append(
        _sse_frame(
            "step.start",
            {"event_type": "step.start", "index": step_index, "step": {"type": "model_output"}},
        )
    )
    if text:
        n_chunks = max(1, min(chunk_count, len(text)))
        step = max(len(text) // n_chunks, 1)
        pos = 0
        while pos < len(text):
            piece = text[pos : pos + step]
            pos += step
            frames.append(
                _sse_frame(
                    "step.delta",
                    {
                        "event_type": "step.delta",
                        "index": step_index,
                        "delta": {"type": "text", "text": piece},
                    },
                )
            )
    frames.append(_sse_frame("step.stop", {"event_type": "step.stop", "index": step_index}))

    if include_completed:
        frames.append(
            _sse_frame(
                "interaction.completed",
                {
                    "event_type": "interaction.completed",
                    "interaction": {"id": "local-interaction", "status": status},
                },
            )
        )
    return frames


class LocalGeminiServer:
    """스크립트 기반 로컬 서버. ``with LocalGeminiServer([...]) as srv:`` 로 사용합니다."""

    def __init__(self, script: list[str], ok_text: str = "{}") -> None:
        self.script = list(script) or ["ok"]
        self.ok_text = ok_text
        self.calls = 0
        self.models: list = []  # 요청 본문에서 읽은 model 값(호출 순서)
        self.stream_flags: list[bool] = []  # 요청 본문에서 읽은 stream 여부(호출 순서)
        self.call_times: list[float] = []
        # 호출 번호(1부터) -> 요청 수신 후 클라이언트 연결 종료를 감지하기까지 걸린 시간(초)
        self.disconnect_after: dict[int, float] = {}
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:  # noqa: D401
                pass

            def handle(self) -> None:  # 클라이언트 중단으로 인한 소켓 오류 소음 억제
                try:
                    super().handle()
                except OSError:
                    pass

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                try:
                    body_json = json.loads(raw or b"{}")
                except (ValueError, AttributeError):
                    body_json = {}
                is_stream = bool(body_json.get("stream")) if isinstance(body_json, dict) else False
                outer.models.append(body_json.get("model") if isinstance(body_json, dict) else None)
                outer.stream_flags.append(is_stream)
                outer._respond(self, is_stream=is_stream)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def __enter__(self) -> "LocalGeminiServer":
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    # ------------------------------------------------------------------
    def _next_action(self) -> tuple[int, str]:
        with self._lock:
            self.calls += 1
            idx = self.calls
            self.call_times.append(time.monotonic())
        action = self.script[min(idx - 1, len(self.script) - 1)]
        return idx, action

    def _wait_watching_disconnect(self, handler: BaseHTTPRequestHandler, idx: int, seconds: float) -> bool:
        """seconds 동안 대기하며 클라이언트 연결 종료를 감지합니다. 종료 감지 시 True."""
        start = time.monotonic()
        while time.monotonic() - start < seconds:
            ready, _, _ = select.select([handler.connection], [], [], 0.02)
            if ready:
                try:
                    if handler.connection.recv(1, 0x2) == b"":  # MSG_PEEK: 상대가 연결을 닫았는지 확인
                        self.disconnect_after[idx] = round(time.monotonic() - start, 3)
                        return True
                except OSError:
                    self.disconnect_after[idx] = round(time.monotonic() - start, 3)
                    return True
        return False

    def _send(self, handler: BaseHTTPRequestHandler, status: int, body: bytes, headers: Optional[dict] = None) -> None:
        handler.send_response(status)
        handler.send_header("content-type", "application/json")
        for key, value in (headers or {}).items():
            handler.send_header(key, value)
        handler.send_header("content-length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def _send_sse(
        self,
        handler: BaseHTTPRequestHandler,
        idx: int,
        frames: list[bytes],
        *,
        gap_s: float = 0.0,
    ) -> None:
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.send_header("cache-control", "no-cache")
        handler.send_header("connection", "close")
        handler.end_headers()
        handler.close_connection = True
        for i, frame in enumerate(frames):
            handler.wfile.write(frame)
            handler.wfile.flush()
            if gap_s > 0 and i < len(frames) - 1:
                if self._wait_watching_disconnect(handler, idx, gap_s):
                    return

    def _respond(self, handler: BaseHTTPRequestHandler, *, is_stream: bool = False) -> None:
        idx, action = self._next_action()
        name, _, rest = action.partition(":")
        if name == "ok":
            if is_stream:
                self._send_sse(handler, idx, sse_interaction_frames(self.ok_text))
            else:
                self._send(handler, 200, interaction_body(self.ok_text))
        elif name.split("_")[0].isdigit():
            status = int(name.split("_")[0])
            headers = {}
            if name.endswith("_ra"):
                headers["Retry-After"] = rest
            err = {"error": {"code": status, "message": "mock error", "status": "MOCK"}}
            self._send(handler, status, json.dumps(err).encode(), headers)
        elif name == "slow_503":
            if not self._wait_watching_disconnect(handler, idx, float(rest)):
                err = {"error": {"code": 503, "message": "mock slow error", "status": "UNAVAILABLE"}}
                self._send(handler, 503, json.dumps(err).encode())
        elif name == "hang":
            self._wait_watching_disconnect(handler, idx, float(rest))
        elif name == "slow_ok":
            if not self._wait_watching_disconnect(handler, idx, float(rest)):
                if is_stream:
                    self._send_sse(handler, idx, sse_interaction_frames(self.ok_text))
                else:
                    self._send(handler, 200, interaction_body(self.ok_text))
        elif name == "drip":
            total_s, gap_s = (float(x) for x in rest.split(":"))
            if is_stream:
                chunks = max(int(total_s / gap_s), 2)
                frames = sse_interaction_frames(self.ok_text, chunk_count=chunks)
                self._send_sse(handler, idx, frames, gap_s=gap_s)
            else:
                body = interaction_body(self.ok_text)
                handler.send_response(200)
                handler.send_header("content-type", "application/json")
                handler.send_header("content-length", str(len(body)))
                handler.end_headers()
                chunks = max(int(total_s / gap_s), 1)
                step = max(len(body) // chunks, 1)
                sent = 0
                while sent < len(body):
                    handler.wfile.write(body[sent:sent + step])
                    handler.wfile.flush()
                    sent += step
                    if sent < len(body) and self._wait_watching_disconnect(handler, idx, gap_s):
                        return
        elif name == "sse_thought":
            self._send_sse(
                handler,
                idx,
                sse_interaction_frames(self.ok_text, chunk_count=3, include_thought=True),
            )
        elif name == "sse_error":
            err_code = rest or "unavailable"
            frames = [
                _sse_frame(
                    "interaction.created",
                    {
                        "event_type": "interaction.created",
                        "interaction": {"id": "local-interaction", "status": "in_progress"},
                    },
                ),
                _sse_frame(
                    "error",
                    {
                        "event_type": "error",
                        "error": {"code": err_code, "message": "mock sse error"},
                    },
                ),
            ]
            self._send_sse(handler, idx, frames)
        elif name == "sse_incomplete":
            self._send_sse(
                handler,
                idx,
                sse_interaction_frames(self.ok_text, status=rest or "incomplete"),
            )
        elif name == "sse_no_completed":
            self._send_sse(
                handler,
                idx,
                sse_interaction_frames(self.ok_text, include_completed=False),
            )
        else:  # pragma: no cover
            raise ValueError(f"unknown action: {action}")
