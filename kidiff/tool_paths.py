"""Locate KiCad's tools and prepare an environment for running kidiff.

KiCad's CLI and Python are packaged differently on each platform (inside the
macOS app bundle, system-wide on Linux, and per version under Program Files on
Windows), and GUI-launched processes do not necessarily inherit a login-shell
PATH. This module centralizes those lookups for settings, the system tests and
launchers, and provides build_kidiff_env() to put KiCad's tool directory on
the PATH of child processes. The bash wrappers in bin/ mirror the Python
lookups because they run before Python is selected.
"""

import glob
import importlib.util
import os
import shutil
import signal
import subprocess
import sys


# Known macOS app bundle locations. Keep this list to layouts verified in the
# wild (and mirrored by the bash wrappers in bin/).
MACOS_APP_BUNDLES = (
    "/Applications/KiCad/KiCad.app",
)
MACOS_BUNDLED_PYTHON = "Contents/Frameworks/Python.framework/Versions/Current/bin/python3"

# Linux install locations for packaged KiCad.
LINUX_KICAD_CLI_PATHS = (
    "/usr/bin/kicad-cli",
    "/usr/local/bin/kicad-cli",
    "/snap/bin/kicad-cli",
    "/opt/kicad/bin/kicad-cli",
    "/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/bin/kicad-cli",
)

# KiCad 7-10 Windows installs keep the CLI under bin/ at the root of each
# versioned install directory. Mirror any version-list changes in
# bin/wrapper-common.sh.
WINDOWS_KICAD_VERSIONS = ("10.0", "9.0", "8.0", "7.0")


def _kicad_cli_name():
    return "kicad-cli.exe" if os.name == "nt" else "kicad-cli"


