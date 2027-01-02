"""Parse .kicad_sch files and render the per-sheet diff tables.

Used by kidiff.py to build the tabbed tables at the bottom of schematic
triptych pages.
"""

import html
import json
import os

from collections import Counter

import sexpr
import svg_geometry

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

# Tabs whose items are sheet drawings rather than connectivity or symbols.
SCHEMATIC_DRAWING_TABS = (
    "Arcs", "Circles", "Curves", "Polylines", "Rectangles", "Text",
)

# Title-block fields shown in the schematic configuration panel. The names
# are the .kicad_sch s-expression keys and the labels are the displayed rows.
SCHEMATIC_CONFIGURATION_FIELDS = (
    ("title", "Title"),
    ("date", "Date"),
    ("rev", "Revision"),
)

# KiCad prefixes references to files embedded in the project/schematic with
# this URI scheme; only the embedded file's name is meaningful in the summary.
EMBEDDED_FILE_PREFIX = "kicad-embed://"

# Keep drawing-sheet paths readable in the narrow summary column: at most the
# last few path segments, fitting within this many characters.
DRAWING_SHEET_PATH_MAX_LENGTH = 40
DRAWING_SHEET_PATH_MAX_SEGMENTS = 3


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


def _union_bboxes(bbox1, bbox2):
    """Union of the two schematic-page bbox estimates, ignoring either None.

    Part 1 is the bbox accumulated from positions carried by changed table
    items (see diff_tabs.render_diff_tabs()); part 2 is the whole-page
    rendered SVG geometry diff (see svg_geometry.geometry_diff_bbox()).
    Either can be None (no SVG paths, unreadable SVG, or no positional table
    items).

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


def schematic_sheet_files(top_path):
    """Return the top sheet and every sub-sheet reachable from it.

    The top sheet comes first; each sub-sheet follows its parent. Paths are
    normalised absolute paths, so a sub-sheet referenced more than once is
    counted once and a cycle cannot loop forever. A referenced sheet whose
    file is missing stays in the list: the reference still represents a sheet
    in the hierarchy even though its primitives cannot be read.
    """

    if not top_path or not os.path.isfile(top_path):
        return []

    root = os.path.normpath(os.path.abspath(top_path))
    seen = [root]
    seen_set = {root}
    pending = [root]

    while pending:
        current = pending.pop(0)

        if not os.path.isfile(current):
            continue

        for _name, sheet_file in parse_schematic_sheets(current):
            if not sheet_file:
                continue

            child = os.path.normpath(
                os.path.join(os.path.dirname(current), sheet_file)
            )

            if child in seen_set:
                continue

            seen_set.add(child)
            seen.append(child)
            pending.append(child)

    return seen


def schematic_graphical_stats(top_path):
    """Count schematic primitives across the hierarchy rooted at top_path.

    Returns symbol totals (with the do-not-populate subset), local/global/
    hierarchical label counts, sheet drawing counts and the number of sheets.
    """

    stats = {
        "symbols": 0,
        "dnp": 0,
        "labels_local": 0,
        "labels_global": 0,
        "labels_hierarchical": 0,
        "drawings": 0,
        "sheets": 0,
    }

    sheet_files = schematic_sheet_files(top_path)
    stats["sheets"] = len(sheet_files)

    label_keys = {
        "Local": "labels_local",
        "Global": "labels_global",
        "Hierarchical": "labels_hierarchical",
    }

    for sheet_path in sheet_files:
        if not os.path.isfile(sheet_path):
            continue

        for tab, _layers, fields, _key, _positions in parse_schematic_items(sheet_path):
            if tab == "Symbols":
                stats["symbols"] += 1
                if len(fields) > 4 and fields[4] == "yes":
                    stats["dnp"] += 1
            elif tab == "Labels":
                key = label_keys.get(fields[0]) if fields else None
                if key is not None:
                    stats[key] += 1
            elif tab in SCHEMATIC_DRAWING_TABS:
                stats["drawings"] += 1

    return stats


def parse_schematic_configuration(sch_path):
    """Return the top sheet's Title, Date, Revision and Paper values."""

    values = {
        "Title": "",
        "Date": "",
        "Revision": "",
        "Paper": "",
    }

    if not sch_path or not os.path.isfile(sch_path):
        return values

    sheet = _schematic_root(sch_path)
    title_block = sexpr.child(sheet, "title_block")

    if title_block is not None:
        for field, label in SCHEMATIC_CONFIGURATION_FIELDS:
            node = sexpr.child(title_block, field)
            if node is not None:
                values[label] = sexpr.atom(node, 0)

    paper = sexpr.child(sheet, "paper")
    if paper is not None:
        values["Paper"] = " ".join(sexpr.atoms(paper))

    return values


