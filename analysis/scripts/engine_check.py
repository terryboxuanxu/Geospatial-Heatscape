"""Check the Python shade model against the website's engine, and SunCalc against NREL SPA.

    python analysis/scripts/engine_check.py      # writes analysis/data/engine_check.json

1. Shade: for four sun positions in three cities, run dist/engine.js in Node
   (analysis/engine_export.cjs) and analysis/heatscape/shade.py on the same city data,
   and compare every street segment's sunlit share on both sidewalks.
2. Sun position: the site uses SunCalc's low-precision formulas (also in
   analysis/heatscape/sun.py). Compare them with pvlib's implementation of NREL's Solar
   Position Algorithm every 15 minutes on July 15 and January 15.

Needs Node 18 or later on the PATH for part 1.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape import ShadeModel, city_view, load_city, local_time, sun_position  # noqa: E402
from heatscape.citydata import REPO  # noqa: E402

OUT = REPO / "analysis" / "data" / "engine_check.json"
CASES = [  # (city, date, local hour, trees)
    ("philadelphia", "2026-07-15", 15.0, True),
    ("philadelphia", "2026-07-15", 18.75, True),
    ("new-york", "2026-07-15", 9.0, True),
    ("miami", "2026-07-15", 12.5, True),
]


def shade_case(slug: str, date: str, hour: float, trees: bool) -> dict:
    city = load_city(slug)
    tz = city_view(slug)["tz"]["summer"]
    az, alt = sun_position(local_time(date, hour, tz), city.lat0, city.lon0)
    t0 = time.time()
    model = ShadeModel(city)
    left, right = model.sidewalk_sun(model.shadow_grid(az, alt, with_trees=trees))
    py_s = time.time() - t0
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "engine.json"
        subprocess.run(["node", str(REPO / "analysis" / "engine_export.cjs"), slug, repr(float(az)), repr(float(alt)),
                        "1" if trees else "0", str(out)], check=True, capture_output=True)
        js = json.loads(out.read_text())
    jl, jr = np.asarray(js["left"]), np.asarray(js["right"])
    diff = np.abs(np.concatenate([np.round(left, 5) - jl, np.round(right, 5) - jr]))
    w = city.edge_length
    return {"city": slug, "date": date, "hour": hour, "trees": trees, "segments": int(len(w)),
            "sun_altitude_deg": round(float(np.degrees(alt)), 2),
            "identical_share": round(float((diff < 1e-4).mean()), 6), "max_abs_diff": round(float(diff.max()), 6),
            "python_sun_share": round(float(((left + right) / 2 * w).sum() / w.sum()), 4),
            "engine_sun_share": round(float(((jl + jr) / 2 * w).sum() / w.sum()), 4),
            "python_seconds": round(py_s, 1), "engine_ms": js["ms"]}


def sun_check() -> dict:
    import pvlib
    city = load_city("philadelphia")
    tz = city_view("philadelphia")["tz"]
    rows = []
    for date, offset in (("2026-07-15", tz["summer"]), ("2027-01-15", tz["winter"])):
        for minutes in range(7 * 60, 19 * 60 + 1, 15):
            when = local_time(date, minutes / 60, offset)
            az, alt = sun_position(when, city.lat0, city.lon0)
            spa = pvlib.solarposition.get_solarposition(pd.DatetimeIndex([when]), city.lat0, city.lon0, method="nrel_numpy")
            # SunCalc azimuth is measured from south, positive toward west; SPA from north, clockwise.
            rows.append({"date": date, "minutes": minutes, "suncalc_alt": np.degrees(alt),
                         "spa_alt": float(spa["apparent_elevation"].iloc[0]), "spa_alt_geometric": float(spa["elevation"].iloc[0]),
                         "suncalc_az": (np.degrees(az) + 180) % 360, "spa_az": float(spa["azimuth"].iloc[0])})
    df = pd.DataFrame(rows)
    up = df[df.spa_alt_geometric > 5]
    d_alt = up.suncalc_alt - up.spa_alt_geometric
    d_az = (up.suncalc_az - up.spa_az + 180) % 360 - 180
    return {"place": "Philadelphia study-area centre", "times": int(len(up)), "above_deg": 5,
            "max_abs_altitude_diff_deg": round(float(d_alt.abs().max()), 3),
            "max_abs_azimuth_diff_deg": round(float(d_az.abs().max()), 3),
            "note": "Compared with SPA's geometric elevation (no refraction); SunCalc does not model refraction either.",
            "table": df.round(3).to_dict(orient="records")}


def main() -> None:
    shade = []
    for case in CASES:
        r = shade_case(*case)
        print(json.dumps(r))
        shade.append(r)
    sun = sun_check()
    print({k: v for k, v in sun.items() if k != "table"})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"shade": shade, "sun": sun}, indent=1))
    print(f"wrote {OUT.relative_to(REPO)}")


if __name__ == "__main__":
    main()
