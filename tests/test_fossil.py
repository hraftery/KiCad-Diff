"""Unit tests for the fossil adapter's schematic file discovery.

These exercise ``_get_sch_files`` and ``get_pages`` against a real throwaway
repository, the same way ``tests/test_git.py`` and ``tests/test_svn.py`` do
for the other adapters.
"""

import shutil
import subprocess

import pytest

from scms.fossil import scm


pytestmark = pytest.mark.skipif(
    shutil.which("fossil") is None,
    reason="fossil is not installed",
)


def run_fossil(*args, cwd=None):
    subprocess.run(
        ["fossil"] + list(args),
        cwd=None if cwd is None else str(cwd),
        check=True,
        capture_output=True,
        text=True,
    )


def fossil_head(cwd):
    output = subprocess.run(
        ["fossil", "status"],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for line in output.splitlines():
        if line.startswith("checkout:"):
            return line.split()[1]
    raise AssertionError("no checkout hash in fossil status")


def _extract_pages(page_path, wc, page, commit_a, commit_b, project="project"):
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(wc), project, page, commit_a, commit_b, page=True
    )
    scm.get_pages(
        page_path, str(wc), project, page,
        artifact_a, artifact_b, datetime_a, datetime_b,
    )
    return artifact_a, artifact_b, datetime_a, datetime_b


@pytest.fixture
def fossil_project(tmp_path, monkeypatch):
    """A fossil checkout with a nested KiCad project and a schematic outside it."""

    # Keep fossil's global config database inside the test directory so the
    # tests never touch (or require write access to) the user's home directory.
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    repo_file = tmp_path / "repo.fossil"
    wc = tmp_path / "wc"
    wc.mkdir()

    run_fossil("init", str(repo_file))
    run_fossil("open", str(repo_file), cwd=wc)

    project = wc / "project"
    (project / "sub").mkdir(parents=True)
    (project / "top.kicad_sch").write_text("top schematic")
    (project / "top.kicad_pro").write_text(
        '{"schematic": {"page_layout_descr_file": "custom.kicad_wks"}}'
    )
    (project / "board.kicad_pcb").write_text("board")
    (project / "sub" / "nested.kicad_sch").write_text("nested schematic")
    (project / "notes.txt").write_text("not a schematic")
    (wc / "outside.kicad_sch").write_text("outside the project")

    run_fossil("add", ".", cwd=wc)
    run_fossil("commit", "-m", "first revision", cwd=wc)
    rev1 = fossil_head(wc)

    (project / "sub" / "deep.kicad_sch").write_text("deep schematic")
    (wc / "stray.kicad_sch").write_text("added later")
    run_fossil("add", ".", cwd=wc)
    run_fossil("commit", "-m", "second revision", cwd=wc)
    rev2 = fossil_head(wc)

    return wc, rev1, rev2


def test_get_sch_files_with_revision(fossil_project):
    """_get_sch_files should find every .kicad_sch file under the project."""

    wc, rev1, rev2 = fossil_project

    assert scm._get_sch_files(str(wc), "project", rev1) == [
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]
    assert scm._get_sch_files(str(wc), "project", rev2) == [
        "sub/deep.kicad_sch",
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]
    # A file outside the project directory is excluded.
    assert "outside.kicad_sch" not in scm._get_sch_files(str(wc), "project", rev2)

    # When the project is the repository root, everything is included.
    assert scm._get_sch_files(str(wc), ".", rev2) == [
        "outside.kicad_sch",
        "project/sub/deep.kicad_sch",
        "project/sub/nested.kicad_sch",
        "project/top.kicad_sch",
        "stray.kicad_sch",
    ]


def test_get_sch_files_local(fossil_project):
    """Without a revision, the working copy is scanned."""

    wc, _rev1, _rev2 = fossil_project

    assert scm._get_sch_files(str(wc), "project") == [
        "sub/deep.kicad_sch",
        "sub/nested.kicad_sch",
        "top.kicad_sch",
    ]


