#!/usr/bin/env python3
"""
center-out.py

Re-orders and re-cuts star SVGs for painting with the AxiDraw: a dot of paint
sits in the center of the star, so every stroke should start as close to the
center as possible and move outwards, and strokes should be plotted from the
center outwards.

What happens to each shape:

  * Closed shapes (rays, spikes, lenses, capsules, star outlines ...) are cut
    at every inner and outer turning point (every point where the outline
    switches between moving away from and towards the center). Each piece
    starts at its inner end and runs outwards. A teardrop ray becomes two
    halves, a zigzag star outline one stroke per edge.
  * Round closed shapes (<circle>/<ellipse>, paths that are close to round
    and tiny dots) stay closed. Their start point is moved to the
    point closest to the center, direction is kept.
  * Open paths are cut the same way and every piece is turned so it starts
    at the end nearer the center.
  * All strokes are sorted center-out: grouped into rings ("bands") by the
    distance of their start point, and within a ring clockwise starting at
    12 o'clock.
  * Styling of the source (classes, style attributes, colors, stroke widths,
    fill rules ...) is dropped. The output is one plain group of paths with
    fill none and a single neutral stroke.

Transforms, groups, arcs and quadratic curves are baked into absolute cubic /
line geometry. viewBox and absolute width/height of the source are kept, so
the output plots at the same size as the input.

Every run re-processes all SVGs in the input folder (inputs are never moved),
writes one SVG per input to the output folder, a colour-coded preview
(blue = first, red = last, dot = start, arrow = direction) to the preview
folder, and verifies each output. The exit code is 1 if any check fails.

Usage:
    python3 center-out.py                      # all SVGs in 01_input
    python3 center-out.py 01_input/Star3.svg   # single file(s)
    python3 center-out.py --center bbox        # center = artwork bbox center
    python3 center-out.py --center 148.8,209.8 # explicit center (user units)

Requires: pip install svgelements
"""

import argparse
import math
import sys
from pathlib import Path as FsPath

from svgelements import (
    SVG, Shape, Path, Move, Close, Line, QuadraticBezier, CubicBezier, Arc,
    Circle, Ellipse,
)

# ---- defaults (SVG user units; the Illustrator files use pt) --------------

BAND = 2.0          # strokes whose start distance lies within this range of
                    # the first stroke of a ring are treated as one ring and
                    # sorted by angle
CIRCLE_TOL = 0.2    # closed path counts as round if (rmax - rmin) / rmean
                    # is below this
DOT_SIZE = 1.5      # closed shapes no larger than this are dots and stay
                    # closed even if they are not perfectly round
CUT_TOL = 0.5       # open paths are only cut at an interior extreme if it is
                    # at least this much nearer/farther than the endpoints
SAMPLE_STEP = 0.25  # sampling distance used for searching extremes
EPS = 1e-9
OUT_STROKE = "black"
OUT_WIDTH = 0.5

# ---- segment geometry ------------------------------------------------------
# A segment is a tuple of complex numbers: (p0, p1) is a line,
# (p0, c1, c2, p1) is a cubic bezier.


def seg_point(s, t):
    if len(s) == 2:
        return s[0] + (s[1] - s[0]) * t
    p0, c1, c2, p1 = s
    mt = 1.0 - t
    return mt * mt * mt * p0 + 3 * mt * mt * t * c1 + 3 * mt * t * t * c2 + t * t * t * p1


def seg_split(s, t):
    if len(s) == 2:
        m = seg_point(s, t)
        return (s[0], m), (m, s[1])
    p0, c1, c2, p1 = s
    a = p0 + (c1 - p0) * t
    b = c1 + (c2 - c1) * t
    c = c2 + (p1 - c2) * t
    d = a + (b - a) * t
    e = b + (c - b) * t
    f = d + (e - d) * t
    return (p0, a, d, f), (f, e, c, p1)


def seg_reverse(s):
    return tuple(reversed(s))


def seg_length(s, n=24):
    if len(s) == 2:
        return abs(s[1] - s[0])
    pts = [seg_point(s, i / n) for i in range(n + 1)]
    return sum(abs(pts[i + 1] - pts[i]) for i in range(n))


