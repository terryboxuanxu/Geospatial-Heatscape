"""Data files for the story page (dist/story/), built from the site's own city data.

    python analysis/scripts/story_assets.py us        # us.json: contiguous-US states + the 30 cities
    python analysis/scripts/story_assets.py philly    # philly.json: Center City close-up (buildings, crowns, streets)
    python analysis/scripts/story_assets.py shade     # shade/HHMM.png: sunlit ground every 15 min, July 15
    python analysis/scripts/story_assets.py stops     # stops.json: bus and trolley stops, rider-minutes in sun by hour
    python analysis/scripts/story_assets.py numbers   # numbers.json: every number the slides show
    python analysis/scripts/story_assets.py html      # the same numbers written into story.html as fallbacks
    python analysis/scripts/story_assets.py all

stops.json and the "stops" numbers come from analysis/scripts/bus_stops_sun.py (run it first).
us.json needs the us-atlas package (ISC licence): `npm pack us-atlas@3.0.1` and pass its
states-10m.json with US_ATLAS=/path/to/states-10m.json. Routes come from analysis/story_routes.cjs.
"""
from __future__ import annotations

import csv
import json
import os
import sys
from pathlib import Path

import numpy as np
import shapely
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape import ShadeModel, city_slugs, city_view, load_city, local_time, sun_position  # noqa: E402
from heatscape.citydata import REPO, polygons_from_rings  # noqa: E402

OUT = REPO / "dist" / "story"
ANALYSIS = REPO / "analysis"
# Close-up window: Philadelphia Museum of Art to the Liberty Bell, with a margin.
WINDOW = (-75.1855, 39.9455, -75.1445, 39.9685)
Q = 100000  # 1e-5 degree (about 1 m) integer coordinates


def write(name: str, data) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    path.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    print(f"{path.relative_to(REPO)}: {path.stat().st_size / 1024:.0f} KB")


# ---------- US outline ----------
def topo_features(topo: dict, name: str):
    """Decode one object of a quantized TopoJSON topology into (properties, shapely geometry)."""
    sx, sy = topo["transform"]["scale"]
    tx, ty = topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        pts = np.cumsum(np.asarray(arc, dtype=float), axis=0)
        arcs.append(np.column_stack([pts[:, 0] * sx + tx, pts[:, 1] * sy + ty]))

    def ring(indices):
        out = []
        for i in indices:
            a = arcs[i] if i >= 0 else arcs[~i][::-1]
            out.append(a if not out else a[1:])
        return np.vstack(out)

    for g in topo["objects"][name]["geometries"]:
        if g["type"] == "Polygon":
            polys = [g["arcs"]]
        elif g["type"] == "MultiPolygon":
            polys = g["arcs"]
        else:
            continue
        geom = shapely.MultiPolygon([shapely.Polygon(ring(p[0]), [ring(h) for h in p[1:]]) for p in polys])
        yield g.get("properties", {}), g.get("id"), shapely.make_valid(geom)


def build_us() -> None:
    atlas = os.environ.get("US_ATLAS")
    if not atlas:
        sys.exit("set US_ATLAS to us-atlas/states-10m.json")
    topo = json.loads(Path(atlas).read_text())
    states = []
    for props, fid, geom in topo_features(topo, "states"):
        if str(fid) in {"02", "15", "72", "78", "60", "66", "69"}:  # outside the contiguous US
            continue
        geom = shapely.simplify(geom, 0.02, preserve_topology=True)
        gj = shapely.geometry.mapping(geom)
        gj = json.loads(json.dumps(gj), parse_float=lambda v: round(float(v), 3))
        states.append({"type": "Feature", "properties": {"name": props.get("name")}, "geometry": gj})
    rows = read_sun_share()
    cities = []
    for slug in city_slugs():
        v = city_view(slug)
        (w, s), (e, n) = v["bounds"]
        r = rows.get(slug, {})
        cities.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round((w + e) / 2, 4), round((s + n) / 2, 4)]},
                       "properties": {"slug": slug, "name": v["name"], "area": v.get("areaName", ""),
                                      "sun": _f(r.get("base_15h")), "sunBuildings": _f(r.get("buildings_only"))}})
    write("us.json", {"states": {"type": "FeatureCollection", "features": states},
                      "cities": {"type": "FeatureCollection", "features": cities}})


