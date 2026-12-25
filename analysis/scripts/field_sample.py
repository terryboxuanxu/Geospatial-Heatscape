"""Pick sidewalk points for a field check of the shade model, ready to walk.

    python analysis/scripts/field_sample.py                    # Center City, 19 March 2027, 11 AM and 2 PM, buildings only
    python analysis/scripts/field_sample.py --date 2027-07-16 --trees

Writes analysis/field/<slug>-<date>/:
  points.csv, points.geojson  one row per point: where to stand, and the model's call at each planned time
  sheet.csv                   the recording sheet, one row per point and planned time (fill in on the street)
  map.png                     the points, numbered in walking order

The sample is stratified so that every combination of the model's calls (sun or shade at
each planned time) and street direction (north-south or east-west) is equally represented,
instead of mostly sunny points. Points are at least 40 m apart and ordered into one walking
loop. In leaf-off months (the site's winter mode) the model is run with buildings only; use
--trees from May to September. See analysis/field/PROTOCOL.md for how to observe.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date as Date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape import ShadeModel, city_view, load_city, local_time, sun_position  # noqa: E402
from heatscape.citydata import REPO  # noqa: E402

DEFAULT_BOX = (-75.1775, 39.9450, -75.1640, 39.9525)   # around Rittenhouse Square, Market Street to Lombard Street
MIN_SPACING_M = 40.0
GENERIC_NAMES = {"", "Service lane", "Footpath", "Steps", "Corridor"}   # labels the pipeline gives unnamed ways
FLIP_WINDOW_MIN = (-10, -5, 5, 10)


def us_dst(day: Date) -> bool:
    """US daylight saving time: second Sunday of March to first Sunday of November."""
    march = Date(day.year, 3, 8) + timedelta(days=(6 - Date(day.year, 3, 8).weekday()) % 7)
    november = Date(day.year, 11, 1) + timedelta(days=(6 - Date(day.year, 11, 1).weekday()) % 7)
    return march <= day < november


def clock(hour: float) -> str:
    h, m = int(hour), round(hour % 1 * 60)
    return f"{(h - 1) % 12 + 1}:{m:02d} {'AM' if h < 12 else 'PM'}"


def compass(dx: float, dy: float) -> str:
    return ("east" if dx > 0 else "west") if abs(dx) > abs(dy) else ("north" if dy > 0 else "south")


class Corners:
    """Finds the nearest crossing street along a street, skipping footpath junctions."""

    def __init__(self, city):
        self.city = city
        self.by_node = {}
        for k, (a, b) in enumerate(city.edge_nodes):
            self.by_node.setdefault(int(a), []).append(k)
            self.by_node.setdefault(int(b), []).append(k)

    def cross_streets(self, node: int, street: str) -> list[str]:
        c = self.city
        return sorted({c.street_name(k) for k in self.by_node.get(node, []) if c.edge_offset[k] > 0} - {street} - GENERIC_NAMES)

    def walk(self, edge: int, node: int, street: str, limit: float = 300.0):
        """From `node`, follow `street` away from `edge` until a crossing street: (node, metres) or None."""
        c, dist, seen = self.city, 0.0, {edge}
        while dist <= limit:
            if self.cross_streets(node, street):
                return node, dist
            nxt = [k for k in self.by_node.get(node, []) if k not in seen and c.street_name(k) == street]
            if not nxt:
                return None
            k = nxt[0]
            seen.add(k)
            dist += c.edge_length[k]
            a, b = c.edge_nodes[k]
            node = int(b if a == node else a)
        return None


def describe(city, corners: Corners, edge: int, t: float, side: int) -> dict:
    """Where to stand, in words: street, side, and distance from the nearer intersection."""
    a, b = (int(v) for v in city.edge_nodes[edge])
    e = city.edge_xy[edge]
    length = city.edge_length[edge]
    nx, ny = -(e[3] - e[1]) / length, (e[2] - e[0]) / length
    street = city.street_name(edge) or "unnamed street"
    side_name = compass(side * nx, side * ny)
    point = np.array([e[0] + t * (e[2] - e[0]), e[1] + t * (e[3] - e[1])])
    options = []
    for node, part in ((a, t * length), (b, (1 - t) * length)):
        found = corners.walk(edge, node, street)
        if found:
            options.append((part + found[1], found[0]))
    where = f"{side_name} side of {street}"
    cross, dist = "", None
    if options:
        dist, node = min(options)
        cross = corners.cross_streets(node, street)[0]
        toward = compass(*(point - city.node_xy[node]))
        where += f", {dist:.0f} m {toward} of {cross}" if dist >= 2 else f", at the corner of {cross}"
    return {"street": street, "side": side_name, "cross_street": cross,
            "metres_from_corner": round(dist) if dist is not None else "", "where_to_stand": where}


def walking_order(xy: np.ndarray, start: np.ndarray) -> list[int]:
    """Nearest-neighbour loop from the point nearest `start`, improved with 2-opt."""
    n = len(xy)
    d = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1))
    order = [int(np.argmin(np.hypot(*(xy - start).T)))]
    left = set(range(n)) - set(order)
    while left:
        nxt = min(left, key=lambda j: d[order[-1], j])
        order.append(nxt)
        left.remove(nxt)
    improved = True
    while improved:
        improved = False
        for i in range(1, n - 1):
            for k in range(i + 1, n):
                a, b, c, e = order[i - 1], order[i], order[k], order[(k + 1) % n]
                if d[a, c] + d[b, e] < d[a, b] + d[c, e] - 1e-9:
                    order[i:k + 1] = order[i:k + 1][::-1]
                    improved = True
    return order


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--city", default="philadelphia")
    ap.add_argument("--date", default="2027-03-19")
    ap.add_argument("--times", nargs="+", default=["11:00", "14:00"], help="planned local clock times, HH:MM")
    ap.add_argument("--trees", action="store_true", help="count tree shade (leaf-on months only)")
    ap.add_argument("--points", type=int, default=40)
    ap.add_argument("--box", type=float, nargs=4, default=DEFAULT_BOX, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    ap.add_argument("--seed", type=int, default=2027)
    args = ap.parse_args()

    city = load_city(args.city)
    view = city_view(args.city)
    day = Date.fromisoformat(args.date)
    offset = view["tz"]["summer"] if us_dst(day) else view["tz"]["winter"]
    zone = view["tz"]["summerName"] if us_dst(day) else view["tz"]["winterName"]
    hours = [int(t[:2]) + int(t[3:]) / 60 for t in args.times]
    model = ShadeModel(city)
    s = model._samples

    # Candidates: sidewalks of named streets (not footpaths or alleys, which are hard to find) inside the box.
    (x0, y0), (x1, y1) = city.xy(np.array(args.box).reshape(2, 2))
    named = np.array([city.street_name(k) not in GENERIC_NAMES for k in range(len(city.edge_length))])
    cand = []
    for side_name, sign in (("left", 1), ("right", -1)):
        x, y = s[side_name]
        ok = (s["nominal_offset"] > 0) & named[s["edge"]] & (x > x0) & (x < x1) & (y > y0) & (y < y1)
        for i in np.flatnonzero(ok):
            cand.append((i, sign, x[i], y[i]))
    idx = np.array([c[0] for c in cand])
    sign = np.array([c[1] for c in cand])
    xy = np.array([[c[2], c[3]] for c in cand])
    edge = s["edge"][idx]

    def calls(hour: float) -> np.ndarray:
        az, alt = sun_position(local_time(args.date, hour, offset), city.lat0, city.lon0)
        return ~model.shadow_grid(az, alt, with_trees=args.trees).hit(xy[:, 0], xy[:, 1])   # True = sun

    sunny = np.column_stack([calls(h) for h in hours])
    stable = np.column_stack([np.all([calls(h + m / 60) == sunny[:, j] for m in FLIP_WINDOW_MIN], axis=0)
                              for j, h in enumerate(hours)])
    e = city.edge_xy[edge]
    north_south = np.abs(e[:, 3] - e[:, 1]) > np.abs(e[:, 2] - e[:, 0])

    # Stratified sample with minimum spacing.
    rng = np.random.default_rng(args.seed)
    strata = {}
    for i in rng.permutation(len(cand)):
        strata.setdefault((tuple(sunny[i]), bool(north_south[i])), []).append(i)
    keys = sorted(strata)
    chosen, taken = [], np.empty((0, 2))
    pointers = {k: 0 for k in keys}
    while len(chosen) < args.points and any(pointers[k] < len(strata[k]) for k in keys):
        for k in keys:
            while pointers[k] < len(strata[k]):
                i = strata[k][pointers[k]]
                pointers[k] += 1
                if not len(taken) or np.hypot(*(taken - xy[i]).T).min() >= MIN_SPACING_M:
                    chosen.append(i)
                    taken = np.vstack([taken, xy[i]])
                    break
            if len(chosen) >= args.points:
                break
    start = city.xy(np.array([-75.1717, 39.9479]))   # Rittenhouse Square, south-east corner
    order = [chosen[j] for j in walking_order(xy[chosen], start)]

    out = REPO / "analysis" / "field" / f"{args.city}-{args.date}"
    out.mkdir(parents=True, exist_ok=True)
    rows, features = [], []
    corners = Corners(city)
    for n, i in enumerate(order, 1):
        k = s["k"][edge[i]]
        t = ((idx[i] - (np.cumsum(s["k"]) - s["k"])[edge[i]]) + .5) / k
        lon, lat = city.ll(xy[i][None, :])[0]
        row = {"point": f"P{n:02d}", "lon": round(float(lon), 6), "lat": round(float(lat), 6),
               **describe(city, corners, int(edge[i]), float(t), int(sign[i])),
               "street_direction": "north-south" if north_south[i] else "east-west", "segment": int(edge[i])}
        for j, h in enumerate(hours):
            row[f"model_{args.times[j].replace(':', '')}"] = "sun" if sunny[i, j] else "shade"
            row[f"stable_10min_{args.times[j].replace(':', '')}"] = bool(stable[i, j])
        rows.append(row)
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
                         "properties": {k: v for k, v in row.items() if k not in ("lon", "lat")}})
    with (out / "points.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "points.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}, indent=1))
    with (out / "sheet.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["point", "planned_time", "where_to_stand", "observed_time", "observation", "shade_from", "sky", "photo", "notes"])
        for t in args.times:
            for r in rows:
                w.writerow([r["point"], t, r["where_to_stand"], "", "", "", "", "", ""])
    meta = {"city": args.city, "date": args.date, "zone": zone, "utc_offset": offset, "times": args.times, "trees": args.trees,
            "points": len(rows), "box": args.box, "seed": args.seed, "candidates": len(cand),
            "strata": {f"{'/'.join('sun' if v else 'shade' for v in k[0])}, {'N-S' if k[1] else 'E-W'}": len(v) for k, v in strata.items()}}
    (out / "plan.json").write_text(json.dumps(meta, indent=1))
    draw_map(city, xy[order], args, zone, out / "map.png", (x0, y0, x1, y1))
    walk = np.hypot(*np.diff(np.vstack([xy[order], xy[order][:1]]), axis=0).T).sum()
    print(f"{len(rows)} points from {len(cand):,} candidates; loop about {walk / 1000:.1f} km straight-line; wrote {out.relative_to(REPO)}")


def draw_map(city, pts, args, zone, path, box):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection, PolyCollection

    from heatscape import style
    style.use()
    x0, y0, x1, y1 = box
    pad = 60
    rings = [r for r in city.building_xy if r[:, 0].max() > x0 - pad and r[:, 0].min() < x1 + pad
             and r[:, 1].max() > y0 - pad and r[:, 1].min() < y1 + pad]
    e = city.edge_xy
    keep = ((e[:, [0, 2]] > x0 - pad) & (e[:, [0, 2]] < x1 + pad) & (e[:, [1, 3]] > y0 - pad) & (e[:, [1, 3]] < y1 + pad)).all(axis=1)
    aspect = (y1 - y0 + 2 * pad) / (x1 - x0 + 2 * pad)
    fig, ax = plt.subplots(figsize=(11, 11 * .96 * aspect / .89))
    fig.subplots_adjust(left=.02, right=.98, bottom=.06, top=.95)
    ax.add_collection(PolyCollection(rings, facecolor="#e4e4e4", edgecolor="none"))
    ax.add_collection(LineCollection(e[keep].reshape(-1, 2, 2), colors="#bdbdbd", linewidths=.6))
    loop = np.vstack([pts, pts[:1]])
    ax.plot(loop[:, 0], loop[:, 1], color=style.INK_2, lw=1, ls=(0, (4, 3)), zorder=2)
    ax.scatter(pts[:, 0], pts[:, 1], s=150, color=style.SHADE, zorder=3, edgecolor="white", linewidth=1.2)
    for n, (x, y) in enumerate(pts, 1):
        ax.text(x, y, str(n), color="white", fontsize=7, ha="center", va="center", fontweight="bold", zorder=4)
    ax.set_xlim(x0 - pad, x1 + pad); ax.set_ylim(y0 - pad, y1 + pad); ax.set_aspect("equal"); ax.axis("off")
    trees = "buildings and trees" if args.trees else "buildings only (leaf-off)"
    ax.set_title(f"HeatScape field check: {len(pts)} points, {args.date}, {', '.join(args.times)} {zone}, model with {trees}", fontsize=11)
    ax.plot([x1 - 200, x1], [y0 - 35, y0 - 35], color=style.INK_2, lw=1.5)
    ax.text(x1 - 100, y0 - 28, "200 m", color=style.INK_2, fontsize=8, ha="center")
    fig.text(.02, .01, "Numbers give the walking order (dashed line, straight-line legs). Where to stand: points.csv. "
             "OpenStreetMap buildings and streets.", fontsize=8, color=style.INK_2)
    fig.savefig(path, bbox_inches=None)
    plt.close(fig)


if __name__ == "__main__":
    main()
