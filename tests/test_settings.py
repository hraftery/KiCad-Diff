"""Unit tests for settings.run_cmd and run_cmd_status.

run_cmd is the shared wrapper for every external tool. Callers that parse
structured output use run_cmd_status so a failed command can be reported
instead of crashing on its half-written payload.
"""

import sys

import settings


def test_run_cmd_returns_stdout_and_stderr(tmp_path):
    stdout, stderr = settings.run_cmd(
        str(tmp_path),
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"],
    )

    assert stdout == "out"
    assert stderr.strip() == "err"


def test_run_cmd_status_returns_exit_code(tmp_path):
    stdout, _stderr, ret = settings.run_cmd_status(
        str(tmp_path),
        [sys.executable, "-c", "print('out'); raise SystemExit(3)"],
    )

    assert stdout == "out"
    assert ret == 3


def test_run_cmd_can_preserve_file_contents(tmp_path):
    """File extracts must keep their trailing newline and indentation."""

    stdout, _stderr = settings.run_cmd(
        str(tmp_path),
        [sys.executable, "-c", "import sys; sys.stdout.write('  line\\n')"],
        strip_output=False,
    )

    assert stdout == "  line\n"


def test_failed_command_prints_its_stderr_without_verbose(tmp_path, capsys):
    settings.run_cmd(
        str(tmp_path),
        [sys.executable, "-c", "import sys; print('it broke', file=sys.stderr); raise SystemExit(1)"],
    )

    captured = capsys.readouterr()

    assert "it broke" in captured.err


def test_failed_command_can_suppress_its_stderr(tmp_path, capsys):
    """A probe whose non-zero exit is an expected answer stays quiet, but the
    caller still receives the stderr to make its own decision."""

    stdout, stderr = settings.run_cmd(
        str(tmp_path),
        [sys.executable, "-c", "import sys; print('not a repo', file=sys.stderr); raise SystemExit(1)"],
        report_stderr=False,
    )

    captured = capsys.readouterr()

    assert captured.err == ""
    assert captured.out == ""
    assert stdout == ""
    assert "not a repo" in stderr


def test_run_cmd_status_suppresses_its_stderr_too(tmp_path, capsys):
    stdout, stderr, ret = settings.run_cmd_status(
        str(tmp_path),
        [sys.executable, "-c", "import sys; print('quiet', file=sys.stderr); raise SystemExit(4)"],
        report_stderr=False,
    )

    captured = capsys.readouterr()

    assert ret == 4
    assert captured.err == ""
    assert "quiet" in stderr


def test_verbose_still_prints_suppressed_stderr(tmp_path, capsys, monkeypatch):
    """-vvv is an explicit request for the raw streams, flag or not."""

    monkeypatch.setattr(settings, "verbose", 3)

    settings.run_cmd(
        str(tmp_path),
        [sys.executable, "-c", "import sys; print('raw detail', file=sys.stderr); raise SystemExit(1)"],
        report_stderr=False,
    )

    captured = capsys.readouterr()

    assert "raw detail" in captured.out
