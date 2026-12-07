#!/usr/bin/env python3
"""
build_a3_sheets.py

Archive-style pipeline for the "Feather" plotter SVGs:

    01_input/    drop new plotter SVGs in here
    02_archive/  every file this script has already processed is moved here
    03_output/   timestamped A3 print sheets land here

Each run picks up whatever is currently sitting in 01_input, arranges it into
A3 sheets (4x2 grid of A6 cards, 8 cards/sheet), writes the timestamped
sheet(s) to 03_output, and moves the processed source files into 02_archive
so the next run only ever picks up newly-added plots.

For each source file:
  - the true drawn bounding box is computed (via svgelements, which accounts for
    each path's individual transform matrix), NOT the nominal 1920x1200 canvas
  - the artwork is rotated 90 degrees about its own center (the feathers are
    wide/landscape, A6 cells are portrait -- rotating lets each card use a
    noticeably larger scale) then uniformly scaled and centered inside a
    content area within each A6 cell (leaving a margin)
  - the original <path> elements are copied verbatim (colors/stroke-widths
    preserved as-is -- both the white-stroke and black-stroke halves are kept,
    since the physical plot uses two pens)
  - the source canvas rect / clipPath (an unused bounding box, invisible in the
    original render) is dropped rather than carried forward

Each output sheet is a real-world-sized SVG (mm units, A3 landscape:
420 x 297mm) with the 4x2 grid of A6 cells (105 x 148.5mm each -- exactly
tiling an A3 sheet), plus subtle black L-shaped corner/register marks at every
cell corner for trimming. The last sheet in a run may be partially filled if
the number of new files isn't a multiple of 8 -- that's fine.

Usage:
    python3 build_a3_sheets.py [--input-dir DIR] [--archive-dir DIR]
                                [--output-dir DIR] [--count N]
                                [--rotate DEGREES] [--no-archive]

Requires: pip install svgelements
"""

import argparse
import re
import shutil
from datetime import datetime
from pathlib import Path

import math

from svgelements import SVG, Matrix, Path as SEPath

# ---- layout constants (mm) ------------------------------------------------

SHEET_W, SHEET_H = 420.0, 297.0        # A3 landscape
COLS, ROWS = 4, 2                       # 4x2 grid -> 8 cards/sheet
CELL_W = SHEET_W / COLS                 # 105.0mm
CELL_H = SHEET_H / ROWS                 # 148.5mm  (A6 nominal height 148mm,
                                         #           +0.5mm from ISO rounding)
CARD_MARGIN = 10.0                      # blank margin inside each cell, mm
CONTENT_W = CELL_W - 2 * CARD_MARGIN
CONTENT_H = CELL_H - 2 * CARD_MARGIN

ROTATE_DEG = 90                         # rotate each artwork about its own
                                         # center before fitting (0 to disable)

CORNER_MARK_LEN = 4.0                   # mm, length of each tick's arm
CORNER_MARK_STROKE = 0.15               # mm, subtle/thin
CORNER_MARK_COLOR = "black"

FILES_PER_SHEET = COLS * ROWS           # 8

PATH_RE = re.compile(r"<path\b[^>]*?/>", re.DOTALL)


def natural_key(p: Path):
    m = re.search(r"(\d+)", p.stem)
    return (int(m.group(1)) if m else 0, p.name)


def compute_bbox(svg_path: Path):
    """True drawn bounding box of all <path> elements, honoring each path's
    own transform matrix (not just the nominal canvas size)."""
    doc = SVG.parse(str(svg_path))
    xs, ys = [], []
    for el in doc.elements():
        if el.__class__.__name__ != "Path":
            continue
        bb = el.bbox()
        if bb is None:
            continue
        x0, y0, x1, y1 = bb
        xs += [x0, x1]
        ys += [y0, y1]
    if not xs:
        raise ValueError(f"No path geometry found in {svg_path}")
    return min(xs), min(ys), max(xs), max(ys)


def extract_paths(svg_text: str):
    """Pull out the raw <path .../> tags verbatim (keeps original stroke
    colors / widths untouched)."""
    return PATH_RE.findall(svg_text)


TRANSFORM_ATTR_RE = re.compile(r'transform="([^"]*)"')
D_ATTR_RE = re.compile(r'd="([^"]*)"')
STROKE_WIDTH_ATTR_RE = re.compile(r'stroke-width="([^"]*)"')


