"""System test for the three-pane view sync on triptych pages.

Panning or zooming any pane (the big diff pane or either side-by-side pane)
must bring the other two to the same view: the same content centre and the
same zoom relative to each pane's content fit. The side panes are exactly half
the diff pane's aspect (50% x 300px vs 100% x 600px), so the shared
centre/zoom reproduces identical framing in all three.

Skipped without KiCad or Playwright.

See ``tests/conftest.py`` for the shared ``git_repo`` fixture and marks.
"""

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
    """A Playwright page that loads the real svg-pan-zoom; CDNs otherwise blocked."""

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
    """Collect uncaught JS exceptions raised by the page under test."""

    errors = []
    zoom_page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


# Evaluate, for each pane, where a fixed viewBox-millimetre point lands on
# screen, normalized by the pane's width. With three equal-aspect panes
# showing the same view, all three normalized positions are identical. The
# letterbox math here is written out independently of triptych.js (which it
# mirrors only in formula, like the other zoom tests do).
_NORMALIZED_VIEWS = """
async () => {
    const panes = [
        {pz: pan_zoom_diff, selector: '#svg-compo-diff image'},
        {pz: pan_zoom_hash1, selector: '#hash1_image image'},
        {pz: pan_zoom_hash2, selector: '#hash2_image image'},
    ];

    const views = [];

    for (const pane of panes) {
        const image = document.querySelector(pane.selector);
        const box = image.getBBox();
        const href = image.getAttribute('href') ||
            image.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
        const text = await (await fetch(
            new URL(href, window.location.href).href
        )).text();
        const m = /<svg\\b[^>]*?\\bviewBox="\\s*([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)[\\s,]+([-\\d.eE+]+)/.exec(text);
        const vb = {
            x: parseFloat(m[1]), y: parseFloat(m[2]),
            width: parseFloat(m[3]), height: parseFloat(m[4]),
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

        // The reference point is the centre of the viewBox.
        const px = mx + (0.5 * vb.width) * (w / vb.width);
        const py = my + (0.5 * vb.height) * (h / vb.height);

        const sizes = pane.pz.getSizes();
        const pan = pane.pz.getPan();
        const zoom = sizes.realZoom;

        views.push({
            nx: (pan.x + px * zoom) / sizes.width,
            ny: (pan.y + py * zoom) / sizes.height,
        });
    }

    return views;
}
"""


def _normalized_views(page):
    views = page.evaluate(_NORMALIZED_VIEWS)
    assert len(views) == 3
    return views


def _assert_views_match(views, context):
    diff, hash1, hash2 = views
    for name, view in (("hash1", hash1), ("hash2", hash2)):
        assert view["nx"] == pytest.approx(diff["nx"], abs=0.01), \
            "{} pane x mismatch {}: {!r}".format(name, context, views)
        assert view["ny"] == pytest.approx(diff["ny"], abs=0.01), \
            "{} pane y mismatch {}: {!r}".format(name, context, views)


def test_panes_share_the_same_view(git_repo, zoom_page, page_errors, tmp_path):
    """Zooming the diff pane or a side pane brings the other panes along."""

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, board_relpath, rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        zoom_page.goto(url)
        zoom_page.wait_for_load_state("load")

        hrefs = zoom_page.evaluate(
            "[...document.querySelectorAll('a[href$=\".html\"]')].map(a => a.getAttribute('href'))"
        )
        pcb_href = next(href for href in hrefs if "00-F" in href)
        zoom_page.goto(urllib.parse.urljoin(url, pcb_href))
        zoom_page.wait_for_load_state("load")

        zoom_page.wait_for_function(
            "typeof pan_zoom_diff !== 'undefined' && pan_zoom_diff !== null"
            " && typeof pan_zoom_hash1 !== 'undefined' && pan_zoom_hash1 !== null"
            " && typeof pan_zoom_hash2 !== 'undefined' && pan_zoom_hash2 !== null",
            timeout=15000,
        )
        # Wait for the initial fit (and its broadcast to all three panes —
        # each pane applies the sync independently, so waiting on one is not
        # enough before asserting on all of them).
        zoom_page.wait_for_function(
            "pan_zoom_diff.getSizes().realZoom !== 1", timeout=15000
        )
        zoom_page.wait_for_function(
            "pan_zoom_hash1.getSizes().realZoom !== 1", timeout=15000
        )
        zoom_page.wait_for_function(
            "pan_zoom_hash2.getSizes().realZoom !== 1", timeout=15000
        )

        # The initial fit must already have all three panes on the same view.
        _assert_views_match(_normalized_views(zoom_page), "after initial fit")

        # Zoom and pan the diff pane; the side panes must follow.
        zoom_page.evaluate("pan_zoom_diff.zoom(3); pan_zoom_diff.pan({x: -120, y: -80});")
        zoom_page.wait_for_function(
            "pan_zoom_hash1.getSizes().realZoom > 1.5", timeout=15000
        )
        zoom_page.wait_for_function(
            "pan_zoom_hash2.getSizes().realZoom > 1.5", timeout=15000
        )
        _assert_views_match(_normalized_views(zoom_page), "after diff-pane zoom")

        # Pan a side pane; the diff pane and the other side pane must follow.
        zoom_page.evaluate("pan_zoom_hash1.pan({x: 40, y: 60});")
        zoom_page.wait_for_function(
            "() => { const p = pan_zoom_diff.getPan(); return Math.abs(p.x - (-120)) > 1; }",
            timeout=15000,
        )
        # hash2 has the same geometry as hash1, so after the sync its pan
        # must equal hash1's.
        zoom_page.wait_for_function(
            "() => Math.abs(pan_zoom_hash2.getPan().x - pan_zoom_hash1.getPan().x) < 1",
            timeout=15000,
        )
        _assert_views_match(_normalized_views(zoom_page), "after side-pane pan")

        assert page_errors == [], page_errors
