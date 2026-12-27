#!/usr/bin/env python3
"""Install the development KiCad-Diff plugin into KiCad's user plugin folder.

The installer stages the same clean package tree as the PCM builder (via
``kicad/pcm/build_pcm.py``) and copies its ``plugins/`` payload into each
selected KiCad version's scripting plugins directory.

Supported default locations:

* macOS:   ``~/Documents/KiCad/<version>/scripting/plugins/kidiff``
* Linux:   ``${XDG_DATA_HOME:-~/.local/share}/kicad/<version>/scripting/plugins/kidiff``
* Windows: ``%USERPROFILE%/Documents/KiCad/<version>/scripting/plugins/kidiff``

Environment overrides:

* ``KICAD_PLUGIN_DIR``: exact destination directory for the plugin package.
  When set, the plugin is installed once there and versions are ignored.
* ``KICAD_USER_DATA_DIR``: user data root containing the per-version folders
  (for example ``~/Documents/KiCad`` on macOS/Windows or
  ``~/.local/share/kicad`` on Linux).
"""

import argparse
import importlib.util
import os
from pathlib import Path
import re
import shutil
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = REPO_ROOT / "kicad" / "pcm" / "build_pcm.py"
PLUGIN_DIR_NAME = "kidiff"
DEFAULT_KICAD_VERSIONS = ("7.0", "8.0", "9.0", "10.0")

_VERSION_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")


class InstallError(RuntimeError):
    """Raised when the development plugin cannot be installed."""


def _load_pcm_builder():
    spec = importlib.util.spec_from_file_location("kidiff_pcm_build", str(BUILD_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as error:
        raise InstallError("Cannot load PCM builder {}: {}".format(BUILD_SCRIPT, error))
    return module


def detect_platform():
    """Return ``macos``, ``windows`` or ``linux`` for the running interpreter."""

    if sys.platform.startswith("darwin"):
        return "macos"
    if os.name == "nt" or sys.platform.startswith("win"):
        return "windows"
    return "linux"


def _home_dir(env):
    home = env.get("HOME")
    if home:
        return Path(home)
    if env.get("USERPROFILE"):
        return Path(env["USERPROFILE"])
    return Path.home()


def default_user_data_dir(platform_name=None, env=None):
    """Return the platform's root folder containing per-version KiCad data."""

    if platform_name is None:
        platform_name = detect_platform()
    if env is None:
        env = os.environ

    if platform_name == "macos":
        return _home_dir(env) / "Documents" / "KiCad"
    if platform_name == "windows":
        home = env.get("USERPROFILE")
        return Path(home if home else _home_dir(env)) / "Documents" / "KiCad"

    xdg_data_home = env.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home) / "kicad"
    return _home_dir(env) / ".local" / "share" / "kicad"


def plugin_destination(version, platform_name=None, env=None):
    """Return the destination folder for one KiCad ``version``.

    ``KICAD_PLUGIN_DIR`` overrides the whole destination path.
    ``KICAD_USER_DATA_DIR`` overrides the version-independent data root.
    """

    if env is None:
        env = os.environ

    plugin_dir = env.get("KICAD_PLUGIN_DIR")
    if plugin_dir:
        return Path(plugin_dir).expanduser()

    user_data_dir = env.get("KICAD_USER_DATA_DIR")
    if user_data_dir:
        root = Path(user_data_dir).expanduser()
    else:
        root = default_user_data_dir(platform_name=platform_name, env=env)

    return root / version / "scripting" / "plugins" / PLUGIN_DIR_NAME


def _remove_destination(destination):
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(str(destination))


def install_plugins(plugins_source, destination):
    """Replace ``destination`` with a clean copy of ``plugins_source``."""

    plugins_source = Path(plugins_source)
    destination = Path(destination)
    if not plugins_source.is_dir():
        raise InstallError("Staged plugin payload is not a directory: {}".format(plugins_source))
    if not (plugins_source / "__init__.py").is_file():
        raise InstallError(
            "Staged plugin payload is missing __init__.py: {}".format(plugins_source)
        )

    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        _remove_destination(destination)
        shutil.copytree(str(plugins_source), str(destination))
    except OSError as error:
        raise InstallError(
            "Cannot install plugin to {}: {}".format(destination, error)
        )
    return destination


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Install the development KiCad-Diff plugin from the same staged tree "
            "as the PCM package."
        )
    )
    parser.add_argument(
        "versions",
        nargs="*",
        help=(
            "KiCad version folders to install into (default: {}).".format(
                " ".join(DEFAULT_KICAD_VERSIONS)
            )
        ),
    )
    parser.add_argument(
        "--version",
        dest="version",
        default=None,
        help="Package version override passed to the PCM stager (default: kidiff/__init__.py).",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    versions = tuple(args.versions) if args.versions else DEFAULT_KICAD_VERSIONS
    for version in versions:
        if not _VERSION_PATTERN.match(version):
            print(
                "Invalid KiCad version {!r}; expected a dotted version like 8.0".format(version),
                file=sys.stderr,
            )
            return 2

    try:
        pcm_builder = _load_pcm_builder()
    except InstallError as error:
        print("Plugin install failed: {}".format(error), file=sys.stderr)
        return 1

    try:
        staged = pcm_builder.stage_package(REPO_ROOT, version=args.version)
        plugins_source = Path(staged["staging_dir"]) / "plugins"

        env = os.environ
        override_dir = env.get("KICAD_PLUGIN_DIR")
        if override_dir:
            targets = [(None, plugin_destination(None, env=env))]
        else:
            targets = [
                (version, plugin_destination(version, env=env))
                for version in versions
            ]

        for version, destination in targets:
            install_plugins(plugins_source, destination)
            label = "KiCad {}".format(version) if version else "custom location"
            print(
                "Installed KiCad Diff {} plugin for {} -> {}".format(
                    staged["version"], label, destination
                )
            )
    except (pcm_builder.BuildError, InstallError) as error:
        print("Plugin install failed: {}".format(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
