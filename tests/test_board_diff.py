"""Unit tests for the board-diff logic in kidiff/board_diff.py.

These run without KiCad, the webserver, or the kidiff CLI: they call
``parse_board_items()`` and ``process_diff()`` directly on the fixture board
files, so they are fast and run in the default (non-slow) suite.
"""

import os
import re

import board_diff
import diff_tabs


FIXTURES = os.path.join(os.path.dirname(os.path.realpath(__file__)), "fixtures")


def board(path):
    return os.path.join(FIXTURES, path)


def tab_sections(html):
    """Map each tab label to the HTML of its section."""

    tabs = {}
    for section in re.findall(r"<section>(.*?)</section>", html, re.S):
        label = re.search(r"<label[^>]*>([^<]*)</label>", section)
        assert label, "tab section without a label: {}".format(section[:200])
        tabs[label.group(1)] = section
    return tabs


def data_rows(section_html):
    """Return the table rows that carry data cells, ignoring header rows."""

    rows = re.findall(r"<tr>(.*?)</tr>", section_html, re.S)
    return [row for row in rows if "<td" in row]


def diff_for(layer, rev1="stats/v1", rev2="stats/v2"):
    items1, _ = board_diff.parse_board_items(board(rev1 + "/board.kicad_pcb"))
    items2, _ = board_diff.parse_board_items(board(rev2 + "/board.kicad_pcb"))
    return board_diff.process_diff(items1, items2, layer)[0]


def test_parse_board_items_returns_layer_map():
    _, layers = board_diff.parse_board_items(board("system/v1/board.kicad_pcb"))
    assert layers[0] == "F.Cu"
    assert layers[5] == "F.SilkS"
    assert layers[25] == "Edge.Cuts"


def test_parse_board_items_collects_primitives():
    items, _ = board_diff.parse_board_items(board("system/v1/board.kicad_pcb"))

    # The system fixture has a single gr_line on F.Cu.
    graphics = [item for item in items if item[0] == "Graphics"]
    assert len(graphics) == 1
    assert graphics[0][1] == ["F.Cu"]
    assert graphics[0][2][:2] == ("10 10", "40 10")


def test_fcu_graphics_tab_shows_changed_line():
    html = diff_for("F.Cu", "system/v1", "system/v2")
    rows = data_rows(tab_sections(html)["Graphics"])
    assert rows, "the Graphics tab is empty"
    # The changed gr_line goes from end 40 10 (rev 1) to end 45 10 (rev 2).
    assert any("45" in row or "40" in row for row in rows)


def test_circles_tab_matches_the_canonical_layer_name():
    # The plotted layer is "F.Silkscreen" but the board file says "F.SilkS".
    # The canonical name from the layer map is what must be matched.
    html = diff_for("F.SilkS", "system/v1", "system/v2")
    rows = data_rows(tab_sections(html)["Circles"])
    assert any("25 20" in row for row in rows), rows


def test_modules_tab_shows_only_changed_footprints():
    html = diff_for("F.Cu")
    rows = data_rows(tab_sections(html)["Modules"])
    assert any("R2" in row for row in rows), rows
    assert any("R3" in row for row in rows), rows
    # R1 is unchanged (only its uuid changed), so it must not appear.
    assert not any("R1" in row for row in rows), rows


def test_vias_and_segments_tabs():
    html = diff_for("F.Cu")

    via_rows = data_rows(tab_sections(html)["Vias"])
    assert any("45 25" in row for row in via_rows), via_rows

    segment_rows = data_rows(tab_sections(html)["Segments"])
    assert any("10 14" in row for row in segment_rows), segment_rows
    assert any("10 16" in row for row in segment_rows), segment_rows
    # Unchanged segments (uuid-only change) must not appear.
    assert not any("10 12" in row for row in segment_rows), segment_rows


def test_fp_text_tab_on_silkscreen():
    html = diff_for("F.SilkS")
    rows = data_rows(tab_sections(html)["Text (FP)"])
    assert any("R2" in row for row in rows), rows


