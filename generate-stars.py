#!/usr/bin/env python3
"""
generate-stars.py

Generates radial star SVGs as input for center-out.py / build-a3-stars.py.

Every spike is a closed outline around a line through the center of the
page. Per star, these vary:

  spikes    number of spikes, 12-32 (evenly spaced, random start angle)
  ends      inner and outer end of the spikes: round (half circle) or pointy
  profile   width along the spike:
              straight   constant width (capsule)
              taper-in   thin at the center, wide outside (teardrop)
              taper-out  wide at the center, thin outside (spike)
              bulge      widest somewhere in between (lens), peak position random
  center    always small: spikes start ~2.5-3.5 units from the center (about
            the paint marker), narrowing to wedges so they never overlap
  rhythm    spike lengths follow a repeating rhythm:
              2-step     long short
              3-step     long short medium
              4-step     long short medium short
              wave       smooth swell, 2-4 waves around the star
            the spike count is always a multiple of the rhythm, so it closes

Profiles, end combinations and rhythms are dealt with a stack picker
(like the cards in build-a3-stars.py), so a batch covers them evenly.

Files use the same A6 artboard as the Illustrator inputs (viewBox
297.6 x 419.5 pt, center 148.8,209.75) and carry no styling beyond one plain
group. The exact center is stored as data-center on the <svg> element, which
center-out.py and build-a3-stars.py use instead of guessing. File names
describe the star:

  gen-<seed>-<nn>-<spikes>-<profile>-<inner end>-<outer end>.svg

Usage:
    python3 generate-stars.py                 # 8 stars into 01_input
    python3 generate-stars.py --count 12 --seed 7
"""

import argparse
import math
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent

VIEW_W, VIEW_H = 297.6, 419.5           # A6 in pt, same as the Illustrator files
CENTER = complex(VIEW_W / 2, VIEW_H / 2)
R_MAX = 125.0                           # longest spike, like the drawn stars
CENTER_R = (2.5, 3.5)                   # inner end of the spikes: about the size of
                                        # the paint marker on the A3 sheet (2 mm
                                        # radius = ~2.6 units at default scale)
K = 0.5522847498                        # cubic bezier quarter circle

PROFILES = ["straight", "taper-in", "taper-out", "bulge"]
ENDS = [("round", "round"), ("pointy", "pointy"), ("pointy", "round"), ("round", "pointy")]
RHYTHMS = ["2-step", "3-step", "4-step", "wave"]


def fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def pt(c):
    return f"{fmt(c.real)},{fmt(c.imag)}"


class Stack:
    """Stack picker: shuffle, deal from the top, reshuffle when empty."""

    def __init__(self, items, rng):
        self.items, self.rng, self.pile = list(items), rng, []

    def draw(self):
        if not self.pile:
            self.pile = self.items[:]
            self.rng.shuffle(self.pile)
        return self.pile.pop()


def profile_fn(kind, peak):
    if kind == "straight":
        return lambda t: 1.0
    if kind == "taper-in":
        return lambda t: 0.2 + 0.8 * t
    if kind == "taper-out":
        return lambda t: 1.0 - 0.8 * t
    a = math.log(0.5) / math.log(peak)  # bulge: sin peak moved to t = peak
    return lambda t: 0.25 + 0.75 * math.sin(math.pi * t ** a)


def smooth_d(points):
    """Catmull-Rom through points as cubic bezier commands (without the M)."""
    out = []
    n = len(points)
    for i in range(n - 1):
        p0 = points[max(i - 1, 0)]
        p1, p2 = points[i], points[i + 1]
        p3 = points[min(i + 2, n - 1)]
        c1 = p1 + (p2 - p0) / 6
        c2 = p2 - (p3 - p1) / 6
        out.append(f"C{pt(c1)} {pt(c2)} {pt(p2)}")
    return out


def half_circle(o, a, b):
    """Two quarter arcs around o from o+a over o+b to o-a (|a| = |b|)."""
    return [f"C{pt(o + a + K * b)} {pt(o + b + K * a)} {pt(o + b)}",
            f"C{pt(o + b - K * a)} {pt(o - a + K * b)} {pt(o - a)}"]


