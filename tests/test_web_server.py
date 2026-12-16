"""Unit tests for the kidiff webserver's disconnect handling.

Browsers sometimes abort an initial request before headers are written. That
should not print a traceback during normal use, but verbose mode keeps the
raw error output for diagnosis.
"""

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
    assert "Exception occurred during processing of request" in stderr
    assert error.__name__ in stderr


def test_other_server_errors_still_print(monkeypatch, capsys):
    monkeypatch.setattr(settings, "verbose", 0)

    _report(RuntimeError("real server failure"))

    stderr = capsys.readouterr().err
    assert "Exception occurred during processing of request" in stderr
    assert "real server failure" in stderr
