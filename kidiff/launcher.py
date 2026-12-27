"""Shared detached launcher and process lifecycle for KiCad-Diff.

Background entry points (such as the KiCad PCB Editor plugin or a future IPC
or desktop launcher) delegate command construction, environment setup, detached
process startup, log redirection, state tracking, replacement, port-conflict
reporting and cleanup to this module. Editor adapters therefore never touch
child PIDs, ``atexit`` handlers, ``killpg`` or Windows creation flags.

This module is deliberately free of wxPython and ``pcbnew`` imports so it can
be unit tested without launching a GUI or a KiCad host process.
"""

import atexit
import contextlib
import ctypes
from dataclasses import dataclass
import errno
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

try:
    from . import tool_paths
except ImportError:
    import tool_paths


DEFAULT_PORT = 9092
STATE_FILENAME = "launcher.json"
LOG_FILENAME = "kidiff.log"
PARENT_PID_ENV = "KIDIFF_PARENT_PID"
DEFAULT_STOP_TIMEOUT = 5.0
PORT_RELEASE_WAIT = 1.0

# Windows process-creation flags exposed on every platform so callers and tests
# can inspect them without importing Windows-only subprocess attributes.
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

# Target extensions whose parent directory is the KiCad project directory.
_PROJECT_FILE_EXTENSIONS = (".kicad_pro", ".kicad_pcb", ".kicad_sch")

# macOS libproc constants for process start-time & zombie inspection.
_PROC_PIDTBSDINFO = 3
_PROC_BSDINFO_SIZE = 136
_MACOS_SZOMB = 5

# Win32 constants for process liveness, creation time and termination.
_WIN_PROCESS_TERMINATE = 0x0001
_WIN_SYNCHRONIZE = 0x00100000
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_STILL_ACTIVE = 259

# Live child handles started by this host process, keyed by real state-file path.
_ACTIVE_CHILDREN = {}  # type: Dict[str, Tuple[subprocess.Popen, Dict[str, object]]]
_ATEXIT_REGISTERED = False


class LauncherError(RuntimeError):
    """Base error raised by the shared KiCad-Diff launcher."""


class PortInUseError(LauncherError):
    """Raised when the requested webserver port is owned by another process."""

    def __init__(self, port: int, message: Optional[str] = None):
        self.port = int(port)
        if message is None:
            message = (
                "Port {port} is already in use by another process. "
                "Stop the process using port {port} or launch KiCad-Diff "
                "with a different port (for example, '-p {alt}')."
            ).format(port=self.port, alt=self.port + 1)
        super().__init__(message)


@dataclass
class LaunchResult:
    """Details of a launched detached KiCad-Diff process."""

    pid: int
    command: Tuple[str, ...]
    target: Optional[str]
    port: int
    state_file: str
    log_file: Optional[str]
    start_time: float
    process: Optional[subprocess.Popen] = None
    replaced_pid: Optional[int] = None


def default_kidiff_script() -> str:
    """Return the path to the bundled ``kidiff.py`` next to this module."""

    return os.path.join(os.path.dirname(os.path.realpath(__file__)), "kidiff.py")


def normalize_target(target) -> Optional[str]:
    """Return an absolute path for ``target``, or ``None`` when unscoped."""

    if target is None:
        return None
    text = os.fspath(target)
    if not text:
        return None
    return os.path.abspath(os.path.expanduser(text))


def resolve_project_dir(target) -> Optional[str]:
    """Return the project directory for ``target`` when one can be determined.

    Returns ``None`` for unscoped launches or targets whose containing directory
    does not exist on disk.
    """

    path = normalize_target(target)
    if path is None:
        return None

    if os.path.isdir(path):
        return path

    parent = os.path.dirname(path)
    ext = os.path.splitext(path)[1].lower()
    if (os.path.isfile(path) or ext in _PROJECT_FILE_EXTENSIONS) and os.path.isdir(parent):
        return parent

    return None


def _temp_unscoped_state_dir() -> str:
    """Fallback per-user directory in the system temp area."""

    suffix = "kidiff"
    if hasattr(os, "getuid"):
        suffix = "kidiff-{}".format(os.getuid())
    return os.path.join(tempfile.gettempdir(), suffix)


