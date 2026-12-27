"""Unit and process-lifecycle tests for kidiff/launcher.py.

These tests exercise command construction, environment setup, detach flags,
state persistence, replacement, stale-state safety, port conflicts and cleanup
using real Python child processes — without launching wxPython or KiCad.
"""

import atexit
import contextlib
import json
import os
import socket
import subprocess
import sys
import textwrap
import time

import pytest

import launcher
import system_helpers as helpers
import tool_paths


def _free_port():
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_until(predicate, timeout=5.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _write_stub_server(script_path):
    """Write a lightweight Python script mimicking a detached kidiff process.

    It binds the port given via ``-p`` (or 0 to skip binding), writes its
    startup metadata (PID, PGID, argv, selected env vars, optional grandchild
    PID) to the JSON file named by ``KIDIFF_TEST_READY_FILE``, writes output to
    both stdout and stderr, and sleeps until terminated.
    """

    code = textwrap.dedent(
        """\
        import json
        import os
        import signal
        import socket
        import subprocess
        import sys
        import time

        args = sys.argv[1:]
        port = 0
        if "-p" in args and "-w" not in args and "--webserver-disable" not in args:
            port = int(args[args.index("-p") + 1])

        bind_host = os.environ.get("KIDIFF_TEST_BIND_HOST", "")
        sock = None
        if port:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((bind_host, port))
            sock.listen(5)

        grandchild = None
        if os.environ.get("KIDIFF_TEST_SPAWN_GRANDCHILD") == "1":
            grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])

        # Write enough bytes to stdout/stderr to block if pipes were ever used.
        print("stub-stdout-start", flush=True)
        print("stub-stderr-start", file=sys.stderr, flush=True)
        if os.environ.get("KIDIFF_TEST_LOUD") == "1":
            print("X" * 200000, flush=True)
            print("Y" * 200000, file=sys.stderr, flush=True)

        ready_file = os.environ.get("KIDIFF_TEST_READY_FILE")
        if ready_file:
            info = {
                "pid": os.getpid(),
                "pgid": os.getpgid(0) if hasattr(os, "getpgid") else None,
                "argv": sys.argv,
                "cwd": os.getcwd(),
                "path": os.environ.get("PATH", ""),
                "kiprjmod": os.environ.get("KIPRJMOD"),
                "parent_pid_env": os.environ.get("KIDIFF_PARENT_PID"),
                "grandchild_pid": grandchild.pid if grandchild else None,
            }
            with open(ready_file, "w", encoding="utf-8") as handle:
                json.dump(info, handle)

        def _handle_term(signum, frame):
            if sock is not None:
                sock.close()
            sys.exit(0)

        signal.signal(signal.SIGTERM, _handle_term)

        while True:
            time.sleep(0.2)
        """
    )
    script_path.write_text(code, encoding="utf-8")
    return script_path


@pytest.fixture(autouse=True)
def _cleanup_launched_children():
    """Ensure every test cleans up any detached children it launched."""

    yield
    launcher.stop_all(timeout=2.0)


def test_build_command_with_and_without_target():
    expected_script = launcher.default_kidiff_script()
    assert os.path.isfile(expected_script)
    assert os.path.basename(expected_script) == "kidiff.py"

    assert launcher.build_command() == [sys.executable, expected_script]
    assert launcher.build_command(target=None) == [sys.executable, expected_script]
    assert launcher.build_command(target="") == [sys.executable, expected_script]

    assert launcher.build_command(target="/work/demo") == [
        sys.executable,
        expected_script,
        "/work/demo",
    ]
    assert launcher.build_command(
        target="/work/demo",
        python_executable="/opt/kicad/python3",
        kidiff_script=expected_script,
        port=9092,
    ) == ["/opt/kicad/python3", expected_script, "/work/demo"]

    assert launcher.build_command(
        target="/work/demo",
        port=9150,
        extra_args=["--no-browser"],
    ) == [sys.executable, expected_script, "-p", "9150", "--no-browser", "/work/demo"]


def test_build_command_resolves_embedded_kicad_host_executable(tmp_path, monkeypatch):
    prefix = tmp_path / "python_runtime"
    python_dir = prefix / "bin"
    python_dir.mkdir(parents=True)
    python_exe = python_dir / ("python.exe" if os.name == "nt" else "python3")
    python_exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_kicad = tmp_path / "kicad"
    fake_kicad.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "executable", str(fake_kicad))
    for attr in ("exec_prefix", "prefix", "base_exec_prefix", "base_prefix"):
        monkeypatch.setattr(sys, attr, str(prefix))
    monkeypatch.setattr(sys, "_base_executable", str(fake_kicad), raising=False)

    command = launcher.build_command(
        target="/work/demo",
        python_executable=str(fake_kicad),
    )

    assert command == [
        str(python_exe),
        launcher.default_kidiff_script(),
        "/work/demo",
    ]


