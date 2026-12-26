"""System test for the triptych "Zoom to differences" (#diff-zoom-differences) button.

The button is wired up by ``kidiff`` against the per-page diff bounding box
that ``process_diff`` / ``process_schematic_diff`` compute. Running it must
pan/zoom the diff view to that box, which sits inside the layer image (so the
fit cannot be confused with "Zoom to Fit" against the whole page) and is
narrower than the whole board (so the fit cannot be confused with a no-op).

Skipped without KiCad or Playwright.

See ``tests/conftest.py`` for the shared ``git_repo`` fixture and marks.
"""

import glob
import json
import os
import urllib.parse

import pytest

import system_helpers as helpers
from conftest import SYSTEM_MARKS


playwright_api = pytest.importorskip(
    "playwright.sync_api",
    reason="playwright is not installed",
)


KICAD_CLI = helpers.find_kicad_cli()

pytestmark = SYSTEM_MARKS


@pytest.fixture
def zoom_page():
    """A Playwright page that loads the real svg-pan-zoom; CDNs otherwise blocked.

    svg-pan-zoom is the only dependency ``window.onload`` needs to build the
    pan/zoom view, so loading it from cache is enough.

    Falls back to a single-process browser when the normal launch fails, which
    is what restricted sandboxes (e.g. some CI runners) require.
    """

    library = helpers.load_svg_pan_zoom()

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception:
            browser = playwright.chromium.launch(
                args=["--no-sandbox", "--single-process"]
            )
        page = browser.new_page()

        def route_handler(route):
            url = route.request.url

            if url.startswith(("http://127.0.0.1", "http://localhost")):
                route.continue_()
            elif url.startswith(helpers.SVG_PAN_ZOOM_URL.rsplit("/", 1)[0]):
                route.fulfill(status=200, content_type="application/javascript", body=library)
            else:
                route.abort()

        page.route("**/*", route_handler)

        try:
            yield page
        finally:
            browser.close()


@pytest.fixture
def page_errors(zoom_page):
    """Collect uncaught JS exceptions raised by the page under test.

    The zoom buttons attach ``.catch()`` to the promise each fit function
    returns, so a fit function that forgets to return its promise throws a
    TypeError while still appearing to work (the fit itself is scheduled
    before the return). Asserting on this list is what catches that.
    """

    errors = []
    zoom_page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


def _pcb_layer_href(page):
    """Return the href of a PCB layer triptych page (the F_Cu layer)."""

    hrefs = page.evaluate(
        "[...document.querySelectorAll('a[href$=\".html\"]')].map(a => a.getAttribute('href'))"
    )

    for href in hrefs:
        if "00-F" in href:
            return href

    raise AssertionError("no PCB layer triptych page found: {}".format(hrefs))


def _schematic_href(page):
    """Return the href of the top schematic triptych page."""

    hrefs = page.evaluate(
        "[...document.querySelectorAll('a[href$=\".html\"]')].map(a => a.getAttribute('href'))"
    )

    for href in hrefs:
        if href.endswith("board.html"):
            return href

    raise AssertionError("no top schematic triptych page found: {}".format(hrefs))


def _diff_bounds_in_image_coords(page):
    """Return the diff bbox mapped into the triptych image-box coordinate space.

    ``realZoom`` converts image-box pixels to screen pixels, not millimetres,
    so the millimetre bbox has to go through the same letterbox mapping the
    browser applies to each layer SVG. Each revision's crop can differ (the
    plotter crops to its own content), so the two mapped rects are unioned.
    A zero height/width is kept: the fixture's change is a line.
    """

    return page.evaluate(
        """async () => {
            const images = document.querySelectorAll('#svg-compo-diff image');
            const bounds = [];

            for (const image of images) {
                const box = image.getBBox();
                const href = image.getAttribute('href') ||
                    image.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
                if (!href) continue;

                const text = await (await fetch(
                    new URL(href, window.location.href).href
                )).text();
                const m = /<svg\\b[^>]*?\\bviewBox="\\s*([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)/.exec(text);
                if (!m) continue;

                const vb = {
                    x: parseFloat(m[1]),
                    y: parseFloat(m[2]),
                    width: parseFloat(m[3]),
                    height: parseFloat(m[4]),
                };
                const aspect = vb.width / vb.height;
                let w = box.width;
                let h = w / aspect;
                if (h > box.height) {
                    h = box.height;
                    w = h * aspect;
                }
                const mx = box.x + (box.width - w) / 2;
                const my = box.y + (box.height - h) / 2;
                const sx = w / vb.width;
                const sy = h / vb.height;

                bounds.push({
                    x: mx + (diff_bbox.x - vb.x) * sx,
                    y: my + (diff_bbox.y - vb.y) * sy,
                    width: diff_bbox.width * sx,
                    height: diff_bbox.height * sy,
                });
            }

            if (!bounds.length) return null;

            let u = bounds[0];
            for (const b of bounds.slice(1)) {
                const x1 = Math.min(u.x, b.x);
                const y1 = Math.min(u.y, b.y);
                const x2 = Math.max(u.x + u.width, b.x + b.width);
                const y2 = Math.max(u.y + u.height, b.y + b.height);
                u = {x: x1, y: y1, width: x2 - x1, height: y2 - y1};
            }
            return u;
        }"""
    )