def default_unscoped_state_dir() -> str:
    """Return the preferred per-user cache/temp directory for unscoped runs."""

    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return os.path.join(local_app_data, "kidiff")
        return _temp_unscoped_state_dir()

    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Caches", "kidiff")

    xdg_cache = os.environ.get("XDG_CACHE_HOME")
    if xdg_cache:
        return os.path.join(os.path.expanduser(xdg_cache), "kidiff")
    return os.path.join(os.path.expanduser("~"), ".cache", "kidiff")


def _nearest_existing_dir(path: str) -> str:
    current = os.path.abspath(path)
    while not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return current


def resolve_state_dir(target=None, state_dir=None, create: bool = False) -> str:
    """Return the directory holding launcher state and default log files.

    When ``create`` is False (the default for read-only lookups), no directory
    is created on disk. When ``create`` is True, the directory is created and
    an unwritable per-user cache location falls back to the system temp area.
    """

    if state_dir is not None:
        resolved = os.path.abspath(os.path.expanduser(os.fspath(state_dir)))
        if create:
            os.makedirs(resolved, exist_ok=True)
        return resolved

    project_dir = resolve_project_dir(target)
    if project_dir is not None:
        resolved = os.path.join(project_dir, ".kidiff")
        if create:
            os.makedirs(resolved, exist_ok=True)
        return resolved

    preferred = default_unscoped_state_dir()
    fallback = _temp_unscoped_state_dir()

    if create:
        try:
            os.makedirs(preferred, exist_ok=True)
            if os.access(preferred, os.W_OK):
                return preferred
        except OSError:
            pass
        os.makedirs(fallback, exist_ok=True)
        return fallback

    if os.path.isfile(os.path.join(preferred, STATE_FILENAME)):
        return preferred
    if os.path.isfile(os.path.join(fallback, STATE_FILENAME)):
        return fallback

    if os.access(_nearest_existing_dir(preferred), os.W_OK):
        return preferred
    return fallback


def state_file_path(target=None, state_dir=None) -> str:
    """Return the path to the JSON state file for ``target``."""

    return os.path.join(resolve_state_dir(target=target, state_dir=state_dir), STATE_FILENAME)


def default_log_file_path(target=None, state_dir=None) -> str:
    """Return the default log file path for ``target``."""

    return os.path.join(resolve_state_dir(target=target, state_dir=state_dir), LOG_FILENAME)


def _extract_port_arg(extra_args: Optional[Sequence[str]]) -> Optional[int]:
    """Return the port passed via ``-p``/``--port`` in ``extra_args``, or None."""

    if not extra_args:
        return None

    args = list(extra_args)
    for index, arg in enumerate(args):
        if arg in ("-p", "--port") and index + 1 < len(args):
            try:
                return int(args[index + 1])
            except ValueError:
                return None
        if arg.startswith("--port="):
            try:
                return int(arg.split("=", 1)[1])
            except ValueError:
                return None
        if arg.startswith("-p") and len(arg) > 2:
            try:
                return int(arg[2:])
            except ValueError:
                return None
    return None


def _disables_webserver(extra_args: Optional[Sequence[str]]) -> bool:
    """Whether ``extra_args`` instructs kidiff not to start its webserver."""

    if not extra_args:
        return False

    for arg in extra_args:
        if arg in ("-w", "--webserver-disable", "-l", "--list-commits"):
            return True
    return False


def effective_port(port: Optional[int] = None, extra_args: Optional[Sequence[str]] = None) -> int:
    """Return the webserver port that a launch with these options will use."""

    if port is not None:
        return int(port)
    parsed = _extract_port_arg(extra_args)
    if parsed is not None:
        return parsed
    return DEFAULT_PORT


def build_command(
    target=None,
    python_executable: Optional[str] = None,
    kidiff_script: Optional[str] = None,
    port: Optional[int] = None,
    extra_args: Optional[Sequence[str]] = None,
) -> List[str]:
    """Build the command list for launching ``kidiff.py`` as a script.

    ``kidiff.py`` relies on its own directory being ``sys.path[0]``, so the
    command always invokes the script path directly rather than ``-m kidiff``.
    ``target`` is omitted when ``None`` or empty so ``kidiff`` opens its picker.
    """
    
    python_exe = tool_paths.resolve_python_executable(python_executable)
    script = (
        os.path.realpath(os.fspath(kidiff_script))
        if kidiff_script
        else default_kidiff_script()
    )
    
    cmd = [python_exe, script]
    
    extra = [os.fspath(item) for item in extra_args] if extra_args else []
    extra_port = _extract_port_arg(extra)
    if port is not None and extra_port is None and int(port) != DEFAULT_PORT:
        cmd.extend(["-p", str(int(port))])
    
    cmd.extend(extra)
    
    if target is not None:
        target_str = os.fspath(target)
        if target_str:
            cmd.append(target_str)
    
    return cmd