# ---------- Philadelphia close-up ----------
def _pack_rings(rings, heights, origin):
    """[h(dm), n, x0, y0, dx, dy, ...] per ring, coordinates in 1e-5 degree from origin."""
    out = []
    for r, h in zip(rings, heights):
        q = np.round((r - origin) * Q).astype(np.int64)
        d = np.vstack([q[:1], np.diff(q, axis=0)])
        out.append([int(round(h * 10)), len(q)] + d.ravel().tolist())
    return out


def build_philly() -> None:
    city = load_city("philadelphia")
    win = shapely.box(*WINDOW)
    origin = np.array(WINDOW[:2])
    b = polygons_from_rings(city.building_ll)
    t = polygons_from_rings(city.tree_ll)
    bi = np.flatnonzero(shapely.intersects(b, win))
    ti = np.flatnonzero(shapely.intersects(t, win))
    a, z = city.edge_nodes[:, 0], city.edge_nodes[:, 1]
    p, q = city.node_ll[a], city.node_ll[z]
    mid = (p + q) / 2
    ei = np.flatnonzero(shapely.contains_xy(win, mid[:, 0], mid[:, 1]))
    streets = np.round((np.hstack([p[ei], q[ei]]) - np.tile(origin, 2)) * Q).astype(np.int64)
    write("philly.json", {
        "window": WINDOW, "origin": origin.tolist(), "q": Q,
        "buildings": _pack_rings([city.building_ll[i] for i in bi], city.building_h[bi], origin),
        "trees": _pack_rings([city.tree_ll[i] for i in ti], city.tree_h[ti], origin),
        "streets": streets.ravel().tolist(),
    })


# ---------- shade frames ----------
def build_shade(step_min: int = 15) -> None:
    """Sunlit ground (not in any building or tree shadow) in the close-up window, as 1-bit PNGs."""
    city = load_city("philadelphia")
    model = ShadeModel(city)
    tz = city_view("philadelphia")["tz"]["summer"]
    w, s, e, n = WINDOW
    (x0, y0), (x1, y1) = city.xy(np.array([[w, s], [e, n]]))
    out = OUT / "shade"
    out.mkdir(parents=True, exist_ok=True)
    frames = []
    for minutes in range(8 * 60, 19 * 60 + 1, step_min):
        when = local_time("2026-07-15", minutes / 60, tz)
        az, alt = sun_position(when, city.lat0, city.lon0)
        grid = model.shadow_grid(az, alt, with_trees=True)
        cols = np.arange(int(np.floor(x0 / 2)), int(np.ceil(x1 / 2)))
        rows = np.arange(int(np.ceil(y1 / 2)) - 1, int(np.floor(y0 / 2)) - 1, -1)  # north to south
        xx, yy = np.meshgrid(cols * 2 + 1.0, rows * 2 + 1.0)
        sunny = ~grid.hit(xx, yy)
        img = Image.fromarray(sunny.astype(np.uint8), mode="P")
        img.putpalette([0, 0, 0, 255, 196, 120] + [0, 0, 0] * 254)
        name = f"{minutes // 60:02d}{minutes % 60:02d}.png"
        img.save(out / name, transparency=0, bits=1)
        frames.append(name[:4])
    # Corners of the frames (cell edges), lon/lat, for a MapLibre image source.
    cx0, cx1 = cols[0] * 2.0, (cols[-1] + 1) * 2.0
    cy1, cy0 = (rows[0] + 1) * 2.0, rows[-1] * 2.0
    corners = city.ll(np.array([[cx0, cy1], [cx1, cy1], [cx1, cy0], [cx0, cy0]]))
    write("shade.json", {"frames": frames, "corners": np.round(corners, 6).tolist(), "date": "2026-07-15", "zone": "EDT",
                         "size": [len(cols), len(rows)]})
    total = sum((out / f"{f}.png").stat().st_size for f in frames)
    print(f"{len(frames)} frames, {total / 1024:.0f} KB")


