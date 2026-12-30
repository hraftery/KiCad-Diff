# KiCad-Diff plugin

KiCad-Diff 2 is available as a KiCad Plugin and Content Manager (PCM) package. The plugin adds a
toolbar button to KiCad's PCB Editor that launches KiCad-Diff targeting the current project.

The plugin is a wrapper around the existing `kidiff` command-line tool. It packs the complete
`kidiff/` package inside the PCM archive, so installing the plugin does not require a separate
install. The `kidiff` tool is launched as a detached process to give it access to your SCM tools
on the PATH, and to allow it to be monitored for logging and stop/restart purposes.

## Features

- Install through KiCad's Plugin and Content Manager as a single package.
- Launch from a toolbar button in the PCB Editor on KiCad 7–10.
- Diffs the whole KiCad project by default: the board layers plus every schematic sheet.
- Self-contained - the bundled script is launched with KiCad's Python.
- Launches detached, logs failures, replaces a previous plugin-launched server for the same
  project, and shuts down when the browser page is closed.
- Keeps the standalone `kidiff` CLI as a first-class entry point with project-scoped,
  board-only and schematic-only targets.

## Installation

In KiCad 7–10, open **Plugin and Content Manager**, add this package repository URL:

```text
https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/pcm/repository.json
```

Then install **KiCad Diff 2**. A **KiCad Diff (kidiff)** toolbar button appears in the PCB
Editor.