def test_schematic_page_has_empty_tabs():
    html = diff_for(None)
    for label, section in tab_sections(html).items():
        assert not data_rows(section), (label, section)
        # An empty tab is marked so it does not look like a mistake.
        assert label.endswith(" (=)"), label


def test_tab_headers_have_no_timestamp_column():
    """The Timestamp column was noise that broke two-column alignment with fields.

    Removing it means every header in DIFF_TABS now has no "Timestamp" entry.
    """

    headers = [headers for _label, headers in board_diff.DIFF_TABS]

    assert all("Timestamp" not in h for h in headers), headers


def test_field_count_matches_header_count():
    """Every parsed item's fields tuple must match the length of its tab headers."""

    items, _ = board_diff.parse_board_items(board("system/v1/board.kicad_pcb"))
    headers_by_tab = dict(board_diff.DIFF_TABS)

    for tab, _layers, fields, _key, _positions in items:
        assert len(fields) == len(headers_by_tab[tab]), (tab, fields, headers_by_tab[tab])


def diff_bbox_for(layer, rev1, rev2):
    """(html, bbox) for a board diff, hiding the [0] index in tests."""

    items1, _ = board_diff.parse_board_items(board(rev1 + "/board.kicad_pcb"))
    items2, _ = board_diff.parse_board_items(board(rev2 + "/board.kicad_pcb"))
    return board_diff.process_diff(items1, items2, layer)


def test_diff_bbox_is_none_when_revisions_are_identical():
    """No diff means no bounding box to zoom to."""

    _html, bbox = diff_bbox_for("F.Cu", "system/v1", "system/v1")
    assert bbox is None


def test_diff_bbox_encompasses_changed_positions():
    """A moved gr_line produces a bbox that covers both ends in mm."""

    # The fixture changes the gr_line end from 40 10 to 45 10. Both endpoints
    # sit on y=10, so the bbox y range collapses to a line; x covers 10..45.
    _html, bbox = diff_bbox_for("F.Cu", "system/v1", "system/v2")
    assert bbox is not None
    assert bbox["x"] == 10
    assert bbox["y"] == 10
    assert bbox["width"] == 35
    assert bbox["height"] == 0


def test_diff_bbox_excludes_other_layers():
    """The gr_circle added on F.SilkS must not appear in the F.Cu bbox."""

    fcu_html, fcu_bbox = diff_bbox_for("F.Cu", "system/v1", "system/v2")
    silks_html, silks_bbox = diff_bbox_for("F.SilkS", "system/v1", "system/v2")

    # F.Cu only changed the line; the new circle (25..28 x, 20 y) is on a
    # different layer and must not widen the F.Cu bbox.
    assert fcu_bbox["width"] == 35, (fcu_html[:200], fcu_bbox)
    assert fcu_bbox["x"] == 10

    # F.SilkS only has the new circle.
    assert silks_bbox is not None
    assert silks_bbox["x"] == 25
    assert silks_bbox["y"] == 20
    assert silks_bbox["width"] == 3


HIDDEN_TEXT_BOARD = """(kicad_pcb (version 20221018) (generator pcbnew)
  (layers
    (0 "F.Cu" signal)
    (5 "F.SilkS" user)
    (31 "B.Cu" signal)
  )
  (gr_text "shown" (at {shown_pos}) (layer "F.SilkS"))
  (gr_text "hidden" (at {hidden_pos}) (layer "F.SilkS")
    (effects (font (size 1 1)) (hide yes))
  )
  (footprint "Test:Plain"
    (layer "F.Cu")
    (at 100 100 0)
    (property "Reference" "R1"
      (at 0 10 0)
      (layer "F.SilkS")
      (effects (font (size 1 1)) (hide yes))
    )
  )
)
"""