def test_effective_port_parsing():
    assert launcher.effective_port() == launcher.DEFAULT_PORT
    assert launcher.effective_port(port=9200) == 9200
    assert launcher.effective_port(extra_args=["-p", "9201"]) == 9201
    assert launcher.effective_port(extra_args=["--port", "9202"]) == 9202
    assert launcher.effective_port(extra_args=["--port=9203"]) == 9203
    assert launcher.effective_port(extra_args=["-p9204"]) == 9204


def test_build_env_delegates_to_tool_paths(monkeypatch):
    monkeypatch.setattr(
        tool_paths,
        "_captured_shell_path",
        lambda env=None: ("/captured/bin",),
    )
    base = {"PATH": "/usr/bin", "KIPRJMOD": "/projects/amp", "KICAD_USER": "1"}
    env = launcher.build_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        helper_dir="/plugin/bin",
        env=base,
    )

    assert env == tool_paths.build_kidiff_env(
        kicad_cli="/opt/kicad/bin/kicad-cli",
        helper_dir="/plugin/bin",
        env=base,
    )
    assert env["PATH"].split(os.pathsep) == [
        "/opt/kicad/bin",
        "/plugin/bin",
        "/captured/bin",
        "/usr/bin",
    ]
    assert env["KIPRJMOD"] == "/projects/amp"
    assert base["PATH"] == "/usr/bin"


def test_detach_popen_kwargs_for_posix_and_windows():
    assert launcher.detach_popen_kwargs(is_windows=False) == {"start_new_session": True}

    win_kwargs = launcher.detach_popen_kwargs(is_windows=True)
    assert win_kwargs == {
        "creationflags": launcher.DETACHED_PROCESS | launcher.CREATE_NEW_PROCESS_GROUP
    }
    assert win_kwargs["creationflags"] == 0x208


def test_state_and_log_paths_for_project_and_unscoped_targets(tmp_path):
    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    board = project_dir / "demo.kicad_pcb"
    board.write_text("(kicad_pcb)", encoding="utf-8")
    pro = project_dir / "demo.kicad_pro"
    pro.write_text("{}", encoding="utf-8")

    expected_state = os.path.join(str(project_dir), ".kidiff", launcher.STATE_FILENAME)
    expected_log = os.path.join(str(project_dir), ".kidiff", launcher.LOG_FILENAME)

    assert launcher.state_file_path(str(project_dir)) == expected_state
    assert launcher.state_file_path(str(board)) == expected_state
    assert launcher.state_file_path(str(pro)) == expected_state
    assert launcher.default_log_file_path(str(project_dir)) == expected_log

    # Read-only path lookups do not create directories on disk.
    assert not (project_dir / ".kidiff").exists()

    custom = tmp_path / "custom-state"
    assert launcher.state_file_path(None, state_dir=str(custom)) == os.path.join(
        str(custom), launcher.STATE_FILENAME
    )
    assert not custom.exists()


