"""Unit tests for the schematic diff logic in kidiff/schematic_diff.py.

These run without KiCad, the webserver, or the kidiff CLI: they call
``parse_schematic_items()`` and ``process_schematic_diff()`` directly on
synthetic and fixture sheet files, so they are fast and run in the default
(non-slow) suite.
"""

import os
import re

import pytest

import schematic_diff


FIXTURES = os.path.join(os.path.dirname(os.path.realpath(__file__)), "fixtures")

# A synthetic sheet covering every primitive the schematic diff understands,
# in the KiCad 9 file format.
SHEET_V1 = """(kicad_sch
(version 20231120)
(generator "eeschema")
(uuid "11111111-1111-1111-1111-111111111111")
(paper "A4")
(lib_symbols
(symbol "Device:LED" (pin 1 input (at 0 0)))
)
(symbol (lib_id "Device:R") (at 100 50 0) (unit 1) (uuid "22222222-2222-2222-2222-222222222222")
(property "Reference" "R1" (at 98 46 0) (effects (font (size 1.27 1.27))))
(property "Value" "10k" (at 98 53 0) (effects (font (size 1.27 1.27)))))
(symbol (lib_id "Device:C") (at 120 50 0) (unit 1) (uuid "33333333-3333-3333-3333-333333333333")
(property "Reference" "C1" (at 118 46 0) (effects (font (size 1.27 1.27)))))
(wire (pts (xy 100 50) (xy 120 50)) (stroke (width 0) (type default)) (uuid "44444444-4444-4444-4444-444444444444"))
(wire (start 150 50) (end 160 50) (stroke (width 0) (type default)) (uuid "55555555-5555-5555-5555-555555555555"))
(wire (pts (xy 200 50) (xy 210 50)) (stroke (width 0) (type default)) (uuid "47474747-4747-4747-4747-474747474747"))
(label "NET1" (at 150 45 0) (effects (font (size 1.27 1.27)) (justify left)))
(global_label "SIG" (shape input) (at 160 45 0) (effects (font (size 1.27 1.27))) (fields_shape))
(hierarchical_label "BUS" (shape bidir) (at 170 45 0) (effects (font (size 1.27 1.27))))
(text "hello" (at 100 30 0) (effects (font (size 1.27 1.27)) (justify left)))
(junction (at 120 50) (uuid "66666666-6666-6666-6666-666666666666"))
(no_connect (at 180 50) (uuid "77777777-7777-7777-7777-777777777777"))
(circle (center 100 100) (end 110 100) (stroke (width 0.2) (type solid)) (fill (type none)))
(arc (start 120 100) (end 130 100) (angle -90) (stroke (width 0.2) (type solid)))
(rectangle (start 140 100) (end 160 110) (stroke (width 0.2) (type solid)) (fill (type none)))
(polyline (pts (xy 100 120) (xy 110 120) (xy 110 130)) (stroke (width 0.2) (type solid)))
(curve (start 120 120) (ctrl1 125 125) (ctrl2 130 115) (end 135 120) (stroke (width 0.2) (type solid)))
(sheet (at 200 100) (size 20 20) (uuid "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
(property "Sheetname" "sub" (at 200 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))
(property "Sheetfile" "sub.kicad_sch" (at 200 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))
(sheet_instances
(path "/" (page "1")))
(embedded_fonts no)
)
"""

SHEET_V2 = (
    SHEET_V1
    # R1: only its uuid changed, so it must not appear in the diff.
    .replace("22222222-2222-2222-2222-222222222222", "22222223-2222-2222-2222-222222222222")
    # C1 moved.
    .replace('(symbol (lib_id "Device:C") (at 120 50 0)', '(symbol (lib_id "Device:C") (at 122 50 0)')
    # D1 appears.
    .replace(
        "(wire (pts",
        '(symbol (lib_id "Device:D") (at 200 20 0) (unit 1) (uuid "dddddddd-dddd-dddd-dddd-dddddddddddd")\n'
        '(property "Reference" "D1" (at 198 16 0) (effects (font (size 1.27 1.27)))))\n'
        "(wire (pts",
    )
    # The pts-format wire end moved; the start/end-format wire is removed.
    .replace("(xy 100 50) (xy 120 50)", "(xy 100 50) (xy 125 50)")
    .replace(
        '(wire (start 150 50) (end 160 50) (stroke (width 0) (type default)) (uuid "55555555-5555-5555-5555-555555555555"))\n',
        "",
    )
    # The third wire only changed its uuid, so it must not appear.
    .replace("47474747-4747-4747-4747-474747474747", "47474748-4747-4747-4747-474747474747")
    # Label moved, global label renamed.
    .replace('(label "NET1" (at 150 45 0)', '(label "NET1" (at 150 46 0)')
    .replace('(global_label "SIG" ', '(global_label "SIG2" ')
    # Text changed.
    .replace('(text "hello" ', '(text "hello world" ')
    # Junction removed, no_connect moved.
    .replace('(junction (at 120 50) (uuid "66666666-6666-6666-6666-666666666666"))\n', "")
    .replace("(no_connect (at 180 50)", "(no_connect (at 180 51)")
    # Graphics moved or resized.
    .replace("(end 110 100)", "(end 112 100)")
    .replace("(angle -90)", "(angle -45)")
    .replace("(rectangle (start 140 100)", "(rectangle (start 141 100)")
    .replace("(xy 100 120) (xy 110 120) (xy 110 130)", "(xy 100 120) (xy 110 122) (xy 110 130)")
    .replace("(ctrl1 125 125)", "(ctrl1 124 124)")
    # The sub-sheet reference moved.
    .replace("(sheet (at 200 100)", "(sheet (at 201 100)"))