def _fmt(n: float) -> str:
    """Compact float formatting (no sci notation, no trailing zeros, and
    snap near-zero noise to a clean 0)."""
    if abs(n) < 1e-9:
        n = 0.0
    s = f"{n:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def bake_path_absolute(path_tag: str, outer: Matrix) -> str:
    """Recompute the path's `d` data as absolute, already-transformed
    coordinates, and drop the transform attribute entirely (rather than
    leaving a single flattened matrix() on the path).

    saxi's SVG importer doesn't appear to understand matrix() transforms at
    all -- shapes plotted from a matrix-transformed path end up off in
    negative space, unaligned to the artboard. The only reliable path is to
    bake every transform (the path's own local matrix, plus the artwork's
    placement matrix) directly into the `d` coordinates, so the emitted
    <path> carries no transform attribute at all.
    """
    m_t = TRANSFORM_ATTR_RE.search(path_tag)
    m_d = D_ATTR_RE.search(path_tag)
    if m_d is None:
        return path_tag  # nothing to bake (shouldn't happen for real paths)

    local = Matrix(m_t.group(1)) if m_t else Matrix()
    combined = local * outer

    geom = SEPath(m_d.group(1))
    geom.transform = combined
    new_d = geom.d()

    new_tag = path_tag
    if m_t:
        new_tag = TRANSFORM_ATTR_RE.sub("", new_tag)
    new_tag = D_ATTR_RE.sub(lambda _: f'd="{new_d}"', new_tag)

    # the transform used to scale the rendered stroke width implicitly;
    # now that geometry is baked to absolute coordinates, scale the
    # stroke-width attribute itself by the same (uniform) linear factor.
    m_sw = STROKE_WIDTH_ATTR_RE.search(new_tag)
    if m_sw:
        try:
            sw = float(m_sw.group(1))
        except ValueError:
            sw = None
        if sw is not None:
            scale_factor = math.sqrt(abs(combined.a * combined.d - combined.b * combined.c))
            new_sw = _fmt(sw * scale_factor)
            new_tag = STROKE_WIDTH_ATTR_RE.sub(f'stroke-width="{new_sw}"', new_tag, count=1)

    # collapse the space left behind by the removed transform attribute
    new_tag = re.sub(r"\s{2,}", " ", new_tag).replace("<path ", "<path ", 1)
    return new_tag


STROKE_ATTR_RE = re.compile(r'stroke="([^"]*)"')


def build_artwork_paths(svg_path: Path, target_cx: float, target_cy: float,
                         rotate_deg: float = ROTATE_DEG):
    """Bake this card's paths to absolute coordinates and split them by pen
    color (white-stroke vs black-stroke -- the physical plot uses two pens,
    one per layer). Returns (white_group, black_group, other_paths):
    white_group/black_group are ready-to-embed `<g data-source="...">` XML
    strings (empty string if that card has no paths of that color), and
    other_paths is a list of any baked path tags whose stroke didn't match
    either "white" or "black" (should be empty in practice; surfaced so the
    caller can warn instead of silently dropping geometry)."""
    x0, y0, x1, y1 = compute_bbox(svg_path)
    w, h = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0

    # after a 90 (or 270) degree rotation about the bbox center, the
    # effective footprint's width/height are swapped for fitting purposes
    if rotate_deg % 180 == 90:
        fit_w, fit_h = h, w
    else:
        fit_w, fit_h = w, h

    scale = min(CONTENT_W / fit_w, CONTENT_H / fit_h)

    # outer placement matrix, applied right-to-left: rotate about (cx,cy)
    # first (this keeps the shape's own center fixed at (cx,cy)), then
    # recenter that point to the origin, then scale (about the origin),
    # then move the origin out to the cell's target center.
    outer = Matrix(
        f"translate({target_cx:.4f},{target_cy:.4f}) "
        f"scale({scale:.6f}) "
        f"translate({-cx:.4f},{-cy:.4f}) "
        f"rotate({rotate_deg},{cx:.4f},{cy:.4f})"
    )

    svg_text = svg_path.read_text(encoding="utf-8")
    baked = [bake_path_absolute(p, outer) for p in extract_paths(svg_text)]

    white, black, other = [], [], []
    for p in baked:
        m = STROKE_ATTR_RE.search(p)
        color = m.group(1).strip().lower() if m else ""
        if color == "white":
            white.append(p)
        elif color == "black":
            black.append(p)
        else:
            other.append(p)

    # the wrapping <g> here carries no transform of its own -- it's purely
    # a label for traceability, so it can't reintroduce the nested-transform
    # composition problem this function exists to avoid.
    def _group(paths):
        if not paths:
            return ""
        inner = "\n".join(f"\t\t\t{p}" for p in paths)
        return f'\t\t<g data-source="{svg_path.name}">\n{inner}\n\t\t</g>'

    return _group(white), _group(black), other


