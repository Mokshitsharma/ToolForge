"""A tiny fake Petstore API on localhost, so live-test stages run offline."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

PET = {"id": 1, "name": "rex", "tag": "dog"}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass

    def _send(self, status, body=None):
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/v1/pets":
            self._send(200, [PET])
        elif path == "/v1/pets/1":
            self._send(200, PET)
        else:
            self._send(404, {"message": "not found"})

    def do_POST(self):
        self._send(201, PET)

    def do_PUT(self):
        self._send(200, {"updated": True})

    def do_DELETE(self):
        self._send(204)


@pytest.fixture
def fake_api(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    monkeypatch.setenv("PETSTORE_BASE_URL", url)  # generated servers read <NAME>_BASE_URL
    monkeypatch.setenv("TOOLFORGE_ALLOW_PRIVATE_NETWORK", "1")  # the fake API is on localhost
    yield url
    server.shutdown()


@pytest.fixture
def mock_api():
    from mockapi import MockAPI

    api = MockAPI().start()
    yield api
    api.stop()