# A revision directory for the page-to-file mapping tests. The top sheet
# references sub-sheets whose Sheetname can differ from the file name, and
# whose files can be nested or contain hyphenated names.
MINIMAL_SHEET = "(kicad_sch (version 20231120) (lib_symbols) (embedded_fonts no) )\n"

TOP_SHEET = MINIMAL_SHEET.replace(
    "(lib_symbols)",
    "(lib_symbols)"
    '(sheet (at 200 100) (size 20 20) (uuid "b1b1b1b1-b1b1-b1b1-b1b1-b1b1b1b1b1b1")'
    '(property "Sheetname" "My Sub" (at 200 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "subdir/other.kicad_sch" (at 200 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))'
    '(sheet (at 230 100) (size 20 20) (uuid "b2b2b2b2-b2b2-b2b2-b2b2-b2b2b2b2b2b2")'
    '(property "Sheetname" "a" (at 230 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "a.kicad_sch" (at 230 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))'
    '(sheet (at 200 130) (size 20 20) (uuid "b3b3b3b3-b3b3-b3b3-b3b3-b3b3b3b3b3b3")'
    '(property "Sheetname" "a-b" (at 200 129.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "ab.kicad_sch" (at 200 150.7 0) (effects (font (size 1.27 1.27)) (justify left top))))',
)

OTHER_SHEET = MINIMAL_SHEET.replace(
    "(lib_symbols)",
    "(lib_symbols)"
    '(sheet (at 200 100) (size 20 20) (uuid "b4b4b4b4-b4b4-b4b4-b4b4-b4b4b4b4b4b4")'
    '(property "Sheetname" "Deep" (at 200 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "deep.kicad_sch" (at 200 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))',
)

A_SHEET = MINIMAL_SHEET.replace(
    "(lib_symbols)",
    "(lib_symbols)"
    '(sheet (at 200 100) (size 20 20) (uuid "b5b5b5b5-b5b5-b5b5-b5b5-b5b5b5b5b5b5")'
    '(property "Sheetname" "b" (at 200 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "b.kicad_sch" (at 200 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))'
    '(sheet (at 230 100) (size 20 20) (uuid "b6b6b6b6-b6b6-b6b6-b6b6-b6b6b6b6b6b6")'
    '(property "Sheetname" "b2" (at 230 99.3 0) (effects (font (size 1.27 1.27)) (justify left bottom)))'
    '(property "Sheetfile" "b2.kicad_sch" (at 230 120.7 0) (effects (font (size 1.27 1.27)) (justify left top))))',
)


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


def diff_for(path1, path2):
    items1 = schematic_diff.parse_schematic_items(path1)
    items2 = schematic_diff.parse_schematic_items(path2)
    return schematic_diff.process_schematic_diff(items1, items2)[0]


def write_sheets(tmp_path):
    v1 = tmp_path / "v1.kicad_sch"
    v2 = tmp_path / "v2.kicad_sch"
    v1.write_text(SHEET_V1)
    v2.write_text(SHEET_V2)
    return str(v1), str(v2)


def make_revision(tmp_path):
    """Build a revision output directory with a three-level sheet tree."""

    rev = tmp_path / "rev"
    (rev / "subdir").mkdir(parents=True)

    (rev / "top.kicad_sch").write_text(TOP_SHEET)
    (rev / "subdir" / "other.kicad_sch").write_text(OTHER_SHEET)
    (rev / "subdir" / "deep.kicad_sch").write_text(MINIMAL_SHEET)
    (rev / "a.kicad_sch").write_text(A_SHEET)
    (rev / "b.kicad_sch").write_text(MINIMAL_SHEET)
    (rev / "b2.kicad_sch").write_text(MINIMAL_SHEET)
    (rev / "ab.kicad_sch").write_text(MINIMAL_SHEET)

    return str(rev)


# Symbols that keep their library, position and unit but change a displayed
# field. Changing those fields must still be a diff, even though nothing moved.
PROPERTY_SHEET_V1 = """(kicad_sch
(version 20231120)
(lib_symbols)
(symbol (lib_id "Device:R") (at 100 50 0) (unit 1) (dnp no) (uuid "r1")
(property "Reference" "R1" (at 98 46 0) (effects (font (size 1.27 1.27))))
(property "Value" "1M" (at 98 53 0) (effects (font (size 1.27 1.27)))))
(symbol (lib_id "Device:C") (at 120 50 0) (unit 1) (dnp no) (uuid "c1")
(property "Reference" "C1" (at 118 46 0) (effects (font (size 1.27 1.27))))
(property "Value" "100nF" (at 118 53 0) (effects (font (size 1.27 1.27)))))
(symbol (lib_id "Device:D") (at 140 50 0) (unit 1) (dnp no) (uuid "d1")
(property "Reference" "D1" (at 138 46 0) (effects (font (size 1.27 1.27))))
(property "Value" "LED" (at 138 53 0) (effects (font (size 1.27 1.27))))
(property "Footprint" "" (at 145 55 0) (effects (font (size 1.27 1.27)) (hide yes))))
(embedded_fonts no)
)
"""

