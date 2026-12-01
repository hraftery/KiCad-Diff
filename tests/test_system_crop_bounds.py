"""System test for PCB layer SVG crop bounds (kidiff/plot_kicad_pcb.py).

A footprint sits on one layer but draws on others: a through-hole pad lives on
every copper layer. The crop has to cover what the *layer* draws, not what the
footprint says its own layer is, otherwise the plotted SVG clips real content
and "zoom to differences" can end up centred on nothing.

Skipped without KiCad's Python (``pcbnew``).

See ``tests/conftest.py`` for the shared marks.
"""

import os
import re
import subprocess
import sys

import pytest

import system_helpers as helpers
from conftest import SYSTEM_MARKS


KICAD_PYTHON = helpers.find_kicad_python()

pytestmark = SYSTEM_MARKS


PLOT_SCRIPT = os.path.join(helpers.REPO_ROOT, "kidiff", "plot_kicad_pcb.py")


# A 20 x 20 mm board outline at the origin and a through-hole footprint parked
# at (100, 100), far outside it. Only a crop that follows the pad's layers can
# include the pad on B.Cu.
BOARD = """(kicad_pcb (version 20241229) (generator pcbnew)
  (general (thickness 1.6))
  (paper "A4")
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (5 "F.SilkS" user)
    (25 "Edge.Cuts" user)
    (31 "B.Mask" user)
    (35 "F.Mask" user)
  )
  (net 0 "")
  (gr_line (start 0 0) (end 20 0) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 20 0) (end 20 20) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 20 20) (end 0 20) (layer "Edge.Cuts") (width 0.1))
  (gr_line (start 0 20) (end 0 0) (layer "Edge.Cuts") (width 0.1))
  (footprint "Test:THT"
    (layer "F.Cu")
    (uuid "11111111-1111-1111-1111-111111111111")
    (at 100 100)
    (property "Reference" "J1"
      (at 0 -2)
      (layer "F.SilkS")
      (uuid "22222222-2222-2222-2222-222222222222")
    )
    (pad "1" thru_hole circle
      (at 0 0)
      (size 2 2)
      (drill 1)
      (layers "*.Cu" "*.Mask")
      (uuid "33333333-3333-3333-3333-333333333333")
    )
  )
)
"""


def _view_box(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        text = handle.read(8000)

    match = re.search(
        r'viewBox="([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)[\s,]+([-\d.eE+]+)',
        text,
    )
    assert match, "no viewBox in {}".format(path)
    return tuple(float(value) for value in match.groups())


def _contains(box, x, y):
    return (
        box[0] <= x <= box[0] + box[2]
        and box[1] <= y <= box[1] + box[3]
    )


@pytest.mark.skipif(KICAD_PYTHON is None, reason="KiCad's bundled Python is not available")
def test_through_hole_pad_widens_every_copper_crop(tmp_path):
    """A THT pad on F.Cu must also appear inside the B.Cu crop.

    The pad is at (100, 100) while the board outline only spans 0..20 mm, so a
    crop derived from the footprint's own layer stops near the outline and the
    B.Cu SVG clips the pad. Both copper crops must contain the pad centre.
    """

    board_dir = tmp_path / "board"
    board_dir.mkdir()
    (board_dir / "board.kicad_pcb").write_text(BOARD, encoding="utf-8")
    (board_dir / "pcb").mkdir()

    result = subprocess.run(
        [KICAD_PYTHON, PLOT_SCRIPT, "-o", "pcb", "board.kicad_pcb"],
        cwd=str(board_dir),
        capture_output=True,
        text=True,
        timeout=300,
    )

    assert result.returncode == 0, result.stdout + result.stderr

    svgs = sorted(os.listdir(str(board_dir / "pcb")))
    assert svgs, "no SVGs plotted: {}".format(result.stdout)

    copper = {
        name: os.path.join(str(board_dir / "pcb"), name)
        for name in svgs
        if re.search(r"-(00-F_Cu|02-B_Cu)\.svg$", name)
    }

    assert "00-F_Cu" in " ".join(copper), svgs
    assert "02-B_Cu" in " ".join(copper), svgs

    for layer, path in copper.items():
        box = _view_box(path)
        assert _contains(box, 100, 100), (layer, box)

    # The crop still covers the board outline next to the pad, so the fix did
    # not simply discard the edge-cuts bounds.
    f_cu = [path for name, path in copper.items() if "00-F_Cu" in name][0]
    box = _view_box(f_cu)
    assert _contains(box, 0, 0) and _contains(box, 20, 20), box
