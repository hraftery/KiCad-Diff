"""Read drawable geometry from rendered SVGs and diff two revisions.

This is the SVG half of the schematic page bbox calculation: it finds the
rendered shapes that changed between two exported SVG revisions so
``schematic_diff.process_schematic_diff()`` can include drawing-sheet changes
(title block fields, frame, paper) that have no positions in the
``.kicad_sch`` file.

Kept free of wx and KiCad imports so the CLI and unit tests can use it
directly, like ``svg_view_box``.
"""

import re
import xml.etree.ElementTree as ET


PATH_TOKEN_RE = re.compile(
    r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?"
)
PATH_ARITY = {
    "M": 2, "L": 2, "H": 1, "V": 1, "C": 6,
    "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0,
}


def _path_points(path_data):
    """Return the path's points (including curve control points)."""

    tokens = PATH_TOKEN_RE.findall(path_data)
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
        count = PATH_ARITY.get(upper)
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


def path_bbox(path_data):
    """Return (x_min, y_min, x_max, y_max) for an SVG path, or None."""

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


def read_geometry(svg_path):
    """Map each drawable SVG shape to its occurrence count and bounding box.

    Returns a dict keyed by the shape's normalized geometry, with values
    ``(count, (x_min, y_min, x_max, y_max))``, or None when the file cannot be
    read or parsed as XML. Comparing these counts between two revisions finds
    the drawn shapes that changed without depending on drawing-sheet text
    labels or where a custom sheet places its title block.
    """

    try:
        root = ET.parse(svg_path).getroot()
    except (OSError, ET.ParseError):
        return None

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
            add(key, path_bbox(data))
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
            tokens = PATH_TOKEN_RE.findall(raw)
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


def geometry_diff_bbox(svg_path1, svg_path2):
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

    geometry1 = read_geometry(svg_path1)
    geometry2 = read_geometry(svg_path2)
    if geometry1 is None or geometry2 is None:
        return None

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