def seg_tangent(s, t):
    if len(s) == 2:
        return s[1] - s[0]
    p0, c1, c2, p1 = s
    mt = 1.0 - t
    d = 3 * mt * mt * (c1 - p0) + 6 * mt * t * (c2 - c1) + 3 * t * t * (p1 - c2)
    if abs(d) < EPS:  # degenerate handle, fall back to chord
        d = seg_point(s, min(1.0, t + 1e-3)) - seg_point(s, max(0.0, t - 1e-3))
    return d


def path_length(segs):
    return sum(seg_length(s) for s in segs)


def reverse_path(segs):
    return [seg_reverse(s) for s in reversed(segs)]


def start_of(segs):
    return segs[0][0]


def end_of(segs):
    return segs[-1][-1]


def sample_path(segs, step=SAMPLE_STEP):
    """Yield (segment index, t, point) along the path, including endpoints."""
    for i, s in enumerate(segs):
        n = max(4, int(math.ceil(seg_length(s) / step)))
        for k in range(n + (1 if i == len(segs) - 1 else 0)):
            t = k / n
            yield i, t, seg_point(s, t)


def locate_extreme(segs, center, mode, step=SAMPLE_STEP):
    """Find (segment index, t, distance) of the point nearest to (mode='min')
    or farthest from (mode='max') the center."""
    sign = 1.0 if mode == "min" else -1.0
    best = None
    for i, t, p in sample_path(segs, step):
        d = sign * abs(p - center)
        if best is None or d < best[0]:
            best = (d, i, t)
    _, i, t = best
    i, t = refine_extreme(segs, center, i, t, mode, step)
    return i, t, abs(seg_point(segs[i], t) - center)


def split_at(segs, i, t, tol=1e-7):
    """Split a segment list at (i, t) -> (before, after)."""
    if t <= tol:
        return segs[:i], segs[i:]
    if t >= 1 - tol:
        return segs[:i + 1], segs[i + 1:]
    a, b = seg_split(segs[i], t)
    return segs[:i] + [a], [b] + segs[i + 1:]


def clean(segs, tol=1e-6):
    return [s for s in segs if seg_length(s) > tol]


def extent(segs):
    pts = [p for _, _, p in sample_path(segs, step=0.5)]
    xs, ys = [p.real for p in pts], [p.imag for p in pts]
    return max(max(xs) - min(xs), max(ys) - min(ys))


def roundness(segs):
    """(rmax - rmin) / rmean around the length-weighted centroid."""
    pts = [p for _, _, p in sample_path(segs, step=0.1)]
    if len(pts) < 3:
        return float("inf")
    w, cx = 0.0, 0j
    for a, b in zip(pts, pts[1:]):
        l = abs(b - a)
        w += l
        cx += (a + b) / 2 * l
    if w < EPS:
        return float("inf")
    cx /= w
    r = [abs(p - cx) for p in pts]
    mean = sum(r) / len(r)
    return (max(r) - min(r)) / mean if mean > EPS else float("inf")


# ---- loading ---------------------------------------------------------------


def _pt(p):
    return complex(p.x, p.y)


def load_subpaths(svg_file):
    """Return (doc, list of subpath dicts) with all geometry baked to absolute
    user-unit coordinates."""
    doc = SVG.parse(str(svg_file), reify=True)
    subpaths = []
    empty = 0
    for el in doc.elements():
        if not isinstance(el, Shape):
            continue
        if el.values.get("display") == "none" or el.values.get("visibility") == "hidden":
            continue
        is_round_el = isinstance(el, (Circle, Ellipse))
        p = abs(Path(el))
        cur, start, closed = [], None, False

        def flush():
            nonlocal cur, start, closed, empty
            segs = clean(cur)
            if segs:
                if not closed and abs(start_of(segs) - end_of(segs)) < 1e-3:
                    closed = True
                subpaths.append(dict(segs=segs, closed=closed, round_el=is_round_el))
            elif start is not None:
                empty += 1
            cur, start, closed = [], None, False

        for seg in p.segments():
            if isinstance(seg, Move):
                flush()
                start = _pt(seg.end)
            elif isinstance(seg, Close):
                if seg.start is not None and seg.end is not None and abs(_pt(seg.start) - _pt(seg.end)) > 1e-6:
                    cur.append((_pt(seg.start), _pt(seg.end)))
                closed = True
                flush()
            elif isinstance(seg, Line):
                cur.append((_pt(seg.start), _pt(seg.end)))
            elif isinstance(seg, QuadraticBezier):
                p0, q, p1 = _pt(seg.start), _pt(seg.control), _pt(seg.end)
                cur.append((p0, p0 + 2 / 3 * (q - p0), p1 + 2 / 3 * (q - p1), p1))
            elif isinstance(seg, CubicBezier):
                cur.append((_pt(seg.start), _pt(seg.control1), _pt(seg.control2), _pt(seg.end)))
            elif isinstance(seg, Arc):
                for cb in seg.as_cubic_curves():
                    cur.append((_pt(cb.start), _pt(cb.control1), _pt(cb.control2), _pt(cb.end)))
            if start is None and cur:
                start = cur[0][0]
        flush()
    return doc, subpaths, empty