def test_hidden_board_text_stays_in_the_table_but_out_of_the_bbox(tmp_path):
    """A hidden gr_text/fp_text edit is a real diff but draws nothing."""

    rev1 = tmp_path / "v1.kicad_pcb"
    rev2 = tmp_path / "v2.kicad_pcb"
    rev1.write_text(
        HIDDEN_TEXT_BOARD.format(shown_pos="10 10 0", hidden_pos="50 50 0"),
        encoding="utf-8",
    )
    rev2.write_text(
        HIDDEN_TEXT_BOARD.format(shown_pos="10 15 0", hidden_pos="90 90 0"),
        encoding="utf-8",
    )

    items1, _ = board_diff.parse_board_items(str(rev1))
    items2, _ = board_diff.parse_board_items(str(rev2))
    html, bbox = board_diff.process_diff(items1, items2, "F.SilkS")
    tabs = tab_sections(html)

    text_rows = data_rows(tabs["Text"])
    # Both text edits appear in the table, hidden or not.
    assert any("shown" in row and "10 10" in row for row in text_rows), text_rows
    assert any("hidden" in row and "50 50" in row for row in text_rows), text_rows

    # Only the shown text feeds the bbox: it must cover (10, 10..15) and
    # nothing else. The hidden text would stretch it to x=90; the footprint's
    # hidden Reference at board (110, 100) would stretch it further.
    assert bbox == {"x": 10.0, "y": 10.0, "width": 0.0, "height": 5.0}, bbox


ROTATED_FOOTPRINT = """(kicad_pcb (version 20221018) (generator pcbnew)
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
  )
  (footprint "Test:Rotated"
    (layer "F.Cu")
    (at 100 100 90)
    (property "Reference" "R1"
      (at 0 10 90)
      (layer "F.SilkS")
    )
    (pad "1" smd rect
      (at 5 0 90)
      (size 2 2)
      (layers "F.Cu" "F.Mask")
    )
  )
)
"""


def test_footprint_children_use_board_coordinates(tmp_path):
    """Pads and fp_text store footprint-relative positions; the bbox needs board space.

    A pad at (5, 0) inside a footprint at (100, 100, 90) sits at board
    (100, 95) after the footprint's rotation, and a property at (0, 10) lands
    at (110, 100). Treating those numbers as absolute would place diff items
    near the board origin and blow the zoom-to-differences bbox out of the
    plotted area.
    """

    path = tmp_path / "board.kicad_pcb"
    path.write_text(ROTATED_FOOTPRINT, encoding="utf-8")

    items, _ = board_diff.parse_board_items(str(path))

    positions = {}
    for tab, _layers, _fields, _key, item_positions in items:
        positions[tab] = item_positions

    # The footprint itself keeps its absolute anchor.
    assert positions["Modules"] == [(100.0, 100.0)]

    # The pad rotates with the footprint: +x local becomes -y on the board.
    assert positions["Pads"] == [(100.0, 95.0)]

    # The "Reference" property at local (0, 10) is one full turn of +y to +x.
    assert positions["Text (FP)"] == [(110.0, 100.0)]


def test_diff_bbox_stays_inside_the_plotted_board(tmp_path):
    """A moved pad must be placed in board space, not near the file origin.

    Regression test for footprint children being read as absolute coordinates.
    Their small local offsets were unioned with the real board positions,
    which pushed the PP-XB bbox to x=-7.65, y=-5.72 while the plotted board
    only spans -1.76..300.95 by 12.58..250.79.

    The fixture footprint sits at (20, 20) and only the pad changes, from
    local (5, 0) to (7, 0). In board space that is 25..27 on y=20; reading the
    local numbers as absolute would report 5..7 on y=0.
    """

    def board_with_pad_at(x):
        return ROTATED_FOOTPRINT.replace(
            '(at 100 100 90)\n    (property "Reference" "R1"\n      (at 0 10 90)',
            '(at 20 20 0)\n    (property "Reference" "R1"\n      (at 0 10 0)',
        ).replace("(at 5 0 90)", "(at {} 0 0)".format(x))

    rev1 = tmp_path / "v1.kicad_pcb"
    rev2 = tmp_path / "v2.kicad_pcb"
    rev1.write_text(board_with_pad_at(5), encoding="utf-8")
    rev2.write_text(board_with_pad_at(7), encoding="utf-8")

    items1, _ = board_diff.parse_board_items(str(rev1))
    items2, _ = board_diff.parse_board_items(str(rev2))
    _html, bbox = board_diff.process_diff(items1, items2, "F.Cu")

    # Only the pad moved; its local offset must land at the footprint anchor.
    assert bbox == {"x": 25.0, "y": 20.0, "width": 2.0, "height": 0.0}, bbox


