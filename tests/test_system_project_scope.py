"""System tests for project, board-only and schematic-only target scopes.

A project directory (or .kicad_pro) diffs the board and every sheet of the
selected schematic. Selecting a .kicad_pcb limits the run to board layers, and
selecting a .kicad_sch limits it to that schematic and its subsheets. Each run
must also work when the other artifact is absent from the repository.

Skipped without KiCad.
"""

import glob
import os
import shutil
import subprocess

import pytest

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


def _make_repo(tmp_path, include_board=True, include_schematic=True):
    """Build a two-commit repo with selected fixture artifact types."""

    repo = tmp_path / "repo"
    project = repo / "project"
    project.mkdir(parents=True)

    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.email", "test@example.com", cwd=repo)
    _git("config", "user.name", "kidiff test", cwd=repo)

    def copy_revision(version):
        source = os.path.join(helpers.FIXTURES_DIR, version)
        for name in os.listdir(source):
            if name.endswith(".kicad_pcb") and not include_board:
                continue
            if name.endswith(".kicad_sch") and not include_schematic:
                continue
            shutil.copy(os.path.join(source, name), project / name)

    copy_revision("v1")
    _git("add", "-A", cwd=repo)
    _git("commit", "-q", "-m", "revision one", cwd=repo)
    rev1 = _git("rev-parse", "HEAD", cwd=repo)

    copy_revision("v2")
    _git("add", "-A", cwd=repo)
    _git("commit", "-q", "-m", "revision two", cwd=repo)
    rev2 = _git("rev-parse", "HEAD", cwd=repo)

    return repo, rev1, rev2


def _index_html(output_dir):
    path = os.path.join(str(output_dir), "web", "index.html")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _triptychs(output_dir):
    return sorted(
        os.path.basename(path)
        for path in glob.glob(
            os.path.join(str(output_dir), "web", "triptych", "*.html")
        )
    )


def test_board_target_renders_only_board_layers(git_repo, tmp_path):
    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"

    with helpers.run_kidiff(
        repo, board_relpath, rev1, rev2, str(output_dir), helpers.free_port(), KICAD_CLI
    ):
        assert glob.glob(os.path.join(str(output_dir), rev1, "pcb", "board-*.svg"))
        assert not glob.glob(os.path.join(str(output_dir), rev1, "sch", "*.svg"))
        assert not os.path.isdir(os.path.join(str(output_dir), rev1, "sch"))

        pages = _triptychs(output_dir)
        assert pages
        assert any(name.startswith("board-00-") for name in pages)
        assert "board.html" not in pages
        assert "board-sub.html" not in pages

        index_html = _index_html(output_dir)
        assert "Board - Graphical" in index_html
        assert "Board - Configuration" in index_html
        assert "Schematic - Graphical" not in index_html
        assert "Schematic - Configuration" not in index_html
        assert "board.html" not in index_html


def test_schematic_target_renders_only_schematic_sheets(git_repo, tmp_path):
    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    schematic_relpath = board_relpath.replace(".kicad_pcb", ".kicad_sch")

    with helpers.run_kidiff(
        repo, schematic_relpath, rev1, rev2, str(output_dir), helpers.free_port(), KICAD_CLI
    ):
        assert glob.glob(os.path.join(str(output_dir), rev1, "sch", "board*.svg"))
        assert not glob.glob(os.path.join(str(output_dir), rev1, "pcb", "*.svg"))
        assert not os.path.isdir(os.path.join(str(output_dir), rev1, "pcb"))

        pages = _triptychs(output_dir)
        assert "board.html" in pages
        assert "board-sub.html" in pages
        assert not any(name.startswith("board-0") for name in pages)

        index_html = _index_html(output_dir)
        assert "Schematic - Graphical" in index_html
        assert "Schematic - Configuration" in index_html
        assert "Board - Graphical" not in index_html
        assert "Board - Configuration" not in index_html
        for label in ("Symbols", "Labels", "Drawings", "Sheet count",
                      "Title", "Date", "Revision", "Paper", "Drawing sheet"):
            assert label in index_html, label
        assert "board-00" not in index_html
        assert "board.html" in index_html
        assert "board-sub.html" in index_html


def test_project_renders_schematic_summary_above_board_summary(tmp_path):
    repo, rev1, rev2 = _make_repo(tmp_path)
    output_dir = tmp_path / "out"

    with helpers.run_kidiff(
        repo, "project", rev1, rev2, str(output_dir), helpers.free_port(), KICAD_CLI
    ):
        index_html = _index_html(output_dir)

        assert index_html.index("Schematic - Graphical") < index_html.index(
            "Board - Graphical"
        )
        assert index_html.index("Schematic - Configuration") < index_html.index(
            "Board - Configuration"
        )
        assert '<tr class="unchanged" title="Total symbols (DNP count in parentheses)">' \
            '<td>Symbols (=)</td>' in index_html
        assert '<td class="red">0 (0)</td>' in index_html
        assert 'title="Local / Global / Hierarchical label counts"' in index_html
        assert '<td>Labels (=)</td>' in index_html
        assert '<td class="red">0/0/0</td>' in index_html
        assert '<td>Sheet count (=)</td>' in index_html
        assert '<td>Drawing sheet (=)</td>' in index_html
        assert '<td class="red">Default</td>' in index_html


def test_project_without_board_schematic_only_run(tmp_path):
    repo, rev1, rev2 = _make_repo(tmp_path, include_board=False)
    output_dir = tmp_path / "out"

    with helpers.run_kidiff(
        repo, "project", rev1, rev2, str(output_dir), helpers.free_port(), KICAD_CLI
    ):
        assert glob.glob(os.path.join(str(output_dir), rev1, "sch", "board*.svg"))
        assert not os.path.isdir(os.path.join(str(output_dir), rev1, "pcb"))

        pages = _triptychs(output_dir)
        assert "board.html" in pages
        assert "board-sub.html" in pages

        index_html = _index_html(output_dir)
        assert "KiCad-Diff: board" in index_html
        assert "Selected Commits" in index_html
        assert rev1 in index_html and rev2 in index_html
        assert "Board - Graphical" not in index_html
        assert "Schematic - Graphical" in index_html
        assert "Schematic - Configuration" in index_html


def test_project_without_schematic_board_only_run(tmp_path):
    repo, rev1, rev2 = _make_repo(tmp_path, include_schematic=False)
    output_dir = tmp_path / "out"

    with helpers.run_kidiff(
        repo, "project", rev1, rev2, str(output_dir), helpers.free_port(), KICAD_CLI
    ):
        assert glob.glob(os.path.join(str(output_dir), rev1, "pcb", "board-*.svg"))
        assert not os.path.isdir(os.path.join(str(output_dir), rev1, "sch"))

        pages = _triptychs(output_dir)
        assert pages
        assert "board.html" not in pages
        assert "board-sub.html" not in pages

        index_html = _index_html(output_dir)
        assert "Board - Graphical" in index_html
        assert "Board - Configuration" in index_html
        assert "Schematic - Graphical" not in index_html
        assert "Schematic - Configuration" not in index_html
