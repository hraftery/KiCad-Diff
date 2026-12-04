"""System test for the triptych region rail.

The triptych pages show a fixed narrow column on the left with one labelled
segment per page region — Visual Diff (#compo-container), Before/After
(#sbs-container), Diff Table (.tabbed) — sized proportionally to the page
height each region occupies, plus a thumb that mirrors the on-screen window
(a scrollbar for the whole page). Clicking a segment smooth-scrolls to its
region. The rail hides on narrow viewports (media query in triptych.css)
where it would crowd the content.

Runs ``kidiff --live-assets`` against the fixture revisions and checks the
rail geometry against region positions measured independently in the page.

Skipped without KiCad or Playwright.

See ``tests/conftest.py`` for the shared ``git_repo`` fixture and marks.
"""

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
def rail_page():
    """A Playwright page that loads the real svg-pan-zoom; CDNs otherwise blocked.

    The viewport is wider than the rail's 540px breakpoint (so the rail
    shows) but shorter than the generated page (600px diff pane plus the
    300px side-by-side row plus tables) so the page actually scrolls —
    otherwise the thumb would rightly fill the whole rail and there would be
    nothing for it to indicate.
    """

    library = helpers.load_svg_pan_zoom()

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception:
            browser = playwright.chromium.launch(
                args=["--no-sandbox", "--single-process"]
            )
        page = browser.new_page(viewport={"width": 1280, "height": 700})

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
def page_errors(rail_page):
    """Collect uncaught JS exceptions raised by the page under test."""

    errors = []
    rail_page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


def _open_pcb_page(rail_page, url):
    """Load a PCB triptych page and wait for the panes and the initial fit."""

    rail_page.goto(url)
    rail_page.wait_for_load_state("load")

    hrefs = rail_page.evaluate(
        "[...document.querySelectorAll('a[href$=\".html\"]')].map(a => a.getAttribute('href'))"
    )
    pcb_href = next(href for href in hrefs if "00-F" in href)
    rail_page.goto(urllib.parse.urljoin(url, pcb_href))
    rail_page.wait_for_load_state("load")

    rail_page.wait_for_function(
        "typeof pan_zoom_diff !== 'undefined' && pan_zoom_diff !== null", timeout=15000
    )
    rail_page.wait_for_function(
        "pan_zoom_diff.getSizes().realZoom !== 1", timeout=15000
    )


# Measure the rail against the regions it should represent, in one evaluate:
# expected segment tops/heights derived from the regions' document offsets
# (an oracle independent of triptych.js) next to the rail's actual values.
_RAIL_GEOMETRY = """
() => {
    const rail = document.getElementById('region-rail');
    const segments = [...rail.querySelectorAll('.region-rail-segment')];
    const railH = rail.clientHeight;
    const regions = [
        document.getElementById('compo-container'),
        document.getElementById('sbs-container'),
        document.querySelector('.tabbed'),
    ];
    const pageH = document.documentElement.scrollHeight;

    // Region boundaries: page top, then each following region's top, then
    // the page bottom (gaps belong to the preceding region).
    const boundaries = [0,
        ...regions.slice(1).map(r => r.getBoundingClientRect().top + window.pageYOffset),
        pageH];

    const expected = [];
    for (let i = 0; i < segments.length; i++) {
        expected.push({
            top: boundaries[i] / pageH * railH,
            height: (boundaries[i + 1] - boundaries[i]) / pageH * railH
        });
    }

    const actual = segments.map(s => ({
        top: parseFloat(s.style.top),
        height: parseFloat(s.style.height),
        label: s.textContent
    }));

    const thumb = rail.querySelector('.region-rail-thumb');
    return {
        railH: railH,
        pageH: pageH,
        labels: segments.map(s => s.textContent),
        expected: expected,
        actual: actual,
        thumbTop: parseFloat(thumb.style.top),
        thumbHeight: parseFloat(thumb.style.height),
        scrollY: window.pageYOffset,
        viewportH: window.innerHeight
    };
}
"""