def _synthetic_items(count, prefix="via", x0=10):
    """Added-entry items for the table-truncation tests.

    Items are (tab, layers, fields, key, positions) tuples, one per index,
    with positions marching along x so the bbox can be told apart from a
    truncated subset.
    """

    items = []
    for n in range(count):
        items.append((
            "Vias",
            ["F.Cu"],
            ("{}{}".format(prefix, n), "{} 10".format(x0 + n)),
            "{}{}".format(prefix, n),
            [(x0 + n, 10)],
        ))
    return items


def test_diff_table_caps_entries_at_thirty():
    """Each side shows at most 30 rows, then a count of the hidden ones."""

    html, _ = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"])], [], _synthetic_items(35), lambda item: True
    )
    rows = data_rows(tab_sections(html)["Vias"])

    # The left table has no rows (nothing removed); the right one shows 30
    # entries plus the row counting the hidden rest.
    assert len(rows) == 31, len(rows)
    assert "5 more entries not shown" in rows[-1]
    assert "via29" in rows[29]
    assert "via30" not in html


def test_diff_table_more_row_is_singular_for_one_entry():
    html, _ = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"])], [], _synthetic_items(31), lambda item: True
    )
    rows = data_rows(tab_sections(html)["Vias"])
    assert "1 more entry not shown" in rows[-1]


def test_diff_table_caps_both_sides_independently():
    """Removed entries cap on the left table, added ones on the right."""

    items1 = _synthetic_items(32, prefix="old")
    items2 = _synthetic_items(40, prefix="new", x0=100)
    html, _ = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"])], items1, items2, lambda item: True
    )
    rows = data_rows(tab_sections(html)["Vias"])
    assert any("2 more entries not shown" in row for row in rows), rows
    assert any("10 more entries not shown" in row for row in rows), rows


def test_diff_table_without_truncation_has_no_more_row():
    html, _ = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"])], [], _synthetic_items(30), lambda item: True
    )
    rows = data_rows(tab_sections(html)["Vias"])
    assert len(rows) == 30
    assert "not shown" not in html


def test_diff_bbox_covers_truncated_entries():
    """Truncation must not shrink the "Zoom to differences" bbox."""

    _, bbox = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"])], [], _synthetic_items(35), lambda item: True
    )
    # Positions from all 35 entries span x 10..44 even though only 30 rows
    # are rendered.
    assert bbox == {"x": 10, "y": 10, "width": 34, "height": 0}, bbox


def test_unchanged_tabs_are_marked_for_muting():
    """Tabs without entries carry the unchanged class on label and panel only."""

    html, _ = diff_tabs.render_diff_tabs(
        [("Vias", ["Ref", "At"]), ("Pads", ["Ref", "At"])],
        _synthetic_items(2),
        [],
        lambda item: True,
    )

    assert "<label for='tabbed0'>Vias</label>" in html
    assert "<label for='tabbed1' class='unchanged'>Pads (=)</label>" in html
    assert "<div class='unchanged'>" in html


