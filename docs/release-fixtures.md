# Release fixture tests

`.github/workflows/release.yml` runs `ci/release/run_release_tests.py` against
the private `KiCad-Diff_Fixtures` corpus for each
supported KiCad major version (7, 8, 9 and 10).

The workflow runs on self-hosted Linux runners labelled:

```
self-hosted, linux, x64, kicad-<major>
```

For example the KiCad 10 job selects `kicad-10`. Each runner must have:

- `kicad-cli` and KiCad's `pcbnew` Python module matching that major version;
- `python3` with wxPython available (used by `kidiff`);
- `git`, `svn` with `svnadmin`, and `fossil` on `PATH`;
- access to the private fixtures repository through the `FIXTURES_TOKEN`
  repository secret (a personal access token with read access to
  `KiCad-Diff_Fixtures`).

## What the runner does

For each fixture in `manifest.json` whose `kicad_major` matches the installed
KiCad version, and for each selected SCM:

1. It seeds a temporary repository with the fixture's `rev1` and `rev2`
   snapshots as two commits/revisions. Two fixed commit timestamps keep git
   history reproducible.
2. It runs `kidiff` headlessly (`-w --no-browser`) to compare `rev1` with
   `rev2`. For the first fixture of each SCM it also compares `rev1` with the
   working copy (`wc`).
3. It checks `manifest.json` expectations: two output revisions, PCB SVGs,
   schematic SVGs, triptych pages, the minimum number of changed gallery tiles,
   and the `changed_marker` (`_rev2`) inside both a board page and a schematic
   page.
4. Successful per-combination directories are deleted; failed ones and all
   logs are kept and uploaded as a workflow artifact.

Fossil is currently checked for PCB output and board diffs only: the Fossil
SCM adapter does not extract schematic pages, so `kidiff` skips schematic
export for that SCM.

## Running locally

The runner defaults to the sibling `KiCad-Diff_Fixtures` checkout.

```bash
# Replace with your path to kicad-cli.
export PATH="/Applications/KiCad/KiCad.app/Contents/MacOS/":"${PATH}"
python3 ci/release/run_release_tests.py \
  --fixtures ../KiCad-Diff_Fixtures \
  --kicad-major 9 \
  --scm git
```

Useful options:

- `--fixture v9/video` limits the run to matching fixture ids (repeatable).
- `--scm git --scm svn --scm fossil` selects SCMs; the default runs all three.
- `--work-dir DIR` keeps repositories, outputs and logs in `DIR`.
- `--keep-work` keeps successful outputs too.
- `--skip-working-copy` skips the `rev1`-vs-working-copy case.
- `--kidiff-python PATH` selects the Python interpreter that runs `kidiff`.