PROPERTY_SHEET_V2 = (
    PROPERTY_SHEET_V1
    # R1 keeps its position but gets a different value.
    .replace('(property "Value" "1M"', '(property "Value" "0R"')
    # C1 keeps its position but becomes do-not-populate.
    .replace('(at 120 50 0) (unit 1) (dnp no)', '(at 120 50 0) (unit 1) (dnp yes)')
    # D1 keeps its position but gets a footprint assigned.
    .replace('(property "Footprint" ""', '(property "Footprint" "LED_SMD:LED_0603"')
)


def test_symbols_tab_reports_value_and_dnp_changes(tmp_path):
    """Changed Value, DNP or Footprint is a symbol diff even when nothing moved."""

    v1 = tmp_path / "props_v1.kicad_sch"
    v2 = tmp_path / "props_v2.kicad_sch"
    v1.write_text(PROPERTY_SHEET_V1)
    v2.write_text(PROPERTY_SHEET_V2)

    html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )
    rows = data_rows(tab_sections(html)["Symbols"])

    assert any("<td>R1</td>" in row and "<td>1M</td>" in row for row in rows), rows
    assert any("<td>R1</td>" in row and "<td>0R</td>" in row for row in rows), rows
    assert any("<td>C1</td>" in row and "<td>no</td>" in row for row in rows), rows
    assert any("<td>C1</td>" in row and "<td>yes</td>" in row for row in rows), rows
    assert any("<td>D1</td>" in row and "<td></td>" in row for row in rows), rows
    assert any("<td>D1</td>" in row and "LED_SMD:LED_0603" in row for row in rows), rows

    # The bbox has to reach the fields that changed even though no symbol
    # moved: Reference text at y=46, Value text at y=53.
    assert bbox is not None
    assert bbox["y"] <= 46, bbox
    assert bbox["y"] + bbox["height"] >= 53, bbox
    # D1's only change is its (hidden) footprint, so it stays in the table
    # but contributes nothing to the bbox: C1's anchor at x=120 is the
    # rightmost visible change, not D1 at x=140.
    assert any("<td>D1</td>" in row for row in rows), rows
    assert bbox["x"] + bbox["width"] == 120, bbox


# A sheet pair where the only changes are in *hidden* fields: a hidden
# Reference edit and a hidden text edit. They are real diffs and belong in
# the tables, but they draw nothing, so they must not feed the diff bbox.
HIDDEN_SHEET_V1 = """(kicad_sch
(version 20231120)
(lib_symbols)
(symbol (lib_id "Device:R") (at 100 50 0) (unit 1) (dnp no) (uuid "r1")
(property "Reference" "R1" (at 98 46 0) (effects (font (size 1.27 1.27))))
(property "Value" "1M" (at 98 53 0) (effects (font (size 1.27 1.27)) (hide yes))))
(symbol (lib_id "Device:C") (at 120 50 0) (unit 1) (dnp no) (uuid "c1")
(property "Reference" "C1" (at 118 46 0) (effects (font (size 1.27 1.27)) (hide yes)))
(property "Value" "100nF" (at 118 53 0) (effects (font (size 1.27 1.27)))))
(text "shown note" (at 200 100 0) (effects (font (size 1.27 1.27))))
(text "hidden note" (at 250 150 0) (effects (font (size 1.27 1.27)) (hide yes)))
(embedded_fonts no)
)
"""

HIDDEN_SHEET_V2 = (
    HIDDEN_SHEET_V1
    # R1's hidden Value changes: invisible, so no bbox contribution.
    .replace('(property "Value" "1M"', '(property "Value" "10k"')
    # C1's hidden Reference is *unhidden*: the field appearing on the sheet is
    # a visible change, so it must feed the bbox.
    .replace(
        '(property "Reference" "C1" (at 118 46 0) (effects (font (size 1.27 1.27)) (hide yes)))',
        '(property "Reference" "C1" (at 118 46 0) (effects (font (size 1.27 1.27))))',
    )
    # The shown text moves: visible.
    .replace('(text "shown note" (at 200 100 0)', '(text "shown note" (at 200 105 0)')
    # The hidden text moves: invisible.
    .replace('(text "hidden note" (at 250 150 0)', '(text "hidden note" (at 260 160 0)')
)


def test_hidden_fields_stay_in_the_table_but_out_of_the_bbox(tmp_path):
    """Visibility decides what the bbox covers, not what the tables show."""

    v1 = tmp_path / "hidden_v1.kicad_sch"
    v2 = tmp_path / "hidden_v2.kicad_sch"
    v1.write_text(HIDDEN_SHEET_V1)
    v2.write_text(HIDDEN_SHEET_V2)

    html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )
    tabs = tab_sections(html)

    symbol_rows = data_rows(tabs["Symbols"])
    # The hidden Value edit is a real diff: both revisions appear in the table.
    assert any("<td>R1</td>" in row and "<td>1M</td>" in row for row in symbol_rows), symbol_rows
    assert any("<td>R1</td>" in row and "<td>10k</td>" in row for row in symbol_rows), symbol_rows

    text_rows = data_rows(tabs["Text"])
    # Both text edits appear in the table, hidden or not.
    assert any("shown note" in row and "200 100" in row for row in text_rows), text_rows
    assert any("hidden note" in row and "250 150" in row for row in text_rows), text_rows

    # The bbox covers the visible changes only: C1's Reference appearing at
    # (118, 46) and the shown text moving to (200, 105). R1's hidden Value at
    # (98, 53) and the hidden text at (250+, 150+) must stay outside.
    assert bbox is not None
    assert bbox["x"] <= 118 and bbox["x"] + bbox["width"] >= 200, bbox
    assert bbox["y"] <= 46 and bbox["y"] + bbox["height"] >= 105, bbox
    assert not (bbox["x"] <= 98 and bbox["y"] + bbox["height"] >= 53
                and bbox["x"] + bbox["width"] >= 260), bbox
    # The hidden text is the rightmost change; if it leaked in, the bbox
    # would reach x=260.
    assert bbox["x"] + bbox["width"] < 260, bbox


