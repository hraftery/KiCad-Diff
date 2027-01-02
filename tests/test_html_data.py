import re

import assets.html_data as html_data

def write_template(path, text):
    with open(path, "w") as file:
        file.write(text)


def _matrix_rows(template, element_id):
    """The feColorMatrix values of a filter or matrix id, as rows of floats."""

    match = re.search(
        r'<filter id="%s"[^>]*>\s*<feColorMatrix[^>]*values="([^"]+)"' % element_id,
        template,
        re.S,
    )
    if not match:
        match = re.search(
            r'<feColorMatrix id="%s"[^>]*values="([^"]+)"' % element_id,
            template,
            re.S,
        )
    assert match, "matrix {} not found in the triptych template".format(element_id)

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
    for their offset-column constants (see the overlay comment in
    kidiff/assets/triptych.html).
    """

    with open(html_data.script_path + "/triptych.css") as css:
        match = re.search(
            r"body\s*\{[^}]*?background-color:\s*#([0-9a-fA-F]{6})", css.read()
        )
    assert match, "body background colour not found in triptych.css"
    hex_value = match.group(1)
    return tuple(int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _table_header_colour(selector):
    """Return a table header's RGB colour; its CSS alpha is separate."""

    with open(html_data.script_path + "/triptych.css") as css:
        match = re.search(
            r"{}\s*\{{[^}}]*?background:\s*#([0-9a-fA-F]{{6}})".format(selector),
            css.read(),
        )
    assert match, "{} background colour not found in triptych.css".format(selector)
    hex_value = match.group(1)
    return tuple(int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _sbs_background():
    """The side-by-side pane background, as an RGB tuple.

    It is set inline on #sbs-container in the template, so the template is
    the oracle for the SBS matrices' offset-column constant.
    """

    match = re.search(
        r'id="sbs-container"[^>]*?background-color:\s*#([0-9a-fA-F]{3,6})',
        html_data.triptych_html,
    )
    assert match, "sbs-container background colour not found in the template"
    hex_value = match.group(1)
    if len(hex_value) == 3:
        hex_value = "".join(channel * 2 for channel in hex_value)
    return tuple(int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _overlay_colour(matrix, ink1, ink2):
    """Apply the f-diff matrix to packed (ink1, ink2, shared) ink."""

    shared = min(ink1, ink2)
    return _apply(matrix, (ink1, ink2, shared, 1.0))


def test_overlay_keeps_grey_midpoint_at_header_extremes():
    """One-sided overlay ink uses the table-header hues; shared ink stays grey.

    The header hues are not complements, so averaging them shifts unchanged
    ink off neutral grey. The blend stack therefore encodes each revision's
    ink into a separate channel (red for revision 1, green for revision 2),
    and f-diff maps one-sided ink to the header hues and equal ink onto the
    paper-to-grey line (grey is 0.5, the previous midpoint).

    The encoding must not use per-image SVG filters inside the svg-pan-zoom
    viewport: WebKit and Firefox rasterise filtered elements before applying
    the zoom transform, making them blank or pixelated. f-diff therefore sits
    on the untransformed outer group, with a fixed user-space filter region,
    while the inner viewport carries only blend-mode colour layers.
    """

    template = html_data.triptych_html
    diff = _matrix_rows(template, "c-diff")
    paper = _paper_colour()
    red_header = _table_header_colour(r"\.tbl\s+th")
    cyan_header = _table_header_colour(r"\.tbr\s+th")
    grey = (0.5, 0.5, 0.5)

    diff_tag = _filter_tag(template, "f-diff")
    assert 'color-interpolation-filters="sRGB"' in diff_tag, diff_tag
    for attr in ('filterUnits="userSpaceOnUse"', 'x="0"', 'y="0"',
                 'width="100%"', 'height="100%"'):
        assert attr in diff_tag, (attr, diff_tag)
    assert 'filter="url(#f-diff)"' in template
    assert '<filter id="f1"' not in template
    assert '<filter id="f2"' not in template

    # The filtered group is outside the zoomed viewport, and the viewport
    # uses svg-pan-zoom's default selector so the library never reuses the
    # filtered group as the transform target.
    outer = template.split('filter="url(#f-diff)"', 1)[1]
    assert re.search(
        r'<g[^>]*filter="url\(#f-diff\)"[^>]*>\s*<g class="svg-pan-zoom_viewport">',
        template,
    ), outer[:300]
    viewport = template.split('<g class="svg-pan-zoom_viewport">', 1)[1]
    viewport = viewport.split('</svg>', 1)[0]
    assert 'filter=' not in viewport
    assert '<filter' not in viewport

    # Each revision turns its image into an opaque ink mask on its colour:
    #   red/green backdrop + image(multiply) -> backdrop * (1 - ink);
    #   same colour(difference)             -> (ink, 0, 0) / (0, ink, 0).
    # compo2's lighten blend then combines them to (ink1, ink2, 0).
    compo1 = re.search(r'<g id="compo1"[^>]*>(.*?)</g>', template, re.S)
    compo2 = re.search(r'<g id="compo2"[^>]*>(.*?)</g>', template, re.S)
    assert compo1 and compo2
    assert 'style="isolation: isolate"' in template
    assert 'style="isolation: isolate; mix-blend-mode: lighten"' in template
    for block, colour in ((compo1.group(1), "#FF0000"), (compo2.group(1), "#00FF00")):
        assert re.search(
            r'<rect[^>]*fill="%s"[^>]*/>\s*'
            r'<image[^>]*style="mix-blend-mode: multiply"[^>]*/>\s*'
            r'<rect[^>]*fill="%s"[^>]*style="mix-blend-mode: difference"[^>]*/>'
            % (colour, colour),
            block,
        ), block
        assert block.count("mix-blend-mode") == 2, block
        assert 'filter=' not in block, block

    # The matrix is the CSS colours, not a second copy of the constants:
    # (ink1, ink2, shared) -> paper + ink1*(red-paper) + ink2*(cyan-paper)
    # + shared*(grey-red-cyan+paper).
    expected = []
    for channel in range(3):
        shared_delta = grey[channel] - red_header[channel] - cyan_header[channel] + paper[channel]
        expected.append([
            red_header[channel] - paper[channel],
            cyan_header[channel] - paper[channel],
            shared_delta,
            0.0,
            paper[channel],
        ])
    expected.append([0.0, 0.0, 0.0, 0.0, 1.0])
    for actual_row, expected_row in zip(diff, expected):
        assert _close(actual_row, expected_row), (actual_row, expected_row)

    assert _close(_overlay_colour(diff, 1.0, 0.0)[:3], red_header)
    assert _close(_overlay_colour(diff, 0.0, 1.0)[:3], cyan_header)
    assert _close(_overlay_colour(diff, 0.0, 0.0)[:3], paper)

    # Equal ink, including partial hairline coverage, stays neutral grey.
    for coverage in (0.25, 0.5, 0.75, 1.0):
        colour = _overlay_colour(diff, coverage, coverage)[:3]
        neutral = [paper[c] + coverage * (grey[c] - paper[c]) for c in range(3)]
        assert _close(colour, neutral), (coverage, colour, neutral)
        spread = max(colour) - min(colour)
        tol = (max(paper) - min(paper)) * (1.0 - coverage) + 1e-3
        assert spread <= tol, (coverage, colour, spread, tol)


def test_overlay_boosts_subpixel_ink_to_header_colours():
    """Schematic hairlines reach full header strength at fit-to-page zoom.

    A 0.1524 mm schematic stroke is sub-pixel at fit-to-page zoom, so its
    antialiased coverage peaks around a third of a pixel. Without a boost
    the overlay only gets a third of the way from paper to the header hue
    (muted red/cyan, and near-paper grey for shared ink), unlike the
    full-coverage board plots. f-diff boosts both ink channels identically
    (clamped to 1) before packing them.
    """

    template = html_data.triptych_html
    diff = _matrix_rows(template, "c-diff")
    paper = _paper_colour()
    red_header = _table_header_colour(r"\.tbl\s+th")
    cyan_header = _table_header_colour(r"\.tbr\s+th")
    grey = (0.5, 0.5, 0.5)

    transfer = re.search(
        r'<feComponentTransfer in="SourceGraphic" result="boosted">(.*?)'
        r'</feComponentTransfer>',
        template,
        re.S,
    )
    assert transfer, "the overlay must boost SourceGraphic ink coverage"
    funcs = re.findall(
        r'<feFunc([RGB])\s+type="linear"\s+slope="([\d.]+)"\s+intercept="([\d.]+)"\s*/>',
        transfer.group(1),
    )
    assert [channel for channel, _, _ in funcs] == ["R", "G", "B"], funcs
    slopes = [float(slope) for _, slope, _ in funcs]
    intercepts = [float(intercept) for _, _, intercept in funcs]
    assert len(set(slopes)) == 1 and slopes[0] >= 4.0, slopes
    assert intercepts == [0.0, 0.0, 0.0], intercepts

    # No later primitive may read the unboosted source.
    assert template.count('in="SourceGraphic"') == 1
    assert '<feBlend in="boosted" in2="swapped"' in template
    assert '<feComposite in="boosted" in2="sharedb"' in template

    def boosted(coverage):
        return min(1.0, slopes[0] * coverage)

    # Hairline coverage down to a quarter pixel saturates the boost.
    assert boosted(0.25) == 1.0
    assert _close(_overlay_colour(diff, boosted(0.34), 0.0)[:3], red_header)
    assert _close(_overlay_colour(diff, 0.0, boosted(0.34))[:3], cyan_header)
    assert _close(
        _overlay_colour(diff, boosted(0.34), boosted(0.34))[:3], grey
    )
    # Full-coverage ink is unchanged by the clamp.
    assert _close(_overlay_colour(diff, boosted(1.0), 0.0)[:3], red_header)


def test_index_summary_table_uses_the_diff_table_colours():
    """The index's top table paints revision 1 with the triptych's left colour.

    The triptych diff table puts revision 1 on the left (.tbl, red) and
    revision 2 on the right (.tbr, cyan), so the index summary table must not
    swap them: a revision keeps one colour across the report. The cyan side
    also needs the dark text the triptych header uses, or the light grey
    would sit unreadably on it.
    """

    # Every summary value cell is tagged with its revision's class: fields
    # 1 -> red, fields 2 -> green (the cyan pair).
    cells = re.findall(
        r'<td class="([^"]+)">\{(\w+)\}</td>', html_data.index_header
    )
    assert len(cells) == 16, cells

    for class_name, field in cells:
        expected = "red" if field.endswith("1") else "green"
        assert class_name == expected, (field, class_name)

    def rule(path, selector, prop):
        with open(html_data.script_path + "/" + path) as css:
            match = re.search(
                r"{}\s*\{{[^}}]*?{}:\s*([^;]+);".format(selector, prop), css.read()
            )
        assert match, (path, selector, prop)
        return match.group(1).strip().lower()

    # The summary colours are the diff table's header colours.
    assert rule("style.css", r"\.red", "background") == rule(
        "triptych.css", r"\.tbl\s+th", "background"
    )
    assert rule("style.css", r"\.green", "background") == rule(
        "triptych.css", r"\.tbr\s+th", "background"
    )
    assert rule("style.css", r"\.green", "color") == rule(
        "triptych.css", r"\.tbr\s+th", "color"
    )


def test_index_templates_and_css_style_unchanged_items():
    """Equal rows and tiles are marked and muted relative to changed ones."""

    assert 'class="gallery{gallery_class}"' in html_data.index_gallery_item
    for placeholder in (
        "version_row_class",
        "date_row_class",
        "time_row_class",
        "modules_row_class",
        "drawings_row_class",
        "nets_row_class",
        "tracks_row_class",
        "zones_row_class",
    ):
        assert "{%s}" % placeholder in html_data.index_header, placeholder

    with open(html_data.script_path + "/style.css") as css:
        style = css.read()
    with open(html_data.script_path + "/triptych.css") as css:
        triptych = css.read()

    assert ".gallery.unchanged img" in style
    assert "tr.unchanged td.red" in style
    assert "tr.unchanged td.green" in style
    assert ".tabbed>section>h1>label.unchanged" in triptych
    assert ".tabbed>section>div.unchanged" in triptych


def test_side_by_side_panes_use_header_coloured_ink_filters():
    """The side-by-side panes recolour ink with the header colours.

    Each pane runs the plotted SVG through its own feColorMatrix that writes
    bg + ink*(header - bg), with ink = A - (R+G+B)/3. Black ink therefore
    lands on the red/cyan table-header colours, and every zero-ink pixel —
    white knockouts (via drills) and the transparent page alike — lands on
    the pane background. An invert-based CSS filter cannot do that: it maps
    white onto a colour too, so a via's drill would be tinted instead of
    becoming a hole.
    """

    template = html_data.triptych_html
    left = re.search(r'<svg id="svg-img1-id"[^>]*>', template)
    right = re.search(r'<svg id="svg-img2-id"[^>]*>', template)
    assert left and 'filter="url(#sbs-rev1)"' in left.group(0), left
    assert right and 'filter="url(#sbs-rev2)"' in right.group(0), right
    assert "layer_class" not in left.group(0)
    assert "layer_class" not in right.group(0)
    # The images sit directly under the filtered root SVG; svg-pan-zoom adds
    # the transform group inside it, leaving the filter fixed.
    assert '<svg id="hash1_image"' not in template
    assert '<svg id="hash2_image"' not in template

    background = _sbs_background()
    black = (0.0, 0.0, 0.0, 1.0)
    white = (1.0, 1.0, 1.0, 1.0)
    transparent = (0.0, 0.0, 0.0, 0.0)

    cases = (
        ("sbs-rev1", _table_header_colour(r"\.tbl\s+th")),
        ("sbs-rev2", _table_header_colour(r"\.tbr\s+th")),
    )
    for filter_id, header in cases:
        assert 'color-interpolation-filters="sRGB"' in _filter_tag(template, filter_id), \
            _filter_tag(template, filter_id)
        rows = _matrix_rows(template, filter_id)
        assert rows[3] == [0.0, 0.0, 0.0, 1.0, 0.0], rows[3]
        assert _close(_apply(rows, black)[:3], header), _apply(rows, black)
        assert _close(_apply(rows, white)[:3], background), _apply(rows, white)
        assert _close(_apply(rows, transparent)[:3], background), _apply(rows, transparent)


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
