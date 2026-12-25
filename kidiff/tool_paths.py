"""Locate KiCad's command-line tools without relying on the caller's PATH.

KiCad's plugin runtime is launched from the GUI, which on macOS does not
inherit a login-shell PATH. This module is the discovery source for Python
callers (settings and the test oracle); the bash wrappers in bin/ mirror the
macOS app bundle lookup because they run before Python is selected.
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

# Linux install locations for packaged KiCad.
LINUX_KICAD_CLI_PATHS = (
    "/usr/bin/kicad-cli",
    "/usr/local/bin/kicad-cli",
    "/snap/bin/kicad-cli",
    "/opt/kicad/bin/kicad-cli",
    "/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/bin/kicad-cli",
)

# KiCad 7-10 Windows installs keep the CLI under bin/ at the root of each
# versioned install directory.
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
    """Return KiCad's Python when the user pointed KICAD_CUSTOM_PATH at it."""

    custom_path = os.environ.get("KICAD_CUSTOM_PATH")
    if not custom_path:
        return None

    candidate = os.path.join(
        custom_path,
        "Contents",
        "Frameworks",
        "Python.framework",
        "Versions",
        "Current",
        "bin",
        "python3",
    )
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

    custom_python = _custom_kicad_python()
    if custom_python:
        return custom_python

    if sys.platform == "darwin":
        for app in _macos_app_bundles():
            candidate = os.path.join(
                app,
                "Contents",
                "Frameworks",
                "Python.framework",
                "Versions",
                "Current",
                "bin",
                "python3",
            )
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


def build_kidiff_env(kicad_cli=None, helper_dir=None, env=None):
    """Return an environment for launching kidiff outside a login shell.

    The existing environment is copied unchanged, so KIPRJMOD, the user's
    KiCad variables and user-installed SCM tools on PATH remain visible. Only
    PATH is extended: KiCad's binary directory (the directory containing
    kicad-cli) and an optional bundled helper directory are prepended.
    """

    child_env = dict(os.environ if env is None else env)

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