def test_symbols_tab_shows_moved_and_added_symbols(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    tabs = tab_sections(diff_for(v1, v2))
    rows = data_rows(tabs["Symbols"])

    assert any("Device:C" in row and "122 50" in row for row in rows), rows
    assert any("Device:D" in row for row in rows), rows
    # R1 only changed its uuid, so it must not appear.
    assert not any("Device:R" in row for row in rows), rows
    # Device:LED exists only in lib_symbols, which must be skipped.
    assert not any("LED" in row for row in rows), rows
    # A tab with entries keeps its plain label.
    assert "Symbols (=)" not in tabs, sorted(tabs)


def test_wires_tab_shows_both_wire_formats(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    rows = data_rows(tab_sections(diff_for(v1, v2))["Wires"])

    # The pts-format wire (KiCad 9) moved its end.
    assert any("125 50" in row for row in rows), rows
    assert any("120 50" in row for row in rows), rows
    # The start/end-format wire (KiCad 7/8) was removed.
    assert any("160 50" in row for row in rows), rows
    # A uuid-only change must not count as a change.
    assert not any("210 50" in row for row in rows), rows


def test_labels_tab_shows_moved_and_renamed_labels(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    rows = data_rows(tab_sections(diff_for(v1, v2))["Labels"])

    assert any("<td>NET1</td>" in row and "150 46" in row for row in rows), rows
    assert any("<td>NET1</td>" in row and "150 45" in row for row in rows), rows
    assert any("<td>SIG2</td>" in row for row in rows), rows
    assert any("<td>SIG</td>" in row for row in rows), rows
    # The hierarchical label is unchanged.
    assert not any("BUS" in row for row in rows), rows


def test_text_and_marker_tabs(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    tabs = tab_sections(diff_for(v1, v2))

    text_rows = data_rows(tabs["Text"])
    assert any("<td>hello</td>" in row for row in text_rows), text_rows
    assert any("<td>hello world</td>" in row for row in text_rows), text_rows

    junction_rows = data_rows(tabs["Junctions"])
    assert any("120 50" in row for row in junction_rows), junction_rows

    no_connect_rows = data_rows(tabs["No Connects"])
    assert any("180 50" in row for row in no_connect_rows), no_connect_rows
    assert any("180 51" in row for row in no_connect_rows), no_connect_rows


def test_graphics_tabs(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    tabs = tab_sections(diff_for(v1, v2))

    assert any("112 100" in row for row in data_rows(tabs["Circles"])), tabs["Circles"]
    assert any("-45" in row for row in data_rows(tabs["Arcs"])), tabs["Arcs"]
    assert any("141 100" in row for row in data_rows(tabs["Rectangles"])), tabs["Rectangles"]
    assert any("110 122" in row for row in data_rows(tabs["Polylines"])), tabs["Polylines"]
    assert any("124 124" in row for row in data_rows(tabs["Curves"])), tabs["Curves"]


def test_sheets_tab_shows_moved_sheet_reference(tmp_path):
    v1, v2 = write_sheets(tmp_path)
    rows = data_rows(tab_sections(diff_for(v1, v2))["Subsheets"])

    assert any("sub" in row and "200 100" in row for row in rows), rows
    assert any("sub" in row and "201 100" in row for row in rows), rows


def test_identical_sheets_diff_is_empty(tmp_path):
    v1, _ = write_sheets(tmp_path)
    items = schematic_diff.parse_schematic_items(v1)
    html, bbox = schematic_diff.process_schematic_diff(items, items)

    tabs = tab_sections(html)
    assert tabs, "no tabs rendered"
    for label, section in tabs.items():
        assert not data_rows(section), (label, section)
        # An empty tab is marked so it does not look like a mistake.
        assert label.endswith(" (=)"), label

    # No differences means no bounding box to zoom to.
    assert bbox is None


def test_schematic_diff_warning_names_the_page_and_escapes_it():
    warning = schematic_diff.schematic_diff_warning("board-sub")
    assert "Schematic diff unavailable" in warning
    assert "'board-sub'" in warning

    escaped = schematic_diff.schematic_diff_warning("<bad>")
    assert "&lt;bad&gt;" in escaped
    assert "'<bad>'" not in escaped


def test_fixture_sheets_show_their_own_changes():
    top_html = diff_for(
        os.path.join(FIXTURES, "system", "v1", "board.kicad_sch"),
        os.path.join(FIXTURES, "system", "v2", "board.kicad_sch"),
    )
    tabs = tab_sections(top_html)

    wire_rows = data_rows(tabs["Wires"])
    assert any("150 100" in row for row in wire_rows), wire_rows
    assert any("160 100" in row for row in wire_rows), wire_rows
    # The sub-sheet reference itself is unchanged between the revisions,
    # so its tab is marked empty.
    assert not data_rows(tabs["Subsheets (=)"]), tabs["Subsheets (=)"]

    sub_html = diff_for(
        os.path.join(FIXTURES, "system", "v1", "sub.kicad_sch"),
        os.path.join(FIXTURES, "system", "v2", "sub.kicad_sch"),
    )
    wire_rows = data_rows(tab_sections(sub_html)["Wires"])
    assert any("120 100" in row for row in wire_rows), wire_rows
    assert any("125 100" in row for row in wire_rows), wire_rows


TITLE_BLOCK_SHEET_V1 = """(kicad_sch
(version 20231120)
(paper "A4")
(title_block
(title "Sensor POD")
(date "2026-11-19")
(rev "A")
(company "Praan")
(comment 1 "Praan, Inc")
(comment 2 "Heath Raftery")
)
(lib_symbols)
(embedded_fonts no)
)
"""


def write_title_svg(path, paths, view_box="0 0 297.0022 210.0072"):
    """Write a minimal kicad-cli-style SVG containing the given path data."""

    elements = [
        '<path d="{}" />'.format(" ".join(path_data.split()))
        for path_data in paths
    ]
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="{}">\n{}\n</svg>\n'.format(
            view_box, "\n".join(elements)
        ),
        encoding="utf-8",
    )
    return path


def test_title_block_tab_shows_changed_sheet_fields(tmp_path):
    """Each sheet's title block is diffed in the triptych table."""

    v1 = tmp_path / "title_v1.kicad_sch"
    v2 = tmp_path / "title_v2.kicad_sch"
    v1.write_text(TITLE_BLOCK_SHEET_V1)
    v2.write_text(
        TITLE_BLOCK_SHEET_V1
        .replace('(date "2026-11-19")', '(date "2026-11-22")')
        .replace('(rev "A")', '(rev "B")')
    )
    svg1 = write_title_svg(tmp_path / "title_v1.svg", [
        "M178 180 L190 180",   # unchanged title glyphs must not widen bbox
        "M200 191 L222 192",   # old date glyphs
        "M263 191 L271 193",   # old revision glyphs
    ])
    svg2 = write_title_svg(tmp_path / "title_v2.svg", [
        "M178 180 L190 180",
        "M200 191 L223 193",   # new date glyphs
        "M263 191 L270 193",   # new revision glyphs
    ])

    html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
        str(svg1),
        str(svg2),
    )
    tabs = tab_sections(html)
    rows = data_rows(tabs["Title Block"])

    assert any("<td>Date</td>" in row and "2026-11-19" in row for row in rows), rows
    assert any("<td>Date</td>" in row and "2026-11-22" in row for row in rows), rows
    assert any("<td>Revision</td>" in row and "<td>A</td>" in row for row in rows), rows
    assert any("<td>Revision</td>" in row and "<td>B</td>" in row for row in rows), rows
    # Unchanged fields stay out of the diff table.
    assert not any("<td>Title</td>" in row for row in rows), rows
    assert not any("<td>Company</td>" in row for row in rows), rows
    assert not any("<td>Paper</td>" in row for row in rows), rows

    # The bbox covers the actual differing SVG geometry (old+new date and
    # revision glyph paths), not a guessed page rectangle or unchanged text.
    assert bbox == {"x": 200.0, "y": 191.0, "width": 71.0, "height": 2.0}


def test_title_block_bbox_comes_from_svg_not_default_sheet_geometry(tmp_path):
    """A custom drawing sheet's field placement is followed, not A4 defaults."""

    v1 = tmp_path / "custom_v1.kicad_sch"
    v2 = tmp_path / "custom_v2.kicad_sch"
    v1.write_text(TITLE_BLOCK_SHEET_V1)
    v2.write_text(TITLE_BLOCK_SHEET_V1.replace('(rev "A")', '(rev "B")'))
    svg1 = write_title_svg(
        tmp_path / "custom_v1.svg",
        ["M31.5 75 L43.5 77"],
        view_box="0 0 100 90",
    )
    svg2 = write_title_svg(
        tmp_path / "custom_v2.svg",
        ["M31.5 75 L44 77.5"],
        view_box="0 0 100 90",
    )

    _html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
        str(svg1),
        str(svg2),
    )

    assert bbox == {"x": 31.5, "y": 75.0, "width": 12.5, "height": 2.5}


def test_title_block_bbox_is_none_without_svg(tmp_path):
    """Without the plotted SVG there is nothing to infer positions from."""

    v1 = tmp_path / "nosvg_v1.kicad_sch"
    v2 = tmp_path / "nosvg_v2.kicad_sch"
    v1.write_text(TITLE_BLOCK_SHEET_V1)
    v2.write_text(TITLE_BLOCK_SHEET_V1.replace('(rev "A")', '(rev "B")'))

    _html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )

    assert bbox is None


