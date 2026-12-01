"""Unit tests for the KiCad-free SVG viewBox helpers."""

import os

import pytest

import svg_view_box


SVG_TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" '
    'data-kidiff-view="cropped">\n<g></g>\n</svg>\n'
)


def write_svg(path, box):
    path.write_text(SVG_TEMPLATE.format(box=box), encoding="utf-8")
    return path


def test_read_view_box_parses_the_root_tag(tmp_path):
    svg = write_svg(tmp_path / "a.svg", "68.85119 29.97500 152.29762 101.02325")

    assert svg_view_box.read_view_box(str(svg)) == pytest.approx(
        (68.85119, 29.97500, 152.29762, 101.02325)
    )


def test_read_view_box_returns_none_without_a_view_box(tmp_path):
    svg = tmp_path / "a.svg"
    svg.write_text("<svg><g></g></svg>", encoding="utf-8")

    assert svg_view_box.read_view_box(str(svg)) is None


def test_union_view_boxes_covers_both():
    a = (0.0, 0.0, 10.0, 10.0)
    b = (5.0, -5.0, 20.0, 10.0)

    assert svg_view_box.union_view_boxes(a, b) == (0.0, -5.0, 25.0, 15.0)


def test_write_view_box_keeps_other_root_attributes(tmp_path):
    svg = write_svg(tmp_path / "a.svg", "0 0 10 10")

    assert svg_view_box.write_view_box(str(svg), (1, 2, 30, 40)) is True

    content = svg.read_text(encoding="utf-8")
    assert 'viewBox="1.00000 2.00000 30.00000 40.00000"' in content
    assert 'data-kidiff-view="cropped"' in content
    assert 'xmlns="http://www.w3.org/2000/svg"' in content


def test_align_directories_gives_both_files_the_union(tmp_path):
    dir1 = tmp_path / "rev1"
    dir2 = tmp_path / "rev2"
    dir1.mkdir()
    dir2.mkdir()

    # Both revisions of one layer were cropped to different content extents.
    svg1 = write_svg(dir1 / "board-00-F_Cu.svg", "0 0 50 20")
    svg2 = write_svg(dir2 / "board-00-F_Cu.svg", "-5 0 60 20")

    # And a layer that is identical in both revisions must be left untouched.
    same1 = write_svg(dir1 / "board-01-B_Cu.svg", "0 0 40 40")
    same2 = write_svg(dir2 / "board-01-B_Cu.svg", "0 0 40 40")

    aligned, skipped = svg_view_box.align_directories(str(dir1), str(dir2))

    assert (aligned, skipped) == (1, 1)
    assert svg_view_box.read_view_box(str(svg1)) == (-5.0, 0.0, 60.0, 20.0)
    assert svg_view_box.read_view_box(str(svg1)) == svg_view_box.read_view_box(str(svg2))
    assert svg_view_box.read_view_box(str(same1)) == (0.0, 0.0, 40.0, 40.0)
    assert svg_view_box.read_view_box(str(same2)) == (0.0, 0.0, 40.0, 40.0)


def test_align_directories_only_pairs_files_present_in_both(tmp_path):
    dir1 = tmp_path / "rev1"
    dir2 = tmp_path / "rev2"
    dir1.mkdir()
    dir2.mkdir()

    write_svg(dir1 / "board-00-F_Cu.svg", "0 0 10 10")
    write_svg(dir2 / "board-00-F_Cu.svg", "0 0 10 10")
    write_svg(dir2 / "board-05-F_SilkS.svg", "0 0 10 10")

    # The extra file only exists in rev2, so there is nothing to align against.
    assert svg_view_box.align_directories(str(dir1), str(dir2)) == (0, 1)
    assert not os.path.exists(os.path.join(str(dir1), "board-05-F_SilkS.svg"))


def test_align_directories_is_a_noop_for_missing_directories(tmp_path):
    assert svg_view_box.align_directories(
        str(tmp_path / "missing1"), str(tmp_path / "missing2")
    ) == (0, 0)