def build_env(
    kicad_cli: Optional[str] = None,
    helper_dir: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Build the deterministic child environment via ``tool_paths``."""
    
    return tool_paths.build_kidiff_env(
        kicad_cli=kicad_cli,
        helper_dir=helper_dir,
        env=env,
    )


def detach_popen_kwargs(is_windows: Optional[bool] = None) -> Dict[str, object]:
    """Return platform-specific ``subprocess.Popen`` kwargs for detached launch."""
    
    if is_windows is None:
        is_windows = os.name == "nt"
    
    if is_windows:
        return {"creationflags": DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP}
    
    return {"start_new_session": True}


def is_port_in_use(port: int) -> bool:
    """Return ``True`` if ``port`` is already bound on localhost or all interfaces.

    On POSIX, probing with ``SO_REUSEADDR`` matches ``KidiffHTTPServer`` and
    avoids false positives on ``TIME_WAIT`` sockets immediately after stopping a
    previous launch. Testing both ``""`` and ``"127.0.0.1"`` catches listeners
    bound to either wildcard or loopback without sending a spurious TCP
    connection to an unrelated server.
    """
    
    port = int(port)
    if port <= 0:
        return False
    
    for host in ("", "127.0.0.1"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, port))
        except OSError as error:
            if error.errno in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
                return True
            # Treat any other bind error on an active port conservatively.
            return True
        finally:
            sock.close()
    
    return False


def _wait_for_port_free(port: int, timeout: float = PORT_RELEASE_WAIT) -> bool:
    """Wait briefly for a recently stopped child's port to become free."""
    
    if not is_port_in_use(port):
        return True
    
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        time.sleep(0.05)
        if not is_port_in_use(port):
            return True
    return False


def read_log_tail(log_file: Optional[str], max_bytes: int = 4096) -> str:
    """Return the end of a launcher log file, or an empty string if unreadable."""
    
    if not log_file:
        return ""
    try:
        with open(log_file, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes))
            data = handle.read()
    except OSError:
        return ""
    return data.decode("utf-8", errors="replace").strip()


def _wait_for_early_exit(
    process: subprocess.Popen, timeout: float
) -> Optional[int]:
    """Wait briefly for a newly started child to exit; return its code or None."""
    
    if timeout <= 0:
        return None
    deadline = time.monotonic() + timeout
    while True:
        exit_code = process.poll()
        if exit_code is not None:
            return exit_code
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.05)