# ---------- numbers ----------
def _f(v):
    try:
        return round(float(v), 4)
    except (TypeError, ValueError):
        return None


def read_sun_share() -> dict:
    path = ANALYSIS / "data" / "sun_share.csv"
    if not path.exists():
        return {}
    with path.open() as f:
        return {r["slug"]: r for r in csv.DictReader(f)}


def build_numbers() -> None:
    reports = {s: json.loads((REPO / "dist" / "data" / f"{s}-report.json").read_text()) for s in city_slugs()}
    totals = {
        "cities": len(reports),
        "area_km2": round(sum(r["area_km2"] for r in reports.values()), 1),
        "lidar_points": sum(p.get("points", 0) for r in reports.values() for p in r["lidar"]),
        "nodes": sum(r["network"]["nodes"] for r in reports.values()),
        "km": round(sum(r["network"]["street_length_km"] for r in reports.values())),
        "buildings": sum(r["buildings"] for r in reports.values()),
        "trees": sum(r["trees"] for r in reports.values()),
        "lidar_heights": sum(r["height_sources"].get("lidar", 0) for r in reports.values()),
        "model_heights": sum(r["height_sources"].get("model", 0) for r in reports.values()),
    }
    rows = read_sun_share()
    cities = []
    for slug in city_slugs():
        r, rep = rows.get(slug, {}), reports[slug]
        cities.append({"slug": slug, "name": city_view(slug)["name"], "sun": _f(r.get("base_15h")),
                       "sunBuildings": _f(r.get("buildings_only")), "mae": rep["height_model"].get("cv_mae_m"),
                       "predicted": rep["height_sources"].get("model", 0), "buildings": rep["buildings"],
                       "treesPerKm2": round(rep["trees"] / rep["area_km2"]),
                       "range": [_f(min(r.get(k, 1) for k in SENS)), _f(max(r.get(k, 0) for k in SENS))] if r else None})
    with_sun = [c for c in cities if c["sun"] is not None]
    med = lambda k: round(float(np.median([c[k] for c in with_sun])), 3) if with_sun else None
    routes = json.loads((OUT / "routes.json").read_text()) if (OUT / "routes.json").exists() else {}
    checks = json.loads((ANALYSIS / "data" / "engine_check.json").read_text()) if (ANALYSIS / "data" / "engine_check.json").exists() else None
    tradeoff = routes.get("tradeoff") or []
    frontier, seen = [], set()
    for t in tradeoff:  # distinct routes, in order of the time budget
        if (t["minutes"], t["sunMinutes"]) in seen:
            continue
        seen.add((t["minutes"], t["sunMinutes"]))
        frontier.append({"extra": round(t["minutes"] - tradeoff[0]["minutes"], 1), "minutes": t["minutes"],
                         "sunMinutes": t["sunMinutes"], "budget": t["extra"]})
    summary = None
    if frontier:
        half = next((f for f in frontier[1:] if f["sunMinutes"] <= frontier[0]["sunMinutes"] / 2), frontier[-1])
        summary = {"fastMinutes": frontier[0]["minutes"], "fastSun": frontier[0]["sunMinutes"],
                   "fastSunShare": round(frontier[0]["sunMinutes"] / frontier[0]["minutes"], 3),
                   "halfExtra": half["extra"], "halfSun": half["sunMinutes"],
                   "halfCut": round(1 - half["sunMinutes"] / frontier[0]["sunMinutes"], 3),
                   "maxExtra": frontier[-1]["extra"], "maxSun": frontier[-1]["sunMinutes"]}
    write("numbers.json", {"totals": totals, "cities": cities, "median": {"sun": med("sun"), "sunBuildings": med("sunBuildings")},
                           "sensitivity": sensitivity(rows), "tradeoff": tradeoff, "frontier": frontier, "walkSummary": summary,
                           "walk": routes.get("walk"), "engineCheck": checks,
                           "sensSummary": sens_summary(sensitivity(rows)),
                           "maeRange": [min(c["mae"] for c in cities if c["mae"] is not None),
                                        max(c["mae"] for c in cities if c["mae"] is not None)],
                           "heat": {"deaths2023": 2325, "increase": 117,
                                    "source": "Howard et al., JAMA 2024; CDC WONDER"},
                           "stops": stop_numbers()})


