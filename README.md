# star-plots

Radial star drawings for painting with an AxiDraw pen plotter. A dot of paint
sits at the center of each star, and the plotter drags it outwards along the
spikes. Every stroke therefore starts at the point nearest the star's center
and runs outwards, and strokes are plotted from the center outwards.

The output is an A3 landscape sheet (420 × 297 mm) holding a 4 × 2 grid of A6
cards. Each card gets a big star, a small star and paint markers, with cut
marks at the card corners.

## Pipeline

```
generate-stars.py  →  01_input/*.svg  →  build-a3-stars.py  →  03_output/a3-stars-*.svg
                                              │
                                              └─ uses center-out.py (stroke cutting + ordering)
```

| Script | What it does |
| --- | --- |
| `generate-stars.py` | Generates random radial star SVGs into `01_input/` (spike count, profile, ends and length rhythm vary per star) |
| `center-out.py` | Cuts every shape into strokes that start at their innermost point and run outwards, then sorts them from the center outwards. Can run on its own to debug single stars |
| `build-a3-stars.py` | Lays out the A3 sheets: picks stars from `01_input/`, scales and offsets them, runs them through `center-out.py`, clips at the sheet edge, writes and checks the sheet |
| `build_a3_sheets.py` | **Legacy**, from the earlier "Feather" project. Not part of the star pipeline. It **moves** its inputs into `02_archive/`, so don't run it on `01_input/` |

## Folders

| Folder | Contents |
| --- | --- |
| `01_input/` | Star SVGs that `build-a3-stars.py` picks from (generated `gen-*.svg` files, optionally hand-drawn ones) |
| `02_debug/` | `center-out.py` output and colour-coded previews, debug PNGs |
| `03_output/` | Finished A3 plot sheets, named `a3-stars-YYYYMMDD-HHMMSS-seed-N.svg` |
| `04_material/` | Original hand-drawn Illustrator stars (`Star*.svg`) |
| `99_archive/` | Older plot sheets moved out of `03_output/` (ignored by git) |

## Setup

Python 3.10+ and one dependency:

```sh
pip install svgelements
```

## Usage

```sh
# 1. Generate stars (8 by default, into 01_input)
python3 generate-stars.py
python3 generate-stars.py --count 12 --seed 7

# 2. Build A3 sheets from everything in 01_input
python3 build-a3-stars.py                  # one sheet, random seed
python3 build-a3-stars.py --sheets 3       # three sheets
python3 build-a3-stars.py --seed 1234      # reproduce a sheet
python3 build-a3-stars.py --no-small       # only one star per card

# Optional: inspect the stroke order of single stars
python3 center-out.py                      # all of 01_input → 02_debug
python3 center-out.py 01_input/gen-1963-01-32-taper-in-round-pointy.svg
```

Every script has `--help` for all options. Both `build-a3-stars.py` and
`center-out.py` check their own output and exit with code 1 if a check fails.

### Generated star file names

```
gen-<seed>-<nn>-<spikes>-<profile>-<inner end>-<outer end>.svg
```

Profiles: `straight`, `taper-in`, `taper-out`, `bulge`. Ends: `round` or `pointy`.

## Sheet layers

Each sheet has four top-level groups, which saxi plots as separate layers in
this order:

1. `1-markers`: paint markers for the big stars and cut marks
2. `2-stars`: the big stars
3. `3-markers-small`: paint markers for the small stars
4. `4-stars-small`: the small stars

## Plotting with saxi

Use these settings, or saxi will undo the stroke order or rescale the sheet:

| Setting | Value |
| --- | --- |
| Sort paths | off |
| Fit page | off (the sheet is already A3, plot 1:1) |
| Margin | 0 (or "crop to margins" off) |
| Path joining | 0 |
| Layer by group | on |