def test_launch_detached_records_state_env_and_log_without_pipes(tmp_path):
    project_dir = tmp_path / "my_project"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    ready_file = tmp_path / "ready.json"
    port = _free_port()

    env = dict(os.environ)
    env["KIPRJMOD"] = str(project_dir)
    env["KIDIFF_TEST_READY_FILE"] = str(ready_file)
    env["KIDIFF_TEST_LOUD"] = "1"

    result = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        kicad_cli="/fake/kicad/bin/kicad-cli",
        env=env,
    )

    assert _wait_until(ready_file.exists), "stub child did not write ready file"
    info = json.loads(ready_file.read_text(encoding="utf-8"))

    assert result.pid == info["pid"]
    assert result.replaced_pid is None
    assert result.port == port
    assert result.target == str(project_dir)
    assert result.state_file == os.path.join(
        str(project_dir), ".kidiff", launcher.STATE_FILENAME
    )
    assert result.log_file == os.path.join(
        str(project_dir), ".kidiff", launcher.LOG_FILENAME
    )
    assert info["argv"] == [os.path.realpath(str(stub)), "-p", str(port), str(project_dir)]
    assert info["path"].split(os.pathsep)[0] == "/fake/kicad/bin"
    assert info["kiprjmod"] == str(project_dir)

    if os.name != "nt":
        assert info["pgid"] == info["pid"]
        assert info["pgid"] != os.getpgrp()

    # Output went to the log file and did not block even with >400 KB written.
    assert launcher.is_process_alive(result.pid, result.process)
    log_text = (project_dir / ".kidiff" / launcher.LOG_FILENAME).read_text(encoding="utf-8")
    assert "stub-stdout-start" in log_text
    assert "stub-stderr-start" in log_text

    # State file records PID, start_time and target.
    state = launcher.read_state(result.state_file)
    assert state is not None
    assert state["pid"] == result.pid
    assert state["target"] == str(project_dir)
    assert state["port"] == port
    assert isinstance(state["start_time"], float)

    assert launcher.stop(result=result) is True
    assert not launcher.is_process_alive(result.pid, result.process)
    assert not os.path.exists(result.state_file)
    # Idempotent second stop.
    assert launcher.stop(result=result) is False


def test_launch_watch_parent_passes_host_pid_only_when_requested(tmp_path):
    project_dir = tmp_path / "watch_parent"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")

    ready = tmp_path / "ready_no_watch.json"
    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready)
    result = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=_free_port(),
        env=env,
    )
    assert _wait_until(ready.exists)
    info = json.loads(ready.read_text(encoding="utf-8"))
    assert info["parent_pid_env"] is None
    assert launcher.stop(result=result) is True

    ready = tmp_path / "ready_watch.json"
    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready)
    result = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=_free_port(),
        env=env,
        watch_parent=True,
    )
    assert _wait_until(ready.exists)
    info = json.loads(ready.read_text(encoding="utf-8"))
    assert info["parent_pid_env"] == str(os.getpid())
    assert launcher.stop(result=result) is True


@pytest.mark.skipif(os.name == "nt", reason="POSIX parent-death watchdog test")
def test_parent_watchdog_exits_child_when_parent_process_dies(tmp_path):
    kidiff_dir = os.path.dirname(os.path.realpath(launcher.__file__))
    pid_file = tmp_path / "child_pid"
    parent_code = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen(\n"
        "    [sys.executable, '-c',\n"
        "     'import launcher, time; '\n"
        "     'launcher.start_parent_watchdog(poll_interval=0.05); '\n"
        "     'time.sleep(30)'],\n"
        "    cwd=sys.argv[1],\n"
        "    env=dict(os.environ, KIDIFF_PARENT_PID=str(os.getpid())),\n"
        ")\n"
        "with open(sys.argv[2], 'w') as handle:\n"
        "    handle.write(str(child.pid))\n"
        "time.sleep(30)\n"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", parent_code, kidiff_dir, str(pid_file)]
    )
    child_pid = None
    try:
        assert _wait_until(pid_file.exists)
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        assert launcher.is_process_alive(child_pid)
        parent.terminate()
        parent.wait(timeout=5.0)
        assert _wait_until(lambda: not launcher.is_process_alive(child_pid), timeout=5.0)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5.0)
        if child_pid and launcher.is_process_alive(child_pid):
            with contextlib.suppress(OSError):
                os.kill(child_pid, 9)


