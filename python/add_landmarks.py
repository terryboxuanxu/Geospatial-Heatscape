"""Add large named landmarks to each city's search list (dist/data/<slug>-places.js).

The pipeline's OSM tiles give places from nodes and ways; landmarks mapped as relations
(multipolygon parks such as Boston Common, large stations and campuses) were missed. This
asks Overpass for named relations and large named ways in each area and adds the ones the
list does not have yet (no same name within 300 m), ahead of ordinary places.

Run: python python/add_landmarks.py [slug ...]
"""
import json
import math
import sys
import time
from pathlib import Path

import requests
from shapely.geometry import Point, shape

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "dist" / "data"
CITIES = ROOT / "dist" / "cities"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
HEADERS = {"User-Agent": "HeatScape course project (github.com/terryboxuanxu/Geospatial-Heatscape)"}

WANTED = [
    ("leisure", "park|garden|stadium|sports_centre|nature_reserve|common"),
    ("tourism", "."), ("historic", "."),
    ("railway", "station"), ("public_transport", "station"),
    ("amenity", "university|college|hospital|library|theatre|arts_centre|townhall|marketplace|place_of_worship|courthouse"),
    ("building", "."),
]
KEYS = ["tourism", "historic", "leisure", "amenity", "shop", "railway", "public_transport", "office", "building", "place"]


def kind_label(tags):
    for key in KEYS:
        if key in tags:
            return "building" if key == "building" else tags[key].replace("_", " ")
    return "place"


def query(bbox):
    s, w, n, e = bbox
    box = f"{s},{w},{n},{e}"
    parts = []
    for key, pattern in WANTED:
        parts.append(f'relation["name"]["{key}"~"{pattern}"]({box});')
        if key != "building":
            parts.append(f'way["name"]["{key}"~"{pattern}"]({box});')
    q = f"[out:json][timeout:110];({''.join(parts)});out center tags;"
    for attempt in range(2):
        for url in OVERPASS:
            try:
                r = requests.post(url, data={"data": q}, headers=HEADERS, timeout=120)
                r.raise_for_status()
                return r.json().get("elements", [])
            except (requests.RequestException, ValueError) as error:
                print("  overpass retry", url, str(error)[:120], flush=True)
                time.sleep(10 * (attempt + 1))
    return None


def load_places(path):
    text = path.read_text(encoding="utf-8")
    return json.loads(text[text.index("=") + 1:].rstrip().rstrip(";"))


def main(slugs):
    views = json.loads((CITIES / "views.json").read_text())
    for slug in slugs or list(views):
        path = DATA / f"{slug}-places.js"
        if not path.exists():
            continue
        area = None
        for f in json.loads((CITIES / f"{slug}.geojson").read_text())["features"]:
            if f["properties"].get("layer") == "land":
                area = shape(f["geometry"])
        reach = area.buffer(0.0015)  # about 150 m, like the data
        west, south, east, north = reach.bounds
        elements = query((south, west, north, east))
        if elements is None:
            print(slug, "Overpass did not answer; unchanged", flush=True)
            continue
        places = load_places(path)
        cos = math.cos(math.radians((south + north) / 2))
        near = lambda a, b: ((a[0] - b[0]) * cos) ** 2 + (a[1] - b[1]) ** 2 < (300 / 111320) ** 2
        by_name = {}
        for p in places:
            by_name.setdefault(p[0].lower(), []).append((p[2], p[3]))
        added = []
        for el in elements:
            tags = el.get("tags", {})
            name = (tags.get("name") or "").strip()
            centre = el.get("center") or ({"lon": el["lon"], "lat": el["lat"]} if "lon" in el else None)
            if not name or not centre:
                continue
            point = (round(centre["lon"], 6), round(centre["lat"], 6))
            if not reach.contains(Point(point)):
                continue
            if any(near(point, q) for q in by_name.get(name.lower(), [])):
                continue
            by_name.setdefault(name.lower(), []).append(point)
            landmark = any(k in tags for k in ("tourism", "historic", "railway", "public_transport")) or "leisure" in tags
            added.append(([name, kind_label(tags), point[0], point[1], tags.get("addr:street", "")], landmark))
        if not added:
            print(slug, "nothing new", flush=True)
            continue
        added.sort(key=lambda p: p[0][0].lower())
        # Parks, stations and sights first in ties; named buildings after the existing places.
        places = [p for p, top in added if top] + places + [p for p, top in added if not top]
        added = [p for p, top in added if top] + [p for p, top in added if not top]
        path.write_text("window.PLACES=" + json.dumps(places, separators=(",", ":"), ensure_ascii=False) + ";", encoding="utf-8")
        print(slug, f"+{len(added)} landmarks:", ", ".join(p[0] for p in added[:12]), flush=True)
        time.sleep(3)


if __name__ == "__main__":
    main(sys.argv[1:])
