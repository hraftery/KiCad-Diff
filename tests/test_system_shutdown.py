"""System tests for webserver shutdown triggers.

Exercises the explicit local POST /shutdown endpoint, the heartbeat-protected
idle timeout used by plugin launches, and the unauthenticated/remote rejection
path against a real kidiff subprocess.
"""

import contextlib
import subprocess
import time
import urllib.error
import urllib.request

from conftest import SYSTEM_MARKS
import system_helpers as helpers


pytestmark = SYSTEM_MARKS


def _start_kidiff(repo, board_relpath, rev1, rev2, output_dir, port, extra_args=None):
    cmd = [
        helpers.KIDIFF_PYTHON,
        helpers.KIDIFF_SCRIPT,
        str(repo / board_relpath),
        "-a", rev1,
        "-b", rev2,
        "-o", str(output_dir),
        "-p", str(port),
        "--no-browser",
    ]
    if extra_args:
        cmd += list(extra_args)

    return subprocess.Popen(
        cmd,
        cwd=helpers.REPO_ROOT,
        env=helpers.build_kidiff_env(helpers.find_kicad_cli()),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _post(url, headers=None):
    request = urllib.request.Request(
        url, data=b"", method="POST", headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def _stop_process(proc):
    with contextlib.suppress(Exception):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=5)


def test_shutdown_endpoint_requires_header_and_stops_server(
    tmp_path, git_repo
):
    repo, board_relpath, rev1, rev2 = git_repo
    port = helpers.free_port()
    proc = _start_kidiff(
        repo, board_relpath, rev1, rev2, tmp_path / "out", port
    )
    try:
        url = helpers.wait_for_server(proc, port)
        base = url.rsplit("/web/index.html", 1)[0]

        status, _body = _post(base + "/shutdown")
        assert status == 403
        assert proc.poll() is None

        status, body = _post(
            base + "/shutdown", headers={"X-Kidiff-Shutdown": "1"}
        )
        assert status == 200
        assert "stopped" in body
        assert proc.wait(timeout=10) == 0
        output = proc.stdout.read()
        assert "Received stop signal from web client, exiting..." in output
    finally:
        _stop_process(proc)


def test_idle_timeout_exits_without_heartbeat(tmp_path, git_repo):
    repo, board_relpath, rev1, rev2 = git_repo
    port = helpers.free_port()
    proc = _start_kidiff(
        repo,
        board_relpath,
        rev1,
        rev2,
        tmp_path / "out",
        port,
        extra_args=["--shutdown-when-idle", "1"],
    )
    try:
        helpers.wait_for_server(proc, port)
        deadline = time.time() + 15
        while time.time() < deadline and proc.poll() is None:
            time.sleep(0.1)
        assert proc.poll() == 0
    finally:
        _stop_process(proc)


def test_heartbeat_keeps_idle_server_alive_until_explicit_shutdown(
    tmp_path, git_repo
):
    repo, board_relpath, rev1, rev2 = git_repo
    port = helpers.free_port()
    proc = _start_kidiff(
        repo,
        board_relpath,
        rev1,
        rev2,
        tmp_path / "out",
        port,
        extra_args=["--shutdown-when-idle", "1"],
    )
    try:
        url = helpers.wait_for_server(proc, port)
        base = url.rsplit("/web/index.html", 1)[0]

        for _ in range(5):
            with urllib.request.urlopen(base + "/heartbeat", timeout=5) as response:
                assert response.status == 204
            time.sleep(0.3)

        assert proc.poll() is None

        status, _body = _post(
            base + "/shutdown", headers={"X-Kidiff-Shutdown": "1"}
        )
        assert status == 200
        assert proc.wait(timeout=10) == 0
    finally:
        _stop_process(proc)