def test_layer_has_diff_follows_the_layer():
    """A change on one layer must not mark every other layer as changed."""

    items1, _ = board_diff.parse_board_items(board("system/v1/board.kicad_pcb"))
    items2, _ = board_diff.parse_board_items(board("system/v2/board.kicad_pcb"))

    # The fixture moves an F.Cu line and adds an F.SilkS circle.
    assert board_diff.layer_has_diff(items1, items2, "F.Cu")
    assert board_diff.layer_has_diff(items1, items2, "F.SilkS")
    assert not board_diff.layer_has_diff(items1, items2, "B.Cu")


PAGE_LAYOUT_BOARD = """(kicad_pcb (version 20221018) (generator pcbnew)
  (paper "{paper}")
  (title_block
    (title "{title}")
    (date "{date}")
    (rev "{rev}")
    (company "{company}")
    (comment 1 "{comment}")
  )
  (layers
    (0 "F.Cu" signal)
  )
  (gr_line (start 10 10) (end 20 10) (layer "F.Cu"))
)
"""


def _page_layout_board(path, **values):
    defaults = {
        "paper": "A4",
        "title": "Same title",
        "date": "2001-02-03",
        "rev": "1",
        "company": "Same company",
        "comment": "same comment",
    }
    defaults.update(values)
    path.write_text(PAGE_LAYOUT_BOARD.format(**defaults), encoding="utf-8")
    return str(path)


def test_layer_has_diff_ignores_title_block_only_changes(tmp_path):
    """A title-block edit is not a change to any plotted layer."""

    rev1 = _page_layout_board(tmp_path / "v1.kicad_pcb")
    rev2 = _page_layout_board(
        tmp_path / "v2.kicad_pcb", date="2001-02-04", rev="2"
    )

    items1, _ = board_diff.parse_board_items(rev1)
    items2, _ = board_diff.parse_board_items(rev2)

    assert not board_diff.layer_has_diff(items1, items2, "F.Cu")
    assert board_diff.page_layout_diff(rev1, rev2)


def test_page_layout_diff_reports_changed_metadata_only(tmp_path):
    """Only title-block/paper fields that differ are reported."""

    rev1 = _page_layout_board(tmp_path / "v1.kicad_pcb")
    rev2 = _page_layout_board(
        tmp_path / "v2.kicad_pcb",
        paper="A3",
        date="2001-02-04",
        rev="2",
        comment="new comment",
    )

    assert board_diff.page_layout_diff(rev1, rev2) == [
        ("Date", "2001-02-03", "2001-02-04"),
        ("Revision", "1", "2"),
        ("Comment 1", "same comment", "new comment"),
        ("Paper", "A4", "A3"),
    ]


def test_page_layout_rows_include_unchanged_fields(tmp_path):
    """The configuration table lists the whole sheet, not just the changes."""

    rev1 = _page_layout_board(tmp_path / "v1.kicad_pcb")
    rev2 = _page_layout_board(tmp_path / "v2.kicad_pcb", rev="2")

    rows = board_diff.page_layout_rows(rev1, rev2)

    assert ("Title", "Same title", "Same title") in rows
    assert ("Company", "Same company", "Same company") in rows
    assert ("Revision", "1", "2") in rows
    assert ("Paper", "A4", "A4") in rows


def test_page_layout_diff_is_empty_for_geometry_only_changes(tmp_path):
    """Layer geometry is reported by the per-layer diff, not the sheet panel."""

    rev1 = _page_layout_board(tmp_path / "v1.kicad_pcb")
    rev2 = tmp_path / "v2.kicad_pcb"
    rev2.write_text(
        PAGE_LAYOUT_BOARD.format(
            paper="A4",
            title="Same title",
            date="2001-02-03",
            rev="1",
            company="Same company",
            comment="same comment",
        ).replace("(end 20 10)", "(end 25 10)"),
        encoding="utf-8",
    )

    assert board_diff.page_layout_diff(rev1, str(rev2)) == []


STACKUP_BOARD = """(kicad_pcb (version 20241229) (generator pcbnew)
  (general (thickness 1.6))
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
  )
  (setup
    (stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "core") (thickness 1.51))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "None")
      (dielectric_constraints no)
    )
  )
)
"""