def _windows_install_roots():
    roots = [
        os.environ.get("ProgramFiles") or r"C:\Program Files",
        os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(os.path.join(local_app_data, "Programs"))
    return roots


def _windows_kicad_install_dirs():
    for root in _windows_install_roots():
        kicad_root = os.path.join(root, "KiCad")
        yield kicad_root
        for version in WINDOWS_KICAD_VERSIONS:
            yield os.path.join(kicad_root, version)


def _macos_app_bundles():
    """Return the installed macOS KiCad app bundles in discovery order."""

    return [bundle for bundle in MACOS_APP_BUNDLES if os.path.isdir(bundle)]


def find_kicad_cli():
    """Return the path to kicad-cli from PATH or a common install location."""

    candidates = [shutil.which(_kicad_cli_name())]

    if sys.platform == "darwin":
        custom_path = os.environ.get("KICAD_CUSTOM_PATH")
        if custom_path:
            candidates.append(
                os.path.join(custom_path, "Contents", "MacOS", "kicad-cli")
            )
        for bundle in _macos_app_bundles():
            candidates.append(os.path.join(bundle, "Contents", "MacOS", "kicad-cli"))
    elif sys.platform.startswith("linux"):
        candidates.extend(LINUX_KICAD_CLI_PATHS)
        candidates.append(
            os.path.expanduser(
                "~/.local/share/flatpak/app/org.kicad.KiCad/current/active/files/bin/kicad-cli"
            )
        )
    elif os.name == "nt":
        for install_dir in _windows_kicad_install_dirs():
            candidates.append(os.path.join(install_dir, "bin", "kicad-cli.exe"))

    for candidate in candidates:
        if candidate and os.path.exists(candidate):
            return candidate
    return None


def _custom_kicad_python():
    """Return KiCad's bundled Python when KICAD_CUSTOM_PATH points at a macOS app."""

    custom_path = os.environ.get("KICAD_CUSTOM_PATH")
    if not custom_path:
        return None

    candidate = os.path.join(custom_path, MACOS_BUNDLED_PYTHON)
    if os.path.exists(candidate):
        return candidate
    return None


def _system_python_has_pcbnew():
    """Whether a Linux/BSD system Python has KiCad's pcbnew module installed."""

    try:
        if importlib.util.find_spec("pcbnew") is not None:
            return True
    except (ImportError, ValueError):
        pass

    patterns = (
        "/usr/lib/python3*/dist-packages/pcbnew.py",
        "/usr/lib/python3*/site-packages/pcbnew.py",
        "/usr/lib64/python3*/dist-packages/pcbnew.py",
        "/usr/lib64/python3*/site-packages/pcbnew.py",
        "/usr/lib/kicad/lib/python3/dist-packages/pcbnew.py",
        "/usr/lib/kicad/local/lib/python3*/dist-packages/pcbnew.py",
    )
    for pattern in patterns:
        if glob.glob(pattern):
            return True
    return False


def find_kicad_python():
    """Return a Python interpreter that can import pcbnew, or None.

    On macOS KiCad bundles its own Python inside the app. On Linux the distro
    packages install pcbnew for the system Python instead.
    """

    if sys.platform == "darwin":
        custom_python = _custom_kicad_python()
        if custom_python:
            return custom_python
        for app in _macos_app_bundles():
            candidate = os.path.join(app, MACOS_BUNDLED_PYTHON)
            if os.path.exists(candidate):
                return candidate
        return None

    if os.name == "nt":
        for install_dir in _windows_kicad_install_dirs():
            candidate = os.path.join(install_dir, "bin", "python.exe")
            if os.path.exists(candidate):
                return candidate
        return None

    if _system_python_has_pcbnew():
        for candidate in ("/usr/bin/python3", sys.executable, shutil.which("python3")):
            if candidate and os.path.exists(candidate):
                return candidate
    return None


def is_python_executable(path):
    """Return ``True`` when ``path`` names a Python interpreter.

    KiCad embeds Python in its own process, so inside a plugin ``sys.executable``
    can be the KiCad GUI executable (``kicad`` / ``kicad.exe``) rather than
    Python.  Passing that path to ``subprocess`` makes KiCad try to open the
    argument (for example ``kidiff.py``) as a project file.
    """

    if not path:
        return False
    try:
        name = os.path.basename(os.path.normpath(os.fspath(path))).lower()
    except TypeError:
        return False
    if name.endswith(".exe"):
        name = name[:-4]
    return name.startswith(("python", "pypy"))


def _runtime_python_candidates():
    """Yield probable Python executables for the current embedded runtime."""

    seen = set()

    def _add(candidate):
        if not candidate:
            return None
        candidate = os.fspath(candidate)
        if candidate not in seen:
            seen.add(candidate)
            return candidate
        return None

    executable = getattr(sys, "executable", None)
    if executable:
        try:
            executable = os.fspath(executable)
        except TypeError:
            executable = None
    if executable:
        executable_dir = os.path.dirname(os.path.abspath(executable))
        if os.name == "nt":
            names = ("python.exe", "python3.exe")
        else:
            names = ("python3", "python")
        for name in names:
            candidate = _add(os.path.join(executable_dir, name))
            if candidate:
                yield candidate

    # macOS app-bundle layouts: .../KiCad.app/Contents/MacOS/kicad embeds
    # .../KiCad.app/Contents/Frameworks/Python.framework/Versions/Current.
    if executable and ".app" in executable:
        bundle_contents = os.path.dirname(
            os.path.dirname(os.path.abspath(executable))
        )
        if os.path.basename(bundle_contents) == "Contents":
            candidate = _add(
                os.path.join(
                    bundle_contents,
                    "Frameworks",
                    "Python.framework",
                    "Versions",
                    "Current",
                    "bin",
                    "python3",
                )
            )
            if candidate:
                yield candidate

    for attr in ("exec_prefix", "prefix", "base_exec_prefix", "base_prefix"):
        prefix = getattr(sys, attr, None)
        if not prefix:
            continue
        prefix = os.path.abspath(os.fspath(prefix))
        if os.name == "nt":
            names = (
                os.path.join(prefix, "python.exe"),
                os.path.join(prefix, "bin", "python.exe"),
                os.path.join(prefix, "Scripts", "python.exe"),
            )
        else:
            names = (
                os.path.join(prefix, "bin", "python3"),
                os.path.join(prefix, "bin", "python"),
            )
        for candidate_path in names:
            candidate = _add(candidate_path)
            if candidate:
                yield candidate


def resolve_python_executable(python_executable=None):
    """Return a Python interpreter to launch ``kidiff.py`` with.

    If the requested path (or ``sys.executable``) is already Python, keep it.
    When KiCad's plugin runtime reports the GUI executable instead, derive the
    Python that belongs to that same runtime from ``sys.prefix``/app bundle or
    fall back to :func:`find_kicad_python`.
    """

    requested = python_executable
    if not requested:
        requested = getattr(sys, "executable", None)
    requested_text = None
    if requested:
        try:
            requested_text = os.fspath(requested)
        except TypeError:
            requested_text = None

    if is_python_executable(requested_text):
        return requested_text

    for candidate in _runtime_python_candidates():
        if os.path.isfile(candidate):
            return candidate

    base_executable = getattr(sys, "_base_executable", None)
    if is_python_executable(base_executable) and os.path.isfile(base_executable):
        return os.fspath(base_executable)

    kicad_python = find_kicad_python()
    if kicad_python:
        return kicad_python

    if requested_text:
        return requested_text
    return getattr(sys, "executable", "")


_SHELL_PATH_BEGIN = "__KIDIFF_SHELL_PATH_BEGIN__"
_SHELL_PATH_END = "__KIDIFF_SHELL_PATH_END__"
_SHELL_PATH_TIMEOUT = 5.0
_shell_path_cache = {}


def _user_shell(env=None):
    """Return the user's executable login shell, or None if none is found."""

    if env is None:
        env = os.environ

    candidates = []
    env_shell = env.get("SHELL")
    if env_shell:
        candidates.append(env_shell)

    try:
        import pwd

        candidates.append(pwd.getpwuid(os.getuid()).pw_shell)
    except (ImportError, KeyError, OSError):
        pass

    if sys.platform == "darwin":
        candidates.extend(("/bin/zsh", "/bin/bash"))
    candidates.append("/bin/sh")

    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _shell_probe_argv(shell):
    """Return the shell invocation and markers used to print its PATH."""

    shell_name = os.path.basename(shell).lower()
    if shell_name == "fish":
        command = "printf '%s\\n' '{}' (string join : $PATH) '{}'".format(
            _SHELL_PATH_BEGIN, _SHELL_PATH_END
        )
        return [shell, "-l", "-i", "-c", command]
    command = "printf '%s\\n' '{}' \"$PATH\" '{}'".format(
        _SHELL_PATH_BEGIN, _SHELL_PATH_END
    )
    return [shell, "-ilc", command]


def _kill_probe_process(process):
    if os.name != "nt":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        process.kill()
    except OSError:
        pass
    try:
        process.communicate(timeout=1.0)
    except subprocess.TimeoutExpired:
        if process.stdout is not None:
            process.stdout.close()
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
    except (OSError, subprocess.SubprocessError):
        pass


def capture_shell_path(env=None, timeout=_SHELL_PATH_TIMEOUT):
    """Return the PATH reported by the user's login/interactive shell.

    GUI-launched KiCad inherits a minimal PATH, not the PATH set up by the
    user's shell rc files. Ask the user's own shell for its PATH instead of
    guessing where tools (git, svn, fossil, Homebrew, ...) are installed.
    Returns None on Windows, when no usable shell is available, when the
    shell does not emit the delimiter markers, or when it times out.
    """

    if os.name == "nt":
        return None

    if env is None:
        env = os.environ

    shell = _user_shell(env)
    if not shell:
        return None

    probe_env = dict(env)
    probe_env.pop("__PYVENV_LAUNCHER__", None)

    popen_kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "env": probe_env,
        "start_new_session": True,
    }
    try:
        process = subprocess.Popen(_shell_probe_argv(shell), **popen_kwargs)
    except OSError:
        return None

    try:
        stdout, _stderr = process.communicate(timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        _kill_probe_process(process)
        return None

    lines = stdout.decode("utf-8", errors="replace").splitlines()
    try:
        start = lines.index(_SHELL_PATH_BEGIN) + 1
        end = lines.index(_SHELL_PATH_END, start)
    except ValueError:
        return None

    value = "\n".join(lines[start:end]).strip()
    if not value or "\x00" in value:
        return None
    return value


def _captured_shell_path(env=None):
    """Return PATH entries captured from the user's shell (cached per session)."""

    if os.name == "nt":
        return ()
    if env is None:
        env = os.environ
    shell = _user_shell(env)
    if not shell:
        return ()
    key = (shell, env.get("HOME"), env.get("USER"), env.get("USERNAME"))
    if key not in _shell_path_cache:
        captured = capture_shell_path(env) or ""
        _shell_path_cache[key] = tuple(
            entry for entry in captured.split(os.pathsep) if entry
        )
    return _shell_path_cache[key]


def build_kidiff_env(kicad_cli=None, helper_dir=None, env=None):
    """Return an environment for launching kidiff outside a terminal.

    The existing environment is copied unchanged, so KIPRJMOD and the user's
    KiCad variables remain intact. PATH starts with KiCad's binary directory
    and an optional bundled helper directory, followed by entries captured
    from the user's login shell (because Finder/desktop launches do not inherit
    the shell PATH), then the existing PATH. Entries already in the existing
    PATH are not duplicated. ``__PYVENV_LAUNCHER__`` is removed because macOS
    Python uses it to replace ``sys.executable`` with the host app launcher,
    which would make child ``kidiff`` runs launch KiCad again.
    """

    child_env = dict(os.environ if env is None else env)
    child_env.pop("__PYVENV_LAUNCHER__", None)

    if kicad_cli is None:
        kicad_cli = find_kicad_cli()

    path_parts = []
    prepared_keys = set()

    def _append_directory(directory):
        if not directory:
            return
        key = os.path.normcase(os.path.normpath(directory))
        if key in prepared_keys:
            return
        prepared_keys.add(key)
        path_parts.append(directory)

    if kicad_cli:
        _append_directory(os.path.dirname(kicad_cli))
    if helper_dir:
        _append_directory(os.fspath(helper_dir))

    existing_path = child_env.get("PATH")
    existing_entries = []
    if existing_path:
        existing_entries = [
            entry for entry in existing_path.split(os.pathsep) if entry
        ]
    existing_keys = {
        os.path.normcase(os.path.normpath(entry)) for entry in existing_entries
    }

    for tool_dir in _captured_shell_path(child_env):
        if os.path.normcase(os.path.normpath(tool_dir)) in existing_keys:
            continue
        _append_directory(tool_dir)

    if existing_path:
        path_parts.append(existing_path)
    if path_parts:
        child_env["PATH"] = os.pathsep.join(path_parts)

    return child_env