def corner_mark(x: float, y: float, dx: int, dy: int) -> str:
    """One L-shaped tick at grid point (x,y), with arms extending inward in
    the direction (dx,dy) (each +-1)."""
    x2 = x + dx * CORNER_MARK_LEN
    y2 = y + dy * CORNER_MARK_LEN
    return (
        f'<path d="M{x:.3f},{y:.3f} L{x2:.3f},{y:.3f} '
        f'M{x:.3f},{y:.3f} L{x:.3f},{y2:.3f}" '
        f'fill="none" stroke="{CORNER_MARK_COLOR}" '
        f'stroke-width="{CORNER_MARK_STROKE}"/>'
    )


def build_cell_corner_marks(col: int, row: int) -> str:
    ox, oy = col * CELL_W, row * CELL_H
    corners = [
        (ox, oy, 1, 1),                     # top-left
        (ox + CELL_W, oy, -1, 1),           # top-right
        (ox, oy + CELL_H, 1, -1),           # bottom-left
        (ox + CELL_W, oy + CELL_H, -1, -1), # bottom-right
    ]
    marks = [corner_mark(x, y, dx, dy) for x, y, dx, dy in corners]
    return "\n\t\t".join(marks)


def build_sheet(files, sheet_index: int, rotate_deg: float = ROTATE_DEG) -> str:
    white_groups = []
    black_groups = []
    marks = []
    for i, f in enumerate(files):
        col, row = i % COLS, i // COLS
        target_cx = col * CELL_W + CELL_W / 2.0
        target_cy = row * CELL_H + CELL_H / 2.0
        white_g, black_g, other = build_artwork_paths(f, target_cx, target_cy, rotate_deg)
        if white_g:
            white_groups.append(white_g)
        if black_g:
            black_groups.append(black_g)
        if other:
            print(f"warning: {f.name} has {len(other)} path(s) with a "
                  f"stroke color other than white/black -- dropped, not "
                  f"assigned to either pen layer")
        marks.append(f"\t\t{build_cell_corner_marks(col, row)}")

    white_xml = "\n".join(white_groups)
    black_xml = "\n".join(black_groups)
    marks_xml = "\n".join(marks)

    return f'''<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     width="{SHEET_W}mm" height="{SHEET_H}mm" viewBox="0 0 {SHEET_W} {SHEET_H}">
\t<!-- A3 sheet {sheet_index}: {len(files)} artworks in a {COLS}x{ROWS} A6 grid -->
\t<!-- artwork: white-pen strokes -->
\t<g id="white-strokes">
{white_xml}
\t</g>
\t<!-- artwork: black-pen strokes -->
\t<g id="black-strokes">
{black_xml}
\t</g>
\t<!-- corner cut/register marks -->
\t<g id="cut-marks">
{marks_xml}
\t</g>
</svg>
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default="01_input",
                     help="folder to pick up new plotter SVGs from")
    ap.add_argument("--archive-dir", default="02_archive",
                     help="processed source files are moved here")
    ap.add_argument("--output-dir", default="03_output",
                     help="timestamped A3 sheets are written here")
    ap.add_argument("--count", type=int, default=None,
                     help="limit how many files from --input-dir to process "
                          "this run (default: all files currently there)")
    ap.add_argument("--rotate", type=float, default=ROTATE_DEG,
                     help="degrees to rotate each artwork about its own "
                          "center before fitting (default 90, use 0 to "
                          "disable)")
    ap.add_argument("--no-archive", action="store_true",
                     help="don't move processed files into --archive-dir "
                          "(useful for a dry run / re-rendering)")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    archive_dir = Path(args.archive_dir)
    output_dir = Path(args.output_dir)
    archive_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    svg_files = sorted(input_dir.glob("*.svg"), key=natural_key)
    if args.count is not None:
        svg_files = svg_files[: args.count]

    if not svg_files:
        print(f"No SVGs found in {input_dir} -- nothing to do.")
        return

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    n_sheets = (len(svg_files) + FILES_PER_SHEET - 1) // FILES_PER_SHEET
    for s in range(n_sheets):
        chunk = svg_files[s * FILES_PER_SHEET:(s + 1) * FILES_PER_SHEET]
        sheet_xml = build_sheet(chunk, s + 1, args.rotate)
        out_path = output_dir / f"a3_sheet_{s + 1}_{timestamp}.svg"
        out_path.write_text(sheet_xml, encoding="utf-8")
        print(f"wrote {out_path} ({len(chunk)} cards: "
              f"{', '.join(f.name for f in chunk)})")

    if not args.no_archive:
        for f in svg_files:
            dest = archive_dir / f.name
            if dest.exists():
                dest = archive_dir / f"{f.stem}_{timestamp}{f.suffix}"
            shutil.move(str(f), str(dest))
        print(f"archived {len(svg_files)} source file(s) to {archive_dir}")


if __name__ == "__main__":
    main()
