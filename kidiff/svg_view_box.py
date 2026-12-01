"""Read and rewrite the root ``viewBox`` of an SVG file.

The PCB plotter crops each revision to its own content, so a layer whose
content grew between revisions ends up with a different ``viewBox``. The
triptych overlays the two revisions of one layer in a single image box, so
different viewBoxes make the same board render at different scales.

These helpers are kept free of wx and pcbnew so the CLI, the unit tests and
any future caller can normalise two SVGs to one shared viewBox.
"""

import fnmatch
import os
import re


ROOT_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.DOTALL)
VIEW_BOX_ATTR_RE = re.compile(r'\sviewBox="[^"]*"', re.DOTALL)
VIEW_BOX_RE = re.compile(
    r'\bviewBox="\s*([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)\s*"'
)


def read_view_box(svg_path):
    """Return ``(x, y, width, height)`` from the root viewBox, or None.

    Only the head of the file is read: the root tag (and its viewBox) is at the
    top, ahead of the drawing commands.
    """

    try:
        with open(svg_path, encoding="utf-8", errors="replace") as handle:
            head = handle.read(8192)
    except OSError:
        return None

    match = VIEW_BOX_RE.search(head)

    if not match:
        return None

    return tuple(float(match.group(i)) for i in range(1, 5))


def union_view_boxes(a, b):
    """Return the smallest ``(x, y, width, height)`` box covering both."""

    x1 = min(a[0], b[0])
    y1 = min(a[1], b[1])
    x2 = max(a[0] + a[2], b[0] + b[2])
    y2 = max(a[1] + a[3], b[1] + b[3])

    return (x1, y1, x2 - x1, y2 - y1)


def write_view_box(svg_path, view_box):
    """Rewrite an SVG's root viewBox, keeping every other root attribute.

    ``data-kidiff-view`` and the namespaces are preserved; only ``viewBox`` is
    replaced (and the physical width/height are left alone, since the plots do
    not set them).
    """

    with open(svg_path, encoding="utf-8") as handle:
        content = handle.read()

    match = ROOT_SVG_TAG_RE.search(content)

    if not match:
        return False

    root = VIEW_BOX_ATTR_RE.sub("", match.group(0))
    x, y, width, height = view_box
    new_root = root[:-1].rstrip() + ' viewBox="{:.5f} {:.5f} {:.5f} {:.5f}">'.format(
        x, y, width, height
    )

    content = content[:match.start()] + new_root + content[match.end():]

    with open(svg_path, "w", encoding="utf-8") as handle:
        handle.write(content)

    return True


def align_directories(dir1, dir2, pattern="*.svg"):
    """Give matching SVGs in two directories one shared (union) viewBox.

    Returns ``(aligned, skipped)``: the number of file pairs rewritten to a
    common box, and the number of pairs left alone (already equal, or a
    viewBox that could not be read).
    """

    if not os.path.isdir(dir1) or not os.path.isdir(dir2):
        return 0, 0

    names = set(fnmatch.filter(os.listdir(dir1), pattern))
    names &= set(fnmatch.filter(os.listdir(dir2), pattern))

    aligned = 0
    skipped = 0

    for name in sorted(names):
        path1 = os.path.join(dir1, name)
        path2 = os.path.join(dir2, name)
        box1 = read_view_box(path1)
        box2 = read_view_box(path2)

        if box1 is None or box2 is None or box1 == box2:
            skipped += 1
            continue

        union = union_view_boxes(box1, box2)
        write_view_box(path1, union)
        write_view_box(path2, union)
        aligned += 1

    return aligned, skipped