def _read_pan_zoom(page):
    return page.evaluate(
        """() => ({
            zoom: pan_zoom_diff.getZoom(),
            realZoom: pan_zoom_diff.getSizes().realZoom,
            pan: pan_zoom_diff.getPan(),
        })"""
    )


def _wait_for_zoom_change(page, previous_zoom):
    page.wait_for_function(
        "previous => Math.abs(pan_zoom_diff.getZoom() - previous) > 1e-6",
        arg=previous_zoom,
        timeout=15000,
    )


def test_diff_bbox_is_embedded_in_pcb_page(git_repo, tmp_path):
    """The diff bbox is exposed on PCB pages whose layer has positional diffs.

    The fixture's v1->v2 change extends an F.Cu gr_line's end from (40, 10)
    to (45, 10), so the F.Cu page's bbox must cover both endpoints. The bbox
    is in mm, matching the SVG viewBox; an F.Cu bbox in page coordinates is
    the test's only way to know the python side actually computed it.
    """

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, board_relpath, rev1, rev2, str(output_dir), port, KICAD_CLI):
        pages = glob.glob(os.path.join(str(output_dir), "web", "triptych", "*-00-F_Cu.html"))
        assert pages, "no F.Cu triptych page generated"
        with open(pages[0], encoding="utf-8") as handle:
            html = handle.read()

    assert "var diff_bbox = " in html, "diff_bbox JS variable missing"
    # The bbox sits somewhere between the variable declaration and the next line.
    bbox_line = [line for line in html.splitlines() if "var diff_bbox = " in line][0]
    payload = bbox_line.split("var diff_bbox = ", 1)[1].rstrip(";").strip()
    bbox = json.loads(payload)

    assert bbox is not None
    assert bbox["x"] == pytest.approx(10.0)
    assert bbox["y"] == pytest.approx(10.0)
    # width spans (10..45) = 35 mm; height collapses to 0 because both y == 10.
    assert bbox["width"] == pytest.approx(35.0)
    assert bbox["height"] == pytest.approx(0.0)


def test_diff_bbox_is_embedded_in_schematic_page(git_repo, tmp_path):
    """The diff bbox is exposed on schematic pages too.

    The fixture's top sheet has a wire (100..150, 100) that becomes
    (100..160, 100) in v2, so the top schematic page's bbox must span the
    union.
    """

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, os.path.dirname(board_relpath), rev1, rev2, str(output_dir), port, KICAD_CLI):
        path = os.path.join(str(output_dir), "web", "triptych", "board.html")
        assert os.path.exists(path), "no top schematic triptych page generated"
        with open(path, encoding="utf-8") as handle:
            html = handle.read()

    bbox_line = [line for line in html.splitlines() if "var diff_bbox = " in line][0]
    payload = bbox_line.split("var diff_bbox = ", 1)[1].rstrip(";").strip()
    bbox = json.loads(payload)

    assert bbox is not None
    assert bbox["x"] == pytest.approx(100.0)
    assert bbox["width"] == pytest.approx(60.0)


