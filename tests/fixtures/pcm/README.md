# KiCad PCM schema fixtures

Copies of the JSON schemas bundled with KiCad, used by the PCM tests to verify
that the generated `repository.json` and `packages.json` validate for every
supported KiCad release without requiring a KiCad installation:

- `pcm-v1-legacy.schema.json` — KiCad 7 and 8 (`kicad/pcm/schemas/pcm.v1.schema.json` at `7.0`/`8.0`)
- `pcm-v1.schema.json` — KiCad 9 (`kicad/pcm/schemas/pcm.v1.schema.json` at `9.0`)
- `pcm-v2.schema.json` — KiCad 10 (`kicad/pcm/schemas/pcm.v2.schema.json` at `10.0`)

Source: https://gitlab.com/kicad/code/kicad