def test_launch_startup_timeout_reports_immediate_failure(tmp_path):
    project_dir = tmp_path / "startup_fail"
    project_dir.mkdir()
    failing_script = tmp_path / "failing_kidiff.py"
    failing_script.write_text(
        "import sys\n"
        "print('startup diagnostic detail', file=sys.stderr)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )

    with pytest.raises(launcher.LauncherError) as excinfo:
        launcher.launch(
            target=str(project_dir),
            kidiff_script=str(failing_script),
            check_port=False,
            startup_timeout=2.0,
        )

    message = str(excinfo.value)
    assert "exited immediately" in message
    assert "exit code 1" in message
    assert "startup diagnostic detail" in message
    assert not os.path.exists(launcher.state_file_path(str(project_dir)))


def test_launch_startup_timeout_accepts_live_child(tmp_path):
    project_dir = tmp_path / "startup_live"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_live.py")
    ready_file = tmp_path / "ready_live.json"
    port = _free_port()
    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready_file)

    result = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env,
        startup_timeout=0.2,
    )

    assert _wait_until(ready_file.exists)
    assert result.process is not None
    assert result.process.poll() is None
    assert launcher.stop(result=result) is True


def test_unscoped_launch_omits_target_and_uses_state_dir(tmp_path):
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    ready_file = tmp_path / "ready_unscoped.json"
    state_dir = tmp_path / "user_cache"
    port = _free_port()

    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready_file)

    result = launcher.launch(
        target=None,
        kidiff_script=str(stub),
        port=port,
        state_dir=str(state_dir),
        env=env,
    )

    assert _wait_until(ready_file.exists)
    info = json.loads(ready_file.read_text(encoding="utf-8"))

    assert result.target is None
    assert info["argv"] == [os.path.realpath(str(stub)), "-p", str(port)]
    assert result.state_file == os.path.join(str(state_dir), launcher.STATE_FILENAME)
    assert launcher.read_state(result.state_file)["target"] is None

    assert launcher.stop(target=None, state_dir=str(state_dir)) is True
    assert launcher.stop(target=None, state_dir=str(state_dir)) is False


def test_inherit_stdio_skips_log_file(tmp_path):
    project_dir = tmp_path / "inherit_proj"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    ready_file = tmp_path / "ready_inherit.json"
    port = _free_port()

    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready_file)

    result = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        inherit_stdio=True,
        env=env,
    )

    assert _wait_until(ready_file.exists)
    assert result.log_file is None
    assert not (project_dir / ".kidiff" / launcher.LOG_FILENAME).exists()
    assert launcher.stop(result=result) is True


