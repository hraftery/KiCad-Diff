"""Unit tests for the kidiff webserver's disconnect and shutdown handling.

Browsers sometimes abort an initial request before headers are written. That
should not print a traceback during normal use, but verbose mode keeps the
raw error output for diagnosis. The shutdown endpoint and idle tracker are
tested here without wx or a full kidiff run.
"""

import threading

import pytest

import settings
import web_server


def _report(error):
    server = web_server.KidiffHTTPServer.__new__(web_server.KidiffHTTPServer)
    try:
        raise error
    except Exception:
        server.handle_error(None, ("127.0.0.1", 1))


@pytest.mark.parametrize(
    "error",
    [BrokenPipeError, ConnectionResetError, ConnectionAbortedError],
)
def test_aborted_browser_requests_are_quiet_by_default(monkeypatch, capsys, error):
    monkeypatch.setattr(settings, "verbose", 0)

    _report(error(32, "Broken pipe"))

    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "error",
    [BrokenPipeError, ConnectionResetError, ConnectionAbortedError],
)
def test_verbose_keeps_aborted_request_tracebacks(monkeypatch, capsys, error):
    monkeypatch.setattr(settings, "verbose", 1)

    _report(error(32, "Broken pipe"))

    stderr = capsys.readouterr().err
    # The stdlib report says "Exception happened" on Python 3.7 and
    # "Exception occurred" on newer versions, so match the stable part.
    assert "during processing of request" in stderr
    assert error.__name__ in stderr


def test_other_server_errors_still_print(monkeypatch, capsys):
    monkeypatch.setattr(settings, "verbose", 0)

    _report(RuntimeError("real server failure"))

    stderr = capsys.readouterr().err
    assert "during processing of request" in stderr
    assert "real server failure" in stderr


class _FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_activity_tracker_expires_only_after_timeout():
    clock = _FakeClock()
    tracker = web_server.ActivityTracker(timeout=10, clock=clock)
    assert tracker.idle_for() == 0
    assert tracker.expired() is False

    clock.now = 9.0
    assert tracker.expired() is False

    tracker.touch()
    clock.now = 18.0
    assert tracker.expired() is False

    clock.now = 28.0
    assert tracker.expired() is True

    disabled = web_server.ActivityTracker(timeout=0, clock=clock)
    clock.now = 1000.0
    assert disabled.expired() is False


def test_idle_watchdog_shuts_down_server_and_can_be_disabled():
    class FakeServer:
        def __init__(self):
            self.shutdown_called = threading.Event()

        def shutdown(self):
            self.shutdown_called.set()

    server = FakeServer()
    tracker = web_server.ActivityTracker(timeout=0.05)
    stop_event = web_server.start_idle_watchdog(
        server, tracker, poll_interval=0.01
    )
    assert stop_event is not None
    try:
        assert server.shutdown_called.wait(2.0)
    finally:
        stop_event.set()

    disabled = web_server.start_idle_watchdog(
        FakeServer(), web_server.ActivityTracker(timeout=0)
    )
    assert disabled is None


def test_trigger_server_shutdown_runs_on_a_separate_thread():
    class FakeServer:
        def __init__(self):
            self.called = threading.Event()
            self.thread_id = None

        def shutdown(self):
            self.thread_id = threading.get_ident()
            self.called.set()

    server = FakeServer()
    thread = web_server.trigger_server_shutdown(server)
    assert server.called.wait(2.0)
    thread.join(timeout=2.0)
    assert server.thread_id != threading.get_ident()


@pytest.mark.parametrize(
    "path,headers,expected",
    [
        ("/shutdown", {"X-Kidiff-Shutdown": "1"}, True),
        ("/shutdown?from=button", {"X-Kidiff-Shutdown": "1"}, True),
        ("/shutdown", {}, False),
        ("/shutdown", {"X-Kidiff-Shutdown": "0"}, False),
        ("/web/index.html", {"X-Kidiff-Shutdown": "1"}, False),
    ],
)
def test_is_shutdown_request_requires_header(path, headers, expected):
    assert web_server.is_shutdown_request(path, headers) is expected
