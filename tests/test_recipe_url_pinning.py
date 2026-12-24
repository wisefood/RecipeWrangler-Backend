"""The URL fetcher connects to the address it checked, and gives up on time (RW-13).

It used to check the name with getaddrinfo and then let `requests` resolve it
again, a window in which a DNS answer could switch to an internal address;
and its 10 s timeout applied per read, so a server dripping bytes could hold
the thread for hours.
"""

from __future__ import annotations

import http.server
import socket
import threading
import time

import pytest

from recipe_wrangler.utils import recipe_url as U
from recipe_wrangler.utils.recipe_url import RecipeUrlError

PAGE = b"<html><body>hello</body></html>"
_REAL_GETADDRINFO = socket.getaddrinfo


def _literal(host) -> bool:
    """Connecting to an address literal also calls getaddrinfo, without DNS: let those through."""
    import ipaddress

    try:
        ipaddress.ip_address(str(host))
        return True
    except ValueError:
        return False


class _Handler(http.server.BaseHTTPRequestHandler):
    seen_hosts: list[str] = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        _Handler.seen_hosts.append(self.headers.get("Host"))
        if self.path.startswith("/redirect-internal"):
            self.send_response(302)
            self.send_header("Location", "http://internal.test/admin")
            self.end_headers()
            return
        if self.path.startswith("/drip"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            try:
                for _ in range(50):
                    self.wfile.write(b"a")
                    self.wfile.flush()
                    time.sleep(0.2)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)


@pytest.fixture
def server():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    _Handler.seen_hosts = []
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def _public_dns(port, lookups):
    """Resolve recipes.test to a public-looking address, and internal.test to a private one."""

    def fake_getaddrinfo(host, *args, **kwargs):
        if _literal(host):
            return _REAL_GETADDRINFO(host, *args, **kwargs)
        lookups.append(host)
        if host == "internal.test":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 80))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]

    return fake_getaddrinfo


def test_the_name_is_resolved_once_and_the_checked_address_is_used(server, monkeypatch):
    lookups = []

    def fake_getaddrinfo(host, *args, **kwargs):
        if _literal(host):
            return _REAL_GETADDRINFO(host, *args, **kwargs)
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", server))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    real_pinned = U._pinned_get
    calls = []

    def pinned(url, ip, **kw):
        calls.append(ip)
        return real_pinned(url.replace("recipes.test", f"recipes.test:{server}"), "127.0.0.1", **kw)

    monkeypatch.setattr(U, "_pinned_get", pinned)
    html, _final = U.fetch_bounded("http://recipes.test/page")
    assert html == PAGE.decode()
    assert lookups == ["recipes.test"]  # the client did not resolve it again
    assert calls == ["93.184.216.34"]  # it connected to the address that was checked
    assert _Handler.seen_hosts == [f"recipes.test:{server}"]  # and still asked for the site by name


def test_a_redirect_to_an_internal_address_is_refused(server, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns(server, []))
    real_pinned = U._pinned_get
    monkeypatch.setattr(U, "_pinned_get", lambda url, ip, **kw: real_pinned(
        url.replace("recipes.test", f"recipes.test:{server}"), "127.0.0.1", **kw))
    with pytest.raises(RecipeUrlError, match="Private"):
        U.fetch_bounded("http://recipes.test/redirect-internal")


def test_a_dripping_server_is_cut_off_by_the_deadline(server, monkeypatch):
    monkeypatch.setenv("RW_URL_FETCH_DEADLINE_S", "1")
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns(server, []))
    real_pinned = U._pinned_get
    monkeypatch.setattr(U, "_pinned_get", lambda url, ip, **kw: real_pinned(
        url.replace("recipes.test", f"recipes.test:{server}"), "127.0.0.1", **kw))
    started = time.monotonic()
    with pytest.raises(RecipeUrlError, match="too long"):
        U.fetch_bounded("http://recipes.test/drip", timeout=5)
    assert time.monotonic() - started < 3


def test_private_names_are_still_refused_before_any_connection(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))])
    monkeypatch.setattr(U, "_pinned_get", lambda *a, **k: pytest.fail("must not connect"))
    with pytest.raises(RecipeUrlError):
        U.fetch_bounded("http://metadata.test/latest")
