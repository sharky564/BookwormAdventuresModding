"""The Mod Builder's window: what happens with one, without one, and next to a running copy."""

import os
import sys
import types
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modkit import appwindow, webui  # noqa: E402


@pytest.fixture
def taken():
    srv, url = webui._bind("127.0.0.1", 0)
    yield srv.server_address[1], url
    srv.server_close()


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(webui.webbrowser, "open", urls.append)
    return urls


def test_a_port_in_use_is_noticed(taken):
    with pytest.raises(OSError):
        webui._bind("127.0.0.1", taken[0])


def test_closing_the_window_stops_the_server(taken, opened, monkeypatch):
    """Also next to a copy that is already running: the window gets a port of its own."""
    seen = []

    def run(url, busy):
        seen.append((url, urllib.request.urlopen(url, timeout=5).status, busy()))
        return True

    monkeypatch.setattr(appwindow, "run", run)
    webui.serve(port=taken[0])
    (url, status, busy), = seen
    assert url != taken[1] and status == 200 and not busy and not opened
    with pytest.raises(OSError):
        urllib.request.urlopen(url, timeout=5)


def test_without_a_window_the_running_copy_opens_in_the_browser(taken, opened, monkeypatch):
    monkeypatch.setattr(appwindow, "run", lambda url, busy: False)
    webui.serve(port=taken[0])
    assert opened == [taken[1]]


def _fake_webview(renderer, window):
    """pywebview as far as run() uses it."""

    class Event(list):
        def __iadd__(self, handler):
            self.append(handler)
            return self

    window.events = types.SimpleNamespace(initialized=Event(), closing=Event())

    def start(**_):
        if all(h(renderer) is not False for h in window.events.initialized):
            window.opened = True
            for h in window.events.closing:
                h(window)

    return types.SimpleNamespace(create_window=lambda *a, **k: window, start=start)


@pytest.mark.parametrize("renderer,busy", [("edgechromium", False), ("edgechromium", True), ("mshtml", False)])
def test_the_window_needs_a_modern_web_view(monkeypatch, renderer, busy):
    window = types.SimpleNamespace(opened=False, confirm_close=None)
    monkeypatch.setitem(sys.modules, "webview", _fake_webview(renderer, window))
    shown = appwindow.run("http://x/", busy=lambda: busy)
    assert shown == window.opened == (renderer != "mshtml")
    assert window.confirm_close == (busy if shown else None)  # asks first while it works


def test_no_pywebview_means_no_window(monkeypatch):
    monkeypatch.setitem(sys.modules, "webview", None)
    assert appwindow.run("http://x/") is False
