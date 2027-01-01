# Generated PCM repository files

The files in this directory (except this README) are **generated**. Do not edit them. They are
placed here and committed so KiCad can resolve the Plugin and Content Manager (PCM) repository
URL. The URL is part of the [plugin install instructions](/README.md#kicad-plugin).

If we move to KiCad's official repository, this folder wont be necessary.

## Generation details

- Source of truth: `kicad/pcm/metadata.json`
- Generator: `kicad/pcm/build_pcm.py`
- Released by: `release/helpers/stage_release_pcm.py` via `release/release.sh`

| File | Purpose |
| --- | --- |
| `repository.json` | PCM repository descriptor; this is the URL added in KiCad |
| `packages.json` | PCM package list referenced by `repository.json` |

Run `python3 kicad/pcm/build_pcm.py` to inspect generated output under `build/`,
or run `release/release.sh` to publish a new release into this directory.
