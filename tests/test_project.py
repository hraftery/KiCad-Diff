"""Unit tests for KiCad project/board/schematic target resolution."""

import os

import pytest

import project


def make_schematic(path, sheets=()):
    """Write a minimal .kicad_sch referencing ``sheets`` as (name, file)."""

    entries = []
    for name, sheet_file in sheets:
        entries.append(
            '(sheet (property "Sheetname" "{}") (property "Sheetfile" "{}"))'.format(
                name, sheet_file
            )
        )

    path.write_text("(kicad_sch (version 20231120) {})".format(" ".join(entries)))
    return path


def make_board(path):
    path.write_text("(kicad_pcb (version 20240108))")
    return path


def test_directory_resolves_same_stem_board_and_schematic_tree(tmp_path):
    board = make_board(tmp_path / "demo.kicad_pcb")
    schematic = make_schematic(
        tmp_path / "demo.kicad_sch", [("sub", "sub.kicad_sch")]
    )
    sub = make_schematic(tmp_path / "sub.kicad_sch")

    context = project.resolve_target(str(tmp_path))

    assert context.scope == project.SCOPE_PROJECT
    assert context.project_dir == str(tmp_path)
    assert context.board_path == str(board)
    assert context.board_filename == "demo.kicad_pcb"
    assert context.schematic_path == str(schematic)
    assert context.schematic_filename == "demo.kicad_sch"
    assert context.has_board and context.has_schematic
    assert context.include_board and context.include_schematic
    assert context.schematic_files == (str(schematic), str(sub))
    assert context.history_filename == "demo.kicad_pcb"
    assert context.default_output_dir == os.path.join(str(tmp_path), ".kidiff")


def test_kicad_pro_file_prefers_its_stem(tmp_path):
    make_board(tmp_path / "demo.kicad_pcb")
    demo_sch = make_schematic(tmp_path / "demo.kicad_sch")
    make_board(tmp_path / "other.kicad_pcb")
    make_schematic(tmp_path / "other.kicad_sch")
    pro = tmp_path / "demo.kicad_pro"
    pro.write_text("{}")

    context = project.resolve_target(str(pro))

    assert context.project_file == str(pro)
    assert context.board_filename == "demo.kicad_pcb"
    assert context.schematic_path == str(demo_sch)


def test_directory_prefers_unique_matching_pair_over_unrelated_files(tmp_path):
    demo_board = make_board(tmp_path / "demo.kicad_pcb")
    demo_sch = make_schematic(tmp_path / "demo.kicad_sch")
    make_board(tmp_path / "spare.kicad_pcb")

    context = project.resolve_target(str(tmp_path))

    assert context.board_path == str(demo_board)
    assert context.schematic_path == str(demo_sch)


def test_subschematics_are_not_top_level_candidates(tmp_path):
    make_board(tmp_path / "demo.kicad_pcb")
    make_schematic(tmp_path / "demo.kicad_sch", [("sub", "sub.kicad_sch")])
    make_schematic(tmp_path / "sub.kicad_sch")

    assert project.discover_schematics(str(tmp_path)) == [str(tmp_path / "demo.kicad_sch")]


def test_ambiguous_boards_list_candidates_and_gui_choice_is_used(tmp_path):
    first = make_board(tmp_path / "one.kicad_pcb")
    second = make_board(tmp_path / "two.kicad_pcb")

    with pytest.raises(project.ProjectError) as error:
        project.resolve_target(str(tmp_path))

    message = str(error.value)
    assert "one.kicad_pcb" in message and "two.kicad_pcb" in message

    calls = []

    def choose(kind, candidates, project_dir):
        calls.append((kind, sorted(candidates), project_dir))
        return "two.kicad_pcb"

    context = project.resolve_target(str(tmp_path), choose=choose)
    assert context.board_path == str(second)
    assert any(kind == "board" for kind, _candidates, _dir in calls)

    assert project.resolve_target(str(tmp_path), choose=lambda *_args: 0).board_path == str(first)


def test_choose_cancelled_or_invalid_reports_error(tmp_path):
    make_board(tmp_path / "one.kicad_pcb")
    make_board(tmp_path / "two.kicad_pcb")

    with pytest.raises(project.ProjectError, match="No KiCad board selected"):
        project.resolve_target(str(tmp_path), choose=lambda *_args: None)

    with pytest.raises(project.ProjectError, match="Unknown KiCad board selection"):
        project.resolve_target(str(tmp_path), choose=lambda *_args: "missing.kicad_pcb")


def test_board_target_is_board_only_even_when_schematic_exists(tmp_path):
    board = make_board(tmp_path / "demo.kicad_pcb")
    make_schematic(tmp_path / "demo.kicad_sch")

    context = project.resolve_target(str(board))

    assert context.scope == project.SCOPE_BOARD
    assert context.project_dir == str(tmp_path)
    assert context.board_path == str(board)
    assert context.board_filename == "demo.kicad_pcb"
    assert context.schematic_path is None
    assert context.schematic_filename is None
    assert context.schematic_files == ()
    assert context.include_board and not context.include_schematic
    assert context.history_filename == "demo.kicad_pcb"


def test_schematic_target_is_schematic_only_with_subsheets(tmp_path):
    make_board(tmp_path / "demo.kicad_pcb")
    schematic = make_schematic(
        tmp_path / "demo.kicad_sch", [("sub", "sub.kicad_sch")]
    )
    sub = make_schematic(tmp_path / "sub.kicad_sch")

    context = project.resolve_target(str(schematic))

    assert context.scope == project.SCOPE_SCHEMATIC
    assert context.project_dir == str(tmp_path)
    assert context.board_path is None
    assert context.schematic_path == str(schematic)
    assert context.schematic_filename == "demo.kicad_sch"
    assert context.schematic_files == (str(schematic), str(sub))
    assert not context.include_board and context.include_schematic
    assert context.history_filename == "demo.kicad_sch"


def test_project_with_only_one_artifact_resolves_that_artifact(tmp_path):
    only_board_dir = tmp_path / "board_only"
    only_board_dir.mkdir()
    board = make_board(only_board_dir / "board.kicad_pcb")

    board_context = project.resolve_target(str(only_board_dir))
    assert board_context.board_path == str(board)
    assert board_context.schematic_path is None
    assert board_context.include_board and not board_context.include_schematic

    only_sch_dir = tmp_path / "sch_only"
    only_sch_dir.mkdir()
    schematic = make_schematic(only_sch_dir / "board.kicad_sch")

    sch_context = project.resolve_target(str(only_sch_dir))
    assert sch_context.board_path is None
    assert sch_context.schematic_path == str(schematic)
    assert not sch_context.include_board and sch_context.include_schematic


def test_empty_directory_and_missing_targets_raise_clear_errors(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()

    with pytest.raises(project.ProjectError, match="No KiCad board"):
        project.resolve_target(str(empty))

    missing = tmp_path / "missing.kicad_pcb"
    with pytest.raises(project.ProjectError, match="does not exist"):
        project.resolve_target(str(missing))

    other = tmp_path / "readme.txt"
    other.write_text("hello")
    with pytest.raises(project.ProjectError, match="Unsupported target"):
        project.resolve_target(str(other))


def test_no_target_raises_clear_error():
    with pytest.raises(project.ProjectError, match="No KiCad project"):
        project.resolve_target(None)
