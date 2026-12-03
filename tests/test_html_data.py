import re

import assets.html_data as html_data

def write_template(path, text):
    with open(path, "w") as file:
        file.write(text)


def _matrix_rows(template, filter_id):
    """The feColorMatrix values of a filter as rows of floats."""

    match = re.search(
        r'<filter id="%s">\s*<feColorMatrix[^>]*values="([^"]+)"' % filter_id,
        template,
        re.S,
    )
    assert match, "filter {} not found in the triptych template".format(filter_id)

    return [
        [float(value) for value in row.split()]
        for row in match.group(1).strip().split("\n")
    ]


def test_side_by_side_panes_use_the_diff_pane_colours():
    """The side-by-side panes tint with the overlay's two colours.

    The overlay (diff pane) tints hash1 cyan (f1) and hash2 red (f2, half
    alpha for stacking). The side-by-side panes are standalone images, so
    they reuse those colour mappings at full alpha: red on the left (hash1,
    f3) and cyan on the right (hash2, f4).
    """

    template = html_data.triptych_html
    f1 = _matrix_rows(template, "f1")
    f2 = _matrix_rows(template, "f2")
    f3 = _matrix_rows(template, "f3")
    f4 = _matrix_rows(template, "f4")

    # Colour rows match the overlay's; the alpha row keeps full opacity
    # (f2's .5 alpha is only for stacking the overlay).
    assert f3[:3] == f2[:3], (f3, f2)
    assert f3[3] == [0.0, 0.0, 0.0, 1.0, 0.0], f3[3]
    assert f4[:3] == f1[:3], (f4, f1)
    assert f4[3] == [0.0, 0.0, 0.0, 1.0, 0.0], f4[3]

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
