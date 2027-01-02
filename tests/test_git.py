"""Unit tests for the git adapter's schematic file discovery.

These exercise ``_get_sch_files`` against a real throwaway repository, the
same way ``tests/test_svn.py`` does for the svn adapter.
"""

import shutil
import subprocess

import pytest

from scms.git import scm


pytestmark = pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git is not installed",
)


def run_git(*args, cwd):
    subprocess.run(["git"] + list(args), cwd=str(cwd), check=True, capture_output=True, text=True)


def git_head(cwd):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(cwd), check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def git_project(tmp_path):
    """A git repo with a nested KiCad project and a schematic outside it."""

    repo = tmp_path / "repo"
    repo.mkdir()
    run_git("init", "-q", "-b", "main", cwd=repo)
    run_git("config", "user.email", "test@example.com", cwd=repo)
    run_git("config", "user.name", "kidiff test", cwd=repo)

    project = repo / "project"
    (project / "sub").mkdir(parents=True)
    (project / "top.kicad_sch").write_text("top schematic")
    (project / "sub" / "nested.kicad_sch").write_text("nested schematic")
    (project / "top.kicad_pro").write_text(
        '{"schematic": {"page_layout_descr_file": "custom.kicad_wks"}}'
    )
    (project / "notes.txt").write_text("not a schematic")
    (repo / "outside.kicad_sch").write_text("outside the project")

    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "first revision", cwd=repo)
    rev1 = git_head(repo)

    (repo / "stray.kicad_sch").write_text("added later")
    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "second revision", cwd=repo)
    rev2 = git_head(repo)

    return repo, rev1, rev2


def test_get_sch_files_with_revision(git_project):
    """_get_sch_files should find every .kicad_sch file under the project."""

    repo, rev1, rev2 = git_project

    assert scm._get_sch_files(str(repo), "project", rev1) == [
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]
    assert scm._get_sch_files(str(repo), "project", rev2) == [
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]
    # A file outside the project directory is excluded.
    assert "outside.kicad_sch" not in scm._get_sch_files(str(repo), "project", rev2)

    # When the project is the repository root, everything is included.
    assert scm._get_sch_files(str(repo), ".", rev2) == [
        "outside.kicad_sch",
        "project/sub/nested.kicad_sch",
        "project/top.kicad_sch",
        "stray.kicad_sch",
    ]


def test_get_sch_files_local(git_project):
    """Without a revision, the working copy is scanned."""

    repo, _rev1, _rev2 = git_project

    assert scm._get_sch_files(str(repo), "project") == [
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]


def test_get_pages_local_copies_all_sheets(git_project, tmp_path):
    """Local mode copies every working-copy sheet, preserving subdirectories."""

    import settings

    repo, _rev1, _rev2 = git_project
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    page = "top.kicad_sch"

    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", page, page, page, page=True
    )

    try:
        scm.get_pages(
            str(repo / "project" / page), str(repo), "project", page,
            artifact_a, artifact_b, datetime_a, datetime_b,
        )
    finally:
        settings.output_dir = previous_output

    assert (out / "working_copy" / "top.kicad_sch").is_file()
    assert (out / "working_copy" / "sub" / "nested.kicad_sch").is_file()
    assert (out / "working_copy" / "top.kicad_pro").is_file()
    # A sheet outside the project directory is not copied.
    assert not (out / "working_copy" / "outside.kicad_sch").exists()


def test_get_pages_extracts_project_file_for_revision(git_project, tmp_path):
    """The project file travels with each revision for drawing-sheet metadata."""

    import settings

    repo, rev1, _rev2 = git_project
    page = "top.kicad_sch"
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", page, rev1, "Working copy", page=True
    )

    try:
        scm.get_pages(
            str(repo / "project" / page), str(repo), "project", page,
            artifact_a, artifact_b, datetime_a, datetime_b,
        )
    finally:
        settings.output_dir = previous_output

    project_file = out / rev1 / "top.kicad_pro"
    assert project_file.is_file()
    assert "custom.kicad_wks" in project_file.read_text()