def test_paper_change_bbox_covers_changed_svg_geometry(tmp_path):
    """Changing the paper redraws the frame, so the bbox covers both frames."""

    v1 = tmp_path / "paper_v1.kicad_sch"
    v2 = tmp_path / "paper_v2.kicad_sch"
    v1.write_text(TITLE_BLOCK_SHEET_V1.replace('(paper "A4")', '(paper "A3")'))
    v2.write_text(TITLE_BLOCK_SHEET_V1)
    svg1 = write_title_svg(
        tmp_path / "paper_v1.svg", ["M0 0 L420 297"], view_box="0 0 420 297"
    )
    svg2 = write_title_svg(
        tmp_path / "paper_v2.svg", ["M0 0 L297 210"], view_box="0 0 297 210"
    )

    html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
        str(svg1),
        str(svg2),
    )
    rows = data_rows(tab_sections(html)["Title Block"])

    assert any("<td>Paper</td>" in row and "A3" in row for row in rows), rows
    assert any("<td>Paper</td>" in row and "A4" in row for row in rows), rows
    assert bbox == {"x": 0.0, "y": 0.0, "width": 420.0, "height": 297.0}


def test_bbox_unions_primitive_positions_with_svg_geometry(tmp_path):
    """SVG geometry is a whole-page visual diff, not a title-block-only one.

    It is unioned with table positions even when the only changed schematic
    items are ordinary primitives, so a shape change anywhere on the sheet
    still widens the zoom box.
    """

    v1 = tmp_path / "union_v1.kicad_sch"
    v2 = tmp_path / "union_v2.kicad_sch"
    v1.write_text(SHEET_V1)
    v2.write_text(SHEET_V2)
    items1 = schematic_diff.parse_schematic_items(str(v1))
    items2 = schematic_diff.parse_schematic_items(str(v2))
    _html, primitive_bbox = schematic_diff.process_schematic_diff(items1, items2)

    svg1 = write_title_svg(tmp_path / "union_v1.svg", ["M500 500 L510 510"])
    svg2 = write_title_svg(tmp_path / "union_v2.svg", ["M500 500 L511 512"])
    _html, bbox = schematic_diff.process_schematic_diff(
        items1, items2, str(svg1), str(svg2)
    )

    assert primitive_bbox is not None
    assert bbox["x"] == min(primitive_bbox["x"], 500.0)
    assert bbox["y"] == min(primitive_bbox["y"], 500.0)
    assert bbox["x"] + bbox["width"] == max(
        primitive_bbox["x"] + primitive_bbox["width"], 511.0
    )
    assert bbox["y"] + bbox["height"] == max(
        primitive_bbox["y"] + primitive_bbox["height"], 512.0
    )


