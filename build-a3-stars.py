#!/usr/bin/env python3
"""
build-a3-stars.py

Builds A3 plot sheets (landscape, 4x2 grid of A6 cards) from the star SVGs in
01_input, for painting with the AxiDraw.

Each sheet has four layers (top-level groups, which saxi splits by group id),
in plot order:

  1-markers        paint markers for the big stars (a circle at each star
                   center, where the paint goes) and L-shaped cut marks at
                   every card corner
  2-stars          one big star per card, random size (0.5x to 2x of --scale),
                   random offset (up to +-45 mm) from the card center, so
                   neighbouring stars overlap
  3-markers-small  paint markers for the small stars
  4-stars-small    a second, smaller star per card (0.25x to 0.5x of --scale),
                   at least 30 mm away from the big star's center, never the
                   same shape as the big star on that card

--no-small gives the old two-layer sheet.
             Every star goes through center-out.py: strokes start at their
             innermost point, run outwards and are ordered from the star's
             center outwards. Stars are plotted card by card.

Star geometry that would leave the sheet is clipped at the sheet edge. All
transforms are baked into absolute coordinates (mm, viewBox = 420 x 297).

Picking: stack picker (one stack for the big stars, one for the small ones). All inputs are shuffled into a stack and dealt from the
top; the stack is only reshuffled when empty, so every star is used equally
often (within one) and no star repeats until every input has been used. With
--sheets N the stack carries over between the sheets of one run.

--seed makes a run reproducible. File names carry a timestamp and the seed:
a3-stars-YYYYMMDD-HHMMSS-seed-N.svg (generation time is also noted inside).

saxi settings (otherwise saxi undoes the ordering or rescales the sheet):
  sort paths      OFF   (it reorders and reverses paths)
  fit page        OFF   (1:1, the sheet is already A3)
  margin          0     (or "crop to margins" OFF)
  path joining    0
  layer by group  ON    (saxi picks this automatically for this file)

Usage:
    python3 build-a3-stars.py                  # one sheet, random seed
    python3 build-a3-stars.py --sheets 3       # three sheets
    python3 build-a3-stars.py --seed 1234      # reproduce a sheet
    python3 build-a3-stars.py --scale 1.8 --jitter 10

Requires: pip install svgelements   (and center-out.py next to this script)
"""

import argparse
import importlib.util
import math
import random
import sys
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path as FsPath

from svgelements import Path, Move, Close, Line, CubicBezier

