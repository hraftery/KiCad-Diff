"""Render the tabbed diff tables shown at the bottom of a triptych page.

Shared by board_diff and schematic_diff. The tab structure, the item lists,
and which items appear on a page are all decided by the caller.

Items are (tab, layers, fields, key, positions) tuples. ``positions`` is a list
of (x, y) tuples used to compute the diff bounding box (returned alongside the
HTML so the triptych page can offer a "Zoom to differences" view).
"""

import html

from difflib import SequenceMatcher


# Number of entry rows shown per table before the rest is collapsed into a
# "x more entries not shown" row. Positions still feed the diff bbox from
# every entry, so "Zoom to differences" spans all changes even when the
# table only lists the first ones.
MAX_TABLE_ENTRIES = 30


def _entry_row(fields):
    """Render one escaped table row of field values."""

    return "<tr>" + "".join(
        "<td>{}</td>".format(html.escape(str(value))) for value in fields
    ) + "</tr>\n"


def _render_rows(rows, colspan, limit):
    """Render at most ``limit`` entry rows and count the hidden rest.

    When rows are dropped, a final row spanning ``colspan`` columns states
    how many entries are not shown. Returns (html, hidden_count).
    """

    hidden = len(rows) - limit

    if hidden <= 0:
        return "".join(rows), 0

    noun = "entry" if hidden == 1 else "entries"
    more_row = (
        "<tr><td colspan='{}' style='text-align: center'>"
        "{} more {} not shown</td></tr>\n"
    ).format(colspan, hidden, noun)

    return "".join(rows[:limit]) + more_row, hidden


def _bbox_of_points(points):
    """Union bounding box of an iterable of (x, y) tuples, or None if empty."""

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]

    if not xs:
        return None

    x_min = min(xs)
    x_max = max(xs)
    y_min = min(ys)
    y_max = max(ys)

    return {"x": x_min, "y": y_min, "width": x_max - x_min, "height": y_max - y_min}


def has_changes(tabs, items1, items2, match):
    """True when at least one tab has a changed, added or removed entry.

    Uses the same tab selection and key comparison as render_diff_tabs(), but
    stops at the first difference and builds no HTML. The main page uses this
    to decide whether a tile should be captioned as unchanged.
    """

    for label, _headers in tabs:
        keys1 = [item[3] for item in items1 if item[0] == label and match(item)]
        keys2 = [item[3] for item in items2 if item[0] == label and match(item)]

        if keys1 != keys2:
            return True

    return False


def render_diff_tabs(tabs, items1, items2, match):
    """Render the tabbed diff tables for one triptych page.

    Returns (html, bbox). ``html`` is the tabbed tables markup. ``bbox`` is the
    union bounding box of positions from every changed/added/removed item on
    the page (across all tabs), or ``None`` when nothing differs.
    """

    tsl = """
        <div class='responsive'>
            <div class = 'tbl'>
                <table style="border: 2px solid #555; width: 100%; height: 2px;">
    """

    tsr = """
        <div class='responsive'>
            <div class = 'tbr'>
                <table style="border: 2px solid #555; width: 100%; height: 2px;">
    """

    top1 = """
        <input name='tabbed' id='tabbed{tabn}' type='radio' {checked}/>
        <section>
            <h1>
                <label for='tabbed{tabn}'{label_class}>{label}</label>
            </h1>
            <div{content_class}>
                {content}
            </div>
        </section>
    """

    clearfix = """
        <div class='clearfix'></div>
    """

    checked = "checked='checked'"
    final = ""

    # Part 1 of the bbox: positions of every primitive that shows up in the
    # diff. Built tab-by-tab and then unioned at the end. For boards this is
    # the final bbox. For schematic pages, process_schematic_diff() later
    # unions this with part 2, which is a diff reverse engineered from the
    # rendered SVG geometry.
    # Part 2 was introduced because drawing-sheet elements have no positions
    # in the .kicad_sch file. Keeping both and unioning provides a safety
    # net. Neither bbox calculation has significant runtime, which is
    # dominated by revision extraction and SVG generation.
    bbox_points = []

    for tabn, (label, headers) in enumerate(tabs):
        matched1 = [
            item for item in items1
            if item[0] == label and match(item)
        ]
        matched2 = [
            item for item in items2
            if item[0] == label and match(item)
        ]

        keys1 = [item[3] for item in matched1]
        keys2 = [item[3] for item in matched2]
        fields1 = [item[2] for item in matched1]
        fields2 = [item[2] for item in matched2]
        positions1 = [item[4] for item in matched1]
        positions2 = [item[4] for item in matched2]

        # A tab with no changed entries (equal keys produce no rows) is
        # marked so an empty table does not look like a mistake, and is
        # styled as unchanged so the tabs with real changes stand out.
        unchanged = keys1 == keys2
        display_label = label + " (=)" if unchanged else label
        unchanged_class = " class='unchanged'" if unchanged else ""

        header = "<tr>" + "".join(
            "<th>{}</th>".format(html.escape(name)) for name in headers
        ) + "</tr>\n"
        tbL = header
        tbR = header

        # Rows are collected first so positions feed the bbox from every
        # entry; the rendering below caps what is shown per side.
        rows_left = []
        rows_right = []

        for tag, i1, i2, j1, j2 in SequenceMatcher(None, keys1, keys2).get_opcodes():
            if tag in ("delete", "replace"):
                for fields, positions in zip(fields1[i1:i2], positions1[i1:i2]):
                    rows_left.append(_entry_row(fields))
                    bbox_points.extend(positions)
            if tag in ("insert", "replace"):
                for fields, positions in zip(fields2[j1:j2], positions2[j1:j2]):
                    rows_right.append(_entry_row(fields))
                    bbox_points.extend(positions)

        colspan = len(headers)
        tbL += _render_rows(rows_left, colspan, MAX_TABLE_ENTRIES)[0]
        tbR += _render_rows(rows_right, colspan, MAX_TABLE_ENTRIES)[0]

        combined = (
            tsl + tbL + "</table></div></div>\n"
            + tsr + tbR + "</table></div></div>\n"
        )
        final += top1.format(
            tabn=tabn,
            content=combined,
            label=display_label,
            checked=checked,
            label_class=unchanged_class,
            content_class=unchanged_class,
        )
        checked = ""

    html_text = "<div class = 'tabbed'>" + final + "</div>" + clearfix
    return html_text, _bbox_of_points(bbox_points)
