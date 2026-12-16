"""Servidor HTTP falso da Cloud API da Meta (spec whatsapp-channel): nenhum teste chama a Meta."""

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Responder = Callable[[int, dict[str, Any]], tuple[int, Any]]


def ok(n: int, body: dict[str, Any]) -> tuple[int, Any]:
    return 200, {"messages": [{"id": f"wamid.{n}"}]}


@dataclass
class Request:
    path: str
    headers: dict[str, str]
    body: dict[str, Any]
    method: str = "POST"


@dataclass
class FakeMeta:
    url: str
    requests: list[Request] = field(default_factory=list)
    responder: Responder = ok
    extra_headers: dict[str, str] = field(default_factory=dict)  # ex.: Location, nos redirects

    def phones(self) -> list[str]:
        return [r.body["to"] for r in self.requests]


@contextmanager
def fake_meta(responder: Responder = ok) -> Iterator[FakeMeta]:
    meta = FakeMeta(url="", responder=responder)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            body = json.loads(raw)
            meta.requests.append(
                Request(self.path, {k.lower(): v for k, v in self.headers.items()}, body)
            )
            status, payload = meta.responder(len(meta.requests), body)
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for key, value in meta.extra_headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # só para provar que um redirect foi seguido
            headers = {k.lower(): v for k, v in self.headers.items()}
            meta.requests.append(Request(self.path, headers, {}, method="GET"))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    meta.url = f"http://127.0.0.1:{server.server_port}/v23.0"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield meta
    finally:
        server.shutdown()
        server.server_close()
