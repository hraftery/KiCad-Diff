"""System test for wheel input on triptych panes.

Browsers do not say which device produced a ``wheel`` event, so
``install_wheel_input`` (in triptych.js) tells the three gestures apart
heuristically:

- trackpad pinch: ``ctrlKey`` wheel events (macOS and Windows),
- shift+scroll: an explicit zoom request, including deltas that browsers
  move onto the horizontal axis,
- mouse wheel notch: an integer pixel delta of >= 100 px, or deltas in
  lines/pages (``deltaMode`` 1/2), repeated or isolated,
- trackpad two-finger scroll and Magic Mouse swipe: small, often fractional
  pixel deltas, horizontal motion, or a rapid stream whose delta keeps
  changing as the gesture accelerates and decelerates.

Plain wheel events must pan the panes 1:1 when they look like a continuous
scroll and zoom at the cursor when they look like a notch or a pinch;
svg-pan-zoom's built-in handler would zoom on every event. Trusted
``page.mouse.wheel`` events carry notch-sized integer deltas, so they behave
like a mouse wheel; two-finger scroll is synthesized as small fractional
``WheelEvent``s, a fast Magic Mouse flick as a rapid stream of changing
integer deltas, and pinch as ``ctrlKey`` ones (real trackpad gestures cannot
be synthesized).

Skipped without KiCad or Playwright.

See ``tests/conftest.py`` for the shared ``git_repo`` fixture and marks.
"""

import time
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
def wheel_page():
    """A Playwright page that loads the real svg-pan-zoom; CDNs otherwise blocked.

    The viewport is taller than the generated page (600px diff pane plus the
    300px side-by-side row) so both panes are on screen and ``mouse.wheel``
    can target the side panes without the page scrolling.
    """

    library = helpers.load_svg_pan_zoom()

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception:
            browser = playwright.chromium.launch(
                args=["--no-sandbox", "--single-process"]
            )
        page = browser.new_page(viewport={"width": 1280, "height": 1000})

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
def page_errors(wheel_page):
    """Collect uncaught JS exceptions raised by the page under test."""

    errors = []
    wheel_page.on("pageerror", lambda exc: errors.append(str(exc)))
    return errors


_PANE_STATE = """
(id) => {
    const pz = {diff: pan_zoom_diff, hash1: pan_zoom_hash1, hash2: pan_zoom_hash2}[id];
    return {
        pan: pz.getPan(),
        realZoom: pz.getSizes().realZoom
    };
}
"""

# Dispatch a wheel event at the centre of the given pane's SVG. Real trackpad
# gestures cannot be synthesized, so two-finger scroll is faked with small
# fractional deltas, a mouse wheel notch with an integer delta >= 100, and
# pinch with ctrlKey set.
_SYNTH_WHEEL = """
(args) => {
    const svg = document.getElementById(args.id);
    const rect = svg.getBoundingClientRect();
    svg.dispatchEvent(new WheelEvent('wheel', {
        deltaX: args.deltaX,
        deltaY: args.deltaY,
        ctrlKey: args.ctrlKey || false,
        shiftKey: args.shiftKey || false,
        clientX: rect.x + rect.width / 2,
        clientY: rect.y + rect.height / 2,
        bubbles: true,
        cancelable: true
    }));
}
"""

# Dispatch a stream of wheel events without any Python round trips between
# them, so they stay inside the rapid-stream window. An optional busy wait
# reproduces a gesture tail that arrives just after the rapid window.
_SYNTH_WHEEL_STREAM = """
(args) => {
    const svg = document.getElementById(args.id);
    const rect = svg.getBoundingClientRect();
    const until = performance.now() + (args.wait_ms || 0);
    while (performance.now() < until) {}

    for (const event of args.events) {
        svg.dispatchEvent(new WheelEvent('wheel', {
            deltaX: event.deltaX,
            deltaY: event.deltaY,
            ctrlKey: event.ctrlKey || false,
            clientX: rect.x + rect.width / 2,
            clientY: rect.y + rect.height / 2,
            bubbles: true,
            cancelable: true
        }));
    }
}
"""