def test_stackup_thicknesses_skip_layers_without_one(tmp_path):
    """Copper, dielectric and mask layers carry a thickness; silk/paste do not."""

    path = tmp_path / "board.kicad_pcb"
    path.write_text(STACKUP_BOARD, encoding="utf-8")

    assert board_diff.stackup_thicknesses(str(path)) == [
        "0.01", "0.035", "1.51", "0.035", "0.01",
    ]


def test_microns_rounds_to_the_nearest_micron():
    assert board_diff.microns("0.01") == "10"
    assert board_diff.microns("0.0354") == "35"
    assert board_diff.microns("0.0356") == "36"
    assert board_diff.microns(1.6) == "1600"
    # A non-numeric entry is shown unchanged instead of raising.
    assert board_diff.microns("odd") == "odd"


def test_stackup_summary_lists_the_layers(tmp_path):
    path = tmp_path / "board.kicad_pcb"
    path.write_text(STACKUP_BOARD, encoding="utf-8")

    assert board_diff.stackup_summary(str(path), "1.6") == (
        "10 | 35 | 1510 | 35 | 10"
    )


def test_stackup_summary_without_a_stackup_keeps_the_total(tmp_path):
    """Boards with no stackup still show the overall thickness."""

    rev = _page_layout_board(tmp_path / "board.kicad_pcb")

    assert board_diff.stackup_thicknesses(rev) == []
    assert board_diff.stackup_summary(rev, "1.6") == "\u2211 1600"


POLYGON_BOARD = """(kicad_pcb (version 20241229) (generator pcbnew)
  (layers
    (0 "F.Cu" signal)
    (5 "F.SilkS" user)
  )
  (zone (net 1) (net_name "GND") (layers "F.Cu") (uuid "zone-{uuid}")
    (hatch edge 0.5)
    (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
    (polygon
      (pts (xy 10 10) (xy 30 10) (xy 30 20) (xy 10 {zone_y}))
    )
    (filled_polygon
      (layer "F.Cu")
      (pts (xy 10 10) (xy 30 10) (xy 30 20) (xy 10 {zone_y}))
    )
  )
  (gr_rect
    (start 40 10)
    (end 50 {rect_y})
    (stroke (width 0.25) (type solid))
    (fill none)
    (layer "F.SilkS")
    (uuid "rect-{uuid}")
  )
  (gr_poly
    (pts (xy 60 10) (xy 70 10) (xy 65 {poly_y}))
    (stroke (width 0.25) (type solid))
    (fill none)
    (layer "F.SilkS")
    (uuid "poly-{uuid}")
  )
  (image
    (at 80 {image_y})
    (scale 1)
    (layer "F.Cu")
    (uuid "image-{uuid}")
    (data "AAAA")
  )
)
"""


def _polygon_board(path, uuid="1", zone_y=20, rect_y=20, poly_y=20, image_y=15):
    path.write_text(
        POLYGON_BOARD.format(
            uuid=uuid,
            zone_y=zone_y,
            rect_y=rect_y,
            poly_y=poly_y,
            image_y=image_y,
        ),
        encoding="utf-8",
    )
    return str(path)


