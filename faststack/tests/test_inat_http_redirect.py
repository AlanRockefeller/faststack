"""An iNaturalist or MycoMap token goes only to the host it was meant for.

Uses servers on 127.0.0.1 and a made-up token.
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from faststack.inat.http import HttpClient

TOKEN = {"Authorization": "Bearer made-up-token"}


class _Server:
    """Answers /start with a redirect to ``location`` and anything else with {}."""

    def __init__(self, status=302):
        self.location = ""
        self.seen: list[tuple[str, str, dict]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.seen.append((self.command, self.path, headers))
                redirect = self.path == "/start"
                self.send_response(status if redirect else 200)
                if redirect:
                    self.send_header("Location", outer.location)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _answer

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.http.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


@pytest.fixture
def servers(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    api, other = _Server(), _Server()
    yield api, other
    api.close()
    other.close()


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_token_is_not_sent_on_to_another_host(servers, method):
    api, other = servers
    api.location = f"{other.url}/landing"

    HttpClient("FastStack-test").request(method, f"{api.url}/start", headers=TOKEN)

    assert api.seen[0][2]["authorization"] == TOKEN["Authorization"]
    ((_, path, headers),) = other.seen
    assert path == "/landing"
    assert "authorization" not in headers
    assert headers["user-agent"] == "FastStack-test"


def test_token_survives_a_redirect_on_the_same_host(servers):
    api, _ = servers
    api.location = "/moved"

    HttpClient("FastStack-test").request("GET", f"{api.url}/start", headers=TOKEN)

    assert [path for _, path, _ in api.seen] == ["/start", "/moved"]
    assert api.seen[1][2]["authorization"] == TOKEN["Authorization"]