def _open_pcb_page(wheel_page, url):
    """Load a PCB triptych page and wait for the panes and the initial fit."""

    wheel_page.goto(url)
    wheel_page.wait_for_load_state("load")

    hrefs = wheel_page.evaluate(
        "[...document.querySelectorAll('a[href$=\".html\"]')].map(a => a.getAttribute('href'))"
    )
    pcb_href = next(href for href in hrefs if "00-F" in href)
    wheel_page.goto(urllib.parse.urljoin(url, pcb_href))
    wheel_page.wait_for_load_state("load")

    wheel_page.wait_for_function(
        "typeof pan_zoom_diff !== 'undefined' && pan_zoom_diff !== null"
        " && typeof pan_zoom_hash1 !== 'undefined' && pan_zoom_hash1 !== null"
        " && typeof pan_zoom_hash2 !== 'undefined' && pan_zoom_hash2 !== null",
        timeout=15000,
    )
    # Wait for the initial fit so the baseline pan/zoom is meaningful.
    wheel_page.wait_for_function(
        "pan_zoom_diff.getSizes().realZoom !== 1", timeout=15000
    )


def _pane_centre(wheel_page, element_id):
    rect = wheel_page.evaluate(
        "(id) => { const r = document.getElementById(id).getBoundingClientRect();"
        " return {x: r.x, y: r.y, width: r.width, height: r.height}; }",
        element_id,
    )
    return {
        "x": rect["x"] + rect["width"] / 2,
        "y": rect["y"] + rect["height"] / 2,
    }


