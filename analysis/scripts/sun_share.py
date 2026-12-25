"""Share of sidewalk length in direct sun inside each study area, with sensitivity runs.

    python analysis/scripts/sun_share.py                # all 30 cities -> analysis/data/sun_share.csv
    python analysis/scripts/sun_share.py miami atlanta  # only these (rows are replaced in the CSV)

Scenarios (July 15, local daylight time, sun at the data centre):
  base_15h          3 PM, buildings and trees as published
  buildings_only    3 PM, trees removed
  hour_14 / hour_16 2 PM and 4 PM
  bldg_h_minus10 / bldg_h_plus10   all building heights x0.9 / x1.1
  tree_h_minus20 / tree_h_plus20   all crown heights x0.8 / x1.2
  crowns_minus1m / crowns_plus1m   crown outlines shrunk / grown by 1 m (leaf-off thinning, outline error)
  base_15h_nominal / buildings_only_nominal   3 PM with every sidewalk sample at its nominal offset,
                    as before the December 2026 fix (samples inside buildings were not moved out)
  samples_moved     share of sidewalk samples (both sides) moved out of a building footprint
"""
from __future__ import annotations

import csv
import sys
import time
from pathlib import Path

import numpy as np
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape import ShadeModel, city_slugs, city_view, load_city, local_time, sun_position, sun_share_by_length  # noqa: E402
from heatscape.citydata import edges_inside, study_area  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "data" / "sun_share.csv"
DATE = "2026-07-15"


def grown_crowns(city, metres):
    """Crown rings buffered by +/- metres (in the local metric frame), as lon/lat rings."""
    from heatscape.citydata import polygons_from_rings
    polys = polygons_from_rings(city.tree_xy)
    out = shapely.buffer(polys, metres, join_style="mitre")
    rings, keep = [], []
    for i, g in enumerate(out):
        if g.is_empty:
            continue
        g = max(shapely.get_parts(g), key=lambda p: p.area) if g.geom_type == "MultiPolygon" else g
        xy = np.asarray(g.exterior.coords)[:-1]
        rings.append(city.ll(xy))
        keep.append(i)
    return rings, np.asarray(keep, dtype=int)


def run(slug: str) -> dict:
    t0 = time.time()
    city = load_city(slug)
    view = city_view(slug)
    inside = edges_inside(city, study_area(slug))
    tz = view["tz"]["summer"]
    sun = {h: sun_position(local_time(DATE, h, tz), city.lat0, city.lon0) for h in (14, 15, 16)}
    row = {"slug": slug, "city": view["name"], "km_sidewalk_centerline": round(city.edge_length[inside].sum() / 1000, 1),
           "sun_alt_15h_deg": round(np.degrees(sun[15][1]), 1)}

    def share(model, h=15, trees=True):
        az, alt = sun[h]
        left, right = model.sidewalk_sun(model.shadow_grid(az, alt, with_trees=trees))
        return round(sun_share_by_length(model, left, right, inside), 4)

    base = ShadeModel(city)
    row["base_15h"] = share(base)
    row["buildings_only"] = share(base, trees=False)
    nominal = ShadeModel(city, keep_samples_outside_buildings=False)
    row["base_15h_nominal"] = share(nominal)
    row["buildings_only_nominal"] = share(nominal, trees=False)
    s = base._samples
    keep = inside[s["edge"]]
    row["samples_moved"] = round(float(np.mean([(s[f"{side}_offset"] < s["nominal_offset"])[keep].mean() for side in ("left", "right")])), 4)
    del nominal
    row["hour_14"] = share(base, 14)
    row["hour_16"] = share(base, 16)
    row["bldg_h_minus10"] = share(ShadeModel(city, building_h=city.building_h * 0.9))
    row["bldg_h_plus10"] = share(ShadeModel(city, building_h=city.building_h * 1.1))
    row["tree_h_minus20"] = share(ShadeModel(city, tree_h=city.tree_h * 0.8))
    row["tree_h_plus20"] = share(ShadeModel(city, tree_h=city.tree_h * 1.2))
    for name, metres in (("crowns_minus1m", -1.0), ("crowns_plus1m", 1.0)):
        rings, keep = grown_crowns(city, metres)
        saved = (city.tree_ll, city.tree_h, city.__dict__.pop("tree_xy", None))
        city.tree_ll, city.tree_h = rings, city.tree_h[keep]
        row[name] = share(ShadeModel(city))
        city.tree_ll, city.tree_h = saved[0], saved[1]
        city.__dict__.pop("tree_xy", None)
    row["seconds"] = round(time.time() - t0)
    return row


def main(slugs: list[str]) -> None:
    rows = {}
    if OUT.exists():
        with OUT.open() as f:
            rows = {r["slug"]: r for r in csv.DictReader(f)}
    for slug in slugs:
        r = run(slug)
        rows[slug] = r
        print(r, flush=True)
        OUT.parent.mkdir(parents=True, exist_ok=True)
        order = [s for s in city_slugs() if s in rows]
        with OUT.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(r.keys()))
            w.writeheader()
            for s in order:
                w.writerow({k: rows[s].get(k) for k in r.keys()})


if __name__ == "__main__":
    main(sys.argv[1:] or city_slugs())