def shorten_path(value, max_length=DRAWING_SHEET_PATH_MAX_LENGTH,
                 max_segments=DRAWING_SHEET_PATH_MAX_SEGMENTS):
    """Abbreviate a long display path, keeping its trailing segments.

    Paths that already fit are returned unchanged. Otherwise keep as many of
    the last segments as fit within ``max_length`` and ``max_segments``,
    prefixing them with an ellipsis when leading segments were dropped. If the
    filename alone is too long, keep its trailing characters after an ellipsis.
    """

    if len(value) <= max_length:
        normalized = value.replace("\\", "/")
        segments = [part for part in normalized.split("/") if part]
        if len(segments) <= max_segments:
            return value

    normalized = value.replace("\\", "/")
    rooted = normalized.startswith("/")
    segments = [part for part in normalized.split("/") if part]

    if not segments:
        return value if len(value) <= max_length else value[:max_length]

    last = segments[-1]
    if len(last) > max_length - 1:
        return "\u2026" + last[-(max_length - 1):]

    if len(segments) == 1:
        return value

    chosen = [last]
    if len(chosen) < len(segments) and len(last) > max_length - 2:
        return "\u2026" + last[-(max_length - 1):]

    for segment in reversed(segments[:-1]):
        if len(chosen) >= max_segments:
            break

        candidate = "/".join([segment] + chosen)
        if len(chosen) + 1 == len(segments):
            candidate_result = ("/" if rooted else "") + candidate
        else:
            candidate_result = "\u2026/" + candidate

        if len(candidate_result) > max_length:
            break

        chosen.insert(0, segment)

    if len(chosen) < len(segments):
        return "\u2026/" + "/".join(chosen)

    return ("/" if rooted else "") + "/".join(chosen)


def parse_drawing_sheet(project_path):
    """Return the schematic drawing sheet named by a .kicad_pro file.

    KiCad stores a custom drawing-sheet reference under
    ``schematic.page_layout_descr_file``; an empty or missing value means the
    built-in default sheet. The row is shown even when no project file was
    extracted, so it reports "Default" rather than disappearing. Embedded
    drawing sheets use a ``kicad-embed://`` reference; its internal scheme
    prefix is stripped so the embedded file's name is shown. Long paths are
    reduced to their trailing segments so the summary stays readable.
    """

    if not project_path or not os.path.isfile(project_path):
        return "Default"

    try:
        with open(project_path, encoding="utf-8", errors="replace") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return "Default"

    schematic = data.get("schematic") if isinstance(data, dict) else None
    if not isinstance(schematic, dict):
        return "Default"

    value = schematic.get("page_layout_descr_file") or ""
    if not isinstance(value, str):
        return "Default"

    if value.startswith(EMBEDDED_FILE_PREFIX):
        value = value[len(EMBEDDED_FILE_PREFIX):]

    if not value:
        return "Default"

    return shorten_path(value)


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
    2. Rendered SVG geometry: svg_geometry.geometry_diff_bbox() boxes the
       drawable SVG shapes that differ between the two exported SVGs. Part 2
       was introduced because drawing-sheet elements (title block fields,
       frame and paper) have no positions in the .kicad_sch file, so part 1
       alone returns None for a title-block-only change. It is a whole-page
       visual diff, not a title-block-specific match, covering custom drawing
       sheets and paper resizes too.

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
    bbox = _union_bboxes(bbox, svg_geometry.geometry_diff_bbox(svg_path1, svg_path2))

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
