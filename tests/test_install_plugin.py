"""Tests for the development plugin installer (kicad/install_plugin.*)."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_SCRIPT = REPO_ROOT / "kicad" / "install_plugin.py"
INSTALL_SH = REPO_ROOT / "kicad" / "install_plugin.sh"
BUILD_SCRIPT = REPO_ROOT / "kicad" / "pcm" / "build_pcm.py"


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_module("kidiff_install_plugin", INSTALL_SCRIPT)
builder = _load_module("kidiff_pcm_build_for_installer", BUILD_SCRIPT)


def _relative_files(root):
    root = Path(root)
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())


def test_plugin_destination_platform_defaults(tmp_path):
    home = str(tmp_path / "home")
    version = "8.0"

    mac = installer.plugin_destination(version, platform_name="macos", env={"HOME": home})
    assert mac == tmp_path / "home" / "Documents" / "KiCad" / version / "scripting" / "plugins" / "kidiff"

    linux = installer.plugin_destination(version, platform_name="linux", env={"HOME": home})
    assert linux == (
        tmp_path / "home" / ".local" / "share" / "kicad" / version / "scripting" / "plugins" / "kidiff"
    )

    xdg = installer.plugin_destination(
        version, platform_name="linux", env={"HOME": home, "XDG_DATA_HOME": str(tmp_path / "data")}
    )
    assert xdg == tmp_path / "data" / "kicad" / version / "scripting" / "plugins" / "kidiff"

    windows_home = str(tmp_path / "users" / "tester")
    windows = installer.plugin_destination(
        version, platform_name="windows", env={"USERPROFILE": windows_home}
    )
    assert windows == Path(windows_home) / "Documents" / "KiCad" / version / "scripting" / "plugins" / "kidiff"


def test_plugin_destination_environment_overrides(tmp_path):
    env = {
        "HOME": str(tmp_path / "home"),
        "KICAD_USER_DATA_DIR": str(tmp_path / "custom-data"),
    }
    destination = installer.plugin_destination("9.0", platform_name="linux", env=env)
    assert destination == tmp_path / "custom-data" / "9.0" / "scripting" / "plugins" / "kidiff"

    direct = tmp_path / "unusual" / "my-plugin"
    env["KICAD_PLUGIN_DIR"] = str(direct)
    assert installer.plugin_destination("9.0", platform_name="linux", env=env) == direct
    assert installer.plugin_destination(None, platform_name="macos", env=env) == direct


def test_installer_copies_exact_staged_plugin_tree(tmp_path):
    destination = tmp_path / "custom" / "kidiff"
    stale = destination / "stale.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["KICAD_PLUGIN_DIR"] = str(destination)
    env["KIDIFF_PYTHON"] = sys.executable

    completed = subprocess.run(
        [sys.executable, str(INSTALL_SCRIPT)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "Installed KiCad Diff" in completed.stdout
    assert not stale.exists()

    staging = builder.stage_package(repo_root=REPO_ROOT)["staging_dir"] / "plugins"
    expected_files = _relative_files(staging)
    actual_files = _relative_files(destination)
    assert actual_files == expected_files
    assert "metadata.json" not in actual_files
    assert "resources/icon.png" not in actual_files
    assert "__init__.py" in actual_files
    assert "kidiff_plugin.py" in actual_files
    assert "kidiff.png" in actual_files
    assert "kidiff/kidiff.py" in actual_files
    assert "kidiff/launcher.py" in actual_files

    for relative in expected_files:
        assert (destination / relative).read_bytes() == (staging / relative).read_bytes(), relative


def test_installer_installs_requested_versions_using_data_root(tmp_path):
    data_root = tmp_path / "kicad-data"
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env.pop("KICAD_PLUGIN_DIR", None)
    env["KICAD_USER_DATA_DIR"] = str(data_root)
    env["KIDIFF_PYTHON"] = sys.executable

    subprocess.run(
        ["bash", str(INSTALL_SH), "8.0", "9.0"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    for version in ("8.0", "9.0"):
        destination = data_root / version / "scripting" / "plugins" / "kidiff"
        assert (destination / "__init__.py").is_file()
        assert (destination / "kidiff" / "kidiff.py").is_file()
        assert not (destination / "metadata.json").exists()
    assert not (data_root / "10.0").exists()


def test_installer_defaults_to_kicad_7_8_9_10(tmp_path):
    data_root = tmp_path / "data"
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env.pop("KICAD_PLUGIN_DIR", None)
    env["KICAD_USER_DATA_DIR"] = str(data_root)
    env["KIDIFF_PYTHON"] = sys.executable

    completed = subprocess.run(
        ["bash", str(INSTALL_SH)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    for version in installer.DEFAULT_KICAD_VERSIONS:
        destination = data_root / version / "scripting" / "plugins" / "kidiff"
        assert (destination / "__init__.py").is_file()
    assert installer.DEFAULT_KICAD_VERSIONS == ("7.0", "8.0", "9.0", "10.0")
    assert completed.stdout.count("Installed KiCad Diff") == 4


def test_installer_rejects_invalid_version(tmp_path):
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["KICAD_PLUGIN_DIR"] = str(tmp_path / "destination")
    env["KIDIFF_PYTHON"] = sys.executable

    completed = subprocess.run(
        ["bash", str(INSTALL_SH), "../outside"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 2
    assert "Invalid KiCad version" in completed.stderr
    assert not (tmp_path / "destination").exists()
