"""CLI version test (slow: launches kidiff, which imports wxPython)."""

import importlib.util
import os
import re
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
KIDIFF_SCRIPT = os.path.join(REPO_ROOT, "kidiff", "kidiff.py")
VERSION_FILE = os.path.join(REPO_ROOT, "kidiff", "__init__.py")

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        importlib.util.find_spec("wx") is None,
        reason="kidiff requires wxPython",
    ),
]


def load_version():
    spec = importlib.util.spec_from_file_location("kidiff_version", VERSION_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.__version__


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_cli_version_reports_release_version(flag):
    version = load_version()
    assert re.match(r"^v\d+\.\d+\.\d+$", version)
    result = subprocess.run(
        [sys.executable, KIDIFF_SCRIPT, flag],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "kidiff {}\n".format(version)
