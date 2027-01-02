"""Unit tests for the KiCad-free SVG geometry helpers."""

import svg_geometry


def write_svg(path, body):
    """Write a minimal SVG document containing body and return its path."""

    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">\n{}\n</svg>\n'.format(body),
        encoding="utf-8",
    )
    return str(path)


def test_path_bbox_handles_absolute_and_relative_commands():
    assert svg_geometry.path_bbox("M10 20 L30 5") == (10.0, 5.0, 30.0, 20.0)
    # m 10,20 then l +5,-5 => (15,15); h +10 => (25,15); v +10 => (25,25)
    assert svg_geometry.path_bbox("m 10 20 l 5 -5 h 10 v 10 z") == (
        10.0, 15.0, 25.0, 25.0
    )


def test_path_bbox_handles_implicit_lineto_curves_and_arcs():
    assert svg_geometry.path_bbox("M0 0 10 10") == (0.0, 0.0, 10.0, 10.0)
    # Curves include control points so their bbox conservatively covers them.
    assert svg_geometry.path_bbox("M0 0 C 1 5 2 -3 3 1") == (
        0.0, -3.0, 3.0, 5.0
    )
    assert svg_geometry.path_bbox("M0 0 Q 2 4 4 0") == (0.0, 0.0, 4.0, 4.0)
    assert svg_geometry.path_bbox("M0 0 S 2 4 4 0 T 8 2") == (
        0.0, 0.0, 8.0, 4.0
    )
    # Arcs only contribute their endpoint (kicad-cli strokes use lines).
    assert svg_geometry.path_bbox("M0 0 A 5 5 0 0 1 10 0") == (
        0.0, 0.0, 10.0, 0.0
    )


def test_path_bbox_returns_none_for_empty_or_unparseable_paths():
    assert svg_geometry.path_bbox("") is None
    assert svg_geometry.path_bbox("M 1") is None


def test_read_geometry_boxes_every_supported_shape_and_ignores_text(tmp_path):
    svg = write_svg(
        tmp_path / "shapes.svg",
        "\n".join([
            '<path d="M0 0 L10 5" />',
            '<rect x="1" y="2" width="3" height="4" />',
            '<circle cx="10" cy="20" r="2" />',
            '<ellipse cx="5" cy="6" rx="3" ry="1" />',
            '<line x1="7" y1="8" x2="2" y2="4" />',
            '<polyline points="0,0 2,3 4,1" />',
            '<polygon points="1,1 3,3 5,1" />',
            '<text x="100" y="100">Title: ignored</text>',
        ]),
    )

    geometry = svg_geometry.read_geometry(svg)
    expected = [
        (1, (0.0, 0.0, 10.0, 5.0)),
        (1, (1.0, 2.0, 4.0, 6.0)),
        (1, (8.0, 18.0, 12.0, 22.0)),
        (1, (2.0, 5.0, 8.0, 7.0)),
        (1, (2.0, 4.0, 7.0, 8.0)),
        (1, (0.0, 0.0, 4.0, 3.0)),
        (1, (1.0, 1.0, 5.0, 3.0)),
    ]

    assert sorted(geometry.values()) == sorted(expected)


def test_read_geometry_normalizes_whitespace_and_counts_duplicates(tmp_path):
    svg = write_svg(
        tmp_path / "duplicates.svg",
        '<path d="M0 0\nL10 10" />\n<path d="M0 0 L10 10" />',
    )

    geometry = svg_geometry.read_geometry(svg)

    assert len(geometry) == 1
    assert list(geometry.values()) == [(2, (0.0, 0.0, 10.0, 10.0))]


def test_read_geometry_ignores_malformed_shapes(tmp_path):
    svg = write_svg(
        tmp_path / "malformed.svg",
        "\n".join([
            '<rect x="oops" y="0" width="1" height="1" />',
            '<polyline points="5" />',
            '<path d="   " />',
            '<path d="M 1" />',
        ]),
    )

    assert svg_geometry.read_geometry(svg) == {}


def test_read_geometry_returns_none_for_unreadable_or_invalid_svg(tmp_path):
    broken = tmp_path / "broken.svg"
    broken.write_text("<svg><path", encoding="utf-8")

    assert svg_geometry.read_geometry(str(tmp_path / "missing.svg")) is None
    assert svg_geometry.read_geometry(str(broken)) is None


def test_geometry_diff_bbox_unions_changed_old_and_new_shapes(tmp_path):
    svg1 = write_svg(
        tmp_path / "rev1.svg",
        '<path d="M0 0 L10 10" />\n<path d="M100 100 L110 110" />',
    )
    svg2 = write_svg(
        tmp_path / "rev2.svg",
        '<path d="M0 0 L12 8" />\n<path d="M100 100 L110 110" />',
    )

    assert svg_geometry.geometry_diff_bbox(svg1, svg2) == {
        "x": 0.0,
        "y": 0.0,
        "width": 12.0,
        "height": 10.0,
    }


def test_geometry_diff_bbox_detects_shape_count_changes(tmp_path):
    svg1 = write_svg(
        tmp_path / "rev1.svg",
        '<path d="M0 0 L10 10" />\n<path d="M0 0 L10 10" />',
    )
    svg2 = write_svg(
        tmp_path / "rev2.svg",
        '<path d="M0 0 L10 10" />',
    )

    assert svg_geometry.geometry_diff_bbox(svg1, svg2) == {
        "x": 0.0,
        "y": 0.0,
        "width": 10.0,
        "height": 10.0,
    }


def test_geometry_diff_bbox_detects_non_path_shapes(tmp_path):
    svg1 = write_svg(
        tmp_path / "rev1.svg",
        '<rect x="1" y="2" width="3" height="4" />\n'
        '<circle cx="30" cy="30" r="2" />',
    )
    svg2 = write_svg(
        tmp_path / "rev2.svg",
        '<rect x="2" y="2" width="3" height="4" />\n'
        '<circle cx="30" cy="30" r="2" />',
    )

    assert svg_geometry.geometry_diff_bbox(svg1, svg2) == {
        "x": 1.0,
        "y": 2.0,
        "width": 4.0,
        "height": 4.0,
    }


def test_geometry_diff_bbox_returns_none_for_identical_or_missing_svgs(tmp_path):
    svg1 = write_svg(tmp_path / "same1.svg", '<path d="M0 0 L10 10" />')
    svg2 = write_svg(tmp_path / "same2.svg", '<path d="M0 0 L10 10" />')

    assert svg_geometry.geometry_diff_bbox(svg1, svg2) is None
    assert svg_geometry.geometry_diff_bbox(svg1, None) is None
    assert svg_geometry.geometry_diff_bbox(
        svg1, str(tmp_path / "missing.svg")
    ) is None

    broken = tmp_path / "broken.svg"
    broken.write_text("<svg><path", encoding="utf-8")
    assert svg_geometry.geometry_diff_bbox(svg1, str(broken)) is None