# ---- cutting / orienting ---------------------------------------------------


def is_round(sp, circle_tol, dot_size=DOT_SIZE):
    """Closed shapes that stay closed: circles/ellipses, near-round paths and
    tiny dots."""
    return sp["closed"] and (sp["round_el"] or extent(sp["segs"]) <= dot_size
                             or roundness(sp["segs"]) <= circle_tol)


def refine_extreme(segs, center, i, t, mode, step=SAMPLE_STEP):
    """Refine a sampled extreme at (i, t) with a golden section search."""
    sign = 1.0 if mode == "min" else -1.0
    s = segs[i]
    n = max(4, int(math.ceil(seg_length(s) / step)))
    lo, hi = max(0.0, t - 1.0 / n), min(1.0, t + 1.0 / n)
    f = lambda u: sign * abs(seg_point(s, u) - center)
    gr = (math.sqrt(5) - 1) / 2
    a, b = lo, hi
    c, d = b - gr * (b - a), a + gr * (b - a)
    for _ in range(60):
        if f(c) < f(d):
            b = d
        else:
            a = c
        c, d = b - gr * (b - a), a + gr * (b - a)
    tr = (a + b) / 2
    for cand in (lo, hi):
        if f(cand) < f(tr):
            tr = cand
    return i, tr


def find_turns(segs, center, delta):
    """Positions (i, t) where the path turns from moving outwards to moving
    inwards or back, ignoring wiggles smaller than delta (hysteresis)."""
    samples = list(sample_path(segs))
    mx, mn = -math.inf, math.inf
    mxk = mnk = 0
    look_for_max = True
    turns = []
    for k, (i, t, p) in enumerate(samples):
        d = abs(p - center)
        if d > mx:
            mx, mxk = d, k
        if d < mn:
            mn, mnk = d, k
        if look_for_max and d < mx - delta:
            turns.append((mxk, "max"))
            mn, mnk, look_for_max = d, k, False
        elif not look_for_max and d > mn + delta:
            turns.append((mnk, "min"))
            mx, mxk, look_for_max = d, k, True
    out = []
    n = len(segs)
    for k, mode in turns:
        i, t, _ = samples[k]
        i, t = refine_extreme(segs, center, i, t, mode)
        if 1e-6 < i + t < n - 1e-6:
            out.append((i, t))
    return out


def cut_at(segs, positions):
    """Cut a segment list at the given (i, t) positions."""
    pieces, rest = [], segs
    for (ci, ct) in sorted(set(positions), key=lambda c: c[0] + c[1], reverse=True):
        rest, tail = split_at(rest, ci, ct)
        pieces.insert(0, tail)
    pieces.insert(0, rest)
    return [clean(p) for p in pieces if clean(p)]


def process_subpath(sp, center, circle_tol=CIRCLE_TOL, cut_tol=CUT_TOL, dot_size=DOT_SIZE):
    """Return a list of strokes (dicts with segs, closed, kind).

    Paths are cut at every point where they turn between moving away from and
    towards the center (wiggles smaller than cut_tol are ignored), so each
    piece runs from an inner point to an outer point. Round shapes stay closed.
    """
    segs = sp["segs"]
    if sp["closed"]:
        i, t, _ = locate_extreme(segs, center, "min")
        before, after = split_at(segs, i, t)
        loop = clean(after + before)  # closed loop starting at innermost point
        if is_round(sp, circle_tol, dot_size):
            return [dict(segs=loop, closed=True, kind="circle")]
        pieces, kind = cut_at(loop, find_turns(loop, center, cut_tol)), "cut"
    else:
        cuts = find_turns(segs, center, cut_tol)
        pieces, kind = cut_at(segs, cuts), ("cut" if cuts else "open")
    out = []
    for piece in pieces:
        if abs(end_of(piece) - center) < abs(start_of(piece) - center):
            piece = reverse_path(piece)
        out.append(dict(segs=piece, closed=False, kind=kind))
    return out


