# Generated PCM repository files

Everything in this directory except this README is generated. Do not edit these
files by hand.

- Source of truth: `kicad/pcm/metadata.json`
- Generator: `kicad/pcm/build_pcm.py`
- Released by: `release/helpers/stage_release_pcm.py` via `release/release.sh`

| File | Purpose |
| --- | --- |
| `repository.json` | PCM repository descriptor; this is the URL added in KiCad |
| `packages.json` | PCM package list referenced by `repository.json` |
| `com.github.hraftery.KiCad-Diff2/metadata.json` | Per-package metadata with release download fields |

Run `python3 kicad/pcm/build_pcm.py` to inspect generated output under `build/`,
or run `release/release.sh` to publish a new release into this directory.