def read_state(state_path: str) -> Optional[Dict[str, object]]:
    """Read and validate a launcher state file, returning ``None`` if absent/invalid."""
    
    try:
        with open(state_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return None
    
    if not isinstance(data, dict):
        return None

    pid = data.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    
    return data


def write_state(state_path: str, state: Dict[str, object]) -> None:
    """Atomically write launcher state JSON to ``state_path``."""
    
    parent = os.path.dirname(os.path.abspath(state_path))
    os.makedirs(parent, exist_ok=True)
    
    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    fd = None
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".launcher-", suffix=".tmp", dir=parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = None
            handle.write(payload)
        os.replace(tmp_path, state_path)
        tmp_path = None
    except OSError:
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
        with open(state_path, "w", encoding="utf-8") as handle:
            handle.write(payload)


def remove_state(state_path: str) -> None:
    """Remove ``state_path`` if present."""
    
    with contextlib.suppress(OSError):
        os.unlink(state_path)


def _macos_proc_info(pid: int) -> Optional[Tuple[int, int, str, float]]:
    """Return ``(status, pgid, start_id, start_epoch)`` on macOS via libproc."""
    
    try:
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        buf = ctypes.create_string_buffer(_PROC_BSDINFO_SIZE)
        ret = libc.proc_pidinfo(
            ctypes.c_int(pid),
            ctypes.c_int(_PROC_PIDTBSDINFO),
            ctypes.c_uint64(0),
            buf,
            ctypes.c_int(_PROC_BSDINFO_SIZE),
        )
        if ret != _PROC_BSDINFO_SIZE:
            return None
        status = struct.unpack_from("<I", buf.raw, 4)[0]
        pgid = struct.unpack_from("<I", buf.raw, 100)[0]
        tv_sec, tv_usec = struct.unpack_from("<QQ", buf.raw, 120)
        start_id = "{}.{:06d}".format(tv_sec, tv_usec)
        start_epoch = tv_sec + (tv_usec / 1000000.0)
        return (status, pgid, start_id, start_epoch)
    except Exception:
        return None


def _linux_proc_info(pid: int) -> Optional[Tuple[str, int, str]]:
    """Return ``(state, pgid, start_ticks)`` from ``/proc/<pid>/stat``."""
    
    try:
        with open("/proc/{}/stat".format(pid), "r", encoding="utf-8") as handle:
            content = handle.read()
        rparen = content.rfind(")")
        if rparen < 0:
            return None
        fields = content[rparen + 2 :].split()
        if len(fields) <= 19:
            return None
        state = fields[0]
        pgid = int(fields[2])
        start_ticks = fields[19]
        return (state, pgid, start_ticks)
    except (OSError, ValueError):
        return None


def _windows_proc_info(pid: int) -> Optional[Tuple[bool, Optional[str]]]:
    """Return ``(is_alive, creation_filetime_str)`` via Win32 kernel32."""
    
    if os.name != "nt":
        return None
    
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            _WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return (False, None)
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return (False, None)
            if exit_code.value != _WIN_STILL_ACTIVE:
                return (False, None)
            
            class _FILETIME(ctypes.Structure):
                _fields_ = [
                    ("dwLowDateTime", ctypes.c_ulong),
                    ("dwHighDateTime", ctypes.c_ulong),
                ]
            
            creation = _FILETIME()
            exit_t = _FILETIME()
            kernel_t = _FILETIME()
            user_t = _FILETIME()
            start_id = None
            if kernel32.GetProcessTimes(
                handle,
                ctypes.byref(creation),
                ctypes.byref(exit_t),
                ctypes.byref(kernel_t),
                ctypes.byref(user_t),
            ):
                ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
                start_id = str(ticks)
            return (True, start_id)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def _get_process_identity(pid: int) -> Tuple[Optional[str], Optional[int], Optional[float]]:
    """Return ``(proc_start_id, pgid, start_epoch)`` for ``pid`` when available."""
    
    if pid <= 0:
        return (None, None, None)
    
    if os.name == "nt":
        info = _windows_proc_info(pid)
        if info is None or not info[0]:
            return (None, None, None)
        return (info[1], None, None)
    
    if sys.platform == "darwin":
        info = _macos_proc_info(pid)
        if info is None or info[0] == _MACOS_SZOMB:
            return (None, None, None)
        return (info[2], info[1], info[3])
    
    if sys.platform.startswith("linux"):
        info = _linux_proc_info(pid)
        if info is None or info[0] in ("Z", "X"):
            return (None, None, None)
        return (info[2], info[1], None)
    
    pgid = None
    if hasattr(os, "getpgid"):
        with contextlib.suppress(OSError):
            pgid = os.getpgid(pid)
    return (None, pgid, None)


def is_process_alive(pid: int, process: Optional[subprocess.Popen] = None) -> bool:
    """Return ``True`` if ``pid`` (or ``process``) is currently running."""
    
    if process is not None:
        return process.poll() is None
    
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    
    if os.name == "nt":
        info = _windows_proc_info(pid)
        return bool(info and info[0])
    
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    
    # Reap if it happened to be a direct child whose Popen handle was dropped.
    if hasattr(os, "waitpid") and hasattr(os, "WNOHANG"):
        try:
            waited_pid, _status = os.waitpid(pid, os.WNOHANG)
            if waited_pid == pid:
                return False
        except ChildProcessError:
            pass
        except OSError:
            pass
    
    if sys.platform == "darwin":
        info = _macos_proc_info(pid)
        if info is not None and info[0] == _MACOS_SZOMB:
            return False
    elif sys.platform.startswith("linux"):
        info = _linux_proc_info(pid)
        if info is not None and info[0] in ("Z", "X"):
            return False
    
    return True


def _pid_owned_by_current_user(pid: int) -> bool:
    """Return ``True`` if ``pid`` is alive and signalable by this user."""
    
    if os.name == "nt":
        info = _windows_proc_info(pid)
        return bool(info and info[0])
    
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    
    return is_process_alive(pid)


def _state_matches_target(
    state: Dict[str, object],
    expected_target: Optional[str],
    expected_project_dir: Optional[str],
) -> bool:
    """Whether a recorded state belongs to the same target or project."""
    
    state_target = state.get("target")
    state_project = state.get("project_dir")
    
    if state_target == expected_target:
        return True
    
    if (
        expected_project_dir is not None
        and state_project is not None
        and state_project == expected_project_dir
    ):
        return True
    
    return False


def _state_matches_live_process(
    state: Dict[str, object],
    process: Optional[subprocess.Popen] = None,
) -> bool:
    """Verify that ``state`` refers to a live child we actually launched.

    Guards against PID reuse and forged/stale state files so the launcher never
    signals an unrelated process.
    """
    
    pid = state.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    
    if pid == os.getpid():
        return False
    
    if process is not None:
        return process.poll() is None
    
    if not _pid_owned_by_current_user(pid):
        return False
    
    observed_start, observed_pgid, observed_epoch = _get_process_identity(pid)
    recorded_start = state.get("proc_start")
    
    if recorded_start is not None:
        if observed_start is None or str(observed_start) != str(recorded_start):
            return False
    else:
        # State file lacked a kernel start identifier (for example, written by
        # an older version). Fall back to comparing wall-clock start time when
        # observable, and require process-group leadership on POSIX.
        recorded_time = state.get("start_time")
        if recorded_time is not None and observed_epoch is not None:
            try:
                if abs(observed_epoch - float(recorded_time)) > 10.0:
                    return False
            except (TypeError, ValueError):
                return False
    
    if os.name != "nt":
        recorded_pgid = state.get("pgid")
        if recorded_pgid is not None:
            actual_pgid = observed_pgid
            if actual_pgid is None and hasattr(os, "getpgid"):
                with contextlib.suppress(OSError):
                    actual_pgid = os.getpgid(pid)
            if actual_pgid is None or actual_pgid != recorded_pgid:
                return False
    
    return True


def _wait_for_process_exit(
    pid: int,
    process: Optional[subprocess.Popen],
    timeout: float,
) -> bool:
    """Wait up to ``timeout`` seconds for a process to exit; return True if exited."""
    
    if process is not None:
        try:
            process.wait(timeout=max(0.0, timeout))
            return True
        except subprocess.TimeoutExpired:
            return process.poll() is not None
    
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not is_process_alive(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _terminate_windows_pid(pid: int, timeout: float) -> bool:
    """Terminate a detached process by PID on Windows via Win32 kernel32."""
    
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(
        _WIN_PROCESS_TERMINATE | _WIN_SYNCHRONIZE, False, int(pid)
    )
    if not handle:
        return False
    try:
        if not kernel32.TerminateProcess(handle, 1):
            return False
        kernel32.WaitForSingleObject(handle, int(max(0.0, timeout) * 1000))
        return True
    finally:
        kernel32.CloseHandle(handle)


def _terminate_process(
    pid: int,
    pgid: Optional[int] = None,
    process: Optional[subprocess.Popen] = None,
    timeout: float = DEFAULT_STOP_TIMEOUT,
    is_windows: Optional[bool] = None,
) -> bool:
    """Stop a live launched child cleanly; return True if a live child was stopped.

    Platform-specific termination rules live here:
    - POSIX signals the child's process group (``os.killpg`` with ``SIGTERM``,
      escalating to ``SIGKILL`` after ``timeout``), never signaling our own
      process group.
    - Windows uses ``process.terminate()`` / ``process.kill()`` (or Win32
      ``TerminateProcess`` when stopping from a persisted state file) and never
      calls any POSIX signal/process-group functions.
    """
    
    if is_windows is None:
        is_windows = os.name == "nt"
    
    if process is not None and process.poll() is not None:
        return False
    
    if is_windows:
        if process is not None:
            with contextlib.suppress(OSError):
                process.terminate()
            if not _wait_for_process_exit(pid, process, timeout):
                with contextlib.suppress(OSError):
                    process.kill()
                _wait_for_process_exit(pid, process, min(2.0, max(0.5, timeout)))
            return True
        return _terminate_windows_pid(pid, timeout)
    
    # POSIX path.
    if process is None and not is_process_alive(pid):
        return False
    
    target_pgid = pgid
    if target_pgid is None and hasattr(os, "getpgid"):
        with contextlib.suppress(OSError):
            target_pgid = os.getpgid(pid)
    
    own_pgrp = os.getpgrp() if hasattr(os, "getpgrp") else None
    use_killpg = (
        hasattr(os, "killpg")
        and target_pgid is not None
        and target_pgid > 0
        and target_pgid != own_pgrp
    )
    
    def _send(sig):
        if use_killpg:
            os.killpg(target_pgid, sig)
        else:
            os.kill(pid, sig)
    
    try:
        _send(signal.SIGTERM)
    except ProcessLookupError:
        if process is not None:
            with contextlib.suppress(Exception):
                process.wait(timeout=0.5)
        return False
    except PermissionError:
        return False
    
    if not _wait_for_process_exit(pid, process, timeout):
        sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            _send(sigkill)
        _wait_for_process_exit(pid, process, min(2.0, max(0.5, timeout)))
    
    return True


def _stop_state_entry(
    state_path: str,
    expected_target: Optional[str] = None,
    expected_project_dir: Optional[str] = None,
    require_target_match: bool = False,
    process_hint: Optional[subprocess.Popen] = None,
    timeout: float = DEFAULT_STOP_TIMEOUT,
) -> Optional[int]:
    """Stop a previous child recorded at ``state_path`` if live and owned.
    
    Returns the stopped PID, or ``None`` when no live matching child was running.
    """
    
    key = os.path.realpath(state_path)
    active = _ACTIVE_CHILDREN.get(key)
    disk_state = read_state(state_path)
    
    proc = process_hint
    state = disk_state
    
    if active is not None:
        active_proc, active_state = active
        if disk_state is None or disk_state.get("pid") == active_state.get("pid"):
            proc = proc or active_proc
            state = state or active_state
    
    if state is None:
        _ACTIVE_CHILDREN.pop(key, None)
        if os.path.exists(state_path):
            remove_state(state_path)
        return None
    
    if require_target_match and not _state_matches_target(
        state, expected_target, expected_project_dir
    ):
        return None
    
    if not _state_matches_live_process(state, process=proc):
        _ACTIVE_CHILDREN.pop(key, None)
        remove_state(state_path)
        return None
    
    pid = int(state["pid"])
    pgid = state.get("pgid")
    stopped = _terminate_process(
        pid,
        pgid=pgid if isinstance(pgid, int) else None,
        process=proc,
        timeout=timeout,
    )
    _ACTIVE_CHILDREN.pop(key, None)
    remove_state(state_path)
    return pid if stopped else None


def launch(
    target=None,
    *,
    python_executable: Optional[str] = None,
    kidiff_script: Optional[str] = None,
    port: Optional[int] = None,
    extra_args: Optional[Sequence[str]] = None,
    kicad_cli: Optional[str] = None,
    helper_dir: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
    log_file=None,
    state_dir=None,
    inherit_stdio: bool = False,
    check_port: bool = True,
    stop_timeout: float = DEFAULT_STOP_TIMEOUT,
    register_exit_cleanup: bool = False,
    watch_parent: bool = False,
    startup_timeout: float = 0.0,
) -> LaunchResult:
    """Launch ``kidiff`` detached, replacing any live previous launch for ``target``.
    
    Parameters:
        target: Project directory, ``.kicad_pro``, ``.kicad_pcb`` or
            ``.kicad_sch`` path, or ``None`` to open kidiff's picker.
        python_executable: Interpreter to run ``kidiff.py`` with (defaults to
            ``sys.executable``).
        kidiff_script: Explicit path to ``kidiff.py`` (defaults to the script
            bundled alongside this module).
        port: Optional webserver port (defaults to ``9092``, or ``-p`` in
            ``extra_args``).
        extra_args: Extra CLI arguments forwarded to ``kidiff.py``.
        kicad_cli: Optional explicit path to ``kicad-cli`` for ``PATH``.
        helper_dir: Optional extra directory prepended to child ``PATH``.
        env: Optional base environment mapping (defaults to ``os.environ``).
        cwd: Optional working directory for the child (defaults to the resolved
            project directory when known).
        log_file: Optional log file path for child stdout/stderr. Ignored when
            ``inherit_stdio=True``. Defaults to ``<state_dir>/kidiff.log``.
        state_dir: Optional override for the directory holding state/log files.
        inherit_stdio: When ``True``, inherit stdout/stderr instead of writing a
            log file. Unread pipes are never used.
        check_port: Check whether the webserver port is free before launching
            and raise :class:`PortInUseError` if an unrelated process owns it.
        stop_timeout: Seconds to wait for a previous launch to exit cleanly.
        register_exit_cleanup: When ``True``, register ``stop_all`` with
            ``atexit`` once so launched children stop on host exit.
        watch_parent: When ``True``, pass this host's PID to the child so it
            exits if the host process dies without running ``atexit`` handlers
            (as embedded Python hosts such as KiCad can).
        startup_timeout: When positive, wait this many seconds for an immediate
            child exit. A non-zero exit raises :class:`LauncherError` with the
            captured log tail so GUI adapters can display startup errors.
    """
    
    norm_target = normalize_target(target)
    project_dir = resolve_project_dir(norm_target)
    resolved_state_dir = resolve_state_dir(
        target=norm_target, state_dir=state_dir, create=True
    )
    state_path = os.path.join(resolved_state_dir, STATE_FILENAME)
    
    resolved_port = effective_port(port=port, extra_args=extra_args)
    
    replaced_pid = _stop_state_entry(
        state_path,
        expected_target=norm_target,
        expected_project_dir=project_dir,
        require_target_match=True,
        timeout=stop_timeout,
    )
    
    should_check_port = (
        check_port
        and resolved_port > 0
        and not _disables_webserver(extra_args)
    )
    if should_check_port:
        if replaced_pid is not None:
            port_free = _wait_for_port_free(resolved_port)
        else:
            port_free = not is_port_in_use(resolved_port)
        if not port_free:
            raise PortInUseError(resolved_port)
    
    cmd = build_command(
        target=norm_target,
        python_executable=python_executable,
        kidiff_script=kidiff_script,
        port=port,
        extra_args=extra_args,
    )
    child_env = build_env(kicad_cli=kicad_cli, helper_dir=helper_dir, env=env)
    if watch_parent:
        child_env[PARENT_PID_ENV] = str(os.getpid())
    popen_kwargs = detach_popen_kwargs()
    
    launch_cwd = os.fspath(cwd) if cwd is not None else project_dir
    
    resolved_log_file = None  # type: Optional[str]
    log_handle = None
    try:
        if inherit_stdio:
            stdio_kwargs = {}
        else:
            if log_file is not None:
                resolved_log_file = os.path.abspath(
                    os.path.expanduser(os.fspath(log_file))
                )
            else:
                resolved_log_file = os.path.join(resolved_state_dir, LOG_FILENAME)
            os.makedirs(os.path.dirname(resolved_log_file), exist_ok=True)
            log_handle = open(resolved_log_file, "wb")
            # Avoid Python block-buffering stdout into the log file while the
            # detached webserver stays running.
            child_env.setdefault("PYTHONUNBUFFERED", "1")
            stdio_kwargs = {
                "stdin": subprocess.DEVNULL,
                "stdout": log_handle,
                "stderr": subprocess.STDOUT,
            }
        
        start_time = time.time()
        proc = subprocess.Popen(
            cmd,
            cwd=launch_cwd,
            env=child_env,
            **stdio_kwargs,
            **popen_kwargs,
        )
    finally:
        if log_handle is not None:
            log_handle.close()
    
    proc_start, observed_pgid, _epoch = _get_process_identity(proc.pid)
    if os.name != "nt":
        pgid = observed_pgid if observed_pgid is not None else proc.pid
    else:
        pgid = None
    
    state = {
        "pid": proc.pid,
        "pgid": pgid,
        "start_time": start_time,
        "proc_start": proc_start,
        "target": norm_target,
        "project_dir": project_dir,
        "port": resolved_port,
        "script": cmd[1],
        "python": cmd[0],
        "log_file": resolved_log_file,
    }
    write_state(state_path, state)
    _ACTIVE_CHILDREN[os.path.realpath(state_path)] = (proc, state)
    
    if startup_timeout and startup_timeout > 0:
        early_exit_code = _wait_for_early_exit(proc, startup_timeout)
        if early_exit_code is not None:
            _ACTIVE_CHILDREN.pop(os.path.realpath(state_path), None)
            remove_state(state_path)
            if early_exit_code != 0:
                detail = read_log_tail(resolved_log_file)
                message = "KiCad Diff exited immediately (exit code {}).".format(
                    early_exit_code
                )
                if detail:
                    message = "{}\n\n{}".format(message, detail)
                elif resolved_log_file:
                    message = "{}\n\nSee log: {}".format(
                        message, resolved_log_file
                    )
                raise LauncherError(message)
    
    if register_exit_cleanup:
        register_atexit_cleanup()
    
    return LaunchResult(
        pid=proc.pid,
        command=tuple(cmd),
        target=norm_target,
        port=resolved_port,
        state_file=state_path,
        log_file=resolved_log_file,
        start_time=start_time,
        process=proc,
        replaced_pid=replaced_pid,
    )


def stop(
    target=None,
    *,
    state_file=None,
    state_dir=None,
    result: Optional[LaunchResult] = None,
    timeout: float = DEFAULT_STOP_TIMEOUT,
) -> bool:
    """Stop a launched ``kidiff`` child if it is still running. Idempotent.
    
    Accepts a :class:`LaunchResult`, an explicit ``state_file`` path, or the
    ``target`` (and optional ``state_dir``) passed to :func:`launch`.
    Returns ``True`` when a live child was stopped, ``False`` otherwise.
    """
    
    proc_hint = None
    if result is not None:
        state_path = result.state_file
        proc_hint = result.process
    elif state_file is not None:
        state_path = os.path.abspath(os.path.expanduser(os.fspath(state_file)))
    else:
        state_path = state_file_path(target=normalize_target(target), state_dir=state_dir)
    
    stopped_pid = _stop_state_entry(
        state_path,
        require_target_match=False,
        process_hint=proc_hint,
        timeout=timeout,
    )
    return stopped_pid is not None


def stop_all(timeout: float = DEFAULT_STOP_TIMEOUT) -> int:
    """Stop every live child tracked by this launcher in the current process.
    
    Idempotent: safe to call repeatedly or from an ``atexit`` hook. Returns the
    number of live children that were stopped.
    """
    
    stopped = 0
    for state_path in list(_ACTIVE_CHILDREN.keys()):
        if stop(state_file=state_path, timeout=timeout):
            stopped += 1
    return stopped


def register_atexit_cleanup() -> bool:
    """Register :func:`stop_all` with ``atexit`` at most once.
    
    Returns ``True`` on the call that registers the handler and ``False`` on
    subsequent calls.
    """
    
    global _ATEXIT_REGISTERED
    if _ATEXIT_REGISTERED:
        return False
    atexit.register(stop_all)
    _ATEXIT_REGISTERED = True
    return True


def start_parent_watchdog(
    parent_pid: Optional[int] = None,
    poll_interval: float = 1.0,
    exit_func=None,
):
    """Exit the current child process when its launcher parent exits.
    
    The launcher passes its PID in ``KIDIFF_PARENT_PID`` for detached launches
    whose host may terminate without running Python ``atexit`` handlers (KiCad's
    embedded Python is one). A daemon thread watches the parent and calls
    ``exit_func`` (``os._exit(0)`` by default) when it is gone.
    
    Returns the watchdog thread, or ``None`` when no parent PID was requested.
    """
    
    if parent_pid is None:
        raw_pid = os.environ.get(PARENT_PID_ENV)
        if not raw_pid:
            return None
        try:
            parent_pid = int(raw_pid)
        except (TypeError, ValueError):
            return None
    
    if parent_pid <= 0 or parent_pid == os.getpid():
        return None
    
    if exit_func is None:
        def exit_func():
            os._exit(0)
    
    def watch():
        if os.name == "nt":
            _wait_for_windows_parent(parent_pid, poll_interval)
        else:
            while True:
                try:
                    current_parent = os.getppid()
                except (AttributeError, OSError):
                    current_parent = parent_pid
                if current_parent != parent_pid:
                    break
                if not is_process_alive(parent_pid):
                    break
                time.sleep(max(0.05, poll_interval))
        exit_func()
    
    thread = threading.Thread(
        target=watch, name="kidiff-parent-watch", daemon=True
    )
    thread.start()
    return thread


def _wait_for_windows_parent(parent_pid: int, poll_interval: float) -> None:
    """Block until the Windows parent process exits (or cannot be opened)."""
    
    try:
        kernel32 = ctypes.windll.kernel32
        synchronize = 0x00100000
        wait_timeout = 0x00000102
        handle = kernel32.OpenProcess(synchronize, False, int(parent_pid))
        if not handle:
            return
        try:
            interval_ms = max(50, int(poll_interval * 1000))
            while kernel32.WaitForSingleObject(handle, interval_ms) == wait_timeout:
                pass
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        # If the Win32 API is unavailable, fall back to polling liveness.
        while is_process_alive(parent_pid):
            time.sleep(max(0.05, poll_interval))
