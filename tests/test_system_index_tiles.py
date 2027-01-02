"""System test for the main page gallery tile count.

Each file included in the diff gets one tile (one gallery item) on
``web/index.html``. The number of tiles must match the number of generated
triptych pages, which in turn matches the plotted layer/schematic SVGs for the
first revision.

Runs ``kidiff --live-assets`` against the fixture revisions. Skipped without
KiCad or Playwright.

See ``tests/conftest.py`` for the shared ``git_repo`` fixture and marks.
"""

import glob
import os
import re

import pytest

import schematic_diff
import system_helpers as helpers
from conftest import SYSTEM_MARKS


playwright_api = pytest.importorskip(
    "playwright.sync_api",
    reason="playwright is not installed",
)


KICAD_CLI = helpers.find_kicad_cli()

pytestmark = SYSTEM_MARKS


@pytest.fixture
def browser_page():
    """A minimal Playwright page; external CDN requests are blocked.

    Falls back to a single-process browser when the normal launch fails,
    which is what restricted sandboxes (e.g. some CI runners) require.
    """

    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception:
            browser = playwright.chromium.launch(
                args=["--no-sandbox", "--single-process"]
            )
        page = browser.new_page()

        def route_handler(route):
            if route.request.url.startswith(("http://127.0.0.1", "http://localhost")):
                route.continue_()
            else:
                route.abort()

        page.route("**/*", route_handler)

        try:
            yield page
        finally:
            browser.close()


def expected_tile_count(output_dir, rev_dir):
    """Count the diff files that should each become a tile.

    Tiles are built from the first revision's plots only: kidiff writes PCB
    layers as ``<project>-NN-<layer>.svg`` and schematics as ``<project>.svg`` /
    ``<project>-<name>.svg``, one tile per file.
    """

    rev_path = os.path.join(str(output_dir), rev_dir)

    board_svgs = glob.glob(os.path.join(rev_path, "pcb", "board-[0-9][0-9]-*.svg"))
    schematic_svgs = glob.glob(os.path.join(rev_path, "sch", "board*.svg"))

    assert board_svgs, "fixture should plot at least one PCB layer"

    return len(board_svgs) + len(schematic_svgs)


def _tile_captions(browser_page, tile_count):
    """Return the caption of every tile on the rendered index page."""

    return [
        browser_page.locator("div.gallery").nth(i).locator(".desc").inner_text().strip()
        for i in range(tile_count)
    ]


def _assert_captions_match_tile_diffs(
    browser_page, output_dir, rev1, rev2, board_relpath, tile_count, hrefs
):
    """PCB captions follow the layer diff; schematic captions follow the sheet.

    The fixture changes an F.Cu line and adds an F.SilkS circle, so only those
    two PCB tiles should lose the " (=)" marker. Schematic tiles keep the
    source-file comparison because each plotted page is a separate sheet.
    """

    filecmp = pytest.importorskip("filecmp")
    board_filename = os.path.basename(board_relpath)
    page_filename = board_filename.replace(".kicad_pcb", ".kicad_sch")

    rev1_dir = os.path.join(str(output_dir), rev1)
    rev2_dir = os.path.join(str(output_dir), rev2)

    # KiCad layer ids 0 and 5: the fixture moves an F.Cu line and adds an
    # F.SilkS circle. Use the ids because the plotted layer name varies with
    # the KiCad version (F.SilkS vs F.Silkscreen).
    changed_layer_ids = {"00", "05"}

    def source_path(rev_dir, triptych_stem):
        return schematic_diff.schematic_file_for_page(
            rev_dir, page_filename, triptych_stem
        )

    def files_equal(a, b):
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        return filecmp.cmp(a, b, shallow=False)

    captions = _tile_captions(browser_page, tile_count)
    pcb_captions = []

    mismatches = []
    for caption, href in zip(captions, hrefs):
        stem = os.path.splitext(os.path.basename(href))[0]
        pcb_match = re.match(r"^board-(\d{2})-", stem)

        if pcb_match:
            pcb_captions.append(caption)
            identical = pcb_match.group(1) not in changed_layer_ids
        else:
            identical = files_equal(
                source_path(rev1_dir, stem), source_path(rev2_dir, stem)
            )

        if (caption.endswith(" (=)")) != identical:
            mismatches.append((stem, caption, identical))

    assert not mismatches, mismatches

    # The old whole-file check marked every PCB tile as changed whenever any
    # layer changed. Both states must now occur on the same board.
    assert any(caption.endswith(" (=)") for caption in pcb_captions), pcb_captions
    assert any(not caption.endswith(" (=)") for caption in pcb_captions), pcb_captions