def test_title_block_fields_are_compared_per_sheet(tmp_path):
    """A field present in only one revision appears on its side of the table."""

    v1 = tmp_path / "side_v1.kicad_sch"
    v2 = tmp_path / "side_v2.kicad_sch"
    v1.write_text(TITLE_BLOCK_SHEET_V1)
    v2.write_text(
        TITLE_BLOCK_SHEET_V1
        .replace('(comment 2 "Heath Raftery")', '(comment 2 "Someone Else")')
        .replace('(company "Praan")\n', "")
    )

    html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )
    rows = data_rows(tab_sections(html)["Title Block"])

    assert bbox is None
    assert any("<td>Company</td>" in row and "<td>Praan</td>" in row for row in rows), rows
    assert any("<td>Comment 2</td>" in row and "Heath Raftery" in row for row in rows), rows
    assert any("<td>Comment 2</td>" in row and "Someone Else" in row for row in rows), rows


def test_tab_headers_have_no_timestamp_column():
    """The Timestamp column was noise that broke two-column alignment with fields."""

    headers = [headers for _label, headers in schematic_diff.SCHEMATIC_DIFF_TABS]

    assert all("Timestamp" not in h for h in headers), headers


def test_field_count_matches_header_count(tmp_path):
    """Every parsed item's fields tuple must match the length of its tab headers."""

    v1, _v2 = write_sheets(tmp_path)
    items = schematic_diff.parse_schematic_items(v1)
    headers_by_tab = dict(schematic_diff.SCHEMATIC_DIFF_TABS)

    for tab, _layers, fields, _key, _positions in items:
        assert len(fields) == len(headers_by_tab[tab]), (tab, fields, headers_by_tab[tab])


def test_schematic_file_for_page_resolves_the_top_sheet(tmp_path):
    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top") == \
        os.path.join(rev, "top.kicad_sch")


def test_schematic_file_for_page_resolves_a_sub_sheet(tmp_path):
    """The SVG name uses the Sheetname, which can differ from the file name."""

    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-My Sub") == \
        os.path.join(rev, "subdir", "other.kicad_sch")


def test_schematic_file_for_page_resolves_a_nested_sheet(tmp_path):
    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-My Sub-Deep") == \
        os.path.join(rev, "subdir", "deep.kicad_sch")


def test_schematic_file_for_page_prefers_the_exact_name(tmp_path):
    """A sheet called "a-b" must not be parsed as "a" followed by "b"."""

    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-a-b") == \
        os.path.join(rev, "ab.kicad_sch")


def test_schematic_file_for_page_walks_hyphenated_names(tmp_path):
    """With no sheet called "a-b2", the walk goes into "a" and finds "b2"."""

    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-a-b2") == \
        os.path.join(rev, "b2.kicad_sch")


def test_schematic_file_for_page_returns_none_when_unresolvable(tmp_path):
    rev = make_revision(tmp_path)

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-unknown") is None
    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "other-x") is None


def test_schematic_file_for_page_returns_none_when_the_file_is_missing(tmp_path):
    rev = make_revision(tmp_path)
    os.remove(os.path.join(rev, "subdir", "other.kicad_sch"))

    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top-My Sub") is None
    # The top sheet is still resolved on its own.
    assert schematic_diff.schematic_file_for_page(rev, "top.kicad_sch", "top") == \
        os.path.join(rev, "top.kicad_sch")


def test_bbox_is_none_when_sheets_match(tmp_path):
    """Identical schematic files produce no bbox for the diff to aim at."""

    v1, _ = write_sheets(tmp_path)
    items = schematic_diff.parse_schematic_items(v1)
    _html, bbox = schematic_diff.process_schematic_diff(items, items)

    assert bbox is None


