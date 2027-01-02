"""Parse .kicad_sch files and render the per-sheet diff tables.

Used by kidiff.py to build the tabbed tables at the bottom of schematic
triptych pages.
"""

import html
import os
import re

import xml.etree.ElementTree as ET

from collections import Counter

import sexpr

from diff_tabs import render_diff_tabs

# Order is alphabetical, with connectivity items first, then graphical.
SCHEMATIC_DIFF_TABS = [
    ("Junctions", ("Position",)),
    ("Labels", ("Type", "Text", "Shape", "Position")),
    ("No Connects", ("Position",)),
    ("Subsheets", ("Name", "Position", "Size")),
    ("Symbols", ("Library ID", "Reference", "Value", "Footprint", "DNP", "Position", "Unit")),
    ("Wires", ("Start", "End")),
    ("Arcs", ("Start", "End", "Angle", "Width")),
    ("Circles", ("Centre", "End", "Width")),
    ("Curves", ("Start", "Control 1", "Control 2", "End", "Width")),
    ("Polylines", ("Points", "Width")),
    ("Rectangles", ("Start", "End", "Width")),
    ("Title Block", ("Field", "Value")),
    ("Text", ("Text", "Position")),
]

TITLE_BLOCK_FIELDS = (
    ("title", "Title"),
    ("date", "Date"),
    ("rev", "Revision"),
    ("company", "Company"),
)

SVG_PATH_TOKEN_RE = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?"
)
SVG_PATH_ARITY = {
    "M": 2, "L": 2, "H": 1, "V": 1, "C": 6,
    "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0,
}

# Placed primitives at the top level of a .kicad_sch file. lib_symbols is
# deliberately not here: its (symbol ...) entries are library definitions,
# not placed instances.
SCHEMATIC_ITEM_HEADS = {
    "symbol", "wire", "label", "global_label", "hierarchical_label", "text",
    "junction", "no_connect", "circle", "arc", "rectangle", "polyline",
    "curve", "sheet",
}

SCHEMATIC_LABEL_TYPES = {
    "label": "Local",
    "global_label": "Global",
    "hierarchical_label": "Hierarchical",
}


def _wire_endpoints(node):
    """Return (start, end) for a wire, in either file format.

    KiCad 7/8 wires use (start ...) (end ...); KiCad 9+ uses
    (pts (xy ...) (xy ...)).
    """

    start = sexpr.child(node, "start")
    end = sexpr.child(node, "end")
    if start is not None and end is not None:
        return sexpr.point_values(start), sexpr.point_values(end)

    pts = sexpr.child(node, "pts")
    points = [part for part in pts[1:] if isinstance(part, list)] if pts is not None else []

    if len(points) >= 2:
        return sexpr.point_values(points[0]), sexpr.point_values(points[-1])

    return "", ""


def _parse_point(text):
    """Return (x, y) parsed from a 'x y' string, or None when unparseable."""

    if not text:
        return None

    parts = text.split()
    if len(parts) < 2:
        return None

    try:
        return (float(parts[0]), float(parts[1]))
    except ValueError:
        return None


def _points_from(texts):
    """List of (x, y) tuples from a list of 'x y' strings, skipping blanks."""

    return [p for p in (_parse_point(text) for text in texts) if p is not None]


def _rect_corners(position_text, size_text):
    """Two opposing corners of a rectangle defined by an anchor and a size.

    Used for sheet sub-blocks: the bounding box has to cover the whole block,
    not just its (at ...) anchor, so a moved sub-sheet does not get clipped to
    its top-left corner.
    """

    anchor = _parse_point(position_text)
    size = _parse_point(size_text)

    if anchor is None or size is None:
        return []

    x, y = anchor
    sx, sy = size
    return [(x, y), (x + sx, y + sy)]


