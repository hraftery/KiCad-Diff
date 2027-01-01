"""Parse .kicad_pcb files and render the per-layer diff tables.

Used by kidiff.py to build the tabbed tables at the bottom of board
triptych pages.
"""

import math

import sexpr

from diff_tabs import has_changes, render_diff_tabs

# Order is alphabetical, with connectivity items first, then graphical.
DIFF_TABS = [
    ("Modules", ("Component", "Reference", "Position")),
    ("Pads", ("Number", "Type", "Shape", "Coordinate", "Size", "Layers", "Ratio")),
    ("Segments", ("Start", "End", "Width", "Net")),
    ("Vias", ("Coordinate", "Size", "Drill", "Layers", "Net")),
    ("Zones", ("Net", "Net name", "Layers", "Outline", "Fill")),
    ("Arcs", ("Start", "End", "Angle", "Width")),
    ("Circles", ("Centre", "End", "Width")),
    ("Graphics", ("Start", "End", "Width", "Net")),
    ("Images", ("Position", "Scale", "Data")),
    ("Polygons", ("Points", "Width", "Net")),
    ("Text", ("Text", "Position")),
    ("Text (FP)", ("Reference", "Coordinate")),
]

DIFF_ITEM_HEADS = {
    "footprint", "module", "pad", "property", "fp_text", "gr_text", "via",
    "gr_line", "gr_arc", "fp_arc", "arc", "gr_circle", "fp_circle", "segment",
    "gr_rect", "gr_poly", "zone", "image",
}


def _layers(node):
    layer = sexpr.child(node, "layer")
    if layer is not None:
        name = sexpr.atom(layer, 0)
        return [name] if name else []

    layers = sexpr.child(node, "layers")
    if layers is not None:
        return sexpr.atoms(layers)

    return []


def _layer_matches(layers, canonical):
    if not canonical:
        return False

    suffix = canonical[canonical.find("."):] if "." in canonical else ""

    for layer in layers:
        if layer == canonical:
            return True
        if layer.startswith("*") and suffix and layer[1:] == suffix:
            return True

    return False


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


def _xy_points(node):
    """Every (x, y) tuple from ``(xy x y)`` nodes nested under ``node``."""

    if not isinstance(node, list):
        return []

    points = []

    if node and node[0] == "xy":
        point = _parse_point(" ".join(sexpr.atoms(node)))
        if point is not None:
            points.append(point)

    for part in node[1:]:
        if isinstance(part, list):
            points.extend(_xy_points(part))

    return points


def _zone_outline_points(node):
    """The authored polygon of a zone, excluding filled/fill geometry."""

    polygon = sexpr.child(node, "polygon")
    return _xy_points(polygon) if polygon is not None else []


def _points_text(points):
    """Compact 'x,y x,y ...' text for a polygon's point list."""

    return " ".join("{:g},{:g}".format(x, y) for x, y in points)


def _footprint_placement(node):
    """Return ``(x, y, angle)`` for a footprint/module node, or None.

    The angle is in degrees, as stored in the file. Footprint children (pads,
    texts, properties, fp_* graphics) are positioned relative to this anchor
    and rotated by this angle.
    """

    values = sexpr.values(node, "at", 3)

    if not values:
        return None

    parts = values.split()

    try:
        x = float(parts[0])
        y = float(parts[1])
    except (IndexError, ValueError):
        return None

    angle = 0.0

    if len(parts) >= 3:
        try:
            angle = float(parts[2])
        except ValueError:
            angle = 0.0

    return (x, y, angle)


def _apply_placement(point, placement):
    """Map a footprint-relative point into board coordinates.

    KiCad stores board Y downwards, and rotates footprint children with
    ``x' = x*cos + y*sin``, ``y' = -x*sin + y*cos`` (see RotatePoint), then
    translates by the footprint anchor.
    """

    if placement is None:
        return point

    px, py = point
    tx, ty, angle = placement

    if not angle:
        return (tx + px, ty + py)

    radians = math.radians(angle)
    cos_a = math.cos(radians)
    sin_a = math.sin(radians)

    return (tx + px * cos_a + py * sin_a, ty - px * sin_a + py * cos_a)