# ---------- bus stops ----------
STOP_HOURS = list(range(6, 21))  # hours with any direct sun at a stop on July 15 (6 AM to 8 PM departures)


def build_stops() -> None:
    """Every stop of the bus stop analysis, with rider-minutes waiting in direct sun per hour."""
    from heatscape.citydata import study_area
    data = ANALYSIS / "data"
    stops = list(csv.DictReader((data / "bus_stops_sun.csv").open()))
    by_hour = {}
    with (data / "bus_stops_sun_by_hour.csv").open() as f:
        for r in csv.DictReader(f):
            if r["measure"] == "rider_minutes_in_sun":
                by_hour[r["stop_id"]] = [round(float(r.get(str(h)) or 0)) for h in STOP_HOURS]
    names = [r["name"] for r in stops]
    dup = {n for n in names if names.count(n) > 1}
    area = shapely.simplify(study_area("philadelphia"), 0.0003)
    rings = [[[round(x, 5), round(y, 5)] for x, y in g.exterior.coords] for g in getattr(area, "geoms", [area])]
    w, so, e, n = area.bounds
    write("stops.json", {
        "hours": STOP_HOURS, "bounds": [[round(w, 4), round(so, 4)], [round(e, 4), round(n, 4)]], "area": rings,
        "fields": ["id", "lon", "lat", "name", "direction", "routes", "boardings", "minutesInSun", "shareInSun", "shelter", "byHour"],
        "stops": [[r["stop_id"], round(float(r["lon"]), 5), round(float(r["lat"]), 5), r["name"],
                   r["direction"].replace("|", ", ").lower() if r["name"] in dup else "",
                   r["routes"].replace("|", ", "), round(float(r["boardings"])), round(float(r["rider_minutes_in_sun"])),
                   round(float(r["share_of_wait_in_sun"] or 0), 3), int(r["has_shelter"] == "True"), by_hour.get(r["stop_id"], [])]
                  for r in stops],
    })


def stop_numbers() -> dict | None:
    data = ANALYSIS / "data"
    if not (data / "bus_stops_sun_summary.json").exists():
        return None
    sm = json.loads((data / "bus_stops_sun_summary.json").read_text())
    hourly = list(csv.DictReader((data / "bus_stops_sun_hourly.csv").open()))
    rows = [{"hour": int(r["hour"]), "waiting": round(float(r["waiting_trees_cap10"])), "inSun": round(float(r["in_sun_trees_cap10"])),
             "inSunBuildings": round(float(r["in_sun_buildings_cap10"]))} for r in hourly if 5 <= int(r["hour"]) <= 21]
    day = [r for r in rows if 9 <= r["hour"] <= 17]
    peak = max(rows, key=lambda r: r["inSun"] / r["waiting"] if r["waiting"] else 0)
    stops = list(csv.DictReader((data / "bus_stops_sun.csv").open()))
    unsheltered = sum(float(r["rider_minutes_in_sun"]) for r in stops if r["has_shelter"] != "True")
    area = lambda a: {"stops": a["stops"], "sun": round(a["afternoon_sun_share"], 3), "sheltered": round(a["boardings_at_sheltered_stops"], 3)}
    return {"count": sm["stops"], "boardings": sm["weekday_boardings"],
            "waitHours": round(sm["rider_minutes_waiting"] / 60), "sunHours": round(sm["rider_minutes_in_sun"] / 60),
            "dayShare": round(sum(r["inSun"] for r in day) / sum(r["waiting"] for r in day), 3),
            "peakHour": peak["hour"], "peakShare": round(peak["inSun"] / peak["waiting"], 3),
            "unshelteredShare": round(unsheltered / sm["rider_minutes_in_sun"], 3),
            "treeCut": round(1 - sm["rider_minutes_in_sun"] / sm["rider_minutes_in_sun_buildings_only"], 3),
            "center": area(sm["center_city"]), "outside": area(sm["outside_center_city"]), "hourly": rows}