def test_zoom_to_differences_centers_on_changed_items(git_repo, zoom_page, page_errors, tmp_path):
    """Clicking "Zoom to differences" pans/zooms to the diff bbox.

    The button's effect has to differ from the initial "Zoom to Fit" view, so
    the test sets a deliberately wrong viewport first and asserts both pan and
    zoom move and that the view ends up looking at the diff bbox (which is a
    smaller, off-centre region of the layer).
    """

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, board_relpath, rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        zoom_page.goto(url)
        zoom_page.wait_for_load_state("load")

        pcb_href = _pcb_layer_href(zoom_page)
        zoom_page.goto(urllib.parse.urljoin(url, pcb_href))
        zoom_page.wait_for_load_state("load")

        zoom_page.wait_for_function(
            "typeof pan_zoom_diff !== 'undefined' && pan_zoom_diff !== null", timeout=15000
        )

        # Make sure the diff bbox is actually populated before clicking.
        zoom_page.wait_for_function("typeof diff_bbox === 'object' && diff_bbox !== null", timeout=15000)

        # Start from a deliberately wrong viewport so the button's effect is clear.
        zoom_page.evaluate("pan_zoom_diff.zoom(4); pan_zoom_diff.pan({x: -500, y: -500});")
        before = _read_pan_zoom(zoom_page)

        button = zoom_page.locator("#diff-zoom-differences")
        assert button.is_enabled()
        button.click()

        _wait_for_zoom_change(zoom_page, before["zoom"])

        after = _read_pan_zoom(zoom_page)

        # --- the viewport actually changed -------------------------------
        assert after["zoom"] != pytest.approx(before["zoom"]), "zoom did not change"
        assert (after["pan"]["x"], after["pan"]["y"]) != (before["pan"]["x"], before["pan"]["y"]), \
            "pan did not change"

        # --- the view is centred on the bbox ------------------------------
        # The bbox covers (10..45, 10..10) in millimetres. realZoom maps
        # image-box pixels to screen pixels, so first map the bbox into the
        # image box (both revisions' crops, unioned) and then apply the pan and
        # zoom. The centre of that strip must land at the viewport's centre.
        sizes = zoom_page.evaluate("pan_zoom_diff.getSizes()")
        bbox = _diff_bounds_in_image_coords(zoom_page)
        assert bbox is not None

        centre_x = after["pan"]["x"] + (bbox["x"] + bbox["width"] / 2) * after["realZoom"]
        centre_y = after["pan"]["y"] + (bbox["y"] + bbox["height"] / 2) * after["realZoom"]
        assert centre_x == pytest.approx(sizes["width"] / 2, abs=5.0)
        assert centre_y == pytest.approx(sizes["height"] / 2, abs=5.0)

        # Clicking must not raise: the handler attaches .catch() to the promise
        # fit_to_diff_bbox returns.
        assert page_errors == [], page_errors


def test_zoom_to_differences_falls_back_on_schematic_page(git_repo, zoom_page, page_errors, tmp_path):
    """On schematic pages the button zooms to the bbox (not the whole page).

    Schematic SVGs are not cropped, so "Zoom to Fit" shows the entire A4 page.
    The diff bbox only spans the small region around the moved wire, so the
    button must produce a tighter zoom than the initial fit.
    """

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, os.path.dirname(board_relpath), rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        zoom_page.goto(url)
        zoom_page.wait_for_load_state("load")

        sch_href = _schematic_href(zoom_page)
        zoom_page.goto(urllib.parse.urljoin(url, sch_href))
        zoom_page.wait_for_load_state("load")

        zoom_page.wait_for_function(
            "typeof pan_zoom_diff !== 'undefined' && pan_zoom_diff !== null", timeout=15000
        )

        zoom_page.wait_for_function("typeof diff_bbox === 'object' && diff_bbox !== null", timeout=15000)

        zoom_page.locator("#diff-zoom-differences").click()

        # The schematic SVG viewBox is the full page (~297 x 210 mm); the diff
        # bbox is ~60 x 0 mm. Zooming into the bbox must produce a larger
        # realZoom than the initial "Zoom to Fit" of the whole page, so this
        # comparison is the test for "the button actually used the bbox".
        zoom_page.wait_for_function(
            "() => pan_zoom_diff.getSizes().realZoom > 5",
            timeout=15000,
        )

        zoom = zoom_page.evaluate("pan_zoom_diff.getSizes().realZoom")
        assert zoom > 5, "zoom did not increase beyond the page-fit level"

        assert page_errors == [], page_errors