def test_bbox_covers_moved_primitives(tmp_path):
    """The bbox of a moved wire/label/text covers the new positions."""

    v1, v2 = write_sheets(tmp_path)
    items1 = schematic_diff.parse_schematic_items(v1)
    items2 = schematic_diff.parse_schematic_items(v2)
    _html, bbox = schematic_diff.process_schematic_diff(items1, items2)

    # The bbox must at least span the bounding box of every individual
    # primitive that contributes. The fixture's diff includes:
    #   - moved wire end at (125, 50), removed wire (150..160, 50)
    #   - moved label (150, 46), moved text (100, 30)
    #   - added symbol D1 at (200, 20) with its Reference text at (198, 16)
    #   - polyline last point at (110, 130)
    # The bbox is the union of all of these, so it must include both the
    # lowest and highest coordinates present in either revision.
    assert bbox is not None
    assert bbox["x"] == 100, bbox           # text (100, 30) is the leftmost x
    assert bbox["y"] == 16, bbox            # D1's Reference text is the topmost y
    assert bbox["x"] + bbox["width"] >= 200, bbox   # D1 is the rightmost x
    assert bbox["y"] + bbox["height"] >= 130, bbox  # polyline last point is the bottommost y


def test_bbox_includes_polyline_points(tmp_path):
    """A polyline's every point feeds the bbox, not just the first/last."""

    v1 = tmp_path / "v1.kicad_sch"
    v2 = tmp_path / "v2.kicad_sch"
    v1.write_text(
        MINIMAL_SHEET.replace(
            "(lib_symbols)",
            '(lib_symbols)'
            '(polyline (pts (xy 10 10) (xy 10 90)) (stroke (width 0.1) (type solid)))',
        )
    )
    v2.write_text(
        MINIMAL_SHEET.replace(
            "(lib_symbols)",
            '(lib_symbols)'
            '(polyline (pts (xy 10 10) (xy 90 10)) (stroke (width 0.1) (type solid)))',
        )
    )

    _html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )

    # The polyline was a tall vertical line in v1 (y goes 10..90), a horizontal
    # line in v2 (x goes 10..90). The bbox covers the union, so both axes
    # span 10..90.
    assert bbox is not None
    assert bbox["x"] == 10, bbox
    assert bbox["y"] == 10, bbox
    assert bbox["width"] == 80, bbox
    assert bbox["height"] == 80, bbox


def test_bbox_includes_sheet_block(tmp_path):
    """A moved sheet's bbox spans the new (at, size) block, not just the anchor."""

    v1 = tmp_path / "v1.kicad_sch"
    v2 = tmp_path / "v2.kicad_sch"
    sheet = (
        '(sheet (at 200 100) (size 20 20) (uuid "u-u-u-u-u-u-u-u-u-u-u-u-u-u-u-u")'
        '(property "Sheetname" "sub" (at 200 99.3 0) (effects (font (size 1.27 1.27))))'
        '(property "Sheetfile" "sub.kicad_sch" (at 200 120.7 0) (effects (font (size 1.27 1.27)))))'
    )
    v1.write_text(MINIMAL_SHEET.replace("(lib_symbols)", "(lib_symbols)" + sheet))
    v2.write_text(
        MINIMAL_SHEET.replace("(lib_symbols)", "(lib_symbols)" + sheet.replace("(at 200 100)", "(at 220 100)"))
    )

    _html, bbox = schematic_diff.process_schematic_diff(
        schematic_diff.parse_schematic_items(str(v1)),
        schematic_diff.parse_schematic_items(str(v2)),
    )

    assert bbox is not None
    # The moved sheet covers (220..240, 100..120) in v2 and (200..220, 100..120)
    # in v1; the bbox must cover the union of both, not just the v1 anchor.
    assert bbox["x"] == 200, bbox
    assert bbox["y"] == 100, bbox
    assert bbox["width"] == 40, bbox
    assert bbox["height"] == 20, bbox


SUMMARY_TOP_SHEET = """(kicad_sch
(version 20231120)
(paper "A3" portrait)
(title_block
(title "Top Title")
(date "2027-01-02")
(rev "B")
)
(lib_symbols)
(symbol (lib_id "Device:R") (at 10 10 0) (unit 1) (dnp no) (uuid "s1")
(property "Reference" "R1" (at 10 9 0) (effects (font (size 1.27 1.27))))
(property "Value" "1k" (at 10 11 0) (effects (font (size 1.27 1.27)))))
(symbol (lib_id "Device:C") (at 20 10 0) (unit 1) (dnp yes) (uuid "s2")
(property "Reference" "C1" (at 20 9 0) (effects (font (size 1.27 1.27))))
(property "Value" "1u" (at 20 11 0) (effects (font (size 1.27 1.27)))))
(label "L1" (at 30 10 0) (effects (font (size 1.27 1.27))))
(global_label "G1" (shape input) (at 40 10 0) (effects (font (size 1.27 1.27))))
(hierarchical_label "H1" (shape input) (at 50 10 0) (effects (font (size 1.27 1.27))))
(text "note" (at 10 20 0) (effects (font (size 1.27 1.27))))
(polyline (pts (xy 10 30) (xy 20 30)) (stroke (width 0.1) (type solid)))
(rectangle (start 30 30) (end 40 40) (stroke (width 0.1) (type solid)))
(circle (center 50 30) (end 55 30) (stroke (width 0.1) (type solid)))
(arc (start 60 30) (end 70 30) (angle -90) (stroke (width 0.1) (type solid)))
(curve (start 10 50) (ctrl1 15 55) (ctrl2 20 45) (end 25 50) (stroke (width 0.1) (type solid)))
(sheet (at 80 10) (size 20 20) (uuid "sh1")
(property "Sheetname" "sub" (at 80 9.3 0) (effects (font (size 1.27 1.27))))
(property "Sheetfile" "sub.kicad_sch" (at 80 30.7 0) (effects (font (size 1.27 1.27)))))
(embedded_fonts no)
)
"""