The prerequisites for the plugin are the same as the command line tool. See
[Requirements](README.md#requirements) for details.

### Supported KiCad versions

The package targets KiCad **7.0 through 10.0** on **macOS and Linux**. Windows is not yet
officially supported, although the launcher itself is platform-neutral.

The plugin uses the legacy SWIG `pcbnew.ActionPlugin` runtime (defined in `kidiff_plugin.py`),
which is the only KiCad plugin API that covers KiCad 7, 8 and 9 as well as 10. SWIG bindings are
deprecated in KiCad 9 and are planned for removal in KiCad 11; the plugin is kept thin so the
adapter (`kicad_context.py`) can later be replaced by an IPC action for KiCad 10+ or KiCad 11's
Schematic Editor plugin support without changing the core.

### PCM schema compatibility

The package uses the new KiCad 10+ PCM **v2** metadata schema. However it uses the `plugin` type,
and remains compatible with KiCad 7+ (which ignores the `schema_version` and validates the fields
it needs).

KiCad's PCM repository automatically downgrades the schema when serving to older versions of
KiCad. But even without the downgrade, KiCad 7, 8 and 9 will accept the plugin descriptor.

## Using the plugin

Click the **KiCad Diff (kidiff)** button in the PCB Editor.

1. If the current board has unsaved changes, a dialog warns that KiCad-Diff compares the files
   saved on disk, not the editor buffer, and lets you cancel or continue.
1. The plugin looks for a `.kicad_pro` file in the `KIPRJMOD` directory that matches the active
   board name. If found, that project file is used as the target. Otherwise `kidiff` opens a
   file picker so the user can specify a project, schematic or board file.
1. The plugin finds the bundled `kidiff/kidiff.py` relative to the installed plugin, checks
   for `wxPython` and `kicad-cli`, and launches a detached `kidiff` process using KiCad's
   runtime Python to construct the diff and show it in a browser window.
1. Output is written to `<project>/.kidiff/kidiff.log`.

Behaviour details:

- **Button location:** the plugin button only appears in the PCB Editor because in KiCad 7-10,
  that's the only place plugin buttons can exist. `kidiff` actually works on a KiCad project as
  a whole by default, and the launcher follows this default.
- **Project scope default:** technically a `.kicad_pro` file is not required - as long as the
  project directory exists, it is searched to find the board and schematic files.
- **Launch state:** the launcher records the process and target in
  `<project>/.kidiff/launcher.json`. Clicking the button again for the same target stops the
  previously launched `kidiff` process it owns before starting a new one.
- **Port conflicts:** if an unrelated process already owns the chosen port, the plugin shows an
  error and never kills the other process.
- **Idle shutdown:** plugin launches pass `--shutdown-when-idle` (currently 8 seconds), so the
  background server stops after the browser page is closed.
- **Errors:** missing prerequisites, launch failures and port conflicts are shown in a wx dialog
  when available, with a fallback to stderr. Launch failures include the tail of the log file.
- **Closing KiCad:** cleanup is delegated to a single shared-launcher call; the plugin does not
  keep child PIDs or register per-click exit handlers.

## PCM package design

### Package layout

`kicad/pcm/build_pcm.py` is a standard-library-only builder that reads the version from
`kidiff/__init__.py` and stages a clean package tree:

```text
metadata.json
plugins/
├── __init__.py
├── kicad_context.py
├── kidiff_plugin.py
├── kidiff.png              # 24x24 toolbar icon
└── kidiff/                 # complete bundled kidiff package
    ├── __init__.py
    ├── kidiff.py
    ├── launcher.py
    ├── project.py
    ├── tool_paths.py
    ├── assets/
    └── ...
resources/
└── icon.png                # 64x64 PCM catalog icon
```

The source of truth remains `kicad/plugin/` and `kidiff/`. The build copies `kidiff/` at stage
time instead of duplicating it in the repository. Caches and generated output (`__pycache__`,
`*.pyc`, `.pytest_cache`, `.kidiff`, `.DS_Store`, etc.) are excluded, and the ZIP is deterministic.

The archive filename is:

```text
com.github.hraftery.KiCad-Diff2_v<version>.zip
```

The identifier does not contain `_`, so `_v` unambiguously separates the identifier from the
version suffix. PCM reads identifiers, versions and download locations from metadata rather than
parsing the filename.

### Metadata and repository

Package metadata uses the PCM v2 schema:

- **Identifier:** `com.github.hraftery.KiCad-Diff2` (stable package identity).
- **Name:** `KiCad Diff 2`.
- **Type:** `plugin` (recognised by older KiCad clients too).
- **Runtime:** `swig`.
- **KiCad versions:** minimum `7.0`, maximum `10.0`.
- **Platforms:** `macos`, `linux`.
- **License:** MIT.

The packaged `metadata.json` contains the version from `kidiff/__init__.py` and deliberately
omits download fields. The generated repository metadata is published in the committed
`docs/pcm/` tree; do not edit these files by hand (see `docs/pcm/README.md`):

- `docs/pcm/repository.json` — generated PCM repository descriptor, including the URL, SHA-256
  and update timestamp of `packages.json`.
- `docs/pcm/packages.json` — generated PCM repository package list referenced by
  `repository.json`.
- `docs/pcm/com.github.hraftery.KiCad-Diff2/metadata.json` — generated per-package metadata.

These record the real `download_url`, `download_sha256`, `download_size` and `install_size` for
the release asset. The stable repository URL (the one to add in KiCad) is:

```text
https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/pcm/repository.json
```

Each release builds the package for the version in `kidiff/__init__.py`, attaches the ZIP to the
GitHub release, and updates the committed repository metadata. `PCM_DOWNLOAD_URL` can override
the recorded download URL for an alternative stable hosting location.

## Troubleshooting

- **No toolbar button:** confirm the plugin is installed under  `scripting/plugins/kidiff` for
  the running KiCad version and restart KiCad. Older manually installed plugins should be removed
  before installing the PCM package.
- **Launch fails immediately:** check `<project>/.kidiff/kidiff.log`. The plugin dialog includes
  the log tail. Common causes are a missing SCM tool on `PATH` or a project outside version control.
- **Missing prerequisite dialog:** install the named tool. The plugin checks for `wxPython` and
  `kicad-cli` before launching.
- **Port already in use:** another unrelated process owns the configured port (default `9092`).
  Stop that process or close the previous diff/page. The launcher only stops processes it started
  itself.
- **Old page or server still running:** close the browser page and wait for the idle shutdown, or
  click the toolbar button again. The launcher replaces its own previous process for the same
  project.