def test_get_pages_local_copies_all_sheets(fossil_project, tmp_path):
    """Local mode copies every working-copy sheet, preserving subdirectories."""

    import settings

    wc, _rev1, _rev2 = fossil_project
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    page = "top.kicad_sch"

    try:
        _extract_pages(str(wc / "project" / page), wc, page, page, page)
    finally:
        settings.output_dir = previous_output

    assert (out / "working_copy" / "top.kicad_sch").is_file()
    assert (out / "working_copy" / "sub" / "nested.kicad_sch").is_file()
    assert (out / "working_copy" / "top.kicad_pro").is_file()
    # A sheet outside the project directory is not copied.
    assert not (out / "working_copy" / "outside.kicad_sch").exists()


def test_get_pages_accepts_board_filename_for_working_copy(fossil_project, tmp_path):
    """A user may name the board file for the working copy, so pages accept it too."""

    import settings

    wc, _rev1, _rev2 = fossil_project
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    page = "top.kicad_sch"

    try:
        _extract_pages(
            str(wc / "project" / page),
            wc,
            page,
            "some-other-board.kicad_pcb",
            "some-other-board.kicad_pcb",
        )
    finally:
        settings.output_dir = previous_output

    assert (out / "working_copy" / page).is_file()
    assert not (out / "some-other-board.kicad_pcb").exists()


def test_get_pages_preserves_exact_file_contents(fossil_project, tmp_path):
    """Saved sheets keep their trailing newline, like the working copy."""

    import settings

    wc, _rev1, _rev2 = fossil_project
    page = "top.kicad_sch"
    page_path = wc / "project" / page
    page_path.write_text("sheet with newline\n")
    run_fossil("commit", "-m", "newline sheet", cwd=wc)
    rev = fossil_head(wc)

    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    try:
        _extract_pages(str(page_path), wc, page, rev, "Working copy")
    finally:
        settings.output_dir = previous_output

    assert (out / rev[:6] / page).read_text() == "sheet with newline\n"
    assert (out / "working_copy" / page).read_text() == "sheet with newline\n"


def test_get_pages_extracts_revision_sheets(fossil_project, tmp_path):
    """Committed revisions extract their own sheets into short-hash folders."""

    import settings

    wc, rev1, rev2 = fossil_project
    previous_output = getattr(settings, "output_dir", None)
    out = tmp_path / "out"
    out.mkdir()
    settings.output_dir = str(out)

    page = "top.kicad_sch"

    try:
        artefacts = scm.get_artefacts(str(wc), "project", "board.kicad_pcb")
        rev_entry = next(a for a in artefacts if a.startswith(rev1[:6]))
        _extract_pages(
            str(wc / "project" / page), wc, page, rev_entry, rev2
        )
    finally:
        settings.output_dir = previous_output

    assert (out / rev1[:6] / page).read_text() == "top schematic"
    assert "custom.kicad_wks" in (out / rev1[:6] / "top.kicad_pro").read_text()
    assert (out / rev1[:6] / "sub" / "nested.kicad_sch").read_text() == "nested schematic"
    assert not (out / rev1[:6] / "sub" / "deep.kicad_sch").exists()
    assert (out / rev2[:6] / "sub" / "deep.kicad_sch").read_text() == "deep schematic"
    assert not (out / rev2[:6] / "outside.kicad_sch").exists()


def test_get_revision_info_is_board_independent(fossil_project, tmp_path):
    """Schematic-only runs get short-hash folders and datetimes without a board."""

    import settings

    wc, rev1, rev2 = fossil_project
    previous_output = getattr(settings, "output_dir", None)
    settings.output_dir = str(tmp_path / "out")

    try:
        artifact1, artifact2, datetime1, datetime2 = scm.get_revision_info(
            str(wc), "project", "top.kicad_sch", rev1, rev2
        )
    finally:
        settings.output_dir = previous_output

    assert (artifact1, artifact2) == (rev1[:6], rev2[:6])
    for datetimes in (datetime1, datetime2):
        fields = datetimes.split(" ")
        assert len(fields) == 2, datetimes
        assert len(fields[0]) == 10 and fields[0][4] == "-"
        assert len(fields[1]) == 8 and fields[1][2] == ":"

    artifacts = scm.get_artefacts(str(wc), "project", "top.kicad_sch")
    rev_entry = next(a for a in artifacts if a.startswith(rev1[:6]))
    entry_artifact, working_copy_artifact, _datetime1, _datetime2 = scm.get_revision_info(
        str(wc), "project", "top.kicad_sch", rev_entry, "Working copy"
    )
    assert entry_artifact == rev1[:6]
    assert working_copy_artifact == "working_copy"