SUMMARY_SUB_SHEET = """(kicad_sch
(version 20231120)
(paper "A4")
(lib_symbols)
(symbol (lib_id "Device:R") (at 10 10 0) (unit 1) (dnp no) (uuid "s3")
(property "Reference" "R2" (at 10 9 0) (effects (font (size 1.27 1.27))))
(property "Value" "2k" (at 10 11 0) (effects (font (size 1.27 1.27)))))
(symbol (lib_id "Device:C") (at 20 10 0) (unit 1) (dnp yes) (uuid "s4")
(property "Reference" "C2" (at 20 9 0) (effects (font (size 1.27 1.27))))
(property "Value" "2u" (at 20 11 0) (effects (font (size 1.27 1.27)))))
(label "L2" (at 30 10 0) (effects (font (size 1.27 1.27))))
(wire (pts (xy 10 20) (xy 20 20)) (stroke (width 0) (type default)))
(polyline (pts (xy 10 30) (xy 20 30)) (stroke (width 0.1) (type solid)))
(embedded_fonts no)
)
"""


def test_schematic_graphical_stats_count_the_hierarchy(tmp_path):
    """Symbols/DNP, labels by type, drawings and sheets span all sheets."""

    top = tmp_path / "top.kicad_sch"
    sub = tmp_path / "sub.kicad_sch"
    top.write_text(SUMMARY_TOP_SHEET)
    sub.write_text(SUMMARY_SUB_SHEET)

    stats = schematic_diff.schematic_graphical_stats(str(top))

    assert stats["symbols"] == 4
    assert stats["dnp"] == 2
    assert stats["labels_local"] == 2
    assert stats["labels_global"] == 1
    assert stats["labels_hierarchical"] == 1
    # Top sheet has text + 5 shapes; sub-sheet adds one polyline. Wires and
    # labels are not drawings.
    assert stats["drawings"] == 7
    assert stats["sheets"] == 2


def test_schematic_configuration_comes_from_the_top_sheet(tmp_path):
    """Title, Date, Revision and Paper are read from the top-level sheet."""

    top = tmp_path / "top.kicad_sch"
    top.write_text(SUMMARY_TOP_SHEET)

    values = schematic_diff.parse_schematic_configuration(str(top))

    assert values == {
        "Title": "Top Title",
        "Date": "2027-01-02",
        "Revision": "B",
        "Paper": "A3 portrait",
    }


def test_parse_drawing_sheet_reads_project_and_defaults(tmp_path):
    """A custom .kicad_pro drawing sheet is named; empty/missing means Default."""

    project = tmp_path / "board.kicad_pro"
    project.write_text('{"schematic": {"page_layout_descr_file": "custom.kicad_wks"}}')
    assert schematic_diff.parse_drawing_sheet(str(project)) == "custom.kicad_wks"

    project.write_text(
        '{"schematic": {"page_layout_descr_file": "kicad-embed://embedded.kicad_wks"}}'
    )
    assert schematic_diff.parse_drawing_sheet(str(project)) == "embedded.kicad_wks"

    project.write_text('{"schematic": {"page_layout_descr_file": ""}}')
    assert schematic_diff.parse_drawing_sheet(str(project)) == "Default"

    project.write_text('{"schematic": {"page_layout_descr_file": "kicad-embed://"}}')
    assert schematic_diff.parse_drawing_sheet(str(project)) == "Default"

    assert schematic_diff.parse_drawing_sheet(str(tmp_path / "missing.kicad_pro")) == "Default"


def test_shorten_path_keeps_trailing_segments_within_limits():
    """Long drawing-sheet paths keep their readable tail within 40 chars."""

    assert schematic_diff.shorten_path("custom.kicad_wks") == "custom.kicad_wks"
    assert schematic_diff.shorten_path("sheets/custom.kicad_wks") == "sheets/custom.kicad_wks"

    # More than three segments: keep the last three, prefixed with an ellipsis.
    many = "/home/user/projects/board/sheets/custom.kicad_wks"
    shortened = schematic_diff.shorten_path(many)
    assert shortened == "\u2026/board/sheets/custom.kicad_wks"
    assert len(shortened) <= 40

    # Long segment names are dropped from the left until the tail fits.
    long_segments = "very-long-directory-name/another-long-directory-name/board/design.kicad_wks"
    shortened = schematic_diff.shorten_path(long_segments)
    assert shortened.startswith("\u2026/")
    assert shortened.endswith("design.kicad_wks")
    assert len(shortened) <= 40

    # A filename longer than the limit keeps its suffix after an ellipsis.
    long_name = "a" * 35 + "custom.kicad_wks"
    shortened = schematic_diff.shorten_path(long_name)
    assert shortened.startswith("\u2026")
    assert shortened.endswith("custom.kicad_wks")
    assert len(shortened) <= 40

    # Windows separators are normalised when a path needs shortening.
    assert schematic_diff.shorten_path(
        "C:\\Users\\designer\\projects\\board\\sheets\\custom.kicad_wks"
    ) == "\u2026/board/sheets/custom.kicad_wks"
