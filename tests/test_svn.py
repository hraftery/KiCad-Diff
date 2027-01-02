import shutil
import subprocess

import pytest

from scms.svn import scm


pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("svn", "svnadmin", "svnmucc")),
    reason="SVN tools are not installed",
)


def run_svn(*args, cwd=None):
    subprocess.run(args, check=True, capture_output=True, text=True, cwd=cwd)


def _extract_boards(board_path, working_copy, board, commit_a, commit_b, project="project"):
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(working_copy), project, board, commit_a, commit_b
    )
    scm.get_boards(
        board_path, str(working_copy), project, board,
        artifact_a, artifact_b, datetime_a, datetime_b,
    )
    return artifact_a, artifact_b, datetime_a, datetime_b


def _extract_pages(page_path, working_copy, page, commit_a, commit_b, project="project"):
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(working_copy), project, page, commit_a, commit_b, page=True
    )
    scm.get_pages(
        page_path, str(working_copy), project, page,
        artifact_a, artifact_b, datetime_a, datetime_b,
    )
    return artifact_a, artifact_b, datetime_a, datetime_b


@pytest.fixture(scope="module")
def svn_project(tmp_path_factory):
    """Create one small SVN repository with a nested KiCad project.

    Module scoped because the tests only read the working copy. The revisions
    are committed with ``svnmucc`` straight to the repository URL, which skips
    the working copy until the final checkout: on this machine each ``svn``
    command that writes a working copy idles for about a second.
    """

    base = tmp_path_factory.mktemp("svn")
    repo_path = base / "repo"
    working_copy = base / "wc"
    stage = base / "stage"
    url = repo_path.as_uri()

    run_svn("svnadmin", "create", str(repo_path))

    (stage / "sub").mkdir(parents=True)
    (stage / "top.kicad_sch").write_text("top schematic")
    (stage / "top.kicad_pro").write_text(
        '{"schematic": {"page_layout_descr_file": "custom.kicad_wks"}}'
    )
    (stage / "board.kicad_pcb").write_text("board")
    # Subsheets can be anywhere. We handle same dir, and sub dirs.
    (stage / "sub-sheet.kicad_sch").write_text("sub schematic")
    (stage / "sub" / "sub-dir-sheet.kicad_sch").write_text("nested schematic")
    (stage / "sub" / "notes.txt").write_text("not a schematic")

    run_svn(
        "svnmucc", "--non-interactive", "-U", url, "-m", "first revision",
        "mkdir", "project",
        "mkdir", "project/sub",
        "put", "top.kicad_sch", "project/top.kicad_sch",
        "put", "top.kicad_pro", "project/top.kicad_pro",
        "put", "board.kicad_pcb", "project/board.kicad_pcb",
        "put", "sub-sheet.kicad_sch", "project/sub-sheet.kicad_sch",
        "put", "sub/sub-dir-sheet.kicad_sch", "project/sub/sub-dir-sheet.kicad_sch",
        "put", "sub/notes.txt", "project/sub/notes.txt",
        cwd=stage,
    )

    (stage / "deep.kicad_sch").write_text("deep schematic")
    (stage / "another.kicad_sch").write_text("another schematic")
    (stage / "board.kicad_pcb").write_text("board two")

    run_svn(
        "svnmucc", "--non-interactive", "-U", url, "-m", "second revision",
        "put", "board.kicad_pcb", "project/board.kicad_pcb",
        "mkdir", "project/sub/deep",
        "put", "deep.kicad_sch", "project/sub/deep/deep.kicad_sch",
        "put", "another.kicad_sch", "project/another.kicad_sch",
        cwd=stage,
    )

    run_svn("svn", "checkout", "--non-interactive", url, str(working_copy))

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
        first = _extract_boards(board_path, working_copy, board, "1", "2")
        _extract_pages(page_path, working_copy, page, "1", "2")

        rev1_dir = out / "1"
        assert (rev1_dir / board).read_text() == "board"
        assert (rev1_dir / page).read_text() == "top schematic"
        assert "custom.kicad_wks" in (rev1_dir / "top.kicad_pro").read_text()

        (rev1_dir / board).write_text("cached board")
        (rev1_dir / page).write_text("cached sheet")

        second = _extract_boards(board_path, working_copy, board, "1", "2")
        _extract_pages(page_path, working_copy, page, "1", "2")

        assert (rev1_dir / board).read_text() == "cached board"
        assert (rev1_dir / page).read_text() == "cached sheet"
        assert second == first

        settings.no_cache = True
        _extract_boards(board_path, working_copy, board, "1", "2")
        _extract_pages(page_path, working_copy, page, "1", "2")

        assert (rev1_dir / board).read_text() == "board"
        assert (rev1_dir / page).read_text() == "top schematic"
    finally:
        settings.output_dir = previous_output
        settings.no_cache = previous_no_cache


def test_working_copy_artefact_writes_pages_to_local(svn_project, tmp_path):
    """Selecting #0 (the working copy) must export pages beside the local board.

    ``get_artefacts`` labels the working copy with ``Working copy``, while
    ``get_boards`` stores it in the ``working_copy`` folder. ``get_pages`` must
    use the same folder or kicad-cli cannot find the schematic.
    """

    import settings

    working_copy, _repo = svn_project
    previous_output = getattr(settings, "output_dir", None)

    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    board = "board.kicad_pcb"
    page = "top.kicad_sch"

    try:
        artefacts = scm.get_artefacts(str(working_copy), "project", board)
        working_copy_artifact = artefacts[0]

        _extract_boards(
            str(working_copy / "project" / board), working_copy, board,
            working_copy_artifact, "1",
        )
        _extract_pages(
            str(working_copy / "project" / page), working_copy, page,
            working_copy_artifact, "1",
        )

        assert (out / "working_copy" / board).read_text() == "board two"
        assert (out / "working_copy" / page).read_text() == "top schematic"
        assert (out / "working_copy" / "top.kicad_pro").is_file()
        assert not (out / working_copy_artifact).exists()
    finally:
        settings.output_dir = previous_output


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


def test_get_revision_info_is_board_independent(svn_project):
    """Schematic-only runs get revisions and datetimes without a board."""

    working_copy, _repo = svn_project

    artifact1, artifact2, datetime1, datetime2 = scm.get_revision_info(
        str(working_copy), "project", "top.kicad_sch", "1", "2"
    )

    assert (artifact1, artifact2) == ("1", "2")
    for datetimes in (datetime1, datetime2):
        fields = datetimes.split(" ")
        assert len(fields) == 2, datetimes
        assert len(fields[0]) == 10 and fields[0][4] == "-"
        assert len(fields[1]) == 8 and fields[1][2] == ":"

    artifacts = scm.get_artefacts(str(working_copy), "project", "top.kicad_sch")
    rev_entry = next(a for a in artifacts if a.startswith("1 |"))
    entry_artifact, working_copy_artifact, _datetime1, _datetime2 = scm.get_revision_info(
        str(working_copy), "project", "top.kicad_sch", rev_entry, artifacts[0]
    )
    assert entry_artifact == "1"
    assert working_copy_artifact == "working_copy"
