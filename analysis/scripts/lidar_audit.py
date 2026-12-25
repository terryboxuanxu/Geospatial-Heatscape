"""LiDAR coverage audit for all 30 study areas, and what fixing Miami and Atlanta changed.

    python analysis/scripts/lidar_audit.py    # writes analysis/data/lidar_coverage.csv and lidar_fix.json

Coverage: the share of a study area inside the published footprint of the LiDAR survey(s)
the pipeline used. "Before" is the survey named in each city report at commit BEFORE (the
pipeline picked one intersecting survey without checking coverage); "after" is what
python/pipeline/lidar.py's coverage_plan picks now. Footprints come from the USGS 3DEP index
(hobu/usgs-lidar on GitHub, cached in raw/lidar/). Hand-picked NOAA surveys are not in that
index; their coverage was checked with sample boxes instead (noted in the table).

The before/after numbers for Miami and Atlanta compare the city reports, and the 3 PM sun share
computed with the same shade model on the data files before and after the rebuild.
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT / "python"))
from heatscape import ShadeModel, city_slugs, city_view, load_city, local_time, sun_position, sun_share_by_length  # noqa: E402
from heatscape.citydata import edges_inside, study_area  # noqa: E402
from pipeline import lidar  # noqa: E402
from pipeline.common import parts  # noqa: E402

BEFORE = "cc4a387"  # last commit with the city data built before the coverage fix
FIXED = ["miami", "atlanta"]
OUT = ROOT / "analysis" / "data"


def git_show(path: str) -> str:
    return subprocess.run(["git", "show", f"{BEFORE}:{path}"], cwd=ROOT, check=True, capture_output=True, text=True).stdout


def survey_name(url: str) -> str:
    return url.rstrip("/").split("/")[-1] if "usgs-lidar-public" in url else "NOAA " + "/".join(url.rstrip("/").split("/")[-2:])


def coverage_rows() -> list[dict]:
    index = {name: fp.buffer(0) for _, name, _, fp in lidar.usgs_resources()}
    rows = []
    for slug in city_slugs():
        area = study_area(slug)
        old_report = json.loads(git_show(f"dist/data/{slug}-report.json"))
        old_sources = [p["source"] for p in old_report["lidar"] if p.get("source")]
        old_cov = None
        if old_sources and all("usgs-lidar-public" in s for s in old_sources):
            fps = [index[survey_name(s)] for s in old_sources if survey_name(s) in index]
            if fps:
                covered = fps[0]
                for fp in fps[1:]:
                    covered = covered.union(fp)
                old_cov = covered.intersection(area).area / area.area
        new_sources, covered_area = [], 0.0
        for part in parts(area):
            steps, cov = lidar.coverage_plan(slug, part)
            covered_area += cov * part.area
            new_sources += [survey_name(url) for _, url, _ in steps]
        rows.append({"slug": slug, "city": city_view(slug)["name"],
                     "before_survey": " + ".join(dict.fromkeys(survey_name(s) for s in old_sources)),
                     "before_coverage": None if old_cov is None else round(old_cov, 3),
                     "after_survey": " + ".join(dict.fromkeys(new_sources)),
                     "after_coverage": round(covered_area / area.area, 3),
                     "checked_by": "USGS index footprints" if old_cov is not None else "sample boxes (NOAA survey, not in the USGS index)"})
        print(rows[-1])
    return rows


def sun_share_3pm(city, slug: str) -> dict:
    tz = city_view(slug)["tz"]["summer"]
    az, alt = sun_position(local_time("2026-07-15", 15, tz), city.lat0, city.lon0)
    inside = edges_inside(city, study_area(slug))
    model = ShadeModel(city)
    out = {}
    for key, trees in (("sun_3pm", True), ("sun_3pm_buildings_only", False)):
        left, right = model.sidewalk_sun(model.shadow_grid(az, alt, with_trees=trees))
        out[key] = round(float(sun_share_by_length(model, left, right, inside)), 4)
    return out


def fix_summary() -> dict:
    out = {}
    for slug in FIXED:
        old_r = json.loads(git_show(f"dist/data/{slug}-report.json"))
        new_r = json.loads((ROOT / "dist" / "data" / f"{slug}-report.json").read_text())
        row = {}
        for label, r, city in (("before", old_r, load_city(slug, git_show(f"dist/data/{slug}.js"))), ("after", new_r, load_city(slug))):
            hs = r["height_sources"]
            row[label] = {"tree_crowns": r["trees"], "crowns_per_km2": round(r["trees"] / r["area_km2"]),
                          "lidar_points": sum(p.get("points", 0) for p in r["lidar"]),
                          "lidar_building_heights": hs.get("lidar", 0), "model_building_heights": hs.get("model", 0),
                          "buildings": r["buildings"], "height_cv_mae_m": r["height_model"].get("cv_mae_m"),
                          **sun_share_3pm(city, slug)}
        out[slug] = row
        print(slug, row)
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = coverage_rows()
    with (OUT / "lidar_coverage.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (OUT / "lidar_fix.json").write_text(json.dumps({"before_commit": BEFORE, "cities": fix_summary()}, indent=1))
    print("wrote analysis/data/lidar_coverage.csv and lidar_fix.json")


if __name__ == "__main__":
    main()