HERE = FsPath(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("center_out", HERE / "center-out.py")
co = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(co)

# ---- layout (mm) -------------------------------------------------------------

SHEET_W, SHEET_H = 420.0, 297.0          # A3 landscape
COLS, ROWS = 4, 2
CELL_W, CELL_H = SHEET_W / COLS, SHEET_H / ROWS   # 105 x 148.5 (A6)

SCALE = 2.2          # star size relative to the source artboard mapped onto
                     # one A6 card (1.0 = original size on the card)
SIZE_MIN = 0.5      # each star gets a random size between SIZE_MIN and
SIZE_MAX = 2.0      # SIZE_MAX times SCALE (log-uniform: as many smaller as
                    # larger than SCALE)
JITTER = 45.0        # max random offset of the star center, mm, in x and y
CENTER_INSET = 10.0  # star centers (= paint markers) stay this far inside the
                     # sheet, however large the jitter
EDGE_MARGIN = 0.0    # stars are clipped this far inside the sheet edge, mm

SMALL_SIZE_MIN = 0.25  # second, smaller star per card: random size between
SMALL_SIZE_MAX = 0.5   # these factors of SCALE (log-uniform)
SMALL_DISTANCE = 30.0  # min distance between the small and the big star center, mm

STAR_WIDTH = 0.3
MARKER_WIDTH = 0.2
PAINT_MARK_R = 2.0           # radius of the paint marker circle, mm
SMALL_MARK_R = 1.5           # radius of the small stars' paint marker, mm

# top-level groups (= saxi / Inkscape layers), in plot order
LAYERS = [  # id, label, stroke
    ("markers", "1-markers", "#e4002b"),
    ("stars", "2-stars", "#2f2912"),
    ("markers-small", "3-markers-small", "#f28c00"),
    ("stars-small", "4-stars-small", "#1f4e79"),
]
CUT_MARK_LEN = 2.5           # arm length of the cut marks, mm (feather: 4)

SVG_NS = "http://www.w3.org/2000/svg"
INK_NS = "http://www.inkscape.org/namespaces/inkscape"

# ---- stars -----------------------------------------------------------------


class Star:
    """One input star, cut and ordered center-out in its own units."""

    def __init__(self, svg_file, args):
        self.file = svg_file
        doc, subpaths, _ = co.load_subpaths(svg_file)
        if not subpaths:
            raise ValueError("no geometry")
        self.center = co.resolve_center(args.center, doc, subpaths)
        self.unit = CELL_W / doc.viewbox.width      # source units -> mm at 1:1
        self.raw = [sp["segs"] for sp in subpaths]  # for verification
        self.offset = 0.0 if co.declared_center(doc) is not None else \
            abs(co.bbox_center(subpaths) - self.center)
        strokes = []
        for sp in subpaths:
            strokes += co.process_subpath(sp, self.center, args.circle_tol,
                                          args.cut_tol, args.dot_size)
        # one paint per star: order all strokes together, whatever their color
        self.strokes = co.order_strokes(strokes, self.center, args.band)


def place(segs, star, origin, k):
    """Map star units to sheet mm: center -> origin, scale by k."""
    return [tuple(origin + (p - star.center) * k for p in s) for s in segs]


# ---- clipping to the sheet ---------------------------------------------------


def _crossings(seg, axis, value, n=64):
    """Parameters t in (0,1) where the segment crosses x=value (axis 0) or
    y=value (axis 1)."""
    f = (lambda t: co.seg_point(seg, t).real - value) if axis == 0 else \
        (lambda t: co.seg_point(seg, t).imag - value)
    ts = []
    prev_t, prev_v = 0.0, f(0.0)
    for k in range(1, n + 1):
        t = k / n
        v = f(t)
        if (prev_v < 0) != (v < 0):
            a, b = prev_t, t
            for _ in range(50):
                m = (a + b) / 2
                if (f(a) < 0) == (f(m) < 0):
                    a = m
                else:
                    b = m
            ts.append((a + b) / 2)
        prev_t, prev_v = t, v
    return [t for t in ts if 1e-9 < t < 1 - 1e-9]


def clip_stroke(segs, closed, box):
    """Clip a stroke to box=(x0,y0,x1,y1). Returns a list of (segs, closed)."""
    x0, y0, x1, y1 = box

    def inside(p):
        return x0 - 1e-6 <= p.real <= x1 + 1e-6 and y0 - 1e-6 <= p.imag <= y1 + 1e-6

    parts = []  # (subsegment, is_inside)
    for s in segs:
        ts = sorted(set(_crossings(s, 0, x0) + _crossings(s, 0, x1) +
                        _crossings(s, 1, y0) + _crossings(s, 1, y1)))
        rest, done = s, 0.0
        for t in ts:
            a, rest = co.seg_split(rest, (t - done) / (1 - done))
            done = t
            parts.append((a, inside(co.seg_point(a, 0.5))))
        parts.append((rest, inside(co.seg_point(rest, 0.5))))

    if all(ins for _, ins in parts):
        return [(segs, closed)]
    pieces, cur = [], []
    for sub, ins in parts:
        if ins:
            cur.append(sub)
        elif cur:
            pieces.append(cur)
            cur = []
    if cur:
        pieces.append(cur)
    return [(co.clean(p), False) for p in pieces if co.clean(p)]


# ---- markers -----------------------------------------------------------------


def circle_d(c, r):
    return (f"M{co.fmt(c.real + r)},{co.fmt(c.imag)} "
            f"A{co.fmt(r)},{co.fmt(r)} 0 1 1 {co.fmt(c.real - r)},{co.fmt(c.imag)} "
            f"A{co.fmt(r)},{co.fmt(r)} 0 1 1 {co.fmt(c.real + r)},{co.fmt(c.imag)} Z")


def cut_marks():
    """One mark per grid point, every arm drawn once: + inside the sheet,
    T on the edges, L in the corners. Arms only point along cut lines that
    exist (into the sheet)."""
    out = []
    for j in range(ROWS + 1):
        for i in range(COLS + 1):
            x, y = i * CELL_W, j * CELL_H
            left, right = i > 0, i < COLS
            up, down = j > 0, j < ROWS
            x0 = x - CUT_MARK_LEN if left else x
            x1 = x + CUT_MARK_LEN if right else x
            y0 = y - CUT_MARK_LEN if up else y
            y1 = y + CUT_MARK_LEN if down else y
            if (left or right) and (up or down) and not (left and right) and not (up and down):
                # corner: one L in a single stroke
                hx = x0 if left else x1
                vy = y0 if up else y1
                out.append(f"M{co.fmt(hx)},{co.fmt(y)} L{co.fmt(x)},{co.fmt(y)} L{co.fmt(x)},{co.fmt(vy)}")
                continue
            out.append(f"M{co.fmt(x0)},{co.fmt(y)} L{co.fmt(x1)},{co.fmt(y)}")
            out.append(f"M{co.fmt(x)},{co.fmt(y0)} L{co.fmt(x)},{co.fmt(y1)}")
    return out


# ---- sheet -------------------------------------------------------------------


def place_star(star, origin, size, args, box):
    """Scale and move a star onto the sheet and clip it. Returns a placement."""
    k = star.unit * args.scale * size
    strokes = []
    for s in star.strokes:
        pieces = clip_stroke(place(s["segs"], star, origin, k), s["closed"], box)
        for segs, closed in pieces:
            # a clipped piece (e.g. of a circle on the sheet edge) may run
            # back towards the center: turn it around
            if len(pieces) > 1 or closed != s["closed"]:
                if abs(co.end_of(segs) - origin) < abs(co.start_of(segs) - origin):
                    segs = co.reverse_path(segs)
            strokes.append((segs, closed))
    return dict(star=star, origin=origin, k=k, size=size, strokes=strokes)


def random_center(rng, col, row, jitter):
    x = (col + 0.5) * CELL_W + rng.uniform(-jitter, jitter)
    y = (row + 0.5) * CELL_H + rng.uniform(-jitter, jitter)
    return complex(min(max(x, CENTER_INSET), SHEET_W - CENTER_INSET),
                   min(max(y, CENTER_INSET), SHEET_H - CENTER_INSET))


def log_uniform(rng, lo, hi):
    return math.exp(rng.uniform(math.log(lo), math.log(hi)))


def build_sheet(stars, rng, args):
    """Returns (svg text, cards) where cards hold what verify() needs."""
    box = (args.edge_margin, args.edge_margin,
           SHEET_W - args.edge_margin, SHEET_H - args.edge_margin)
    cards = []
    for idx in range(COLS * ROWS):
        col, row = idx % COLS, idx // COLS
        star = args.deck(rng)
        big = place_star(star, random_center(rng, col, row, args.jitter),
                         log_uniform(rng, args.size_min, args.size_max), args, box)
        small = None
        if not args.no_small:
            small_star = args.small_deck(rng, avoid=star)
            # keep the small star's paint dot away from the big one's
            best = None
            for _ in range(100):
                o = random_center(rng, col, row, args.jitter)
                if best is None or abs(o - big["origin"]) > abs(best - big["origin"]):
                    best = o
                if abs(o - big["origin"]) >= args.small_distance:
                    break
            small = place_star(small_star, best,
                               log_uniform(rng, args.small_size_min, args.small_size_max), args, box)
        cards.append(dict(col=col, row=row, big=big, small=small))

    def marker_paths(key, radius):
        return [f'    <path data-card="{i}" d="{circle_d(c[key]["origin"], radius)}"/>\n'
                for i, c in enumerate(cards, 1) if c[key]]

    def star_paths(key, label):
        out = []
        for i, c in enumerate(cards, 1):
            p = c[key]
            if not p:
                continue
            out.append(f'    <!-- card {i}{label}: {p["star"].file.name}, size x{p["size"]:.2f}, '
                       f'center {co.fmt(p["origin"].real)},{co.fmt(p["origin"].imag)} -->\n')
            out += [f'    <path data-card="{i}" d="{co.segs_to_d(segs, closed)}"/>\n'
                    for segs, closed in p["strokes"]]
        return out

    content = {
        "markers": marker_paths("big", PAINT_MARK_R)
        + [f'    <path d="{d}"/>\n' for d in cut_marks()],
        "stars": star_paths("big", ""),
        "markers-small": marker_paths("small", SMALL_MARK_R),
        "stars-small": star_paths("small", " small"),
    }
    groups = []
    for gid, label, stroke in LAYERS:
        if gid.endswith("-small") and args.no_small:
            continue
        width = MARKER_WIDTH if gid.startswith("markers") else STAR_WIDTH
        groups.append(f'  <g id="{gid}" inkscape:groupmode="layer" inkscape:label="{label}" '
                      f'fill="none" stroke="{stroke}" stroke-width="{width}">\n'
                      + "".join(content[gid]) + '  </g>\n')

    small_info = ("" if args.no_small else
                  f", small x{args.small_size_min}-{args.small_size_max}")
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="{SVG_NS}" xmlns:inkscape="{INK_NS}" '
        f'width="{co.fmt(SHEET_W)}mm" height="{co.fmt(SHEET_H)}mm" '
        f'viewBox="0 0 {co.fmt(SHEET_W)} {co.fmt(SHEET_H)}">\n'
        f'  <!-- build-a3-stars.py, {args.generated}, seed {args.seed_used}, scale {args.scale} '
        f'x {args.size_min}-{args.size_max}{small_info}, jitter {args.jitter}mm -->\n'
        + "".join(groups) +
        '</svg>\n')
    return svg, cards


