# KiCad-Diff 2

[workflow-badge]: https://github.com/hraftery/KiCad-Diff/actions/workflows/release.yml?query=event%3Apush+branch%3Amaster

| Latest Version | Release Check Results |
| --- | :---: |
| [![Release](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/release.json)](https://github.com/hraftery/KiCad-Diff/tags) | [![KiCad 7 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-git.json)][workflow-badge] [![KiCad 8 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-git.json)][workflow-badge] [![KiCad 9 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-git.json)][workflow-badge] [![KiCad 10 git](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-git.json)][workflow-badge] <br/> [![KiCad 7 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-svn.json)][workflow-badge] [![KiCad 8 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-svn.json)][workflow-badge] [![KiCad 9 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-svn.json)][workflow-badge] [![KiCad 10 svn](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-svn.json)][workflow-badge] <br/> [![KiCad 7 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-7-fossil.json)][workflow-badge] [![KiCad 8 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-8-fossil.json)][workflow-badge] [![KiCad 9 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-fossil.json)][workflow-badge] [![KiCad 10 fossil](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-10-fossil.json)][workflow-badge] |

<p align="center">
  <b>Visually compare revisions of KiCad schematic and PCB files.</b>
  <img src="docs/triptych-crop.png" width="600" alt="Hero shot">
</p>

KiCad-Diff shows the differences between two revisions of a KiCad project as a
[gallery](#screenshots) of schematic sheets and board layers on a web page. Clicking on a tile
shows a visual diff, highlighting differences with colour.

The two revisions are also analysed for non-graphical differences. Those characterstics are
presented in tables showing their values side-by-side for easy comparison.

Files and characteristics that are the same are clearly indicated, and the visual diff can be
zoomed to include only the section that is different. This makes subtle differences easy to spot.

## Requirements

- KiCad 7, 8, 9 or 10.
  - Python 3.7 or later
  - `pcbnew` (KiCad's Python library)
  - `wxPython` (for the revision picker window)
- A version control tool: Git, Fossil or Subversion.
  - The associated `git`, `fossil` or `svn` command line tool must be available on your PATH.

Generally if you have KiCad installed and are using version control, these requirements are met.
See [Installing dependencies](#installing-dependencies) for further details.

## Usage

### KiCad plugin

The easiest way to use KiCad-Diff is via the KiCad plugin. In KiCad open the
**Plugin and Content Manager**, click "Manage..." and add the KiCad-Diff 2 package
repository URL:

```text
https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/kicad/pcm/repository/repository.json
```

Then select the new "KiCad-Diff" repository and install **KiCad Diff 2**.

A new KiCad-Diff toolbar button will appear in the PCB Editor. Click it to run
KiCad-Diff on the open project. Save the project files before running to ensure
KiCad-Diff sees the latest copy.

See [plugin.md](docs/plugin.md) for more details on the plugin.

### Command line

The more flexible way to use KiCad-Diff is from the command line:

1. Clone or download the [KiCad-Diff repository](https://github.com/hraftery/KiCad-Diff).
1. Add the `bin` folder to your PATH so the `kidiff` and `plot_kicad_pcb` wrappers will be
available from the command line.
    - This can be done easily with:

```bash
cd KiCad-Diff
source env.sh
```

Then simply run `kidiff`. By default you will be prompted for the information it needs.

### Ending a session

To stop `kidiff`, simply close the webpage window and then hit Ctrl-C in `kidiff`'s terminal
window to stop the server. Alternatively the **(X)** button in the webpage will stop the server
for you.

When using the KiCad plugin, the terminal is not visible. So if the webpage is closed the
webserver will automatically stop after a timeout.

### Command line help

```bash
usage: kidiff [-h] [-a COMMIT_A] [-b COMMIT_B] [-s SCM] [-d DISPLAY] [-p PORT] [-w] [--no-browser] [-v] [-o OUTPUT_DIR] [-l] [-f] [PCB_FILE_PATH]

Kicad visual diffs.

positional arguments:
  PCB_FILE_PATH         Kicad PCB file path

optional arguments:
  -h, --help            Show this help message and exit
  -a COMMIT_A           Commit A hash/revision. Use "wc" to specify the local working copy.
  -b COMMIT_B           Commit B hash/revision. Use "wc" to specify the local working copy.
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

#### CLI usage examples

```bash
# Infer the source control management tool (precedence: Git > Fossil > SVN)
kidiff my_kicad_project.kicad_pro

# Diff the board only, and force an specific source control management (SCM) tool.
kidiff my_kicad_project.kicad_pcb --scm fossil

# Specify a Subversion repo, comparing revision 1 and 3
kidiff my_kicad_project.kicad_pro -a 1 -b 3 -s svn
```

## Installing dependencies

By default, a KiCad install includes the Python, `pcbnew` and `wxPython` dependencies, so there is
nothing more to be done.

Technically KiCad [supports Python 3.6](https://gitlab.com/kicad/code/kicad/-/blob/1ed62b5336bb1915348f6e3bf1c2b564a0921b46/CMakeLists.txt#L984),
but is typically [bundled with Python 3.8](https://gitlab.com/kicad/packaging/kicad-mac-builder/-/blob/702eca9a25419af83278914433dc77931c1d40da/kicad-mac-builder/CMakeLists.txt#L46)
or later. This project uses features (eg. `subprocess` and `dataclasses`) that require at least
Python 3.7.

If your KiCad build doesn't include `wxPython`, the following will install it in your system wide
Python install:

```bash
cd KiCad-Diff
pip3 install -r requirements.txt
```

Or on Ubuntu, install it with:
```bash
sudo apt install python3-wxgtk4.0
```

### KiCad tool discovery

KiCad-Diff creates diffs based on PNG exports from the KiCad design files. Board exports are made
with the Python library `pcbnew`, while schematic exports are generated using KiCad's `kicad-cli`.
So KiCad-Diff must be able to find KiCad's installation. It does this with `kidiff/tool_paths.py`.

The expected location depends on the OS:

- macOS: inside the app bundle `/Applications/KiCad/KiCad.app`.
  - Set `KICAD_CUSTOM_PATH` to a KiCad `.app` bundle to override the macOS location.
- Linux: in package locations: `/usr/bin`; `/usr/local/bin`; Snap; Flatpak; or `/opt/kicad`.
- Windows: under `Program Files/KiCad/<version>/bin`.

For convenient command line use, the `bin/kidiff` and `bin/plot_kicad_pcb` wrappers first find
and launch KiCad's Python.

If `kicad-cli` cannot be found, `kidiff` prints a warning, skips schematic export and continues
with PCB-only output.

See [Entrypoints](#entrypoints) for more information.

## User Interface

By default `kidiff` automatically starts a webserver and opens a browser window to visualise the results. The main page shows:

- A table of side-by-side meta data and project statistics. Commit A is on the left and commit B on the right.
- A clickable gallery of individual schematic sheets and board layers. A preview of commit A, is shown in the gallery tile.
  - If commit A and commit B are identical for that sheet/layer, `(=)` is shown in the caption to indicate they are equal.
  - Board layers are drawn in the colour of that layer as defined in KiCad.

### Triptych view

Clicking any of the tiles opens that sheet/layer in a triptych view. It shows:

- Commit A and commit B overlaid and blended, so that equivalent sections are drawn in grey, sections unique to commit A are drawn in red, and sections unique to commit B are drawn in cyan.
- Commit A (the "before" view) in its own frame, in red.
- Commit B (the "after view) in its own frame, in cyan.
- A table of differences, grouped by category.
  - If there are no differences for that category, `(=)` is shown in the tab name to indicate they are equal.

### Screenshots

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

## Troubleshooting

When using the command line tool, there should be some output in the launch terminal. Please copy
this and include it in any issues posted. If the program is not working, check that you can run
run the `plot_kicad_pcb` routine directly by invoking it from the command line and passing the
name of the `*.kicad_pcb` file.

```bash
plot_kicad_pcb board.kicad_pcb
```

When using the plugin, the terminal output is not visible. The plugin attempts to catch any
unexpected behaviour and show the output in dialog. If that is not sufficient, the run log
will be written to `.kidiff/kidiff.log` in the directory of the project open in KiCad.

## History

This project is a overhaul of the genre-defining [KiCad-Diff](https://github.com/Gasman2014/KiCad-Diff)
project. The concept, architecture, underlying diff method and style are all due to the original.
This overhaul introduces test, agent, version and CI architecture, establishes support for modern
KiCad, and replaces the plugin to be compatible with KiCad's V2 schema. The CI process runs tests
on this project that use a private repo of KiCad project test fixtures, and it publishes plugin
release artefacts attached to this project. The overhaul also introduces dozens of features and
bug fixes, reframes the fundamental target to be the KiCad project instead of the board, and
focuses on guiding the user towards differences, rather than presenting them for the user to find.

This is approaching [Ship of Theseus](https://en.wikipedia.org/wiki/Ship_of_Theseus) scale
changes, hence the use of the "2" moniker to provide a clear distinction.

### Roadmap

The support for KiCad 7 through 10 was deliberately chosen to provide wide compatibility with
operating systems, Python installations and KiCad itself, while also committing to the modern
`kicad-cli` tool for artefact generation. Targeting these versions also allows for a standard
approach to plugin packaging with the [Plugin and Content Manager](https://dev-docs.kicad.org/en/addons/index.html#_the_plugin_and_content_manager) (PCM).

However, KiCad 10 is the last version to support the SWIG-based Python bindings. Going forward,
this project will need to move to the [IPC API](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/for-addon-developers/#_api_status_and_goals).

Thus the groundwork has been laid, with the plugin already using the modern [v2 schema](https://dev-docs.kicad.org/en/addons/index.html#_metadata_file_format)
and a launcher created to abstract the plugin from the internals. This project is also geared to
target a KiCad *project* rather than just a *board*, ready to take advantage of KiCad 11's
Schematic Editor plugin support.

## Development

### Local Testing

```bash
pytest # (~13 s, no KiCad/Playwright required)
pytest --slow # (~60 s, end to end tests, skipped if KiCad/Playwright can't be found)
```

### Development Plugin Install

The plugin can be built and installed into the KiCad user scripting plugin folder with:

```bash
kicad/install_plugin.py            # Installs into 7.0, 8.0, 9.0 and 10.0.
kicad/install_plugin.py 10.0       # Installs just chosen versions
kicad/install_plugin.sh            # For compatibility with Git Bash on Windows
```

The installer copies the staged `plugins/` payload to `scripting/plugins/kidiff` under the
platform's KiCad data folder. See `kicad/install_plugin.py` for all options.

### Entrypoints

Use this diagram to understand how the various entrypoints discover the dependencies.

```mermaid
---
config:
  # The "layered" layout was introduced in 12.3.0. It supports curved, stepped and straight edge
  # routing. GitHub supports 12.4.1, but my renderer is only 12.2.0, so haven't experimented yet.
  layout: dagre
  flowchart:
    curve: basis
---
flowchart LR
    subgraph entrypoints["Entrypoints"]
        tests["Tests"]
        wrappers["CLI wrappers<br/>bin/kidiff, bin/plot_kicad_pcb"]
        plugin["KiCad plugin"]
    end

    subgraph launcher_layer["Launcher"]
        shared_launcher["<tt>launcher.py</tt><br/>Detached process."]
    end

    subgraph discovery["Discovery"]
        wrapper_lookup["<tt>wrapper-common.sh</tt><br/>Shell lookup"]
        find_kicad_python["<tt>tool_paths</tt><br/><tt>find_kicad_python()</tt>"]
        own_python["<tt>tool_paths</tt><br/><tt>resolve_python_executable()</tt>"]
        build_kidiff_env["<tt>tool_paths</tt><br/><tt>build_kidiff_env()</tt>"]
        find_kicad_cli["<tt>tool_paths</tt><br/><tt>find_kicad_cli()</tt>"]
    end

    subgraph tools["KiCad tools"]
        python["Python"]
        pcbnew["pcbnew"]
        kicad_cli["kicad-cli"]
    end

    tests --> find_kicad_python --> python
    tests --> build_kidiff_env
    tests -->|"launch"| find_kicad_cli

    wrappers --> wrapper_lookup --> python
    plugin --> shared_launcher
    shared_launcher --> own_python --> python
    shared_launcher --> build_kidiff_env

    python --> pcbnew
    python -->|"launch"| find_kicad_cli
    build_kidiff_env -->|"get path only"| find_kicad_cli
    find_kicad_cli --> kicad_cli
```

Note:
- formatting Mermaid diagrams on GitHub is a nightmare. This is a best effort.
- a key goal is to launch KiCad's Python. From there `pcbnew` and the rest of KiCad-Diff can be run.
- the CLI wrappers have their own `find_kicad_python` functionality, because they run in a shell without a Python dependency.
- the KiCad plugin is launched by KiCad's Python, but delegates to `kidiff/launcher.py`. It resolves the runtime Python, calls `build_kidiff_env()` and spawns the bundled `kidiff.py` as a detached process.
- `build_kidiff_env()` prepares the child process environment, and uses `find_kicad_cli()` just to add `kicad_cli` to the PATH. Other pathways use `find_kicad_cli()` to actually launch `kicad_cli`.

### Release

#### Release Checks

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

#### Create Release

To create a new release, run the release script from a clean, pushed `master` branch:

```bash
release/release.sh
```

The script prompts for the version bump and release notes, then checks whether the last release
check workflow run succeeded (asking before continuing if not). It:

1. copies the badges from the `badges` branch into `docs/badges/`
1. updates `__version__` in `kidiff/__init__.py`
1. prepends the release notes to `RELEASE_NOTES.md`
1. builds the PCM zip file for that version
1. stages the PCM repository descriptor and metadata in `kicad/pcm/repository/`
1. commits the changes with the release notes in the commit message
1. creates an annotated `vX.Y.Z` tag
1. pushes the tagged commit
1. creates the GitHub release with the PCM zip file attached.

The script uses the GitHub CLI (`gh`) to check the last workflow run, and to attach the archive
to the release. If `gh` is not available, the script warns, prompts whether to continue, and if
accepted skips the workflow check and prints the commands to run manually instead.

By default the PCM metadata lists the GitHub release asset as the download URL. Set
`PCM_DOWNLOAD_URL` to record a different download URL. The zip file is uploaded as a GitHub
release asset regardless.
