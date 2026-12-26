"""Unit tests for the per-revision extraction cache.

The SCM adapters record a small manifest in each output folder once the files
for a revision have been fetched. Later runs must reuse that folder instead of
asking the SCM again, unless ``--no-cache`` (``settings.no_cache``) is set.

These tests drive the git adapter against a real throwaway repository and check
the files on disk, the same way ``tests/test_git.py`` does.
"""

import json
import shutil
import subprocess

import pytest

import settings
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


def file_text(path):
    """Read a file ignoring surrounding whitespace.

    These tests check cache reuse, not byte-exact extraction (that is
    ``tests/test_git.py::test_get_pages_preserves_exact_file_contents``).
    """

    return path.read_text().strip()


@pytest.fixture
def cached_project(tmp_path):
    """A git repo whose board and schematic both change between two commits."""

    repo = tmp_path / "repo"
    repo.mkdir()
    run_git("init", "-q", "-b", "main", cwd=repo)
    run_git("config", "user.email", "test@example.com", cwd=repo)
    run_git("config", "user.name", "kidiff test", cwd=repo)

    project = repo / "project"
    project.mkdir()

    (project / "board.kicad_pcb").write_text("first board\n")
    (project / "board.kicad_sch").write_text("first sheet\n")
    (project / "sub.kicad_sch").write_text("first sub-sheet\n")
    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "first revision", cwd=repo)
    rev1 = git_head(repo)

    (project / "board.kicad_pcb").write_text("second board\n")
    (project / "board.kicad_sch").write_text("second sheet\n")
    (project / "sub.kicad_sch").write_text("second sub-sheet\n")
    run_git("add", "-A", cwd=repo)
    run_git("commit", "-q", "-m", "second revision", cwd=repo)
    rev2 = git_head(repo)

    return repo, rev1, rev2


@pytest.fixture
def output_dir(tmp_path):
    """Point settings.output_dir at a temp folder and restore it afterwards."""

    previous_output = getattr(settings, "output_dir", None)
    previous_no_cache = settings.no_cache

    out = tmp_path / "out"
    out.mkdir()

    settings.output_dir = str(out)
    settings.no_cache = False

    try:
        yield out
    finally:
        settings.output_dir = previous_output
        settings.no_cache = previous_no_cache


def get_boards(repo, rev1, rev2):
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_pcb", rev1, rev2
    )
    scm.get_boards(
        str(repo / "project" / "board.kicad_pcb"),
        str(repo),
        "project",
        "board.kicad_pcb",
        artifact_a,
        artifact_b,
        datetime_a,
        datetime_b,
    )
    return artifact_a, artifact_b, datetime_a, datetime_b


def get_pages(repo, rev1, rev2):
    artifact_a, artifact_b, datetime_a, datetime_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_sch", rev1, rev2, page=True
    )
    scm.get_pages(
        str(repo / "project" / "board.kicad_sch"),
        str(repo),
        "project",
        "board.kicad_sch",
        artifact_a,
        artifact_b,
        datetime_a,
        datetime_b,
    )
    return artifact_a, artifact_b, datetime_a, datetime_b


