import shutil
import subprocess

import pytest

from scms.svn import scm


pytestmark = pytest.mark.skipif(
    shutil.which("svn") is None or shutil.which("svnadmin") is None,
    reason="SVN tools are not installed",
)


def run_svn(*args):
    subprocess.run(args, check=True, capture_output=True, text=True)


@pytest.fixture(scope="module")
def svn_project(tmp_path_factory):
    """Create one small SVN repository with a nested KiCad project.

    Module scoped: building it runs several working-copy-writing ``svn``
    commands, and every test only reads the working copy.
    """

    base = tmp_path_factory.mktemp("svn")
    repo_path = base / "repo"
    working_copy = base / "wc"
    project_path = working_copy / "project"

    run_svn("svnadmin", "create", str(repo_path))
    run_svn("svn", "checkout", "--non-interactive", repo_path.as_uri(), str(working_copy))

    (project_path / "sub").mkdir(parents=True)
    (project_path / "top.kicad_sch").write_text("top schematic")
    (project_path / "board.kicad_pcb").write_text("board")
    # Subsheets can be anywhere. We handle same dir, and sub dirs.
    (project_path / "sub-sheet.kicad_sch").write_text("sub schematic")
    (project_path / "sub" / "sub-dir-sheet.kicad_sch").write_text("nested schematic")
    (project_path / "sub" / "notes.txt").write_text("not a schematic")

    run_svn("svn", "add", "--non-interactive", str(project_path))
    run_svn("svn", "commit", "--non-interactive", str(working_copy), "-m", "first revision")

    (project_path / "sub" / "deep").mkdir()
    (project_path / "sub" / "deep" / "deep.kicad_sch").write_text("deep schematic")
    (project_path / "another.kicad_sch").write_text("another schematic")
    (project_path / "board.kicad_pcb").write_text("board two")

    run_svn("svn", "add", "--non-interactive", str(project_path / "sub" / "deep"))
    run_svn("svn", "add", "--non-interactive", str(project_path / "another.kicad_sch"))
    run_svn("svn", "commit", "--non-interactive", str(working_copy), "-m", "second revision")
    run_svn("svn", "update", "--non-interactive", str(working_copy))

    return working_copy, repo_path


def test_get_sch_files_with_and_without_revision(svn_project):
    """_get_sch_files should find every .kicad_sch file for either branch."""

    working_copy, _repo = svn_project
    revision_one_files = scm._get_sch_files(str(working_copy), "project", "1")
    revision_two_files = scm._get_sch_files(str(working_copy), "project", "2")
    local_files = scm._get_sch_files(str(working_copy), "project")

    # Note order matters. Makes test more stringent, but harder to use. Probably not
    # more useful, on balance, but will do for now.
    assert revision_one_files == [
        "sub/sub-dir-sheet.kicad_sch",
        "sub-sheet.kicad_sch",
        "top.kicad_sch",
    ]
    assert revision_two_files == [
        "another.kicad_sch",
        "sub/deep/deep.kicad_sch",
        "sub/sub-dir-sheet.kicad_sch",
        "sub-sheet.kicad_sch",
        "top.kicad_sch",
    ]
    assert local_files == revision_two_files


def test_revision_folders_are_reused(svn_project, tmp_path):
    """Cached SVN folders are reused unless --no-cache is set."""

    import settings

    working_copy, _repo = svn_project
    previous_output = getattr(settings, "output_dir", None)
    previous_no_cache = settings.no_cache

    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)
    settings.no_cache = False

    board = "board.kicad_pcb"
    page = "top.kicad_sch"
    board_path = str(working_copy / "project" / board)
    page_path = str(working_copy / "project" / page)

    try:
        first = scm.get_boards(board_path, str(working_copy), "project", board, "1", "2")
        scm.get_pages(page_path, str(working_copy), "project", page, "1", "2")

        rev1_dir = out / "1"
        assert (rev1_dir / board).read_text() == "board"
        assert (rev1_dir / page).read_text() == "top schematic"

        (rev1_dir / board).write_text("cached board")
        (rev1_dir / page).write_text("cached sheet")

        second = scm.get_boards(board_path, str(working_copy), "project", board, "1", "2")
        scm.get_pages(page_path, str(working_copy), "project", page, "1", "2")

        assert (rev1_dir / board).read_text() == "cached board"
        assert (rev1_dir / page).read_text() == "cached sheet"
        assert second == first

        settings.no_cache = True
        scm.get_boards(board_path, str(working_copy), "project", board, "1", "2")
        scm.get_pages(page_path, str(working_copy), "project", page, "1", "2")

        assert (rev1_dir / board).read_text() == "board"
        assert (rev1_dir / page).read_text() == "top schematic"
    finally:
        settings.output_dir = previous_output
        settings.no_cache = previous_no_cache


def test_get_artefacts_reports_failed_svn_log(svn_project, capsys):
    """An unreachable repository is reported, not turned into a ParseError."""

    working_copy, repo_path = svn_project
    moved_repo = repo_path.with_name("repo-gone")

    shutil.move(str(repo_path), str(moved_repo))
    try:
        with pytest.raises(SystemExit) as exit_info:
            scm.get_artefacts(str(working_copy), "project", "board.kicad_pcb")
    finally:
        shutil.move(str(moved_repo), str(repo_path))

    assert exit_info.value.code == 1

    captured = capsys.readouterr()
    assert "Could not read the SVN log" in captured.out
    # The svn error itself is visible without verbose mode.
    assert "svn:" in captured.err