def _positions_of(node):
    """Return a list of (x, y) tuples describing where the node sits on the board.

    Used by the diff bbox to find the spatial extent of changed primitives.
    Positions are in millimetres, matching the SVG viewBox the plotters write.
    Returns an empty list when the node has no parseable position.
    """

    head = node[0] if node and isinstance(node[0], str) else ""

    if head in ("footprint", "module"):
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "pad":
        return _points_from([sexpr.values(node, "at", 2)])

    if head in ("property", "fp_text", "gr_text"):
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "via":
        return _points_from([sexpr.values(node, "at", 2)])

    if head == "gr_line":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head in ("gr_arc", "fp_arc", "arc"):
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "segment":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head in ("gr_circle", "fp_circle"):
        return _points_from([
            sexpr.values(node, "center", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "gr_rect":
        return _points_from([
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
        ])

    if head == "gr_poly":
        return _xy_points(node)

    if head == "zone":
        return _zone_outline_points(node)

    if head == "image":
        return _points_from([sexpr.values(node, "at", 2)])

    return []


def _board_item(node, placement=None):
    """Return (tab, layers, fields, key, positions) for a board primitive, or None.

    ``positions`` is a list of (x, y) tuples used by the diff bbox. Footprint
    children store their ``at``/``start``/``end`` coordinates relative to the
    footprint, so ``placement`` (the parent footprint's ``(x, y, angle)``) is
    applied to those positions to put them in board space. The displayed
    ``fields`` are left as written in the file.
    """

    if not node or not isinstance(node[0], str):
        return None

    head = node[0]
    layers = _layers(node)
    positions = [_apply_placement(point, placement) for point in _positions_of(node)]

    if head in ("footprint", "module"):
        reference = ""
        prop = sexpr.named_child(node, "property", "Reference")
        if prop is not None:
            reference = sexpr.atom(prop, 1)
        if not reference:
            fp_text = sexpr.named_child(node, "fp_text", "reference")
            if fp_text is not None:
                reference = sexpr.atom(fp_text, 1)

        position = sexpr.values(node, "at", 2)
        fields = (sexpr.atom(node, 0), reference, position)

        return ("Modules", layers, fields, fields, positions)

    if head == "pad":
        fields = (
            sexpr.atom(node, 0),
            sexpr.atom(node, 1),
            sexpr.atom(node, 2),
            sexpr.values(node, "at", 2),
            sexpr.values(node, "size"),
            sexpr.values(node, "layers"),
            sexpr.values(node, "roundrect_rratio"),
        )
        return ("Pads", layers, fields, fields, positions)

    if head == "property":
        name = sexpr.atom(node, 0)
        if name not in ("Reference", "Value"):
            return None
        fields = (sexpr.atom(node, 1), sexpr.values(node, "at", 2))
        # Hidden footprint text is a real diff (it belongs in the table) but
        # draws nothing, so it must not feed the diff bbox.
        if sexpr.is_hidden(node):
            positions = []
        return ("Text (FP)", layers, fields, fields, positions)

    if head == "fp_text":
        fields = (sexpr.atom(node, 1), sexpr.values(node, "at", 2))
        if sexpr.is_hidden(node):
            positions = []
        return ("Text (FP)", layers, fields, fields, positions)

    if head == "gr_text":
        fields = (sexpr.atom(node, 0), sexpr.values(node, "at", 2))
        if sexpr.is_hidden(node):
            positions = []
        return ("Text", layers, fields, fields, positions)

    if head == "via":
        fields = (
            sexpr.values(node, "at", 2),
            sexpr.values(node, "size"),
            sexpr.values(node, "drill"),
            sexpr.values(node, "layers"),
            sexpr.values(node, "net"),
        )
        return ("Vias", layers, fields, fields, positions)

    if head == "gr_line":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
            sexpr.values(node, "net"),
        )
        return ("Graphics", layers, fields, fields, positions)

    if head in ("gr_arc", "fp_arc", "arc"):
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.values(node, "angle"),
            sexpr.width(node),
        )
        return ("Arcs", layers, fields, fields, positions)

    if head == "segment":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.values(node, "width"),
            sexpr.values(node, "net"),
        )
        return ("Segments", layers, fields, fields, positions)

    if head in ("gr_circle", "fp_circle"):
        fields = (
            sexpr.values(node, "center", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
        )
        return ("Circles", layers, fields, fields, positions)

    if head == "gr_rect":
        fields = (
            sexpr.values(node, "start", 2),
            sexpr.values(node, "end", 2),
            sexpr.width(node),
            sexpr.values(node, "net"),
        )
        return ("Graphics", layers, fields, fields, positions)

    if head == "gr_poly":
        # A polygon's authored points are its identity, so the full list both
        # fills the "Points" cell and keys the comparison. uuid/tstamp churn
        # is ignored.
        points = _xy_points(node)
        points_text = _points_text(points)
        width = sexpr.width(node)
        net = sexpr.values(node, "net")
        fields = (points_text, width, net)
        key = (tuple(points), width, net)
        return ("Polygons", layers, fields, key, positions)

    if head == "zone":
        # Zone fills are regenerated on repour, so they are deliberately not
        # part of the key: the authored outline, net and fill flag describe
        # the zone. Filled polygons are not recorded as positions either;
        # they sit inside the outline that already feeds the diff bbox.
        outline = _zone_outline_points(node)
        net = sexpr.values(node, "net")
        net_name = sexpr.values(node, "net_name")
        fill = sexpr.values(node, "fill")
        fields = (
            net,
            net_name,
            ", ".join(layers),
            _points_text(outline),
            fill if fill else "no",
        )
        key = ("zone", net, net_name, tuple(layers), tuple(outline), fill)
        return ("Zones", layers, fields, key, positions)

    if head == "image":
        position = sexpr.values(node, "at", 2)
        scale = sexpr.values(node, "scale")
        data = sexpr.values(node, "data")
        # The embedded image data can be long; the cell reports its length
        # while the key keeps the data itself so a different picture is a diff.
        fields = (position, scale, "{} chars".format(len(data)))
        key = (position, scale, data)
        return ("Images", layers, fields, key, positions)

    return None


def _collect_items(node, items, placement=None):
    head = node[0] if node and isinstance(node[0], str) else ""

    found = _board_item(node, placement)
    if found is not None:
        items.append(found)

    # Footprints contain pads and text items, which are positioned relative to
    # the footprint. Pass the footprint's placement down so those positions can
    # be mapped into board coordinates for the diff bbox.
    child_placement = placement

    if head in ("footprint", "module"):
        child_placement = _footprint_placement(node)

    if head in ("footprint", "module") or head not in DIFF_ITEM_HEADS:
        for part in node[1:]:
            if isinstance(part, list):
                _collect_items(part, items, child_placement)


def parse_board_items(board_path):
    """Return (items, layer_names) for a .kicad_pcb file.

    items is a list of (tab, [layers], fields, key) tuples for every primitive
    that can appear in a triptych diff table. layer_names maps the numeric
    layer ID to the canonical name used inside the board file.
    """

    with open(board_path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    root = sexpr.parse(sexpr.tokenize(text))
    board = root[0] if root else []
    items = []
    layer_names = {}

    for node in board[1:]:
        if not isinstance(node, list):
            continue

        if node and node[0] == "layers":
            for entry in node[1:]:
                if isinstance(entry, list) and len(entry) >= 2:
                    try:
                        layer_names[int(entry[0])] = entry[1]
                    except (ValueError, TypeError):
                        pass

        _collect_items(node, items)

    return items, layer_names


PAGE_LAYOUT_LABELS = {
    "title": "Title",
    "date": "Date",
    "rev": "Revision",
    "company": "Company",
}


def parse_page_layout(board_path):
    """Return the drawing-sheet metadata of a .kicad_pcb file.

    Only fields that appear in the page title block, plus the paper size, are
    collected. These describe the drawing sheet rather than any plotted layer,
    so a change to them must not mark every layer tile as changed.
    """

    with open(board_path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    root = sexpr.parse(sexpr.tokenize(text))
    board = root[0] if root else []
    values = {}

    title_block = sexpr.child(board, "title_block")

    if title_block is not None:
        for field, label in PAGE_LAYOUT_LABELS.items():
            node = sexpr.child(title_block, field)
            if node is not None:
                values[label] = sexpr.atom(node, 0)

        for child in title_block[1:]:
            if not (isinstance(child, list) and child and child[0] == "comment"):
                continue

            index = sexpr.atom(child, 0)
            label = "Comment {}".format(index) if index else "Comment"
            values[label] = sexpr.atom(child, 1)

    paper = sexpr.child(board, "paper")

    if paper is not None:
        values["Paper"] = " ".join(sexpr.atoms(paper))

    return values


def stackup_thicknesses(board_path):
    """Return the declared thickness of every stackup layer, in file order.

    Silkscreen, paste and any other stackup layers without a ``thickness``
    child are skipped; copper, dielectric and solder-mask layers carry one.
    """

    with open(board_path, encoding="utf-8", errors="replace") as handle:
        text = handle.read()

    root = sexpr.parse(sexpr.tokenize(text))
    board = root[0] if root else []

    setup = sexpr.child(board, "setup")
    if setup is None:
        return []

    stackup = sexpr.child(setup, "stackup")
    if stackup is None:
        return []

    thicknesses = []

    for node in stackup[1:]:
        if not (isinstance(node, list) and node and node[0] == "layer"):
            continue

        thickness = sexpr.child(node, "thickness")
        value = sexpr.atom(thickness, 0) if thickness is not None else ""

        if value:
            thicknesses.append(value)

    return thicknesses


def microns(value):
    """Return a millimetre thickness as whole microns, rounded to nearest.

    Non-numeric values are returned unchanged so an odd stackup entry still
    shows instead of raising.
    """

    try:
        return str(int(round(float(value) * 1000)))
    except (TypeError, ValueError):
        return str(value)


def stackup_summary(board_path, total):
    """Return ``a | b | ...`` for a board's stackup thicknesses.

    Every thickness is shown in microns, rounded to the nearest micron.
    ``total`` is the board's overall thickness (the old "Thickness" value).
    Boards without a stackup still show the overall thickness.
    """

    layers = [microns(value) for value in stackup_thicknesses(board_path)]
    total = microns(total)

    if layers:
        return " | ".join(layers)
    
    return "\u2211 {}".format(total)


def page_layout_rows(board1_path, board2_path):
    """Return [(label, old_value, new_value)] for every page-layout field.

    Fields present in either revision are returned in file order; a field
    absent from one revision is shown as an empty string. Rows that are empty
    in both revisions are skipped. Geometry is deliberately excluded: layer
    changes are diffed per layer.
    """

    values1 = parse_page_layout(board1_path)
    values2 = parse_page_layout(board2_path)

    labels = list(values1)

    for label in values2:
        if label not in values1:
            labels.append(label)

    rows = []

    for label in labels:
        value1 = values1.get(label, "")
        value2 = values2.get(label, "")

        if not value1 and not value2:
            continue

        rows.append((label, value1, value2))

    return rows


def page_layout_diff(board1_path, board2_path):
    """Return the page-layout rows whose values differ between revisions."""

    return [
        row for row in page_layout_rows(board1_path, board2_path)
        if row[1] != row[2]
    ]


def layer_has_diff(items1, items2, canonical_layer):
    """True when process_diff() would render at least one entry for a layer."""

    return has_changes(
        DIFF_TABS, items1, items2,
        lambda item: _layer_matches(item[1], canonical_layer),
    )


def process_diff(items1, items2, canonical_layer):
    """Render the tabbed per-layer diff tables for one PCB layer triptych page.

    items1/items2 come from parse_board_items() for the two revisions.
    canonical_layer is the board-file layer name (e.g. "F.Cu"); only items on
    that layer appear in the tables.

    Returns (html, bbox). ``html`` is the tabbed tables markup. ``bbox`` is the
    union of positions of every changed/added/removed primitive on this layer,
    as ``{x, y, width, height}`` in millimetres, or ``None`` when the layer has
    no positional diff (the SVG viewBox is also in mm, so they line up).
    """

    return render_diff_tabs(
        DIFF_TABS, items1, items2,
        lambda item: _layer_matches(item[1], canonical_layer),
    )
