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


def build_kidiff_env(kicad_cli=None, helper_dir=None, env=None):
    """Return an environment for launching kidiff outside a login shell.

    The existing environment is copied unchanged, so KIPRJMOD, the user's
    KiCad variables and user-installed SCM tools on PATH remain visible. Only
    PATH is extended: KiCad's binary directory (the directory containing
    kicad-cli) and an optional bundled helper directory are prepended.
    ``__PYVENV_LAUNCHER__`` is removed because macOS Python uses it to replace
    ``sys.executable`` with the host app launcher, which would make child
    ``kidiff`` runs launch KiCad again.
    """

    child_env = dict(os.environ if env is None else env)
    child_env.pop("__PYVENV_LAUNCHER__", None)

    if kicad_cli is None:
        kicad_cli = find_kicad_cli()

    path_parts = []
    if kicad_cli:
        path_parts.append(os.path.dirname(kicad_cli))
    if helper_dir:
        path_parts.append(helper_dir)

    if path_parts:
        existing_path = child_env.get("PATH")
        if existing_path:
            path_parts.append(existing_path)
        child_env["PATH"] = os.pathsep.join(path_parts)

    return child_env