def spike_d(angle, r_in, r_out, half_w, profile, inner, outer, spikes, taper=0.25, samples=14):
    u = complex(math.cos(angle), math.sin(angle))
    n = u * 1j
    f = profile_fn(*profile)

    def w(t):
        v = half_w * f(t)
        if outer == "pointy":
            v *= math.sin(math.pi / 2 * min(1.0, (1 - t) / taper))
        if inner == "pointy":
            v *= math.sin(math.pi / 2 * min(1.0, t / taper))
        # never wider than ~40% of the gap to the neighbour spike at this radius
        return min(v, 0.4 * math.pi * r(t) / spikes)

    straight = profile[0] == "straight" and inner == "round" and outer == "round"
    r = lambda t: r_in + (r_out - r_in) * t
    straight = straight and half_w <= 0.4 * math.pi * r_in / spikes
    ts = [0.0, 1.0] if straight else [i / samples for i in range(samples + 1)]
    side_a = [CENTER + u * r(t) + n * w(t) for t in ts]
    side_b = [CENTER + u * r(t) - n * w(t) for t in reversed(ts)]

    def side(points):
        return [f"L{pt(points[-1])}"] if straight else smooth_d(points)

    d = [f"M{pt(side_a[0])}"] + side(side_a)
    if outer == "round":
        d += half_circle(CENTER + u * r_out, n * w(1.0), u * w(1.0))
    d += side(side_b)
    if inner == "round":
        d += half_circle(CENTER + u * r_in, -n * w(0.0), -u * w(0.0))
    d.append("Z")
    return " ".join(d)


def rhythm_lengths(rng, rhythm, spikes_min, spikes_max):
    """Returns (spike count, list of length factors 0..1, one per spike)."""
    if rhythm == "wave":
        waves = rng.randint(2, 4)
        depth = rng.uniform(0.35, 0.6)
        counts = [n for n in range(spikes_min, spikes_max + 1) if n % waves == 0]
        spikes = rng.choice(counts)
        return spikes, [1 - depth * (1 - math.cos(2 * math.pi * waves * i / spikes)) / 2
                        for i in range(spikes)], f"wave x{waves}"
    short, medium = rng.uniform(0.4, 0.6), rng.uniform(0.65, 0.85)
    pattern = {"2-step": [1, short], "3-step": [1, short, medium],
               "4-step": [1, short, medium, short]}[rhythm]
    counts = [n for n in range(spikes_min, spikes_max + 1) if n % len(pattern) == 0]
    spikes = rng.choice(counts)
    return spikes, [pattern[i % len(pattern)] for i in range(spikes)], rhythm


def make_star(rng, profile, ends, rhythm, spikes_min=12, spikes_max=32):
    inner, outer = ends
    spikes, factors, rhythm_name = rhythm_lengths(rng, rhythm, spikes_min, spikes_max)
    half_w = rng.uniform(1.0, 3.8) * (24 / spikes) ** 0.5     # fewer spikes -> wider
    peak = rng.uniform(0.3, 0.75)
    r_long = rng.uniform(0.85, 1.0) * R_MAX
    # small center: spikes start about where the paint marker ends; near the
    # center they narrow to wedges so they never overlap
    r_in = rng.uniform(*CENTER_R)
    start = rng.uniform(0, 2 * math.pi / spikes)
    paths = []
    for i in range(spikes):
        r_out = max(r_long * factors[i], r_in + 15)
        a = start + 2 * math.pi * i / spikes - math.pi / 2
        paths.append(spike_d(a, r_in, r_out, half_w, (profile, peak), inner, outer, spikes))
    info = dict(spikes=spikes, profile=profile, inner=inner, outer=outer, rhythm=rhythm_name,
                half_width=round(half_w, 2), peak=round(peak, 2), r_in=round(r_in, 1),
                r_out=round(r_long, 1))
    return paths, info


def write_svg(path, paths, info):
    desc = ", ".join(f"{k} {v}" for k, v in info.items())
    body = "".join(f'    <path d="{d}"/>\n' for d in paths)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {fmt(VIEW_W)} {fmt(VIEW_H)}" '
        f'data-center="{pt(CENTER)}">\n'
        f'  <!-- generate-stars.py: {desc} -->\n'
        '  <g fill="none" stroke="black">\n'
        f'{body}'
        '  </g>\n'
        '</svg>\n', encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Generate radial star SVGs.")
    ap.add_argument("--count", type=int, default=8)
    ap.add_argument("--seed", type=int, default=None, help="random seed (default: random)")
    ap.add_argument("--spikes-min", type=int, default=12)
    ap.add_argument("--spikes-max", type=int, default=32)
    ap.add_argument("--output-dir", type=Path, default=HERE / "01_input")
    args = ap.parse_args(argv)

    seed = args.seed if args.seed is not None else random.randrange(10000)
    rng = random.Random(seed)
    profiles, ends, rhythms = Stack(PROFILES, rng), Stack(ENDS, rng), Stack(RHYTHMS, rng)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for k in range(1, args.count + 1):
        paths, info = make_star(rng, profiles.draw(), ends.draw(), rhythms.draw(),
                                args.spikes_min, args.spikes_max)
        name = (f"gen-{seed}-{k:02d}-{info['spikes']}-{info['profile']}-"
                f"{info['inner']}-{info['outer']}.svg")
        write_svg(args.output_dir / name, paths, info)
        print(f"wrote {name}  (rhythm {info['rhythm']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