def _assert_geometry(geometry, tolerance=1.5):
    """Segments must divide the rail proportionally to the regions."""

    assert geometry["labels"] == ["Overlay", "Side-by-side", "Table"], \
        geometry["labels"]

    for i, (expected, actual) in enumerate(zip(geometry["expected"], geometry["actual"])):
        assert actual["top"] == pytest.approx(expected["top"], abs=tolerance), \
            "segment {} top: {} vs {}".format(i, actual, expected)
        assert actual["height"] == pytest.approx(expected["height"], abs=tolerance), \
            "segment {} height: {} vs {}".format(i, actual, expected)

    # Segments tile the rail without leaving holes (rounding may leave a
    # fraction of a pixel at the bottom).
    total = sum(s["height"] for s in geometry["actual"])
    assert total == pytest.approx(geometry["railH"], abs=len(geometry["actual"])), \
        "segments do not tile the rail: {}".format(geometry["actual"])


def test_region_rail_indicates_scroll_position(git_repo, rail_page, page_errors, tmp_path):
    """The rail labels the three regions and its thumb tracks scrolling."""

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, board_relpath, rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        _open_pcb_page(rail_page, url)

        rail = rail_page.locator("#region-rail")
        assert rail.is_visible(), "rail must show on a >=540px viewport"

        # The rail is centred in the gutter between the viewport edge and the
        # body. That symmetry now comes from stacked margins (the html margin
        # plus the body's left margin) and the rail's own offset and width, so
        # compare the rendered boxes rather than the body's computed margins.
        gaps = rail_page.evaluate(
            """() => {
                const rail = document.getElementById('region-rail')
                    .getBoundingClientRect();
                const body = document.body.getBoundingClientRect();
                return {
                    left: rail.left,
                    right: body.left - rail.right,
                };
            }"""
        )
        assert gaps["left"] == pytest.approx(gaps["right"], abs=0.5), gaps
        assert gaps["left"] > 0, gaps
        assert rail_page.evaluate(
            "() => document.getElementById('region-rail').offsetWidth"
        ) == 30, "the rail must be 30px wide"

        # At the top of the page the thumb starts at the rail top and is as
        # tall as the viewport is, as a fraction of the page.
        geometry = rail_page.evaluate(_RAIL_GEOMETRY)
        _assert_geometry(geometry)
        assert geometry["thumbTop"] == pytest.approx(0, abs=1.5), geometry
        assert geometry["thumbHeight"] == pytest.approx(
            geometry["viewportH"] / geometry["pageH"] * geometry["railH"], abs=1.5
        ), geometry

        # Scrolling towards the tables moves the thumb down proportionally.
        rail_page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        rail_page.wait_for_function(
            """() => {
                const rail = document.getElementById('region-rail');
                const thumb = rail.querySelector('.region-rail-thumb');
                const pageH = document.documentElement.scrollHeight;
                const expected = window.pageYOffset / pageH * rail.clientHeight;
                return Math.abs(parseFloat(thumb.style.top) - expected) < 1.5;
            }""",
            timeout=15000,
        )

        # Clicking the "Diff Table" segment scrolls towards the tables; the
        # browser clamps at the maximum scroll position when the region top
        # cannot reach the viewport top, so expect the clamped target.
        rail_page.click("#region-rail .region-rail-segment:nth-of-type(3)")
        rail_page.wait_for_function(
            """() => {
                const tables = document.querySelector('.tabbed');
                const target = tables.getBoundingClientRect().top + window.pageYOffset - 8;
                const maxScroll = document.documentElement.scrollHeight - window.innerHeight;
                const expected = Math.min(target, Math.max(maxScroll, 0));
                return Math.abs(window.pageYOffset - expected) < 5;
            }""",
            timeout=15000,
        )

        # The rail is visible from 540px and hides below that; it is the
        # same skinny width at every visible size.
        rail_page.set_viewport_size({"width": 700, "height": 900})
        rail_page.wait_for_function(
            "() => document.getElementById('region-rail').clientHeight > 0",
            timeout=15000,
        )
        assert rail_page.evaluate(
            "() => document.getElementById('region-rail').offsetWidth"
        ) == 30

        rail_page.set_viewport_size({"width": 500, "height": 900})
        rail_page.wait_for_function(
            "() => document.getElementById('region-rail').clientHeight === 0",
            timeout=15000,
        )
        assert rail_page.evaluate(
            "() => getComputedStyle(document.getElementById('region-rail')).display"
        ) == "none"

        rail_page.set_viewport_size({"width": 1280, "height": 700})
        rail_page.wait_for_function(
            "() => document.getElementById('region-rail').clientHeight > 0",
            timeout=15000,
        )
        assert rail_page.evaluate(
            "() => document.getElementById('region-rail').offsetWidth"
        ) == 30

        assert page_errors == [], page_errors