def test_two_finger_scroll_pans_and_wheel_notch_and_pinch_zoom(
    git_repo, wheel_page, page_errors, tmp_path
):
    """Two-finger scroll and Magic Mouse flicks pan; notches and pinch zoom."""

    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, board_relpath, rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        _open_pcb_page(wheel_page, url)

        # --- diff pane: two-finger scroll (fractional deltas) pans 1:1 ------
        centre = _pane_centre(wheel_page, "svg-compo-diff")
        wheel_page.mouse.move(centre["x"], centre["y"])

        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-compo-diff", "deltaX": -2.5, "deltaY": 4.5, "ctrlKey": False
        })
        after = wheel_page.evaluate(_PANE_STATE, "diff")

        # The content must follow the fingers: pan moves by exactly the
        # pixel deltas, and the zoom must not change.
        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 4.5, abs=0.1)
        assert after["pan"]["x"] == pytest.approx(before["pan"]["x"] + 2.5, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "two-finger scroll changed the zoom"

        # --- integer delta below the notch threshold still pans ------------
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-compo-diff", "deltaX": 0, "deltaY": 53, "ctrlKey": False
        })
        after = wheel_page.evaluate(_PANE_STATE, "diff")

        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 53, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "a sub-notch integer delta changed the zoom"

        # --- Magic Mouse flick: rapid three-digit deltas still pan ---------
        # A fast Magic Mouse swipe ramps from small deltas through integers
        # past the notch threshold; the changing magnitude shows a continuous
        # device, not a quantized wheel.
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL_STREAM, {
            "id": "svg-compo-diff",
            "events": [
                {"deltaX": 0, "deltaY": 20},
                {"deltaX": 0, "deltaY": 60},
                {"deltaX": 0, "deltaY": 105},
                {"deltaX": 0, "deltaY": 70},
                {"deltaX": 0, "deltaY": 30},
            ],
        })
        after = wheel_page.evaluate(_PANE_STATE, "diff")

        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 285, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "a Magic Mouse flick changed the zoom"

        # --- flick tail after a short pause still pans ---------------------
        # Momentum events can arrive just after the rapid window; the gesture
        # stays a pan because the magnitude keeps changing.
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL_STREAM, {
            "id": "svg-compo-diff",
            "wait_ms": 50,
            "events": [{"deltaX": 0, "deltaY": 120}],
        })
        after = wheel_page.evaluate(_PANE_STATE, "diff")

        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 120, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "a Magic Mouse momentum tail changed the zoom"

        # --- diagonal three-digit swipe pans -------------------------------
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL_STREAM, {
            "id": "svg-compo-diff",
            "wait_ms": 120,
            "events": [{"deltaX": -5, "deltaY": 140}],
        })
        after = wheel_page.evaluate(_PANE_STATE, "diff")

        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 140, abs=0.1)
        assert after["pan"]["x"] == pytest.approx(before["pan"]["x"] + 5, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "a diagonal swipe changed the zoom"

        # --- diff pane: mouse wheel notch zooms ----------------------------
        # Let the pan gesture go idle so the next tick is a fresh notch
        # rather than the tail of the swipe above.
        time.sleep(0.25)

        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.mouse.wheel(0, 120)
        wheel_page.wait_for_function(
            "() => pan_zoom_diff.getSizes().realZoom < {}".format(before["realZoom"] * 0.97),
            timeout=15000,
        )

        # --- diff pane: pinch (ctrl+wheel) zooms, sync still follows -------
        # The pinch arrives right after the notch zoom above, and the zoom
        # delta maths rate-smooths consecutive events (steps shrink to a few
        # percent when they are <30ms apart), so assert a measurable change
        # rather than a minimum step size.
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        hash1_before = wheel_page.evaluate(_PANE_STATE, "hash1")["realZoom"]
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-compo-diff", "deltaX": 0, "deltaY": -120, "ctrlKey": True
        })
        wheel_page.wait_for_function(
            "() => Math.abs(pan_zoom_diff.getSizes().realZoom - {}) > {}".format(
                before["realZoom"], before["realZoom"] * 0.001
            ),
            timeout=15000,
        )
        # The zoom broadcast must still bring the side panes along: after the
        # panes were on the same view, zooming the diff pane by any factor
        # changes the side pane's realZoom too (its viewport is half the
        # size, so the absolute zoom differs — the change is what matters).
        wheel_page.wait_for_function(
            "() => Math.abs(pan_zoom_hash1.getSizes().realZoom - {}) > {}".format(
                hash1_before, hash1_before * 0.001
            ),
            timeout=15000,
        )

        # --- shift+scroll zooms even for small fractional deltas -----------
        # Without shift this event would be a two-finger pan.
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-compo-diff", "deltaX": 0, "deltaY": 4.5,
            "ctrlKey": False, "shiftKey": True
        })
        wheel_page.wait_for_function(
            "() => Math.abs(pan_zoom_diff.getSizes().realZoom - {}) > {}".format(
                before["realZoom"], before["realZoom"] * 0.001
            ),
            timeout=15000,
        )

        # --- shift+scroll can arrive on the horizontal axis ----------------
        # Browsers may swap the vertical wheel delta onto deltaX while shift
        # is held; the zoom branch still has to see the motion.
        before = wheel_page.evaluate(_PANE_STATE, "diff")
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-compo-diff", "deltaX": 120, "deltaY": 0,
            "ctrlKey": False, "shiftKey": True
        })
        wheel_page.wait_for_function(
            "() => Math.abs(pan_zoom_diff.getSizes().realZoom - {}) > {}".format(
                before["realZoom"], before["realZoom"] * 0.001
            ),
            timeout=15000,
        )

        # --- side pane: two-finger scroll pans, zoom untouched -------------
        centre = _pane_centre(wheel_page, "svg-img1-id")
        wheel_page.mouse.move(centre["x"], centre["y"])

        before = wheel_page.evaluate(_PANE_STATE, "hash1")
        wheel_page.evaluate(_SYNTH_WHEEL, {
            "id": "svg-img1-id", "deltaX": 0, "deltaY": 4.5, "ctrlKey": False
        })
        after = wheel_page.evaluate(_PANE_STATE, "hash1")

        assert after["pan"]["y"] == pytest.approx(before["pan"]["y"] - 4.5, abs=0.1)
        assert after["realZoom"] == pytest.approx(before["realZoom"]), \
            "two-finger scroll on a side pane changed the zoom"

        # --- side pane: mouse wheel notch zooms ----------------------------
        # The side pane has its own gesture state; wait out the pan above so
        # the notch is not swallowed as that gesture's tail.
        time.sleep(0.25)

        before = wheel_page.evaluate(_PANE_STATE, "hash1")
        wheel_page.mouse.wheel(0, 120)
        wheel_page.wait_for_function(
            "() => pan_zoom_hash1.getSizes().realZoom < {}".format(before["realZoom"] * 0.97),
            timeout=15000,
        )

        assert page_errors == [], page_errors