def angle_from_top(p, center):
    """0 at 12 o'clock, increasing clockwise on screen (SVG y points down)."""
    d = p - center
    return (math.atan2(d.imag, d.real) + math.pi / 2) % (2 * math.pi)


def order_strokes(strokes, center, band=BAND):
    for k, s in enumerate(strokes):
        s["seq"] = k
        s["d0"] = abs(start_of(s["segs"]) - center)
        pts = [p for _, _, p in sample_path(s["segs"], step=1.0)]
        s["angle"] = angle_from_top(sum(pts) / len(pts), center)
    by_dist = sorted(strokes, key=lambda s: (s["d0"], s["seq"]))
    bands, cur = [], []
    for s in by_dist:
        if cur and s["d0"] - cur[0]["d0"] > band:
            bands.append(cur)
            cur = []
        cur.append(s)
    if cur:
        bands.append(cur)
    ordered = []
    for b in bands:
        ordered += sorted(b, key=lambda s: (round(s["angle"], 6), s["d0"], s["seq"]))
    return ordered


# ---- output ----------------------------------------------------------------


def fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def segs_to_d(segs, closed):
    def pt(c):
        return f"{fmt(c.real)},{fmt(c.imag)}"
    parts = [f"M{pt(segs[0][0])}"]
    for s in segs:
        if len(s) == 2:
            parts.append(f"L{pt(s[1])}")
        else:
            parts.append(f"C{pt(s[1])} {pt(s[2])} {pt(s[3])}")
    if closed:
        parts.append("Z")
    return " ".join(parts)


def svg_header(doc, extra_ns=""):
    vb = doc.viewbox
    attrs = [f'viewBox="{fmt(vb.x)} {fmt(vb.y)} {fmt(vb.width)} {fmt(vb.height)}"'] if vb else []
    for key in ("width", "height"):
        raw = doc.values.get(key)
        if raw and not str(raw).endswith("%"):
            attrs.append(f'{key}="{raw}"')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg"{extra_ns} {" ".join(attrs)}>\n')


def write_output(path, doc, strokes, src_name):
    lines = [svg_header(doc),
             f"  <!-- center-out.py from {src_name}: strokes ordered center-out, "
             f"each starting at its innermost point -->\n",
             f'  <g fill="none" stroke="{OUT_STROKE}" stroke-width="{OUT_WIDTH}">\n']
    for s in strokes:
        lines.append(f'    <path d="{segs_to_d(s["segs"], s["closed"])}"/>\n')
    lines.append("  </g>\n</svg>\n")
    path.write_text("".join(lines), encoding="utf-8")