def test_get_boards_reuses_cached_folder(cached_project, output_dir):
    """A second run must not fetch the board again when the folder is cached."""

    repo, rev1, rev2 = cached_project

    first = get_boards(repo, rev1, rev2)
    assert first[0] == rev1
    assert first[1] == rev2

    rev1_dir = output_dir / rev1
    assert file_text(rev1_dir / "board.kicad_pcb") == "first board"
    assert (rev1_dir / ".kidiff-pcb-cache.json").is_file()

    # A cached run leaves the extracted file alone: overwrite it and check that
    # the second call neither re-fetches nor rewrites it.
    (rev1_dir / "board.kicad_pcb").write_text("cached copy")

    second = get_boards(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_pcb") == "cached copy"
    # Cached runs still return the same commit metadata.
    assert second == first


def test_no_cache_fetches_again(cached_project, output_dir):
    """--no-cache must overwrite files that were already cached."""

    repo, rev1, rev2 = cached_project

    get_boards(repo, rev1, rev2)

    rev1_dir = output_dir / rev1
    (rev1_dir / "board.kicad_pcb").write_text("cached copy")

    settings.no_cache = True
    get_boards(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_pcb") == "first board"


def test_missing_manifest_fetches_again(cached_project, output_dir):
    """A folder without a manifest is not trusted (e.g. an interrupted run)."""

    repo, rev1, rev2 = cached_project

    get_boards(repo, rev1, rev2)

    rev1_dir = output_dir / rev1
    (rev1_dir / "board.kicad_pcb").write_text("cached copy")
    (rev1_dir / ".kidiff-pcb-cache.json").unlink()

    get_boards(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_pcb") == "first board"


def test_manifest_for_another_board_fetches_again(cached_project, output_dir):
    """A manifest recorded for a different path must not satisfy this board."""

    repo, rev1, rev2 = cached_project

    get_boards(repo, rev1, rev2)

    rev1_dir = output_dir / rev1
    (rev1_dir / "board.kicad_pcb").write_text("cached copy")

    manifest_path = rev1_dir / ".kidiff-pcb-cache.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["path"] = "project/other.kicad_pcb"
    manifest_path.write_text(json.dumps(manifest))

    get_boards(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_pcb") == "first board"


def test_local_revision_is_never_cached(cached_project, output_dir):
    """The working copy changes without a commit, so local is always re-copied."""

    repo, rev1, _rev2 = cached_project

    board = repo / "project" / "board.kicad_pcb"
    board.write_text("working copy one\n")

    get_boards(repo, rev1, "board.kicad_pcb")

    local_dir = output_dir / "working_copy"
    assert file_text(local_dir / "board.kicad_pcb") == "working copy one"

    board.write_text("working copy two\n")
    get_boards(repo, rev1, "board.kicad_pcb")

    assert file_text(local_dir / "board.kicad_pcb") == "working copy two"


def test_get_pages_reuses_cached_folder(cached_project, output_dir):
    """Schematic sheets are cached independently from the board."""

    repo, rev1, rev2 = cached_project

    get_pages(repo, rev1, rev2)

    rev1_dir = output_dir / rev1
    assert file_text(rev1_dir / "board.kicad_sch") == "first sheet"
    assert file_text(rev1_dir / "sub.kicad_sch") == "first sub-sheet"
    assert (rev1_dir / ".kidiff-sch-cache.json").is_file()

    (rev1_dir / "board.kicad_sch").write_text("cached sheet")
    (rev1_dir / "sub.kicad_sch").write_text("cached sub-sheet")

    get_pages(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_sch") == "cached sheet"
    assert file_text(rev1_dir / "sub.kicad_sch") == "cached sub-sheet"

    settings.no_cache = True
    get_pages(repo, rev1, rev2)

    assert file_text(rev1_dir / "board.kicad_sch") == "first sheet"
    assert file_text(rev1_dir / "sub.kicad_sch") == "first sub-sheet"


def test_get_revision_info_reuses_cached_datetime(cached_project, output_dir):
    """A cached folder supplies its commit datetime without asking the SCM."""

    repo, rev1, rev2 = cached_project
    get_boards(repo, rev1, rev2)

    manifest_path = output_dir / rev1 / ".kidiff-pcb-cache.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["datetime"] = "1999-12-31 23:59:59"
    manifest_path.write_text(json.dumps(manifest))

    artifact_a, artifact_b, datetime_a, _datetime_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_pcb", rev1, rev2
    )

    assert artifact_a == rev1
    assert artifact_b == rev2
    assert datetime_a == "1999-12-31 23:59:59"

    settings.no_cache = True
    _artifact_a, _artifact_b, refreshed_a, _refreshed_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_pcb", rev1, rev2
    )
    assert refreshed_a != "1999-12-31 23:59:59"


def test_get_pages_cache_stores_datetime_for_revision_info(cached_project, output_dir):
    """Schematic extraction records the datetime schematic-only runs reuse."""

    repo, rev1, rev2 = cached_project
    _artifact_a, _artifact_b, datetime_a, _datetime_b = get_pages(repo, rev1, rev2)

    manifest = json.loads(
        (output_dir / rev1 / ".kidiff-sch-cache.json").read_text()
    )
    assert manifest["datetime"] == datetime_a

    manifest["datetime"] = "2000-01-01 00:00:00"
    (output_dir / rev1 / ".kidiff-sch-cache.json").write_text(json.dumps(manifest))

    artifact_a, artifact_b, cached_a, _cached_b = scm.get_revision_info(
        str(repo), "project", "board.kicad_sch", rev1, rev2, page=True
    )
    assert artifact_a == rev1
    assert artifact_b == rev2
    assert cached_a == "2000-01-01 00:00:00"