def test_get_pages_accepts_board_filename_for_working_copy(git_project, tmp_path):
    """A user may name the board file for the working copy, so pages accept it too."""

    import settings

    repo, _rev1, _rev2 = git_project
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    page = "top.kicad_sch"

    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo),
        "project",
        page,
        "some-other-board.kicad_pcb",
        "some-other-board.kicad_pcb",
        page=True,
    )

    try:
        scm.get_pages(
            str(repo / "project" / page),
            str(repo),
            "project",
            page,
            artifact_a,
            artifact_b,
            datetime_a,
            datetime_b,
        )
    finally:
        settings.output_dir = previous_output

    assert (out / "working_copy" / "top.kicad_sch").is_file()
    assert not (out / "some-other-board.kicad_pcb").exists()


def test_is_working_copy_accepts_wc_alias():
    """The -a/-b options accept the short ``wc`` for the working copy."""

    assert scm.is_working_copy("wc", "board.kicad_pcb")
    assert scm.is_working_copy("Working copy", "board.kicad_pcb")
    assert scm.is_working_copy("board.kicad_pcb", "board.kicad_pcb")
    assert not scm.is_working_copy("abc123 | 2026-01-01 | me | msg", "board.kicad_pcb")


def test_display_revision_names_working_copy_on_disk():
    """The user sees "On disk" rather than the URL-safe folder name."""

    assert scm.display_revision("working_copy") == "On disk"
    assert scm.display_revision("abc123") == "abc123"


def test_get_pages_preserves_exact_file_contents(git_project, tmp_path):
    """Saved revision sheets keep their trailing newline, like the working copy."""

    import settings

    repo, _rev1, _rev2 = git_project
    page = "newline.kicad_sch"
    page_path = repo / "project" / page
    page_path.write_text("sheet with newline\n")

    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "newline sheet", cwd=repo)
    rev = git_head(repo)

    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", page, rev, "Working copy", page=True
    )

    try:
        scm.get_pages(
            str(page_path), str(repo), "project", page,
            artifact_a, artifact_b, datetime_a, datetime_b,
        )
    finally:
        settings.output_dir = previous_output

    assert (out / rev / page).read_text() == "sheet with newline\n"
    assert (out / "working_copy" / page).read_text() == "sheet with newline\n"


def test_get_boards_carries_on_when_two_revisions_are_identical(tmp_path):
    """Identical revisions still produce both files, so the pages can report
    "no differences" instead of crashing on a None return."""

    import settings

    repo = tmp_path / "repo"
    project = repo / "project"
    project.mkdir(parents=True)
    run_git("init", "-q", "-b", "main", cwd=repo)
    run_git("config", "user.email", "test@example.com", cwd=repo)
    run_git("config", "user.name", "kidiff test", cwd=repo)

    board = project / "board.kicad_pcb"
    board.write_text("(kicad_pcb (version 20240108))\n")
    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "only revision", cwd=repo)
    rev = git_head(repo)

    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_pcb", rev, rev
    )

    try:
        scm.get_boards(
            str(board), str(repo), "project", "board.kicad_pcb",
            artifact_a, artifact_b, datetime_a, datetime_b,
        )
    finally:
        settings.output_dir = previous_output

    assert artifact_a == artifact_b == rev
    assert (out / rev / "board.kicad_pcb").is_file()


def test_get_revision_info_is_board_independent(git_project):
    """Schematic-only runs get commit folders and datetimes without a board."""

    repo, rev1, rev2 = git_project

    artifact1, artifact2, datetime1, datetime2 = scm.get_revision_info(
        str(repo), "project", "top.kicad_sch", rev1, "Working copy", page=True
    )

    assert artifact1 == rev1
    assert artifact2 == "working_copy"
    for datetimes in (datetime1, datetime2):
        fields = datetimes.split(" ")
        assert len(fields) == 2, datetimes
        assert len(fields[0]) == 10 and fields[0][4] == "-"
        assert len(fields[1]) == 8 and fields[1][2] == ":"

    artifacts = scm.get_artefacts(str(repo), "project", "top.kicad_sch")
    rev_entry = next(a for a in artifacts if a.startswith(rev1[:7]))
    entry_artifact, second, _datetime1, _datetime2 = scm.get_revision_info(
        str(repo), "project", "top.kicad_sch", rev_entry, rev2
    )
    assert entry_artifact == rev_entry.split(" ")[0]
    assert second == rev2