def test_relaunch_same_target_replaces_previous_child_and_reuses_port(tmp_path):
    project_dir = tmp_path / "proj_replace"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    ready1 = tmp_path / "ready1.json"
    ready2 = tmp_path / "ready2.json"
    port = _free_port()

    env1 = dict(os.environ)
    env1["KIDIFF_TEST_READY_FILE"] = str(ready1)
    first = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env1,
    )
    assert _wait_until(ready1.exists)
    assert launcher.is_port_in_use(port)

    env2 = dict(os.environ)
    env2["KIDIFF_TEST_READY_FILE"] = str(ready2)
    second = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env2,
    )
    assert _wait_until(ready2.exists)

    assert second.replaced_pid == first.pid
    assert second.pid != first.pid
    assert not launcher.is_process_alive(first.pid, first.process)
    assert launcher.is_process_alive(second.pid, second.process)
    assert launcher.read_state(second.state_file)["pid"] == second.pid

    assert launcher.stop(target=str(project_dir)) is True
    assert not launcher.is_process_alive(second.pid, second.process)


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group killpg test")
def test_relaunch_from_disk_state_stops_previous_process_group(tmp_path):
    """Simulate a fresh host process replacing a child using only launcher.json."""

    project_dir = tmp_path / "proj_pgid"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    ready1 = tmp_path / "ready1.json"
    ready2 = tmp_path / "ready2.json"
    port = _free_port()

    env1 = dict(os.environ)
    env1["KIDIFF_TEST_READY_FILE"] = str(ready1)
    env1["KIDIFF_TEST_SPAWN_GRANDCHILD"] = "1"
    first = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env1,
    )
    assert _wait_until(ready1.exists)
    info1 = json.loads(ready1.read_text(encoding="utf-8"))
    grandchild_pid = info1["grandchild_pid"]
    assert grandchild_pid is not None
    assert launcher.is_process_alive(grandchild_pid)

    # Forget in-memory Popen handle so replacement must validate and stop via
    # the persisted state file and POSIX killpg.
    launcher._ACTIVE_CHILDREN.clear()

    env2 = dict(os.environ)
    env2["KIDIFF_TEST_READY_FILE"] = str(ready2)
    second = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env2,
    )
    assert _wait_until(ready2.exists)

    assert second.replaced_pid == first.pid
    assert _wait_until(lambda: not launcher.is_process_alive(first.pid))
    assert _wait_until(lambda: not launcher.is_process_alive(grandchild_pid))
    # Reap our direct child handle cleanly.
    first.process.wait(timeout=2.0)

    assert launcher.stop(result=second) is True


def test_stale_state_with_dead_pid_or_corrupt_json_is_ignored(tmp_path):
    project_dir = tmp_path / "proj_stale"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    state_path = launcher.state_file_path(str(project_dir))

    # Create a guaranteed-dead PID.
    short = subprocess.Popen([sys.executable, "-c", "pass"])
    short.wait(timeout=5.0)

    launcher.write_state(
        state_path,
        {
            "pid": short.pid,
            "pgid": short.pid,
            "start_time": time.time() - 60,
            "proc_start": "dead-proc",
            "target": str(project_dir),
            "project_dir": str(project_dir),
            "port": launcher.DEFAULT_PORT,
        },
    )

    ready = tmp_path / "ready_dead.json"
    port = _free_port()
    env = dict(os.environ)
    env["KIDIFF_TEST_READY_FILE"] = str(ready)

    res = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=port,
        env=env,
    )
    assert _wait_until(ready.exists)
    assert res.replaced_pid is None
    assert launcher.stop(result=res) is True

    # Corrupt JSON state file is also ignored cleanly.
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as handle:
        handle.write("{not valid json")
    assert launcher.read_state(state_path) is None

    ready2 = tmp_path / "ready_corrupt.json"
    env["KIDIFF_TEST_READY_FILE"] = str(ready2)
    res2 = launcher.launch(
        target=str(project_dir),
        kidiff_script=str(stub),
        port=_free_port(),
        env=env,
    )
    assert _wait_until(ready2.exists)
    assert res2.replaced_pid is None
    assert launcher.stop(result=res2) is True


def test_stale_state_pointing_at_unrelated_live_process_never_kills_it(tmp_path):
    """If an OS recycled a PID for an unrelated process, launcher must not kill it."""

    project_dir = tmp_path / "proj_recycled"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    state_path = launcher.state_file_path(str(project_dir))

    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        launcher.write_state(
            state_path,
            {
                "pid": unrelated.pid,
                "pgid": unrelated.pid + 999999,
                "start_time": time.time() - 3600,
                "proc_start": "0.000000-unrelated",
                "target": str(project_dir),
                "project_dir": str(project_dir),
                "port": launcher.DEFAULT_PORT,
            },
        )

        # Neither stop() nor launch() may signal the unrelated process.
        assert launcher.stop(target=str(project_dir)) is False
        assert unrelated.poll() is None

        # Write the stale state again and test launch().
        launcher.write_state(
            state_path,
            {
                "pid": unrelated.pid,
                "pgid": unrelated.pid + 999999,
                "start_time": time.time() - 3600,
                "proc_start": "0.000000-unrelated",
                "target": str(project_dir),
                "project_dir": str(project_dir),
                "port": launcher.DEFAULT_PORT,
            },
        )

        ready = tmp_path / "ready_recycled.json"
        env = dict(os.environ)
        env["KIDIFF_TEST_READY_FILE"] = str(ready)

        res = launcher.launch(
            target=str(project_dir),
            kidiff_script=str(stub),
            port=_free_port(),
            env=env,
        )
        assert _wait_until(ready.exists)
        assert res.replaced_pid is None
        assert unrelated.poll() is None
        assert launcher.stop(result=res) is True
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5.0)