def hsl_hex(h, s=0.85, l=0.45):
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = l - c / 2
    r, g, b = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][int(h // 60) % 6]
    return "#%02x%02x%02x" % tuple(int(round((v + m) * 255)) for v in (r, g, b))


def write_preview(path, doc, all_strokes, center):
    vb = doc.viewbox
    out = [svg_header(doc),
           f'  <rect x="{fmt(vb.x)}" y="{fmt(vb.y)}" width="{fmt(vb.width)}" '
           f'height="{fmt(vb.height)}" fill="white"/>\n',
           f'  <path d="M{fmt(center.real - 4)},{fmt(center.imag)} h8 M{fmt(center.real)},'
           f'{fmt(center.imag - 4)} v8" stroke="#999" stroke-width="0.3"/>\n']
    total = max(1, len(all_strokes) - 1)
    for k, s in enumerate(all_strokes):
        col = hsl_hex(230 * (1 - k / total))
        segs = s["segs"]
        out.append(f'  <path d="{segs_to_d(segs, s["closed"])}" fill="none" '
                   f'stroke="{col}" stroke-width="0.5"/>\n')
        p0 = start_of(segs)
        out.append(f'  <circle cx="{fmt(p0.real)}" cy="{fmt(p0.imag)}" r="0.7" fill="{col}"/>\n')
        # arrow head: at the end for open strokes, shortly after the start for circles
        if s["closed"]:
            seg, t = segs[0], 0.35
        else:
            seg, t = segs[-1], 1.0
        tip, tan = seg_point(seg, t), seg_tangent(seg, t)
        if abs(tan) > EPS:
            tan /= abs(tan)
            size = 1.6
            base = tip - tan * size
            nrm = tan * 1j * size * 0.45
            a, b = base + nrm, base - nrm
            out.append(f'  <path d="M{fmt(tip.real)},{fmt(tip.imag)} L{fmt(a.real)},{fmt(a.imag)} '
                       f'L{fmt(b.real)},{fmt(b.imag)} Z" fill="{col}"/>\n')
    out.append("</svg>\n")
    path.write_text("".join(out), encoding="utf-8")


# ---- verification ----------------------------------------------------------


class _Grid:
    def __init__(self, pts, cell):
        self.cell = cell
        self.g = {}
        for p in pts:
            self.g.setdefault((int(p.real // cell), int(p.imag // cell)), []).append(p)

    def near(self, p, eps):
        cx, cy = int(p.real // self.cell), int(p.imag // self.cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in self.g.get((cx + dx, cy + dy), ()):
                    if abs(q - p) <= eps:
                        return True
        return False


def verify(in_file, out_file, center, band=BAND, circle_tol=CIRCLE_TOL, dot_size=DOT_SIZE,
           tol=0.02, eps=0.2):
    """Re-read the written output and check it against the input.
    Returns a list of problem strings (empty = all good)."""
    problems = []
    _, src = load_subpaths(in_file)[:2]
    _, res = load_subpaths(out_file)[:2]

    # 1. same drawing: every input point lies on the output and vice versa
    pin = [p for sp in src for _, _, p in sample_path(sp["segs"], 0.5)]
    pout = [p for sp in res for _, _, p in sample_path(sp["segs"], 0.5)]
    fin = [p for sp in src for _, _, p in sample_path(sp["segs"], 0.1)]
    fout = [p for sp in res for _, _, p in sample_path(sp["segs"], 0.1)]
    gin, gout = _Grid(fin, eps), _Grid(fout, eps)
    miss_out = sum(1 for p in pin if not gout.near(p, eps))
    miss_in = sum(1 for p in pout if not gin.near(p, eps))
    if miss_out:
        problems.append(f"{miss_out} input sample(s) not covered by the output")
    if miss_in:
        problems.append(f"{miss_in} output sample(s) not on the input geometry")
    lin = sum(path_length(sp["segs"]) for sp in src)
    lout = sum(path_length(sp["segs"]) for sp in res)
    if lin > 0 and abs(lin - lout) / lin > 0.005:
        problems.append(f"total length changed: {lin:.2f} -> {lout:.2f}")

    # 2. circles stay closed circles
    n_round_in = sum(1 for sp in src if is_round(sp, circle_tol, dot_size))
    n_closed_out = sum(1 for sp in res if sp["closed"])
    if n_round_in != n_closed_out:
        problems.append(f"round shapes in input: {n_round_in}, closed strokes in output: {n_closed_out}")

    # 3. every stroke starts at its innermost point, open strokes run outwards
    starts = []
    for k, sp in enumerate(res):
        segs = sp["segs"]
        d_start = abs(start_of(segs) - center)
        _, _, dmin = locate_extreme(segs, center, "min")
        if d_start > dmin + tol:
            problems.append(f"stroke {k + 1}: starts {d_start - dmin:.3f} outside its innermost point")
        if not sp["closed"] and abs(end_of(segs) - center) < d_start - tol:
            problems.append(f"stroke {k + 1}: runs inwards")
        starts.append(d_start)

    # 4. order: no stroke starts more than one band inside an earlier one
    run_max = -1.0
    for k, d in enumerate(starts):
        if d < run_max - band - tol:
            problems.append(f"stroke {k + 1} starts at r={d:.2f} "
                            f"after a stroke at r={run_max:.2f}")
            break
        run_max = max(run_max, d)
    return problems


# ---- driver ----------------------------------------------------------------


def declared_center(doc):
    """Center written into the file as <svg data-center="x,y"> (e.g. by
    generate-stars.py), or None."""
    raw = doc.values.get("data-center")
    try:
        x, y = (float(v) for v in str(raw).split(","))
        return complex(x, y)
    except (ValueError, TypeError):
        return None


def resolve_center(spec, doc, subpaths):
    if spec == "viewbox":
        if declared_center(doc) is not None:
            return declared_center(doc)
        vb = doc.viewbox
        if vb is None:
            raise SystemExit("no viewBox, use --center bbox or --center X,Y")
        return complex(vb.x + vb.width / 2, vb.y + vb.height / 2)
    if spec == "bbox":
        return bbox_center(subpaths)
    try:
        x, y = (float(v) for v in spec.split(","))
        return complex(x, y)
    except ValueError:
        raise SystemExit(f"bad --center value: {spec!r} (use viewbox, bbox or X,Y)")


def bbox_center(subpaths):
    pts = [p for sp in subpaths for _, _, p in sample_path(sp["segs"], 1.0)]
    xs, ys = [p.real for p in pts], [p.imag for p in pts]
    return complex((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)


def process_file(in_file, out_dir, preview_dir, args):
    doc, subpaths, empty = load_subpaths(in_file)
    if not subpaths:
        print(f"{in_file.name}: no drawable geometry, skipped")
        if empty:
            print(f"  ({empty} empty path(s))")
        return True
    center = resolve_center(args.center, doc, subpaths)

    strokes = []
    for sp in subpaths:
        strokes += process_subpath(sp, center, args.circle_tol, args.cut_tol, args.dot_size)

    strokes = order_strokes(strokes, center, args.band)

    out_file = out_dir / in_file.name
    write_output(out_file, doc, strokes, in_file.name)
    if preview_dir is not None:
        write_preview(preview_dir / f"{in_file.stem}-preview.svg", doc, strokes, center)

    kinds = {}
    for s in strokes:
        kinds[s["kind"]] = kinds.get(s["kind"], 0) + 1
    off = 0.0 if declared_center(doc) is not None else abs(bbox_center(subpaths) - center)
    msg = (f"{in_file.name}: {len(subpaths)} shapes -> {len(strokes)} strokes "
           f"({kinds.get('circle', 0)} circles, {kinds.get('cut', 0)} cut, "
           f"{kinds.get('open', 0)} open), center {fmt(center.real)},{fmt(center.imag)}")
    if empty:
        msg += f", {empty} empty path(s) (bare moveto) dropped"
    print(msg)
    if off > 2.0:
        print(f"  note: artwork bbox center is {off:.1f} units away from the center used. "
              f"If the star is drawn off-center, re-center it in the source file or use --center X,Y")

    if args.no_verify:
        return True
    problems = verify(in_file, out_file, center, args.band, args.circle_tol, args.dot_size)
    if problems:
        print(f"  VERIFY FAILED ({len(problems)}):")
        for p in problems[:20]:
            print(f"    - {p}")
        return False
    print("  verified: geometry unchanged, starts innermost, strokes run outwards, order center-out")
    return True


def main(argv=None):
    here = FsPath(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip(),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=FsPath,
                    help="SVG files to process (default: all SVGs in --input-dir)")
    ap.add_argument("--input-dir", type=FsPath, default=here / "01_input")
    ap.add_argument("--output-dir", type=FsPath, default=here / "02_debug" / "center-out")
    ap.add_argument("--preview-dir", type=FsPath, default=here / "02_debug" / "center-out-preview")
    ap.add_argument("--no-preview", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--center", default="viewbox",
                    help="viewbox (default: the file's data-center attribute if it has "
                         "one, else the page center), bbox (artwork center) or X,Y")
    ap.add_argument("--band", type=float, default=BAND,
                    help=f"ring width for grouping before sorting by angle (default {BAND})")
    ap.add_argument("--circle-tol", type=float, default=CIRCLE_TOL,
                    help=f"roundness tolerance for keeping closed paths as circles (default {CIRCLE_TOL})")
    ap.add_argument("--dot-size", type=float, default=DOT_SIZE,
                    help=f"closed shapes up to this size stay closed dots (default {DOT_SIZE})")
    ap.add_argument("--cut-tol", type=float, default=CUT_TOL,
                    help=f"min. gain before an open path is cut at an interior extreme (default {CUT_TOL})")
    args = ap.parse_args(argv)

    files = args.files or sorted(args.input_dir.glob("*.svg"))
    if not files:
        print(f"no SVGs found in {args.input_dir}")
        return 0
    args.output_dir.mkdir(parents=True, exist_ok=True)
    preview_dir = None if args.no_preview else args.preview_dir
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)

    ok = True
    for f in files:
        ok &= process_file(f, args.output_dir, preview_dir, args)
    print("all outputs verified" if ok else "SOME OUTPUTS FAILED VERIFICATION")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
