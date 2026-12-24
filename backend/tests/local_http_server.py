"""A real HTTP/1.1 server on 127.0.0.1 for the provider client's network tests.

Each test gives a `respond(connection, request)` function that writes whatever bytes it wants,
as slowly as it wants, so the tests can reproduce servers that answer normally, never answer,
drip their headers or body, or close the connection. The server counts TCP connections and
requests, supports keep-alive (a connection serves requests until the client closes it or
`respond` returns False) and stops every handler when the test ends.
"""

import json
import socket
import socketserver
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

type Respond = Callable[[socket.socket, bytes, threading.Event], bool | None]


class _Server(socketserver.ThreadingTCPServer):
    # socketserver's listen backlog is 5. With more simultaneous connection attempts, Linux drops
    # the extra SYNs and the client retries after about a second, which looked like a request
    # timing out in the parallel-pool test on CI. A deep backlog takes the server out of the timing.
    request_queue_size = 128


class LocalServer:
    def __init__(self, respond: Respond) -> None:
        self._respond = respond
        self._lock = threading.Lock()
        self.connections = 0
        self.requests = 0
        self.active = 0
        self.max_active = 0
        self.stopping = threading.Event()
        server = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                server._handle(self.request)

        self._server = _Server(("127.0.0.1", 0), Handler, bind_and_activate=True)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def url(self, path: str = "/v4") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _count(self, field: str, change: int = 1) -> None:
        with self._lock:
            setattr(self, field, getattr(self, field) + change)
            self.max_active = max(self.max_active, self.active)

    def _handle(self, connection: socket.socket) -> None:
        self._count("connections")
        connection.settimeout(0.1)
        buffer = b""
        try:
            while not self.stopping.is_set():
                try:
                    data = connection.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    return
                buffer += data
                while b"\r\n\r\n" in buffer:
                    request, buffer = buffer.split(b"\r\n\r\n", 1)
                    self._count("requests")
                    self._count("active")
                    try:
                        keep_open = self._respond(connection, request, self.stopping)
                    finally:
                        self._count("active", -1)
                    if keep_open is False:
                        return
        except OSError:
            return

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self._server.shutdown()
        self._server.server_close()


@contextmanager
def local_server(respond: Respond) -> Iterator[LocalServer]:
    server = LocalServer(respond)
    server.start()
    try:
        yield server
    finally:
        server.stop()


def response_bytes(body: bytes, status: str = "200 OK", headers: dict[str, str] | None = None) -> bytes:
    lines = [f"HTTP/1.1 {status}", "Content-Type: application/json", f"Content-Length: {len(body)}"]
    lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def json_reply(payload: Any, *, delay: float = 0.0, status: str = "200 OK") -> Respond:
    body = json.dumps(payload).encode()

    def respond(connection: socket.socket, _request: bytes, stopping: threading.Event) -> None:
        if delay:
            stopping.wait(delay)
        connection.sendall(response_bytes(body, status))

    return respond


def drip(data: bytes, interval: float, *, after: bytes = b"") -> Respond:
    """Sends `after` at once, then `data` one byte every `interval` seconds (forever if it repeats)."""

    def respond(connection: socket.socket, _request: bytes, stopping: threading.Event) -> bool:
        if after:
            connection.sendall(after)
        for byte in data:
            if stopping.wait(interval):
                break
            try:
                connection.sendall(bytes([byte]))
            except OSError:
                break
        return False

    return respond


def silent(_connection: socket.socket, _request: bytes, stopping: threading.Event) -> bool:
    stopping.wait(30)
    return False


def elapsed(start: float) -> float:
    return time.monotonic() - start
