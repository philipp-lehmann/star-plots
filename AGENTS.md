# AGENTS.md

Notes for coding agents working in this repo. See `README.md` for the user-facing
overview.

## What this is

Python scripts that make A3 SVG plot sheets of radial stars for painting with an
AxiDraw. Paint sits at each star's center, so the one hard rule is:
**every stroke starts at its point nearest the star center and runs outwards,
and strokes are ordered center-out.** Don't break this.

Pipeline: `generate-stars.py` → `01_input/` → `build-a3-stars.py` (which loads
`center-out.py`) → `03_output/`.

## Files

- `generate-stars.py`: writes `gen-*.svg` stars into `01_input/`. A6 artboard
  (viewBox 297.6 × 419.5 pt, center 148.8,209.75); the exact center is stored as
  `data-center` on the `<svg>` element.
- `center-out.py`: cuts shapes at turning points, orients strokes outwards,
  sorts them into rings by distance and clockwise from 12 o'clock within a ring.
  Writes to `02_debug/center-out/` and previews to `02_debug/center-out-preview/`.
- `build-a3-stars.py`: A3 layout. Imports `center-out.py` via `importlib`
  (the hyphen in the name prevents a normal import), so keep that file next to it
  and keep its function names (`BAND`, `CIRCLE_TOL`, `DOT_SIZE`, `CUT_TOL`,
  `declared_center`, `process_subpath`, ...) stable or update both.
- `build_a3_sheets.py`: **legacy "Feather" script, unrelated to the stars.** It
  moves files out of the input folder into `02_archive/`. Never run it unless
  asked.

## Conventions

- Python 3, only dependency `svgelements`. No package, no tests folder; each
  script has a built-in `verify()` that re-reads its output and exits 1 on
  failure. Run it after any change.
- Geometry uses complex numbers for points; a segment is a tuple
  `(p0, p1)` (line) or `(p0, c1, c2, p1)` (cubic).
- Output SVGs are plain: absolute coordinates, no transforms, no styling beyond
  one stroke per layer. A3 sheets use mm (viewBox `0 0 420 297`).
- Sheets have four top-level groups (`1-markers`, `2-stars`,
  `3-markers-small`, `4-stars-small`); saxi turns groups into layers, so group
  ids and order matter.
- Random choices go through the seeded `random.Random`; keep runs reproducible
  with `--seed`. Stars and shape variants are dealt with a stack picker (shuffle,
  deal, reshuffle when empty) so a batch covers inputs evenly.
- Tunable defaults live as UPPER_CASE constants at the top of each script with
  a matching CLI flag. Add new knobs the same way and document them in the
  module docstring, which is also the `--help` text.
- Keep the module docstrings current; they are the main documentation.

## Checking a change

```sh
T=$(mktemp -d)
python3 generate-stars.py --count 8 --seed 1 --output-dir $T/stars
python3 center-out.py --input-dir $T/stars --output-dir $T/co --preview-dir $T/co-prev
python3 build-a3-stars.py --input-dir $T/stars --output-dir $T/out --seed 1
```

Use separate output folders when testing so `01_input/` and `03_output/` stay
clean; `03_output/` holds real plot sheets. All three must end with a passing
verify. For visual changes, look at the preview SVGs (blue = first stroke,
red = last, dot = start, arrow = direction).

## Don'ts

- Don't add `transform` attributes, styling or extra top-level groups to the
  output; saxi relies on the plain structure.
- Don't delete or rewrite files in `01_input/`, `03_output/` or `04_material/`
  unless asked.
