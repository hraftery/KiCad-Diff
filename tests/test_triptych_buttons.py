"""Browser test for the triptych control buttons' pressed state.

Bootstrap 4 paints its *hover* shade on ``:focus`` too, so a clicked
``.btn-dark`` stayed darker until focus moved elsewhere. ``triptych.css``
neutralises the hover/focus shades and leaves the darker one to ``:active``.
A disabled button (the "Zoom to differences" button on diff-less pages) must
also stay at the resting colour under the pointer instead of showing a hover
shade.

The page is built locally with the verbatim Bootstrap 4.4.1 ``.btn-dark``
rules (the version ``triptych.html`` links) so it runs without network access.

Marked slow: it needs Playwright/Chromium.
"""

import os

import pytest


playwright_api = pytest.importorskip(
    "playwright.sync_api",
    reason="playwright is not installed",
)


pytestmark = pytest.mark.slow

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
TRIPTYCH_CSS = os.path.join(REPO_ROOT, "kidiff", "assets", "triptych.css")

# Verbatim .btn-dark rules from bootstrap 4.4.1 (the triptych's stylesheet).
BOOTSTRAP_DARK_BUTTON = """
.btn-dark{color:#fff;background-color:#343a40;border-color:#343a40}
.btn-dark:hover{color:#fff;background-color:#23272b;border-color:#1d2124}
.btn-dark:focus,.btn-dark.focus{color:#fff;background-color:#23272b;border-color:#1d2124;box-shadow:0 0 0 .2rem rgba(82,88,93,.5)}
.btn-dark:not(:disabled):not(.disabled):active,.btn-dark:not(:disabled):not(.disabled).active{color:#fff;background-color:#1d2124;border-color:#171a1d}
.btn.disabled,.btn:disabled{opacity:.65;box-shadow:none}
"""

PAGE = """<!DOCTYPE html>
<html>
<head>
<link rel="stylesheet" href="bootstrap.css">
<link rel="stylesheet" href="triptych.css">
</head>
<body>
<button class="btn btn-dark" id="b">x</button>
<button class="btn btn-dark" id="d">x</button>
<button class="btn btn-dark" id="s" disabled>x</button>
</body>
</html>
"""

BASE = "rgb(52, 58, 64)"     # #343a40, resting .btn-dark
HOVER = "rgb(73, 80, 87)"    # #495057, lighter than resting
PRESSED = "rgb(29, 33, 36)"  # #1d2124, .btn-dark:active, darker than resting


@pytest.fixture
def button_page(tmp_path):
    (tmp_path / "bootstrap.css").write_text(BOOTSTRAP_DARK_BUTTON, encoding="utf-8")
    (tmp_path / "triptych.css").write_text(
        open(TRIPTYCH_CSS, encoding="utf-8").read(), encoding="utf-8"
    )
    page_path = tmp_path / "page.html"
    page_path.write_text(PAGE, encoding="utf-8")

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception:
            # Restricted sandboxes deny the Mach ports Chromium needs.
            browser = playwright.chromium.launch(args=["--no-sandbox", "--single-process"])

        page = browser.new_page()

        try:
            yield page, page_path.as_uri()
        finally:
            browser.close()


def _background(page):
    return page.evaluate(
        "() => getComputedStyle(document.getElementById('b')).backgroundColor"
    )


def _box_shadow(page):
    return page.evaluate(
        "() => getComputedStyle(document.getElementById('b')).boxShadow"
    )


def _channel_sum(colour):
    """Brightness proxy from a computed 'rgb(r, g, b)' string."""

    digits = [int(part) for part in colour.strip("rgb() ").split(",")]
    return sum(digits)


def test_button_darkens_only_while_pressed(button_page):
    """Hover highlights, pressing darkens, and nothing sticks after release."""

    page, url = button_page
    page.goto(url)

    resting = _background(page)

    box = page.locator("#b").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    hovered = _background(page)

    page.mouse.down()
    pressed = _background(page)

    page.mouse.up()
    released_over_button = _background(page)

    page.mouse.move(0, 0)
    after_leaving = _background(page)

    assert resting == BASE, resting
    assert hovered == HOVER, "hover must be its own (lighter) shade"
    assert pressed == PRESSED, "pressed button must look pressed"
    # After release the pointer is still on the button: it must fall back to
    # the hover shade, never to the pressed one.
    assert released_over_button == HOVER, released_over_button
    assert after_leaving == BASE, "button stayed dark after the pointer left"

    # The three states have to be distinguishable: only pressing darkens.
    assert _channel_sum(HOVER) > _channel_sum(BASE), (HOVER, BASE)
    assert _channel_sum(PRESSED) < _channel_sum(BASE), (PRESSED, BASE)

    # A mouse click must not leave a focus ring either ...
    assert page.evaluate("() => document.activeElement.id") == "b"
    assert _box_shadow(page) == "none"

    # ... but keyboard focus still has to be visible (reload for a clean
    # sequential-focus start; blur() leaves the starting point past the button).
    page.goto(url)
    page.keyboard.press("Tab")
    assert page.evaluate("() => document.activeElement.id") == "b"
    assert _box_shadow(page) != "none", "keyboard focus indicator is missing"


def test_disabled_button_stays_at_resting_colour(button_page):
    """A disabled button must not advertise interactivity under the pointer.

    triptych.js disables the "Zoom to differences" button on pages with no
    positional diff (giving it a title that explains why). Whatever an
    engine does with ``:hover`` on disabled controls, the button must sit at
    the resting colour while disabled and light up again once enabled.
    """

    page, url = button_page
    page.goto(url)

    # Hovering the (still enabled) button must show the hover shade. This
    # proves the page can display hover on this very button, so the
    # assertions below cannot pass vacuously.
    box = page.locator("#d").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert page.evaluate(
        "() => getComputedStyle(document.getElementById('d')).backgroundColor"
    ) == HOVER, "enabled button must show the hover shade"

    # Disabling it while the pointer sits on it (triptych.js does this at
    # load time) must drop it straight back to the resting colour, without
    # the pointer moving.
    page.evaluate("() => { document.getElementById('d').disabled = true; }")
    assert page.evaluate(
        "() => getComputedStyle(document.getElementById('d')).backgroundColor"
    ) == BASE, "disabled button must not show the hover shade"

    # And it must light up again when re-enabled (a 1px nudge re-arms the
    # hover chain, which engines may have dropped for the disabled control).
    page.evaluate("() => { document.getElementById('d').disabled = false; }")
    page.mouse.move(box["x"] + box["width"] / 2 + 1, box["y"] + box["height"] / 2)
    assert page.evaluate(
        "() => getComputedStyle(document.getElementById('d')).backgroundColor"
    ) == HOVER, "re-enabled button must show the hover shade again"

    # A button disabled from the start must also stay at the resting colour.
    box = page.locator("#s").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert page.evaluate(
        "() => getComputedStyle(document.getElementById('s')).backgroundColor"
    ) == BASE, "a button disabled from the start must not show the hover shade"