def test_zone_rect_polygon_and_image_are_parsed(tmp_path):
    """The four remaining plotted primitives get a table row and positions."""

    rev = _polygon_board(tmp_path / "board.kicad_pcb")
    items, _ = board_diff.parse_board_items(rev)

    by_tab = {}
    for tab, layers, fields, _key, positions in items:
        by_tab.setdefault(tab, []).append((layers, fields, positions))

    zone = by_tab["Zones"][0]
    assert zone[0] == ["F.Cu"]
    assert zone[1][0] == "1"
    assert zone[1][1] == "GND"
    assert zone[1][3] == "10,10 30,10 30,20 10,20"
    assert zone[1][4] == "yes"
    assert zone[2] == [(10.0, 10.0), (30.0, 10.0), (30.0, 20.0), (10.0, 20.0)]

    # gr_rect shares the Graphics tab with gr_line.
    rect = by_tab["Graphics"][0]
    assert rect[0] == ["F.SilkS"]
    assert rect[1][:2] == ("40 10", "50 20")
    assert rect[2] == [(40.0, 10.0), (50.0, 20.0)]

    poly = by_tab["Polygons"][0]
    assert poly[0] == ["F.SilkS"]
    assert poly[1][0] == "60,10 70,10 65,20"
    assert poly[2] == [(60.0, 10.0), (70.0, 10.0), (65.0, 20.0)]

    image = by_tab["Images"][0]
    assert image[0] == ["F.Cu"]
    assert image[1] == ("80 15", "1", "4 chars")
    assert image[2] == [(80.0, 15.0)]


def test_new_primitives_show_in_the_diff_and_bbox(tmp_path):
    """A changed zone/rect/poly/image appears on its layer's page with a bbox."""

    rev1 = _polygon_board(tmp_path / "v1.kicad_pcb")
    rev2 = _polygon_board(
        tmp_path / "v2.kicad_pcb", zone_y=25, rect_y=25, poly_y=25, image_y=18
    )

    items1, _ = board_diff.parse_board_items(rev1)
    items2, _ = board_diff.parse_board_items(rev2)

    fcu_html, fcu_bbox = board_diff.process_diff(items1, items2, "F.Cu")
    fcu_tabs = tab_sections(fcu_html)
    assert any("10,25" in row for row in data_rows(fcu_tabs["Zones"])), fcu_tabs["Zones"]
    assert any("80 18" in row for row in data_rows(fcu_tabs["Images"])), fcu_tabs["Images"]
    # Zone outline (y 10..25) plus image at x=80.
    assert fcu_bbox == {"x": 10.0, "y": 10.0, "width": 70.0, "height": 15.0}, fcu_bbox

    silk_html, silk_bbox = board_diff.process_diff(items1, items2, "F.SilkS")
    silk_tabs = tab_sections(silk_html)
    assert any("50 25" in row for row in data_rows(silk_tabs["Graphics"])), silk_tabs["Graphics"]
    assert any("65,25" in row for row in data_rows(silk_tabs["Polygons"])), silk_tabs["Polygons"]
    # Rect x 40..50 and polygon x 60..70, both y 10..25.
    assert silk_bbox == {"x": 40.0, "y": 10.0, "width": 30.0, "height": 15.0}, silk_bbox


def test_uuid_only_changes_to_new_primitives_are_ignored(tmp_path):
    """uuid/tstamp churn must not make a zone/rect/poly/image look changed."""

    rev1 = _polygon_board(tmp_path / "v1.kicad_pcb", uuid="1")
    rev2 = _polygon_board(tmp_path / "v2.kicad_pcb", uuid="2")

    items1, _ = board_diff.parse_board_items(rev1)
    items2, _ = board_diff.parse_board_items(rev2)

    assert not board_diff.layer_has_diff(items1, items2, "F.Cu")
    assert not board_diff.layer_has_diff(items1, items2, "F.SilkS")
    assert board_diff.process_diff(items1, items2, "F.Cu")[1] is None
    assert board_diff.process_diff(items1, items2, "F.SilkS")[1] is None


def test_new_primitives_only_mark_their_own_layer(tmp_path):
    """A zone edit must not caption every PCB layer as changed."""

    rev1 = _polygon_board(tmp_path / "v1.kicad_pcb", zone_y=20)
    rev2 = _polygon_board(tmp_path / "v2.kicad_pcb", zone_y=25)

    items1, _ = board_diff.parse_board_items(rev1)
    items2, _ = board_diff.parse_board_items(rev2)

    assert board_diff.layer_has_diff(items1, items2, "F.Cu")
    assert not board_diff.layer_has_diff(items1, items2, "F.SilkS")
