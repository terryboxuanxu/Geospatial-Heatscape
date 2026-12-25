"""Tree crown and LiDAR survey facts for every city, for the data-quality notebook.

    python analysis/scripts/crown_stats.py      # writes analysis/data/crown_stats.csv (about 3 minutes)

Crowns are counted as the site uses them: the convex outlines in dist/data/<slug>.js.
That file covers the study area plus a margin (shadows from just outside the area reach
in), so heights are summarised for crowns whose centre is inside the study area, with
the number in the margin given separately. Crowns per km² uses the build report's count
(dist/data/<slug>-report.json), which is what the site quotes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape.citydata import (DATA, M_PER_DEG, REPO, _rings, city_slugs, city_view, polygons_from_rings,  # noqa: E402
                                read_packed, study_area)

OUT = REPO / "analysis" / "data" / "crown_stats.csv"


def survey_facts(report: dict) -> dict:
    parts = report.get("lidar") or []
    years = sorted({p.get("survey_year") or 0 for p in parts})
    return {
        "surveys": len(parts),
        "survey_years": " + ".join(str(y) if y else "unknown" for y in years),
        "vegetation_classes": all(p.get("vegetation_classes") for p in parts) if parts else False,
        "points_per_m2": round(min(p.get("density_pts_m2") or 0 for p in parts), 1) if parts else None,
    }


def city_row(slug: str) -> dict:
    d = read_packed(slug)
    ox, oy = d["origin"]
    heights, rings = _rings(d["trees"], ox, oy, d["q"])
    w, s, e, n = d["meta"]["bounds"]
    sx = M_PER_DEG * np.cos(np.radians((s + n) / 2))
    area = shapely.area(polygons_from_rings([np.column_stack([(r[:, 0] - ox) * sx, (r[:, 1] - oy) * M_PER_DEG]) for r in rings]))
    centre = np.array([r.mean(axis=0) for r in rings])
    zone = study_area(slug)
    shapely.prepare(zone)
    inside = shapely.contains_xy(zone, centre[:, 0], centre[:, 1])
    margin_tall = int(((heights >= 30) & ~inside).sum())
    heights, area = heights[inside], area[inside]
    report = json.loads((DATA / f"{slug}-report.json").read_text())
    return {
        "slug": slug, "city": city_view(slug)["name"], "study_area_km2": report["area_km2"],
        "crowns_in_report": report["trees"], "crowns_per_km2": round(report["trees"] / report["area_km2"]),
        "crown_polygons_in_area": len(heights), "crown_polygons_in_margin": int((~inside).sum()),
        "crowns_30m_plus_in_margin": margin_tall, "crown_area_in_area_km2": round(float(area.sum()) / 1e6, 2),
        "canopy_share_of_area": round(float(area.sum()) / 1e6 / report["area_km2"], 3),
        "crown_height_median_m": round(float(np.median(heights)), 1),
        "crown_height_p95_m": round(float(np.percentile(heights, 95)), 1),
        "share_crowns_30m_plus": round(float((heights >= 30).mean()), 4),
        "share_crown_area_30m_plus": round(float(area[heights >= 30].sum() / area.sum()), 4),
        **survey_facts(report),
    }


def main() -> None:
    rows = []
    for slug in city_slugs():
        rows.append(city_row(slug))
        print(slug, flush=True)
    pd.DataFrame(rows).to_csv(OUT, index=False)
    print("wrote", OUT.relative_to(REPO))


if __name__ == "__main__":
    main()
