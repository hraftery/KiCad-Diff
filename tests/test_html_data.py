import re

import assets.html_data as html_data

def write_template(path, text):
    with open(path, "w") as file:
        file.write(text)


def _matrix_rows(template, filter_id):
    """The feColorMatrix values of a filter as rows of floats."""

    match = re.search(
        r'<filter id="%s"[^>]*>\s*<feColorMatrix[^>]*values="([^"]+)"' % filter_id,
        template,
        re.S,
    )
    assert match, "filter {} not found in the triptych template".format(filter_id)

    return [
        [float(value) for value in row.split()]
        for row in match.group(1).strip().split("\n")
    ]


def _filter_tag(template, filter_id):
    """The opening <filter> tag of a filter, attributes included."""

    match = re.search(r'<filter id="%s"[^>]*>' % filter_id, template)
    assert match, "filter {} not found in the triptych template".format(filter_id)
    return match.group(0)


def _apply(rows, rgba):
    """Apply a 4x5 feColorMatrix to one premultiplied RGBA pixel."""

    out = []
    for row in rows:
        value = row[4]
        for channel, coefficient in enumerate(row[:4]):
            value += coefficient * rgba[channel]
        out.append(min(1.0, max(0.0, value)))
    return out


def _close(actual, expected, tol=1e-3):
    return all(abs(a - e) <= tol for a, e in zip(actual, expected))


def _paper_colour():
    """The body background from triptych.css, as an RGB tuple.

    The overlay matrices blend from this colour, so the CSS is the oracle
    for their offset-column constants (see the comment above f1 in
    kidiff/assets/triptych.html).
    """

    with open(html_data.script_path + "/triptych.css") as css:
        match = re.search(
            r"body\s*\{[^}]*?background-color:\s*#([0-9a-fA-F]{6})", css.read()
        )
    assert match, "body background colour not found in triptych.css"
    hex_value = match.group(1)
    return tuple(int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def test_overlay_matrices_average_symmetric_ink_tints():
    """The diff overlay is a 50/50 average of two opaque ink tints.

    f1/f2 map ink amount (A - (R+G+B)/3 on premultiplied values) to a
    blend from the page paper colour (the body background in
    triptych.css) to red / cyan, and f2 is stacked at half alpha. The
    symmetric mapping keeps unchanged areas neutral grey at every
    antialiasing coverage: the previous alpha-boost matrices turned
    every partially covered pixel red-shifted, which tinted whole
    hairline schematic pages. Opaque white shapes (pcbnew knockout
    fills) have zero ink and stay paper.
    """

    template = html_data.triptych_html
    f1 = _matrix_rows(template, "f1")
    f2 = _matrix_rows(template, "f2")
    paper = _paper_colour()

    # The paper constants in the offset columns are sRGB values; in the
    # linearRGB filter default they would mean a different colour.
    for filter_id in ("f1", "f2"):
        assert 'color-interpolation-filters="sRGB"' in _filter_tag(template, filter_id), \
            _filter_tag(template, filter_id)

    black = (0.0, 0.0, 0.0, 1.0)
    white = (1.0, 1.0, 1.0, 1.0)
    empty = (0.0, 0.0, 0.0, 0.0)

    # f1: black ink to red; empty or white to the opaque paper colour.
    assert _close(_apply(f1, black), [1.0, 0.0, 0.0, 1.0]), _apply(f1, black)
    assert _close(_apply(f1, white)[:3], paper), _apply(f1, white)
    assert _close(_apply(f1, empty)[:3], paper), _apply(f1, empty)
    assert f1[3] == [0.0, 0.0, 0.0, 0.0, 1.0], f1[3]

    # f2: black ink to cyan, same paper, a uniform half-alpha veil.
    assert _close(_apply(f2, black), [0.0, 1.0, 1.0, 0.5]), _apply(f2, black)
    assert _close(_apply(f2, white)[:3], paper), _apply(f2, white)
    assert _close(_apply(f2, empty)[:3], paper), _apply(f2, empty)
    assert f2[3] == [0.0, 0.0, 0.0, 0.0, 0.5], f2[3]

    # Unchanged black ink at partial coverage (antialiased hairlines)
    # must stay neutral: the 50/50 composite may not exceed the paper's
    # own chroma, and it fades to exactly the paper colour at zero
    # coverage. The old matrices were ~0.13/1.0 red-shifted here.
    for coverage in (0.25, 0.5, 0.75, 1.0):
        bottom = _apply(f1, (0.0, 0.0, 0.0, coverage))
        top = _apply(f2, (0.0, 0.0, 0.0, coverage))
        composited = [top[c] * 0.5 + bottom[c] * (1.0 - 0.5) for c in range(3)]
        tol = (max(paper) - min(paper)) * (1.0 - coverage) + 1e-3
        spread = max(composited) - min(composited)
        assert spread <= tol, (coverage, composited, spread, tol)


def test_side_by_side_panes_keep_alpha_boost_tints():
    """The side-by-side panes tint with plain alpha-boosted hues.

    Unlike the overlay matrices, the side-by-side panes are standalone
    images: each revision is tinted over the pane background at full
    alpha with no neutrality requirement, so they keep the simple
    alpha-boost mapping (hash1 red on the left, hash2 cyan on the
    right) whose paper stays transparent.
    """

    template = html_data.triptych_html
    f3 = _matrix_rows(template, "f3")
    f4 = _matrix_rows(template, "f4")

    # Alpha-boost hue tints: the hue channel gains the alpha, everything
    # else passes through, alpha is untouched (transparent paper).
    assert f3 == [
        [1.0, 0.0, 0.0, 1.0, 0.0],
        [0.0, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0, 0.0],
    ], f3
    assert f4 == [
        [1.0, 0.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0, 0.0],
    ], f4

    # The left image (hash1) is tinted red, the right one (hash2) cyan.
    left = re.search(r'hash1_image">(.*?)<image[^>]*filter="url\(#(\w+)\)"', template, re.S)
    right = re.search(r'hash2_image">(.*?)<image[^>]*filter="url\(#(\w+)\)"', template, re.S)
    assert left and left.group(2) == "f3", left
    assert right and right.group(2) == "f4", right

    # The side-by-side svgs must not carry layer_class: the style.css
    # per-layer filter chains would run after the feColorMatrix and
    # re-colourize the red/cyan result (grey for schematics, layer colours
    # for boards). The index tiles keep layer_class for their colours.
    assert not re.search(r'<svg id="svg-img[12]-id"[^>]*class=', template), \
        "side-by-side svgs must not carry a layer_class filter"


def test_reload_templates_rebinds_on_change(tmp_path):
    header_path = tmp_path / "index_header.html"
    write_template(header_path, "<p>first</p>")

    original = html_data.templates["index_header"]
    html_data.templates["index_header"] = str(header_path)
    html_data.template_stamps.pop("index_header", None)

    try:
        assert html_data.reload_templates() is True
        assert html_data.index_header == "<p>first</p>"

        # Nothing changed: no re-read, no rebound globals.
        assert html_data.reload_templates() is False

        write_template(header_path, "<p>second</p>")
        assert html_data.reload_templates() is True
        assert html_data.index_header == "<p>second</p>"
    finally:
        html_data.templates["index_header"] = original
        html_data.reload_templates(force=True)