@pytest.mark.parametrize("bind_host", ["127.0.0.1", ""])
def test_port_conflict_reports_clear_error_and_never_kills_owner(tmp_path, bind_host):
    project_dir = tmp_path / "proj_conflict"
    project_dir.mkdir()
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    port = _free_port()

    unrelated_ready = tmp_path / "unrelated_ready.json"
    unrelated_env = dict(os.environ)
    unrelated_env["KIDIFF_TEST_READY_FILE"] = str(unrelated_ready)
    unrelated_env["KIDIFF_TEST_BIND_HOST"] = bind_host
    unrelated = subprocess.Popen(
        [sys.executable, str(stub), "-p", str(port)],
        env=unrelated_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        assert _wait_until(unrelated_ready.exists)

        with pytest.raises(launcher.PortInUseError) as exc_info:
            launcher.launch(
                target=str(project_dir),
                kidiff_script=str(stub),
                port=port,
            )

        assert exc_info.value.port == port
        message = str(exc_info.value)
        assert str(port) in message
        assert "already in use" in message.lower()

        # The unrelated process must remain untouched.
        assert unrelated.poll() is None
        assert launcher.is_port_in_use(port)

        # With -w (webserver disabled), launch does not fail on the busy port.
        ready_noweb = tmp_path / "ready_noweb.json"
        env_noweb = dict(os.environ)
        env_noweb["KIDIFF_TEST_READY_FILE"] = str(ready_noweb)
        res = launcher.launch(
            target=str(project_dir),
            kidiff_script=str(stub),
            port=port,
            extra_args=["-w"],
            env=env_noweb,
        )
        assert _wait_until(ready_noweb.exists)
        assert unrelated.poll() is None
        assert launcher.stop(result=res) is True
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5.0)


def test_stop_all_and_register_atexit_cleanup_once(tmp_path, monkeypatch):
    stub = _write_stub_server(tmp_path / "stub_kidiff.py")
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()

    ready_a = tmp_path / "ready_a.json"
    ready_b = tmp_path / "ready_b.json"

    env_a = dict(os.environ)
    env_a["KIDIFF_TEST_READY_FILE"] = str(ready_a)
    env_b = dict(os.environ)
    env_b["KIDIFF_TEST_READY_FILE"] = str(ready_b)

    registered = []
    monkeypatch.setattr(launcher, "_ATEXIT_REGISTERED", False)
    monkeypatch.setattr(atexit, "register", lambda fn: registered.append(fn))

    res_a = launcher.launch(
        target=str(proj_a),
        kidiff_script=str(stub),
        port=_free_port(),
        env=env_a,
        register_exit_cleanup=True,
    )
    res_b = launcher.launch(
        target=str(proj_b),
        kidiff_script=str(stub),
        port=_free_port(),
        env=env_b,
        register_exit_cleanup=True,
    )
    assert _wait_until(lambda: ready_a.exists() and ready_b.exists())

    # Registered exactly once despite two launches.
    assert registered == [launcher.stop_all]
    assert launcher.register_atexit_cleanup() is False
    assert registered == [launcher.stop_all]

    assert launcher.stop_all() == 2
    assert not launcher.is_process_alive(res_a.pid, res_a.process)
    assert not launcher.is_process_alive(res_b.pid, res_b.process)
    assert launcher.stop_all() == 0