def _polyline_points(node):
    """Return every (x, y) in a polyline's (pts ...) list."""

    pts = sexpr.child(node, "pts")
    if pts is None:
        return []

    return _points_from(sexpr.point_values(part) for part in pts[1:] if isinstance(part, list))


def _positions_of(node):
    """Return a list of (x, y) tuples describing where the node sits in the sheet.

    Positions are in millimetres, matching the SVG viewBox kicad-cli writes.
    Returns an empty list when the node has no parseable position.
    """

    head = node[0] if node and isinstance(node[0], str) else ""

    if head == "symbol":
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "wire":
        start, end = _wire_endpoints(node)
        return _points_from([start, end])

    if head in SCHEMATIC_LABEL_TYPES:
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "text":
        return _points_from([sexpr.values(node, "at", 2)])

    if head in ("junction", "no_connect"):
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "circle":
        return _points_from([
            sexpr.values(node, "center", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "arc":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "rectangle":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "polyline":
        return _polyline_points(node)

    if head == "curve":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "ctrl1", 2),
            sexpr.values(node, "ctrl2", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "sheet":
        return _rect_corners(
            sexpr.values(node, "at", 2),
            sexpr.values(node, "size", 2),
        )

    return []


def _node_property(node, name):
    prop = sexpr.named_child(node, "property", name)
    return sexpr.atom(prop, 1) if prop is not None else ""


def _symbol_text_positions(node):
    """Positions of the symbol properties that are drawn in the sheet.

    KiCad writes schematic property coordinates in absolute sheet millimetres,
    unlike footprint children on a board, so they can be used as-is. Only
    shown Reference/Value fields are included: hidden text is not drawn, so
    it must not widen the diff bbox.
    """

    positions = []

    for name in ("Reference", "Value"):
        prop = sexpr.named_child(node, "property", name)
        if prop is not None and not sexpr.is_hidden(prop):
            positions.extend(_points_from([sexpr.values(prop, "at", 2)]))

    return positions


def _schematic_item(node):
    """Return (tab, fields, key, positions) for a placed schematic primitive, or None.

    ``positions`` is a list of (x, y) tuples used by the diff bbox.
    """

    if not node or not isinstance(node[0], str):
        return None

    head = node[0]
    positions = _positions_of(node)

    if head == "symbol":
        lib_id_node = sexpr.child(node, "lib_id")
        lib_id = sexpr.atom(lib_id_node, 0) if lib_id_node is not None else ""
        unit_node = sexpr.child(node, "unit")
        unit = sexpr.atom(unit_node, 0) if unit_node is not None else ""
        position = sexpr.values(node, "at", 2)

        # Reference, Value, Footprint and DNP are part of the symbol's identity
        # here: changing any of them changes what the sheet draws (a renamed
        # part, a different value, or a do-not-populate marker) or what the
        # board gets (the footprint assignment), so it has to appear in the
        # Symbols table and in the diff bbox even though the symbol itself has
        # not moved.
        reference = _node_property(node, "Reference")
        value = _node_property(node, "Value")
        footprint = _node_property(node, "Footprint")
        dnp_node = sexpr.child(node, "dnp")
        dnp = sexpr.atom(dnp_node, 0) if dnp_node is not None else ""

        # Reference/Value text is only drawn when the property's "Show" flag
        # is on; the Footprint assignment is never drawn and a DNP marker
        # always is. The shown flags ride along in the key so
        # _strip_invisible_change_positions() can tell whether a changed
        # symbol's difference is visible on the sheet.
        ref_prop = sexpr.named_child(node, "property", "Reference")
        val_prop = sexpr.named_child(node, "property", "Value")
        ref_shown = ref_prop is not None and not sexpr.is_hidden(ref_prop)
        val_shown = val_prop is not None and not sexpr.is_hidden(val_prop)

        fields = (lib_id, reference, value, footprint, dnp, position, unit)
        # Older files without a (dnp ...) flag mean "populated", same as an
        # explicit "no", so an upgrade must not make every symbol look changed.
        key = (lib_id, reference, value, footprint, dnp or "no", position, unit,
               ref_shown, val_shown)
        positions = positions + _symbol_text_positions(node)

        return ("Symbols", fields, key, positions)

    if head == "wire":
        start, end = _wire_endpoints(node)
        fields = (start, end)
        return ("Wires", fields, fields, positions)

    if head in SCHEMATIC_LABEL_TYPES:
        shape_node = sexpr.child(node, "shape")
        shape = sexpr.atom(shape_node, 0) if shape_node is not None else ""
        fields = (SCHEMATIC_LABEL_TYPES[head], sexpr.atom(node, 0), shape,
                  sexpr.values(node, "at", 2))
        return ("Labels", fields, (head,) + fields[1:], positions)

    if head == "text":
        fields = (sexpr.atom(node, 0), sexpr.values(node, "at", 2))
        # Hidden text is a real diff (it belongs in the table) but draws
        # nothing, so it must not feed the diff bbox.
        if sexpr.is_hidden(node):
            positions = []
        return ("Text", fields, fields, positions)

    if head in ("junction", "no_connect"):
        fields = (sexpr.values(node, "at", 2),)
        tab = "Junctions" if head == "junction" else "No Connects"
        return (tab, fields, fields, positions)

    if head == "circle":
        fields = (
            sexpr.values(node, "center", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
        )
        return ("Circles", fields, fields, positions)

    if head == "arc":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.values(node, "angle"),
            sexpr.width(node),
        )
        return ("Arcs", fields, fields, positions)

    if head == "rectangle":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
        )
        return ("Rectangles", fields, fields, positions)

    if head == "polyline":
        pts = sexpr.child(node, "pts")
        points = [part for part in pts[1:] if isinstance(part, list)] if pts is not None else []
        points_str = ", ".join(sexpr.point_values(part) for part in points)
        fields = (points_str, sexpr.width(node))
        return ("Polylines", fields, fields, positions)

    if head == "curve":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "ctrl1", 2),
            sexpr.values(node, "ctrl2", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
        )
        return ("Curves", fields, fields, positions)

    if head == "sheet":
        name = _node_property(node, "Sheetname") or _node_property(node, "Sheetfile")
        if name.endswith(".kicad_sch"):
            name = name[: -len(".kicad_sch")]
        fields = (name, sexpr.values(node, "at", 2), sexpr.values(node, "size", 2))
        return ("Subsheets", fields, fields, positions)

    return None


def _schematic_root(sch_path):
    with open(sch_path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    root = sexpr.parse(sexpr.tokenize(text))
    return root[0] if root else []


def _path_points(path_data):
    """Return the path's points (including curve control points)."""

    tokens = SVG_PATH_TOKEN_RE.findall(path_data)
    points = []
    command = None
    x = y = 0.0
    start_x = start_y = 0.0
    index = 0

    def read_values(start, count):
        values = []
        position = start
        for _ in range(count):
            if position >= len(tokens) or tokens[position].isalpha():
                return None, position
            try:
                values.append(float(tokens[position]))
            except ValueError:
                return None, position
            position += 1
        return values, position

    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
            if command in "Zz":
                x, y = start_x, start_y
                continue

        if command is None:
            break

        upper = command.upper()
        count = SVG_PATH_ARITY.get(upper)
        if not count:
            # Unknown or malformed command: skip one token to make progress.
            index += 1
            continue

        values, next_index = read_values(index, count)
        if values is None:
            index += 1
            continue
        index = next_index

        relative = command.islower()
        base_x, base_y = x, y

        if upper == "M":
            x = values[0] + (base_x if relative else 0.0)
            y = values[1] + (base_y if relative else 0.0)
            start_x, start_y = x, y
            points.append((x, y))
            # Extra coordinate pairs after moveto are implicit lineto.
            command = "l" if relative else "L"
        elif upper == "L":
            x = values[0] + (base_x if relative else 0.0)
            y = values[1] + (base_y if relative else 0.0)
            points.append((x, y))
        elif upper == "H":
            x = values[0] + (base_x if relative else 0.0)
            points.append((x, y))
        elif upper == "V":
            y = values[0] + (base_y if relative else 0.0)
            points.append((x, y))
        elif upper in ("C", "S", "Q", "T"):
            last_x, last_y = base_x, base_y
            for offset in range(0, count, 2):
                px = values[offset] + (base_x if relative else 0.0)
                py = values[offset + 1] + (base_y if relative else 0.0)
                points.append((px, py))
                last_x, last_y = px, py
            x, y = last_x, last_y
        elif upper == "A":
            # Include the arc endpoint; control arguments are not points.
            x = values[5] + (base_x if relative else 0.0)
            y = values[6] + (base_y if relative else 0.0)
            points.append((x, y))

    return points


def _path_bbox(path_data):
    points = _path_points(path_data)
    if not points:
        return None

    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _merge_bboxes(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _svg_geometry(svg_path):
    """Map each drawable SVG shape to its occurrence count and bounding box.

    Comparing these geometry counts between two revisions finds exactly the
    drawn shapes that changed, without depending on drawing-sheet text labels
    or where a custom sheet places its title block.
    """

    try:
        root = ET.parse(svg_path).getroot()
    except (OSError, ET.ParseError):
        return {}

    geometry = {}

    def add(key, bbox):
        if bbox is None:
            return
        count, existing = geometry.get(key, (0, None))
        geometry[key] = (count + 1, _merge_bboxes(existing, bbox))

    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        attrib = element.attrib

        if tag == "path":
            data = attrib.get("d", "")
            if not data.strip():
                continue
            key = ("path", " ".join(data.split()))
            add(key, _path_bbox(data))
        elif tag == "rect":
            try:
                x = float(attrib.get("x", "0"))
                y = float(attrib.get("y", "0"))
                width = float(attrib.get("width", "0"))
                height = float(attrib.get("height", "0"))
            except ValueError:
                continue
            key = (
                "rect", attrib.get("x", "0"), attrib.get("y", "0"),
                attrib.get("width", "0"), attrib.get("height", "0"),
                attrib.get("rx", ""), attrib.get("ry", ""),
            )
            add(key, (x, y, x + width, y + height))
        elif tag in ("circle", "ellipse"):
            try:
                cx = float(attrib.get("cx", "0"))
                cy = float(attrib.get("cy", "0"))
                rx = float(attrib.get("r", attrib.get("rx", "0")))
                ry = float(attrib.get("r", attrib.get("ry", "0")))
            except ValueError:
                continue
            key = (
                tag, attrib.get("cx", "0"), attrib.get("cy", "0"),
                attrib.get("r", attrib.get("rx", "0")),
                attrib.get("r", attrib.get("ry", "0")),
            )
            add(key, (cx - rx, cy - ry, cx + rx, cy + ry))
        elif tag == "line":
            try:
                x1 = float(attrib.get("x1", "0"))
                y1 = float(attrib.get("y1", "0"))
                x2 = float(attrib.get("x2", "0"))
                y2 = float(attrib.get("y2", "0"))
            except ValueError:
                continue
            key = (
                "line", attrib.get("x1", "0"), attrib.get("y1", "0"),
                attrib.get("x2", "0"), attrib.get("y2", "0"),
            )
            add(key, (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))
        elif tag in ("polyline", "polygon"):
            raw = attrib.get("points", "")
            tokens = SVG_PATH_TOKEN_RE.findall(raw)
            numbers = []
            try:
                numbers = [float(token) for token in tokens if not token.isalpha()]
            except ValueError:
                continue
            if len(numbers) < 2:
                continue
            xs = numbers[0::2]
            ys = numbers[1::2]
            key = (tag, " ".join(raw.split()))
            add(key, (min(xs), min(ys), max(xs), max(ys)))

    return geometry


def _svg_geometry_diff_bbox(svg_path1, svg_path2):
    """Bounding box of rendered shapes that differ between two revisions.

    This is part 2 of the schematic page bbox. It was introduced because
    drawing-sheet elements (title block fields, frame and paper) are drawn
    by KiCad and have no positions stored in the .kicad_sch file, so part 1
    (positions carried by parsed table items) cannot see a title-block-only
    change. Comparing the rendered SVG geometry finds those visible shapes
    without guessing a standard title block location or matching text labels,
    so custom drawing sheets work too.

    This is a whole-page visual diff, not a title-block-only match: any
    differing rendered shape contributes. Reading both SVGs costs only
    milliseconds per page, insignificant compared with revision extraction
    and SVG generation.
    """

    if not svg_path1 or not svg_path2:
        return None

    geometry1 = _svg_geometry(svg_path1)
    geometry2 = _svg_geometry(svg_path2)
    changed = None

    for key in set(geometry1) | set(geometry2):
        count1, bbox1 = geometry1.get(key, (0, None))
        count2, bbox2 = geometry2.get(key, (0, None))
        if count1 == count2:
            continue
        changed = _merge_bboxes(changed, bbox1)
        changed = _merge_bboxes(changed, bbox2)

    if changed is None:
        return None

    return {
        "x": changed[0],
        "y": changed[1],
        "width": changed[2] - changed[0],
        "height": changed[3] - changed[1],
    }


def _union_bboxes(bbox1, bbox2):
    """Union of the two schematic-page bbox estimates, ignoring either None.

    Part 1 is the bbox accumulated from positions carried by changed table
    items (see diff_tabs.render_diff_tabs()); part 2 is the whole-page
    rendered SVG geometry diff (see _svg_geometry_diff_bbox()). Either can be
    None (no SVG paths, unreadable SVG, or no positional table items).

    Unioning them is a safety net rather than a requirement: part 2 covers
    drawing-sheet changes with no .kicad_sch positions, while part 1 remains
    the fallback when SVG geometry is unavailable and guards against anything
    the SVG geometry comparison misses. Neither calculation has significant
    runtime impact compared with revision extraction and SVG generation.
    """

    if bbox1 is None:
        return bbox2
    if bbox2 is None:
        return bbox1

    x_min = min(bbox1["x"], bbox2["x"])
    y_min = min(bbox1["y"], bbox2["y"])
    x_max = max(bbox1["x"] + bbox1["width"], bbox2["x"] + bbox2["width"])
    y_max = max(bbox1["y"] + bbox1["height"], bbox2["y"] + bbox2["height"])

    return {
        "x": x_min,
        "y": y_min,
        "width": x_max - x_min,
        "height": y_max - y_min,
    }


def _title_block_items(sheet):
    """Return Title Block tab items for a sheet's title block and paper.

    Each field is a (label, value) row. Empty fields are skipped like empty
    board page-layout rows. Positions stay empty because the .kicad_sch file
    stores no coordinates for the drawing sheet; any visual change there is
    covered by the rendered-SVG geometry bbox in process_schematic_diff().
    """

    values = []
    title_block = sexpr.child(sheet, "title_block")

    if title_block is not None:
        for field, label in TITLE_BLOCK_FIELDS:
            node = sexpr.child(title_block, field)
            if node is not None:
                values.append((label, sexpr.atom(node, 0)))

        for child in title_block[1:]:
            if not (isinstance(child, list) and child and child[0] == "comment"):
                continue

            index = sexpr.atom(child, 0)
            label = "Comment {}".format(index) if index else "Comment"
            values.append((label, sexpr.atom(child, 1)))

    paper = sexpr.child(sheet, "paper")
    if paper is not None:
        values.append(("Paper", " ".join(sexpr.atoms(paper))))

    items = []
    for label, value in values:
        if not value:
            continue

        fields = (label, value)
        items.append(("Title Block", [], fields, fields, []))

    return items


def parse_schematic_items(sch_path):
    """Return schematic items for a .kicad_sch file.

    items is a list of (tab, layers, fields, key, positions) tuples in the same
    shape parse_board_items() returns (the layer list is empty for schematics),
    for every placed primitive that can appear in a schematic diff table, plus
    the per-sheet title block fields.
    ``positions`` is a list of (x, y) tuples used by the diff bbox.
    Only direct children of the sheet are collected, so the lib_symbols
    definitions and the sheet_instances metadata are skipped.
    """

    sheet = _schematic_root(sch_path)
    items = []

    for node in sheet[1:]:
        if isinstance(node, list) and node and node[0] in SCHEMATIC_ITEM_HEADS:
            found = _schematic_item(node)
            if found is not None:
                tab, fields, key, positions = found
                items.append((tab, [], fields, key, positions))

    items.extend(_title_block_items(sheet))

    return items


def parse_schematic_sheets(sch_path):
    """Return [(sheetname, sheetfile)] for each (sheet ...) in a .kicad_sch file.

    The sheetfile is the path to the sub-sheet file, relative to this file's
    directory, as written in the Sheetfile property.
    """

    sheet = _schematic_root(sch_path)
    sheets = []

    for node in sheet[1:]:
        if not (isinstance(node, list) and node and node[0] == "sheet"):
            continue

        sheets.append((
            _node_property(node, "Sheetname"),
            _node_property(node, "Sheetfile"),
        ))

    return sheets


def schematic_file_for_page(rev_dir, page_filename, svg_page_stem):
    """Map a schematic triptych page to the .kicad_sch file that drew it.

    We use kicad-cli to create the SVG's so have to subsequently match them
    to their sheet by the filename. They are currently named according to the
    sheet names, from the top sheet down to that sheet, joined by '-' (eg.
    "board-sub", "top-My Sub-Deep").
    
    rev_dir is one revision's output directory, page_filename the top-level
    sheet file name, and svg_page_stem is the plotted SVG's file name without
    the extension. Returns None when the page is not a sheet of this project
    or the file is not present in rev_dir.
    """

    top_path = os.path.join(rev_dir, page_filename)
    top_stem = os.path.splitext(page_filename)[0]

    if svg_page_stem == top_stem:
        return top_path if os.path.isfile(top_path) else None

    if not svg_page_stem.startswith(top_stem + "-"):
        return None

    remaining = svg_page_stem[len(top_stem) + 1:]
    current = top_path

    while remaining:
        if not os.path.isfile(current):
            return None

        sheets = parse_schematic_sheets(current)

        # Prefer an exact name match; otherwise the longest name that starts
        # the remaining path, so a sheet called "a" does not shadow one
        # called "a-b".
        sheet_file = None
        for name, file_name in sheets:
            if name and remaining == name:
                sheet_file = file_name
                remaining = ""
                break

        if sheet_file is None:
            best_name, best_file = None, None
            for name, file_name in sheets:
                if (
                    name
                    and remaining.startswith(name + "-")
                    and (best_name is None or len(name) > len(best_name))
                ):
                    best_name, best_file = name, file_name

            if best_file is None:
                return None

            sheet_file = best_file
            remaining = remaining[len(best_name) + 1:]

        current = os.path.normpath(os.path.join(os.path.dirname(current), sheet_file))

    return current if os.path.isfile(current) else None


def process_schematic_diff(items1, items2, svg_path1=None, svg_path2=None):
    """Render the tabbed diff tables for one schematic triptych page.

    items1/items2 come from parse_schematic_items() for the two revisions of
    the sheet that drew the page.

    Two different bboxes are calculated for the page and then unioned as a
    safety net:

    1. Table-item positions: render_diff_tabs() accumulates the positions of
       every changed/added/removed parsed primitive (wire endpoints, symbol
       fields, text, etc.).
    2. Rendered SVG geometry: _svg_geometry_diff_bbox() boxes the drawable
       SVG shapes that differ between the two exported SVGs. Part 2 was
       introduced because drawing-sheet elements (title block fields, frame
       and paper) have no positions in the .kicad_sch file, so part 1 alone
       returns None for a title-block-only change. It is a whole-page visual
       diff, not a title-block-specific match, covering custom drawing sheets
       and paper resizes too.

    Part 1 remains the fallback when SVG paths are absent or unreadable, and
    part 2 covers drawing-sheet and any other rendered changes; keeping both
    is cheap because neither bbox calculation has significant runtime impact
    compared with revision extraction and SVG generation.

    Returns (html, bbox). ``html`` is the tabbed tables markup. ``bbox`` is the
    union of both boxes above, as ``{x, y, width, height}`` in millimetres, or
    ``None`` when the sheet has no positional diff.
    """

    items1 = _strip_invisible_change_positions(items1, items2)
    items2 = _strip_invisible_change_positions(items2, items1)
    diff_html, bbox = render_diff_tabs(
        SCHEMATIC_DIFF_TABS, items1, items2, lambda item: True
    )
    # Part 1 is bbox; part 2 is the rendered SVG geometry diff.
    bbox = _union_bboxes(bbox, _svg_geometry_diff_bbox(svg_path1, svg_path2))

    return diff_html, bbox


def _symbol_visible_key(key):
    """The part of a symbol's diff key that is actually drawn on the sheet.

    key is (lib_id, reference, value, footprint, dnp, position, unit,
    ref_shown, val_shown). The library, position, unit and DNP marker always
    draw; Reference and Value text only when their "Show" flag is on; the
    Footprint assignment never draws. Two symbols with the same visible key
    look identical on the sheet, so whatever differs between them (a footprint
    assignment, a hidden field's text, ...) cannot be zoomed to.
    """

    lib_id, reference, value, _footprint, dnp, position, unit, ref_shown, val_shown = key

    return (
        lib_id, position, unit, dnp,
        reference if ref_shown else None,
        value if val_shown else None,
    )


def _strip_invisible_change_positions(items, other_items):
    """Drop bbox positions from symbols whose changes are all invisible.

    An invisible change (a footprint assignment, or a field whose "Show" flag
    is off) is a real diff and belongs in the Symbols table, but it draws
    nothing, so zooming to it would show the user nothing. Pairing each symbol
    with the other revision's symbol that has the same visible key tells us
    its changes are all invisible; those symbols keep their table row but
    contribute nothing to the diff bbox. If every change on the sheet is
    invisible, the bbox is None and the "Zoom to differences" button disables
    itself.
    """

    other_visible = Counter(
        _symbol_visible_key(item[3]) for item in other_items if item[0] == "Symbols"
    )

    stripped = []
    for item in items:
        if item[0] == "Symbols":
            visible_key = _symbol_visible_key(item[3])
            if other_visible[visible_key] > 0:
                other_visible[visible_key] -= 1
                item = (item[0], item[1], item[2], item[3], [])
        stripped.append(item)

    return stripped


def schematic_diff_warning(page_stem):
    """A visible note for a schematic page whose sheet file could not be resolved.

    Rendered above the (empty) diff tables so an unresolvable page does not
    look like 'nothing changed'.
    """

    return (
        "<div style='margin:8px;padding:8px;border:1px solid #b00;background:#3a1010;"
        "color:#f2d7d7;'>"
        "Schematic diff unavailable: no .kicad_sch file could be resolved for page "
        "'{stem}' in either revision, so the tables below are empty. Check the "
        "top sheet's Sheetname/Sheetfile references.".format(stem=html.escape(page_stem))
        + "</div>"
    )
