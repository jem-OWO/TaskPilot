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


class LocalGeminiServer:
    """스크립트 기반 로컬 서버. ``with LocalGeminiServer([...]) as srv:`` 로 사용합니다."""

    def __init__(self, script: list[str], ok_text: str = "{}") -> None:
        self.script = list(script) or ["ok"]
        self.ok_text = ok_text
        self.calls = 0
        self.models: list = []  # 요청 본문에서 읽은 model 값(호출 순서)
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
                    outer.models.append(json.loads(raw or b"{}").get("model"))
                except (ValueError, AttributeError):
                    outer.models.append(None)
                outer._respond(self)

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

    def _respond(self, handler: BaseHTTPRequestHandler) -> None:
        idx, action = self._next_action()
        name, _, rest = action.partition(":")
        if name == "ok":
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
                self._send(handler, 200, interaction_body(self.ok_text))
        elif name == "drip":
            total_s, gap_s = (float(x) for x in rest.split(":"))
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
        else:  # pragma: no cover
            raise ValueError(f"unknown action: {action}")
