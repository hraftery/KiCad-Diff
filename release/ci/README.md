# Release tests

`.github/workflows/release.yml` runs `release/ci/run_release_tests.py` against
the private `KiCad-Diff_Fixtures` corpus for the supported KiCad major versions
(7, 8, 9 and 10). It is the only workflow file with triggers: a matrix job per
KiCad version calls the reusable job in `.github/workflows/release-check.yml`,
so each version runs independently (`fail-fast: false`) and publishes its own
badge document.

It runs on pushes to `master` (except pushes that only touch non-executable
stuff) and on manual dispatch.

The jobs run on GitHub-hosted `ubuntu-24.04` runners inside Docker containers
matching the Ubuntu series supported by each KiCad release:

- KiCad 7 and 8 run on `ubuntu:20.04` with system Python 3.8.
- KiCad 9 runs on `ubuntu:22.04` with system Python 3.10.
- KiCad 10 runs on `ubuntu:24.04` with system Python 3.12.

Using the matching Ubuntu container keeps `/usr/bin/python3` aligned with the
Python ABI of each release's KiCad `pcbnew` and wxPython packages. The host
runner only provides Docker; the tests execute inside the container.

Each job installs the matching KiCad major version, `python3-wxgtk4.0`, and the
SCM tools (`git`, `svn`/`svnadmin`, `fossil`) before running the fixtures.
Every supported KiCad release comes from its official KiCad release PPA.

The workflow also needs access to the private fixtures repository through the
`FIXTURES_TOKEN` repository secret (a personal access token with read access
to `KiCad-Diff_Fixtures`).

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

## JSON output

`run_release_tests.py` can write two JSON files. Both are written even when
tests fail or the run errors out, so CI can publish the failure as a badge.

- `--json-out PATH` writes the run summary:

  ```json
  {
    "schema": "kidiff-release-summary/1",
    "kicad_major": 9,
    "kicad_version": "9.0.9",
    "started_at": "2026-12-21T10:00:00Z",
    "finished_at": "2026-12-21T10:20:00Z",
    "status": "failed",
    "fixtures": ["v9/video"],
    "scms": ["git"],
    "totals": {"passed": 1, "failed": 1},
    "results": [
      {"fixture": "v9/video", "scm": "git", "case": "history",
       "status": "passed", "seconds": 12.3, "error": null},
      {"fixture": "v9/video", "scm": "git", "case": "wc",
       "status": "failed", "seconds": null, "error": "..."}
    ],
    "error": null
  }
  ```

  `status` is `passed`, `failed` (one or more cases failed) or `error` (the
  run could not start or crashed; `error` then holds the message). There is one
  `results` entry per fixture/SCM/case; a seeding failure is recorded as a
  `"case": "seed"` entry.

- `--badge-out PATH` writes a shields.io endpoint document derived from the
  summary:

  ```json
  {"schemaVersion": 1, "label": "KiCad 9", "message": "1/2 passed", "color": "red"}
  ```

  Runs show `<passed>/<total> passed` in `brightgreen` when they succeed and in
  `red` when any case fails; runs that never started show `error` in `lightgrey`.

- `--badges-dir DIR` writes the same overall badge to `kicad-<major>.json` and
  one badge per selected SCM to `kicad-<major>-<scm>.json`, with labels such as
  `KiCad 9 git` and totals counted from that SCM's results. All files are written
  even when the run fails or errors.

## Badges

To use the `--badge-out` document described above in the README, it must be
persisted somewhere shields.io can access it. shields.io needs a public,
stable, unauthenticated URL serving raw JSON. A run artifact cannot serve as
the source because: downloads require authentication; they come as a zip
rather than a JSON document; and they expire.

So each matrix job runs `publish_badges.sh` to stage its check-result badges on
the `badges` branch as `kicad-<major>.json` and `kicad-<major>-<scm>.json`. This
only happens on push-triggered runs, so a manual dispatch with a different
`fixtures_ref` cannot repaint the badges. The script runs after the tests, even
when they failed.

When a release is made, the latest badges in the `badges` branch are fetched
by `release/release.sh` and copied into `docs/badges/` in the release commit,
along with a `release.json` carrying the version string. So badges will show
the last release result and version, even when a later push to `master` has
a different result.

The README then uses shields.io endpoint badges reading those files:

```
https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/release.json
https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9.json
https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/hraftery/KiCad-Diff/master/docs/badges/kicad-9-git.json
```

GitHub's native workflow status badge works without the publish step, but it
tracks the latest `master` run rather than the last release, is aggregate (it
is red if any KiCad version fails) and only shows passing/failing:

```
https://github.com/hraftery/KiCad-Diff/actions/workflows/release.yml/badge.svg?branch=master&event=push
```

Note that the publish step could be removed: if the workflow always creates
a run artefact (instead of only on failure like now), the release script
could download it and extract the badges from there. That would do away with
the publish script and the badges branch (and `contents: write`). Not done
for now because it's a bit more fragile - the artefacts expire, and fetching
them has a few more dependencies.

## Running locally

The runner defaults to the sibling `KiCad-Diff_Fixtures` checkout.

```bash
# Replace with your path to kicad-cli.
export PATH="/Applications/KiCad/KiCad.app/Contents/MacOS/":"${PATH}"
python3 release/ci/run_release_tests.py \
  --fixtures ../KiCad-Diff_Fixtures \
  --kicad-major 9 \
  --scm git \
  --json-out /tmp/summary.json \
  --badge-out /tmp/badge.json
```

Useful options:

- `--fixture v9/video` limits the run to matching fixture ids (repeatable).
- `--scm git --scm svn --scm fossil` selects SCMs; the default runs all three.
- `--work-dir DIR` keeps repositories, outputs and logs in `DIR`.
- `--keep-work` keeps successful outputs too.
- `--skip-working-copy` skips the `rev1`-vs-working-copy case.
- `--kidiff-python PATH` selects the Python interpreter that runs `kidiff`.
- `--json-out PATH` / `--badge-out PATH` / `--badges-dir DIR` write the JSON
  files described above.

`publish_badges.sh` can be exercised against any git remote by setting
`BADGE_REMOTE`:

```bash
BADGE_FILE=/tmp/badge.json KICAD_MAJOR=9 BADGE_REMOTE=path/to/bare.git \
  release/ci/publish_badges.sh
```
