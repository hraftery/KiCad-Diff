# KiCad-Diff

[![Release](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/release.json)](https://github.com/hraftery/KiCad-Diff/tags)

[workflow-badge]: https://github.com/hraftery/KiCad-Diff/actions/workflows/release.yml?query=event%3Apush+branch%3Amaster

| | Overall | git | svn | fossil |
| --- | --- | --- | --- | --- |
| KiCad 7 | [![KiCad 7](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7.json)][workflow-badge] | [![KiCad 7 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-git.json)][workflow-badge] | [![KiCad 7 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-svn.json)][workflow-badge] | [![KiCad 7 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-fossil.json)][workflow-badge] |
| KiCad 8 | [![KiCad 8](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8.json)][workflow-badge] | [![KiCad 8 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-git.json)][workflow-badge] | [![KiCad 8 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-svn.json)][workflow-badge] | [![KiCad 8 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-fossil.json)][workflow-badge] |
| KiCad 9 | [![KiCad 9](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9.json)][workflow-badge] | [![KiCad 9 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-git.json)][workflow-badge] | [![KiCad 9 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-svn.json)][workflow-badge] | [![KiCad 9 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-fossil.json)][workflow-badge] |
| KiCad 10 | [![KiCad 10](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10.json)][workflow-badge] | [![KiCad 10 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-git.json)][workflow-badge] | [![KiCad 10 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-svn.json)][workflow-badge] | [![KiCad 10 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-fossil.json)][workflow-badge] |

Visually compare revisions of KiCad schematic and board files.

The sheets of a schematic and the layers of a board in a KiCad project are both exported to SVG, and the output is presented as a gallery of images on a web page. Clicking on a tile presents a visual diff that can be zoomed and panned, with differences highlighted using colour.

The revisions are also analysed for meaningful differences, both graphical and otherwise. Those characterstics are presented in tables showing their values side-by-side.

Files and characteristics that are the same are clearly indicated, and the visual diff can be zoomed to include only the section that is different. This makes subtle differences easy to spot.


## Instructions

### Dependencies

- KiCad 7 or later
- Python 3
  - `wxPython` (for the revision picker ui)
- A version control tool like Git, Fossil or Subversion.

#### Installing Python dependencies

```bash
cd KiCad-Diff
pip3 install -r requirements.txt
```

_On Ubuntu_, wxWidgets can be installed with:
```bash
sudo apt install python3-wxgtk4.0
```

### `kicad-cli` and PATH

Diffs are created based on exports from the KiCad design files. Board exports are made
with the Python library `pcbnew`. But schematic exports are generated using `kicad-cli`.
`kidiff` locates `kicad-cli` as follows:

- **macOS:** `bin/kidiff` prepends `/Applications/KiCad/KiCad.app/Contents/MacOS/` to
  `PATH`, so `kicad-cli` is assumed to be at that location (see `bin/kidiff`).
  Installations in other locations must already be on `PATH`.
- **Linux and Windows:** `bin/kidiff` does not add any KiCad directory; `kicad-cli` (or
  `kicad-cli.exe` on Windows) must be on `PATH`. Common locations such as
  `C:\Program Files\KiCad\<version>\bin` are not searched automatically.

If `kicad-cli` cannot be found, `kidiff` prints a warning, skips schematic export and
continues with PCB-only output.

## Usage

Add the script path to your PATH too so `kidiff` and `plot_kicad_pcb` will be available.
This can be done easily with:

```bash
cd KiCad-Diff
source env.sh
```

Make sure you have a SCM tool (`git`, `fossil` or `svn`) available on your PATH too.

Then simply run the script. By default you will be prompted for the information it needs:

```bash
kidiff
```

### Command line help

```bash
usage: kidiff [-h] [-a COMMIT_A] [-b COMMIT_B] [-g] [-s SCM] [-d DISPLAY] [-p PORT] [-w] [--no-browser] [-v] [-o OUTPUT_DIR] [-l] [-f] [PCB_FILE_PATH]

Kicad visual diffs.

positional arguments:
  PCB_FILE_PATH         Kicad PCB file path

optional arguments:
  -h, --help            Show this help message and exit
  -a COMMIT_A           Commit A hash/revision. Use "wc" to specify the local working copy.
  -b COMMIT_B           Commit B hash/revision. Use "wc" to specify the local working copy.
  -g, --gui             Use gui
  -s SCM, --scm SCM     Select SCM (git, svn, fossil)
  -p PORT, --port PORT  Set webserver port
  -w, --webserver-disable
                        Do not execute webserver (just generate images)
  --no-browser          Do not automatically open a browser window (webserver still runs)
  -v, --verbose         Increase verbosity (use up to three to increase further: -vvv)
  -o OUTPUT_DIR, --output-dir OUTPUT_DIR
                        Set output directory. Default is '.kidiff'.
  -l, --list-commits    List commits and exit
  -f, --frame           Plot whole page frame

optional arguments for development use:
  --dev, --live-assets  Link webserver to source files, so changes can be seen live.
```

### Usage examples

```bash
# With a Git repo
kidiff led_test.kicad_pcb

# Forcing an specific SCM when more than one is available (Precedence: Git > Fossil > SVN)
kidiff led_test.kicad_pcb --scm fossil

# With a SVN repo, comparing revision 1 and 3
kidiff led_test.kicad_pcb -a 1 -b 3 -s svn
```

## Troubleshooting

There should be some output in the launch terminal. Please copy this and include it in any issues posted. If the program is not working, please check that you can run the `plot_kicad_pcb` routine directly by invoking it from the command line and passing the name of the `*.kicad_pcb` file.

```bash
plot_kicad_pcb board.kicad_pcb
```

# User Interface

By default `kidiff` automatically starts a webserver and opens a browser window to visualise the results. The main page shows:

- A table of side-by-side meta data and project statistics. Commit A is on the left and commit B on the right.
- A clickable gallery of individual schematic sheets and board layers. A preview of commit A, is shown in the gallery tile.
  - If commit A and commit B are identical for that sheet/layer, `(=)` is shown in the caption to indicate they are equal.
  - Board layers are drawn in the colour of that layer as defined in KiCad.

Clicking any of the tiles opens that sheet/layer in a triptych view. It shows:

- Commit A and commit B overlaid and blended, so that equivalent sections are drawn in grey, sections unique to commit A are drawn in red, and sections unique to commit B are drawn in cyan.
- Commit A (the "before" view) in its own frame, in red.
- Commit B (the "after view) in its own frame, in cyan.
- A table of differences, grouped by category.
  - If there are no differences for that category, `(=)` is shown in the tab name to indicate they are equal.

## Screenshots

<p align="center">
  <img src="docs/gui.png" width="600" alt="Commits Selection GUI">
  <br>
  Commits Selection
  <br>
</p>

<p align="center">
  <img src="docs/gallery.png" width="850" alt="Gallery view">
  <br>
  Gallery View
  <br>
</p>

<p align="center">
  <img src="docs/triptych.png" width="850" alt="Triptych view">
  <br>
  Triptych view
  <br>
</p>

<p align="center">
  <img src="docs/modules.png" width="850" alt="Attributes Diff">
  <br>
  Attributes Diff
  <br>
</p>

# Development

## Local Testing

```bash
pytest # (~3 s, no KiCad/Playwright required)
pytest --slow # (~45 s, end to end tests, skipped if KiCad/Playwright can't be found)
```

## Release

### Release Checks

A GitHub Actions workflow runs on every push to `master`, except pushes that only touch
release notes, docs, tests or the version file.
The workflow runs a set of project test fixtures for every supported KiCad version and
SCM tool. See [release/ci/README.md](release/ci/README.md) for details.

The workflow can also be run manually from the GitHub interface, or with `gh` like so:

```bash
gh workflow run release.yml --ref master -f fixtures_ref=main
gh run watch
```

Each check publishes its results as shields.io endpoint JSON files on the `badges`
branch: an overall `kicad-<major>.json` plus `kicad-<major>-<scm>.json` for git, svn
and fossil (`kicad-7.json` to `kicad-10-fossil.json`). A release copies those results
into `docs/badges/` and writes the release version badge into `docs/badges/release.json`;
the badges at the top of this README read the released copies from `master`.

### Create Release

To create a new release, run the release script from a clean, pushed `master` branch:

```bash
release/release.sh
```

The script prompts for the version bump and release notes, then checks whether the last release
check workflow run succeeded (asking before continuing if not).
It copies the badges from the `badges` branch into `docs/badges/`, updates `__version__` in
`kidiff/__init__.py`, prepends the release notes to `RELEASE_NOTES.md`, commits, creates an
annotated `vX.Y.Z` tag and pushes the tagged commit.