# ---------- static fallbacks in story.html ----------
def _fmt(v, how):
    """The same formats as fmt() in dist/story.js."""
    if v is None:
        return None
    v = float(v)
    if how == "1":
        return f"{v:.1f}"
    if how == "pct":
        return f"{round(v * 100)}%"
    if how == "pct1":
        return f"{v * 100:.1f}%"
    if how == "billions":
        return f"{v / 1e9:.1f}B"
    if how == "millions":
        return f"{v / 1e6:.2f}M"
    return f"{round(v):,}"


def bake_html() -> None:
    """Write the current numbers into story.html too, so the page reads right before (or without) JavaScript."""
    import re
    numbers = json.loads((OUT / "numbers.json").read_text())
    path = REPO / "dist" / "story.html"
    html = path.read_text()

    def pick(path_):
        node = numbers
        for k in path_.split("."):
            node = node[int(k)] if isinstance(node, list) else node.get(k) if isinstance(node, dict) else None
            if node is None:
                return None
        return node

    def fill(m):
        attrs, text = m.group(2), m.group(3)
        key = re.search(r'data-(?:bind|count)="([^"]+)"', attrs).group(1)
        how = re.search(r'data-fmt="([^"]+)"', attrs)
        value = _fmt(pick(key), how.group(1) if how else None)
        return f"<{m.group(1)}{attrs}>{value if value is not None else text}</{m.group(1)}>"

    html2 = re.sub(r'<(span|b)((?:\s+[\w-]+="[^"]*")*\s+data-(?:bind|count)="[^"]+"(?:\s+[\w-]+="[^"]*")*)>([^<]*)</\1>', fill, html)
    path.write_text(html2)
    print(f"story.html: {sum(a != b for a, b in zip(html.splitlines(), html2.splitlines()))} lines updated")


SENS = ["bldg_h_minus10", "bldg_h_plus10", "tree_h_minus20", "tree_h_plus20", "crowns_minus1m", "crowns_plus1m"]
SENS_ROWS = [  # (column, label, reference row?)
    ("bldg_h_minus10", "Building heights 10% lower", False),
    ("bldg_h_plus10", "Building heights 10% higher", False),
    ("tree_h_minus20", "Tree heights 20% lower", False),
    ("tree_h_plus20", "Tree heights 20% higher", False),
    ("crowns_minus1m", "Crown outlines 1 m smaller", False),
    ("crowns_plus1m", "Crown outlines 1 m larger", False),
    ("hour_14", "One hour earlier (2 PM)", False),
    ("hour_16", "One hour later (4 PM)", False),
    ("buildings_only", "No trees at all", True),
]


def sens_summary(sens: list) -> dict:
    """Typical size of each test's effect: mean of the absolute medians of its two directions."""
    m = {r["key"]: abs(r["median"]) for r in sens}
    pair = lambda a, b: round((m[a] + m[b]) / 2, 1) if a in m and b in m else None
    return {"buildings": pair("bldg_h_minus10", "bldg_h_plus10"), "treeHeights": pair("tree_h_minus20", "tree_h_plus20"),
            "crowns": pair("crowns_minus1m", "crowns_plus1m"), "hour": pair("hour_14", "hour_16"),
            "noTrees": round(m["buildings_only"], 1) if "buildings_only" in m else None}


def sensitivity(rows: dict) -> list:
    """Change in the 3 PM sun share, in percentage points, for each test: median and range over cities."""
    out = []
    for key, label, reference in SENS_ROWS:
        d = [(float(r[key]) - float(r["base_15h"])) * 100 for r in rows.values() if r.get(key) and r.get("base_15h")]
        if d:
            out.append({"key": key, "label": label, "reference": reference, "cities": len(d),
                        "median": round(float(np.median(d)), 2), "lo": round(min(d), 2), "hi": round(max(d), 2)})
    return out

if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    steps = {"us": build_us, "philly": build_philly, "shade": build_shade, "stops": build_stops, "numbers": build_numbers,
             "html": bake_html}
    for name, fn in steps.items():
        if what in (name, "all"):
            fn()