# ---- verification --------------------------------------------------------------


def segs_from_d(d):
    """Parse a d attribute into (segs, closed) subpaths (lines/cubics/arcs)."""
    out, cur, closed = [], [], False
    for seg in Path(d).segments():
        if isinstance(seg, Move):
            if cur:
                out.append((cur, closed))
            cur, closed = [], False
        elif isinstance(seg, Close):
            if abs(co._pt(seg.start) - co._pt(seg.end)) > 1e-6:
                cur.append((co._pt(seg.start), co._pt(seg.end)))
            closed = True
        elif isinstance(seg, Line):
            cur.append((co._pt(seg.start), co._pt(seg.end)))
        elif isinstance(seg, CubicBezier):
            cur.append((co._pt(seg.start), co._pt(seg.control1), co._pt(seg.control2), co._pt(seg.end)))
        else:  # arcs (marker circles)
            for cb in seg.as_cubic_curves():
                cur.append((co._pt(cb.start), co._pt(cb.control1), co._pt(cb.control2), co._pt(cb.end)))
    if cur:
        out.append((cur, closed))
    return out


def verify(out_file, cards, args, tol=0.01, eps=0.1):
    """Re-read the written sheet and check structure, geometry and ordering."""
    problems = []
    root = ET.parse(out_file).getroot()
    tag = lambda e: e.tag.split("}")[-1]
    paths = lambda g: [e for e in g.iter() if tag(e) == "path"]

    # structure: one top-level group per layer, no transforms, no nested ids
    expected = [gid for gid, _, _ in LAYERS if not (args.no_small and gid.endswith("-small"))]
    groups = [e for e in root if tag(e) == "g"]
    if [g.get("id") for g in groups] != expected:
        problems.append(f"top-level groups are {[g.get('id') for g in groups]}, expected {expected}")
        return problems
    if any(e.get("transform") for e in root.iter()):
        problems.append("output contains transform attributes")
    if any(tag(e) == "g" and e.get("id") for g in groups for e in g.iter() if e is not g):
        problems.append("nested group ids (saxi would split them into extra layers)")
    if len({g.get("stroke") for g in groups}) != len(groups):
        problems.append("layers share a stroke color")
    group = {g.get("id"): g for g in groups}

    # markers: one paint circle per star at its center, 4 cut marks per card
    def check_markers(gid, key):
        circles = [p for p in paths(group[gid]) if p.get("data-card")]
        if len(circles) != len(cards):
            problems.append(f"{gid}: {len(circles)} paint markers for {len(cards)} cards")
        for p in circles:
            c = cards[int(p.get("data-card")) - 1][key]
            (segs, closed), = segs_from_d(p.get("d"))
            pts = [q for _, _, q in co.sample_path(segs, 0.2)]
            if not closed or abs(sum(pts) / len(pts) - c["origin"]) > 0.05:
                problems.append(f"{gid}: marker {p.get('data-card')} is not centered on its star")
        return len(paths(group[gid])) - len(circles)

    check_markers("markers", "big")
    cut_segs = []
    for p in paths(group["markers"]):
        if not p.get("data-card"):
            for segs, _ in segs_from_d(p.get("d")):
                cut_segs += segs
    seen_pts, overlaps = {}, set()
    grid = {(round(i * CELL_W, 2), round(j * CELL_H, 2))
            for i in range(COLS + 1) for j in range(ROWS + 1)}
    for n, s in enumerate(cut_segs):  # samples along each line, 0.1 mm apart
        steps = max(1, int(round(co.seg_length(s) / 0.1)))
        for k in range(steps + 1):
            q = co.seg_point(s, k / steps)
            key = (round(q.real, 2), round(q.imag, 2))
            if key in seen_pts and seen_pts[key] != n and key not in grid:
                overlaps.add(key)  # drawn twice (a crossing only shares the grid point)
            seen_pts.setdefault(key, n)
    if overlaps:
        problems.append(f"cut marks: {len(overlaps)} points drawn twice, e.g. {sorted(overlaps)[0]}")
    for c in cards:  # every card corner has both arms pointing into the card
        for cx, cy, dx, dy in ((0, 0, 1, 1), (1, 0, -1, 1), (0, 1, 1, -1), (1, 1, -1, -1)):
            x, y = (c["col"] + cx) * CELL_W, (c["row"] + cy) * CELL_H
            for q in (complex(x + dx * 1.0, y), complex(x, y + dy * 1.0)):
                if (round(q.real, 2), round(q.imag, 2)) not in seen_pts:
                    problems.append(f"cut marks: card corner {co.fmt(x)},{co.fmt(y)} not marked")
    if not args.no_small:
        if check_markers("markers-small", "small"):
            problems.append("markers-small: unexpected extra paths")
        for i, c in enumerate(cards, 1):
            if c["small"]["star"] is c["big"]["star"] and len(args.stars) > 1:
                problems.append(f"card {i}: small star is the same as the big one")

    # stars
    x0 = y0 = args.edge_margin
    x1, y1 = SHEET_W - args.edge_margin, SHEET_H - args.edge_margin
    on_edge = lambda p: min(abs(p.real - x0), abs(p.real - x1), abs(p.imag - y0), abs(p.imag - y1)) < 1e-3

    def check_stars(gid, key):
        seen, by_card = [], {}
        for p in paths(group[gid]):
            if not p.get("data-card"):
                problems.append(f"{gid}: path without card number")
                continue
            i = int(p.get("data-card"))
            if not seen or seen[-1] != i:
                seen.append(i)
            by_card.setdefault(i, []).extend(segs_from_d(p.get("d")))
        if seen != list(range(1, len(cards) + 1)):
            problems.append(f"{gid}: not plotted card by card: {seen}")
        for i, card in enumerate(cards, 1):
            c = card[key]
            strokes = by_card.get(i, [])
            band = args.band * c["k"]
            run_max = -1.0
            for n, (segs, closed) in enumerate(strokes, 1):
                pts = [q for _, _, q in co.sample_path(segs, 0.25)]
                if any(not (x0 - tol <= q.real <= x1 + tol and y0 - tol <= q.imag <= y1 + tol) for q in pts):
                    problems.append(f"{gid} card {i} stroke {n}: leaves the sheet")
                s, e = co.start_of(segs), co.end_of(segs)
                ds = abs(s - c["origin"])
                if not on_edge(s):  # a stroke re-entering the sheet starts at the edge
                    _, _, dmin = co.locate_extreme(segs, c["origin"], "min")
                    if ds > dmin + tol:
                        problems.append(f"{gid} card {i} stroke {n}: does not start at its innermost point")
                    if ds < run_max - band - tol:
                        problems.append(f"{gid} card {i} stroke {n}: out of center-out order")
                    run_max = max(run_max, ds)
                if not closed and abs(e - c["origin"]) < ds - tol:
                    problems.append(f"{gid} card {i} stroke {n}: runs inwards")

            # geometry: the placed, clipped source drawing and the output must match
            star = c["star"]
            placed = [place(segs, star, c["origin"], c["k"]) for segs in star.raw]
            src = [q for segs in placed for _, _, q in co.sample_path(segs, 0.3)]
            src = [q for q in src if x0 + eps < q.real < x1 - eps and y0 + eps < q.imag < y1 - eps]
            fine_src = [q for segs in placed for _, _, q in co.sample_path(segs, 0.05)]
            out = [q for segs, _ in strokes for _, _, q in co.sample_path(segs, 0.3)]
            fine_out = [q for segs, _ in strokes for _, _, q in co.sample_path(segs, 0.05)]
            g_out, g_src = co._Grid(fine_out, eps), co._Grid(fine_src, eps)
            miss = sum(1 for q in src if not g_out.near(q, eps))
            extra = sum(1 for q in out if not g_src.near(q, eps))
            if miss:
                problems.append(f"{gid} card {i}: {miss} points of {star.file.name} missing")
            if extra:
                problems.append(f"{gid} card {i}: {extra} output points not on {star.file.name}")

    check_stars("stars", "big")
    if not args.no_small:
        check_stars("stars-small", "small")
    return problems