def test_windows_termination_uses_terminate_then_kill_without_posix_calls(monkeypatch):
    """Verify Windows branch never touches os.killpg/os.kill/os.getpgid."""

    def _forbid(*_args, **_kwargs):
        raise AssertionError("POSIX process call invoked on Windows path")

    if hasattr(os, "killpg"):
        monkeypatch.setattr(os, "killpg", _forbid)
    if hasattr(os, "getpgid"):
        monkeypatch.setattr(os, "getpgid", _forbid)
    monkeypatch.setattr(os, "kill", _forbid)

    class _FakeWinProcess:
        def __init__(self, exits_on_terminate):
            self.exits_on_terminate = exits_on_terminate
            self.alive = True
            self.calls = []

        def poll(self):
            return None if self.alive else 0

        def terminate(self):
            self.calls.append("terminate")
            if self.exits_on_terminate:
                self.alive = False

        def kill(self):
            self.calls.append("kill")
            self.alive = False

        def wait(self, timeout=None):
            if self.alive:
                raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0)
            return 0

    graceful = _FakeWinProcess(exits_on_terminate=True)
    assert launcher._terminate_process(
        pid=4242, process=graceful, timeout=0.1, is_windows=True
    ) is True
    assert graceful.calls == ["terminate"]

    stubborn = _FakeWinProcess(exits_on_terminate=False)
    assert launcher._terminate_process(
        pid=4343, process=stubborn, timeout=0.05, is_windows=True
    ) is True
    assert stubborn.calls == ["terminate", "kill"]

    already_dead = _FakeWinProcess(exits_on_terminate=True)
    already_dead.alive = False
    assert launcher._terminate_process(
        pid=4444, process=already_dead, timeout=0.05, is_windows=True
    ) is False
    assert already_dead.calls == []


def test_launcher_imports_without_wx_or_pcbnew():
    """Launcher must stay independent of wxPython and pcbnew."""

    code = (
        "import sys; "
        "import launcher; "
        "assert 'wx' not in sys.modules; "
        "assert 'pcbnew' not in sys.modules; "
        "print('ok')"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.dirname(os.path.realpath(launcher.__file__))
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "ok"


@pytest.mark.slow
@pytest.mark.skipif(
    not helpers.REQUIRES_PCB_PLOT or not helpers.REQUIRES_SCH_PLOT,
    reason="KiCad plotting tools (pcbnew / kicad-cli) are not available",
)
def test_launcher_runs_and_replaces_real_kidiff(git_repo):
    """End-to-end check: launch real kidiff detached, serve, replace and stop."""

    repo, board_relpath, rev1, rev2 = git_repo
    project_dir = os.path.dirname(os.path.join(str(repo), board_relpath))
    port = _free_port()

    first = launcher.launch(
        target=project_dir,
        python_executable=helpers.KIDIFF_PYTHON,
        port=port,
        extra_args=["-a", rev1, "-b", rev2, "--no-browser"],
    )
    helpers.wait_for_server(first.process, port)
    assert os.path.isfile(os.path.join(project_dir, ".kidiff", "web", "index.html"))
    assert os.path.isfile(first.log_file)
    assert os.path.isfile(first.state_file)
    assert "Starting webserver" in open(first.log_file, encoding="utf-8").read()

    # Relaunching for the same project replaces the running webserver on the same port.
    second = launcher.launch(
        target=project_dir,
        python_executable=helpers.KIDIFF_PYTHON,
        port=port,
        extra_args=["-a", rev1, "-b", rev2, "--no-browser"],
    )
    assert second.replaced_pid == first.pid
    assert not launcher.is_process_alive(first.pid, first.process)
    helpers.wait_for_server(second.process, port)

    assert launcher.stop(target=project_dir) is True
    assert not launcher.is_process_alive(second.pid, second.process)
    assert _wait_until(lambda: not launcher.is_port_in_use(port))

