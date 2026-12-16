"""System test for the empty-diff webserver prompt.

When the selected revision and the local working copy are identical the
generated pages show no differences, so kidiff must not start the webserver on
its own. A non-interactive stdin (piped input, CI, this test) answers the
prompt with its default, so the process exits after writing the pages instead
of blocking or serving them.
"""

import os
import shutil
import subprocess
import sys

import system_helpers as helpers
from conftest import SYSTEM_MARKS


KICAD_CLI = helpers.find_kicad_cli()

pytestmark = SYSTEM_MARKS


def _git(*args, cwd):
    result = subprocess.run(
        ["git"] + list(args),
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def test_identical_revisions_do_not_start_the_webserver(tmp_path):
    repo = tmp_path / "repo"
    project = repo / "project"
    project.mkdir(parents=True)

    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.email", "test@example.com", cwd=repo)
    _git("config", "user.name", "kidiff test", cwd=repo)

    # Commit one fixture revision, then leave the working copy untouched so
    # the commit and the working copy are identical: the no-change scenario.
    for name in os.listdir(os.path.join(helpers.FIXTURES_DIR, "v2")):
        shutil.copy(os.path.join(helpers.FIXTURES_DIR, "v2", name), project / name)

    _git("add", "-A", cwd=repo)
    _git("commit", "-q", "-m", "only revision", cwd=repo)
    rev = _git("rev-parse", "HEAD", cwd=repo)

    output_dir = tmp_path / "out"
    port = helpers.free_port()

    cmd = [
        sys.executable,
        helpers.KIDIFF_SCRIPT,
        str(project / "board.kicad_pcb"),
        "-a", rev,
        "-b", "Working copy",
        "-o", str(output_dir),
        "-p", str(port),
        "--no-browser",
    ]

    result = subprocess.run(
        cmd,
        cwd=helpers.REPO_ROOT,
        env=helpers.build_kidiff_env(KICAD_CLI),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
    )

    output = result.stdout + result.stderr

    assert result.returncode == 0, output
    assert "No differences found; not starting the webserver." in output
    assert "Starting webserver" not in output

    # The pages are still generated, so the user can open them manually.
    assert os.path.isfile(os.path.join(str(output_dir), "web", "index.html"))