# ---- driver --------------------------------------------------------------------


def make_deck(stars):
    """Stack picker: shuffle all stars into a stack and deal from the top;
    reshuffle only when the stack is empty. Every star is dealt equally often
    (within one), and a reshuffle never deals the same star twice in a row."""
    pile, last = [], [None]

    def draw(rng, avoid=None):
        if not pile:
            pile.extend(stars)
            rng.shuffle(pile)
            if len(pile) > 1 and pile[-1] is last[0]:
                pile[0], pile[-1] = pile[-1], pile[0]
        if avoid is not None and len(stars) > 1 and pile[-1] is avoid:
            # take the next one instead and keep `avoid` for later
            if len(pile) == 1:
                rest = [s for s in stars if s is not avoid]
                rng.shuffle(rest)
                pile[:0] = rest
            pile[-1], pile[-2] = pile[-2], pile[-1]
        last[0] = pile.pop()
        return last[0]
    return draw


def main(argv=None):
    ap = argparse.ArgumentParser(description="A3 sheets of 8 overlapping, center-out ordered stars.",
                                 epilog="See the top of the file for the saxi settings.")
    ap.add_argument("files", nargs="*", type=FsPath, help="star SVGs (default: all in --input-dir)")
    ap.add_argument("--input-dir", type=FsPath, default=HERE / "01_input")
    ap.add_argument("--output-dir", type=FsPath, default=HERE / "03_output")
    ap.add_argument("--sheets", type=int, default=1)
    ap.add_argument("--seed", type=int, default=None, help="random seed (default: random)")
    ap.add_argument("--scale", type=float, default=SCALE,
                    help=f"star size, 1.0 = source artboard fills one A6 card (default {SCALE})")
    ap.add_argument("--size-min", type=float, default=SIZE_MIN,
                    help=f"smallest random size as a factor of --scale (default {SIZE_MIN})")
    ap.add_argument("--size-max", type=float, default=SIZE_MAX,
                    help=f"largest random size as a factor of --scale (default {SIZE_MAX})")
    ap.add_argument("--small-size-min", type=float, default=SMALL_SIZE_MIN,
                    help=f"smallest size of the second star, factor of --scale (default {SMALL_SIZE_MIN})")
    ap.add_argument("--small-size-max", type=float, default=SMALL_SIZE_MAX,
                    help=f"largest size of the second star, factor of --scale (default {SMALL_SIZE_MAX})")
    ap.add_argument("--small-distance", type=float, default=SMALL_DISTANCE,
                    help=f"min distance between small and big star center in mm (default {SMALL_DISTANCE})")
    ap.add_argument("--no-small", action="store_true", help="only one star per card")
    ap.add_argument("--jitter", type=float, default=JITTER,
                    help=f"max random offset of each star in mm (default {JITTER})")
    ap.add_argument("--edge-margin", type=float, default=EDGE_MARGIN,
                    help=f"clip stars this far inside the sheet edge in mm (default {EDGE_MARGIN})")
    ap.add_argument("--center", default="viewbox", help="star center: viewbox, bbox or X,Y (source units)")
    ap.add_argument("--band", type=float, default=co.BAND)
    ap.add_argument("--circle-tol", type=float, default=co.CIRCLE_TOL)
    ap.add_argument("--dot-size", type=float, default=co.DOT_SIZE)
    ap.add_argument("--cut-tol", type=float, default=co.CUT_TOL)
    ap.add_argument("--no-verify", action="store_true")
    args = ap.parse_args(argv)

    files = args.files or sorted(args.input_dir.glob("*.svg"))
    stars = []
    for f in files:
        try:
            stars.append(Star(f, args))
            if stars[-1].offset > 2.0:
                print(f"{f.name}: note: artwork is {stars[-1].offset:.1f} units off the page "
                      f"center -- if the star itself is off-center, its paint marker will be too")
        except ValueError as e:
            print(f"{f.name}: skipped ({e})")
    if not stars:
        print("no usable star SVGs")
        return 1

    args.seed_used = args.seed if args.seed is not None else random.randrange(10000)
    rng = random.Random(args.seed_used)
    args.deck = make_deck(stars)
    args.small_deck = make_deck(stars)
    args.stars = stars
    args.output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    args.generated = now.strftime("%Y-%m-%d %H:%M:%S")

    ok = True
    for n in range(1, args.sheets + 1):
        svg, cards = build_sheet(stars, rng, args)
        suffix = f"-{n}" if args.sheets > 1 else ""
        out = args.output_dir / f"a3-stars-{stamp}-seed-{args.seed_used}{suffix}.svg"
        out.write_text(svg, encoding="utf-8")
        n_strokes = sum(len(c[k]["strokes"]) for c in cards for k in ("big", "small") if c[k])
        print(f"wrote {out.name}: {n_strokes} star strokes")
        for i, c in enumerate(cards, 1):
            line = f"  card {i}: {c['big']['star'].file.stem} x{c['big']['size']:.2f}"
            if c["small"]:
                line += f" + small {c['small']['star'].file.stem} x{c['small']['size']:.2f}"
            print(line)
        if args.no_verify:
            continue
        problems = verify(out, cards, args)
        if problems:
            ok = False
            print(f"  VERIFY FAILED ({len(problems)}):")
            for p in problems[:20]:
                print(f"    - {p}")
        else:
            print(f"  verified: {2 if args.no_small else 4} layers, no transforms, markers on star centers, stars inside "
                  "the sheet, geometry intact, strokes start innermost and run outwards, "
                  "center-out order per card")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