def test_index_tile_count_matches_diff_files(git_repo, browser_page, tmp_path):
    repo, board_relpath, rev1, rev2 = git_repo
    output_dir = tmp_path / "out"
    port = helpers.free_port()

    with helpers.run_kidiff(repo, os.path.dirname(board_relpath), rev1, rev2, str(output_dir), port, KICAD_CLI) as url:
        browser_page.goto(url)
        browser_page.wait_for_load_state("load")

        # One .gallery per tile, per index_gallery_item.html.
        tiles = browser_page.locator("div.gallery")
        tile_count = tiles.count()

        triptych_pages = glob.glob(os.path.join(str(output_dir), "web", "triptych", "*.html"))
        expected = expected_tile_count(output_dir, rev1)

        assert expected >= 1
        assert tile_count == expected, (tile_count, expected)
        assert len(triptych_pages) == expected, (len(triptych_pages), expected)

        # Every tile links to its own triptych page.
        hrefs = [
            tiles.nth(i).locator("a[href$='.html']").first.get_attribute("href")
            for i in range(tile_count)
        ]
        assert all(hrefs)
        assert len(set(hrefs)) == tile_count, hrefs

        # A PCB tile is marked " (=)" when its own parsed diff is empty, not
        # when the whole .kicad_pcb is byte-identical. Schematic tiles keep the
        # per-sheet source comparison.
        _assert_captions_match_tile_diffs(
            browser_page, output_dir, rev1, rev2, board_relpath, tile_count, hrefs
        )

        # Unchanged tiles and summary rows are muted, while changed ones keep
        # full contrast. Verify the CSS actually applies in the browser.
        unchanged_tiles = browser_page.locator("div.gallery.unchanged")
        assert 0 < unchanged_tiles.count() < tile_count
        changed_tile = browser_page.locator("div.gallery:not(.unchanged) img").first
        unchanged_tile = unchanged_tiles.first.locator("img")
        assert float(changed_tile.evaluate("el => getComputedStyle(el).opacity")) == 1
        assert float(unchanged_tile.evaluate("el => getComputedStyle(el).opacity")) < 1
        unchanged_rows = browser_page.locator("tr.unchanged")
        assert unchanged_rows.count() >= 1

        # The fixtures' title blocks differ. That is drawing-sheet metadata,
        # not a layer change, so it belongs in the configuration table above
        # the tiles.
        index_html = browser_page.content()
        file_cell = re.search(
            r'<div class="board-summary-file-content">\s*'
            r"<span>KiCad-Diff: ([^<]*)</span>",
            index_html,
        )
        assert file_cell, index_html[:500]
        assert "board" in file_cell.group(1), file_cell.group(1)
        assert ".kicad_pcb" not in file_cell.group(1), file_cell.group(1)
        assert "Commits" in index_html
        assert "Schematic - Graphical" in index_html
        assert "Schematic - Configuration" in index_html
        assert "Board - Graphical" in index_html
        assert "Board - Configuration" in index_html
        assert index_html.index("Schematic - Graphical") < index_html.index("Board - Graphical")
        assert index_html.index("Schematic - Configuration") < index_html.index("Board - Configuration")
        assert "Stackup (\u00b5m)" in index_html
        assert "Title" in index_html and "Company" in index_html
        assert "2001-02-03" in index_html and "2001-02-04" in index_html
        assert "first layout" in index_html and "second layout" in index_html

        # Equal configuration entries are marked " (=)", changed ones are not.
        assert "Title (=)" in index_html
        assert "Company (=)" in index_html
        assert "Paper (=)" in index_html
        assert "Stackup (\u00b5m) (=)" in index_html
        assert "Revision (=)" not in index_html
        assert "Comment 1 (=)" not in index_html

        # The left summary gets the same marker: modules, nets, tracks and
        # zones match between the fixtures, while the added circle changes
        # the drawing count. Match whole cells so a layer caption such as
        # "User_Drawings (=)" cannot satisfy the assertion.
        def summary_label(name):
            match = re.search(
                r"<td>(" + re.escape(name) + r"(?: \(=\))?)</td>", index_html
            )
            return match.group(1) if match else None

        assert summary_label("Modules") == "Modules (=)"
        assert summary_label("Nets") == "Nets (=)"
        assert summary_label("Tracks") == "Tracks (=)"
        assert summary_label("Zones") == "Zones (=)"
        assert summary_label("Drawings") == "Drawings"
        assert summary_label("Version") == "Version"
