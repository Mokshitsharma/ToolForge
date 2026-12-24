"""The tester with a local OpenAI-compatible server, played here by a small HTTP server."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from toolforge import tester


@pytest.fixture
def server(monkeypatch):
    seen: list[tuple[str, dict]] = []
    replies: list[tuple[int, dict]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            status, body = replies.pop(0)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    monkeypatch.setenv("TOOLFORGE_LOCAL_URL", f"http://127.0.0.1:{http.server_port}/v1/")
    yield seen, replies
    http.shutdown()
    http.server_close()


def _reply(**message) -> tuple[int, dict]:
    return 200, {"choices": [{"message": {"role": "assistant", "content": None, **message}}]}


def test_tool_calls_come_back_in_the_shape_the_tester_reads(server):
    seen, replies = server
    call = {"id": "1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}
    replies.append(_reply(tool_calls=[call]))
    local = tester.make_tester("local")
    message = local.client.chat.completions.create(model=local.model, messages=[], tools=[]).choices[0].message
    assert message.tool_calls[0].function.name == "f"
    assert json.loads(message.tool_calls[0].function.arguments) == {"a": 1}
    path, body = seen[0]
    assert path == "/v1/chat/completions"
    assert body["chat_template_kwargs"] == {"enable_thinking": False} and body["temperature"] == 0


def test_a_plain_reply_has_no_tool_calls(server):
    server[1].append(_reply(content="done"))
    message = tester.LocalTester().client.chat.completions.create(model="m", messages=[]).choices[0].message
    assert message.tool_calls is None and message.content == "done"


def test_server_errors_are_not_hidden(server):
    server[1].append((500, {"error": "boom"}))
    with pytest.raises(httpx.HTTPStatusError):
        tester.LocalTester().client.chat.completions.create(model="m", messages=[])
