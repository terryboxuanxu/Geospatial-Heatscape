"""Aerial thumbnails of each city's mapped area (explore page).

Imagery: USDA National Agriculture Imagery Program (NAIP), about 0.6 m per pixel,
public domain, served by the USGS National Map. The frame is the square around the
city's own area (the land polygon in dist/cities/<slug>.geojson) with a small margin,
so the picture shows exactly what the map covers. The square (Web Mercator metres) is
saved in credits.json so the explore page can draw the area's outline on top. Output:
dist/thumbs/<slug>.jpg (800 px). Run on GitHub Actions; needs requests and Pillow."""
import io
import json
import math
import time
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageEnhance, ImageFilter, ImageStat

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "thumbs"
NAIP = "https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage"
HEADERS = {"User-Agent": "HeatScape course project (github.com/terryboxuanxu/Geospatial-Heatscape)"}
SIZE = 800


def merc(lon, lat):
    return math.radians(lon) * 6378137, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * 6378137


def land_points(slug):
    g = json.loads((ROOT / "dist" / "cities" / f"{slug}.geojson").read_text())
    land = next(f["geometry"] for f in g["features"] if f["properties"].get("layer") == "land")
    polys = [land["coordinates"]] if land["type"] == "Polygon" else land["coordinates"]
    return [p for poly in polys for p in poly[0]]


def fetch(bbox):
    params = {"bbox": ",".join(f"{v:.1f}" for v in bbox), "bboxSR": 3857, "imageSR": 3857,
              "size": f"{SIZE},{SIZE}", "format": "jpg", "f": "image"}
    for attempt in range(5):
        try:
            r = requests.get(NAIP, params=params, headers=HEADERS, timeout=120)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                return Image.open(io.BytesIO(r.content)).convert("RGB")
            print("  status", r.status_code, r.text[:120])
        except requests.RequestException as error:
            print("  retry", error)
        time.sleep(5 * (attempt + 1))
    return None


def nodata_share(image):
    small = image.resize((100, 100))
    return sum(1 for p in small.getdata() if sum(p) < 30) / 10000


def fill_nodata(image):
    """NAIP has no pixels over open water far from shore (black). Paint those with the
    median colour of the nearby water so the frame stays clean."""
    px = image.load()
    w, h = image.size
    # Missing pixels reach the frame edge; dark building shadows downtown do not (filling
    # those smeared Seattle's skyline), so only black regions connected to the edge count.
    dark = lambda x, y: sum(px[x, y]) < 30
    seen = set()
    stack = [(x, y) for x in range(w) for y in (0, h - 1)] + [(x, y) for y in range(h) for x in (0, w - 1)]
    stack = [p for p in stack if dark(*p)]
    while stack:
        x, y = stack.pop()
        if (x, y) in seen:
            continue
        seen.add((x, y))
        for q in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if 0 <= q[0] < w and 0 <= q[1] < h and q not in seen and dark(*q):
                stack.append(q)
    empty = list(seen)
    if len(empty) < 400:  # a few dark pixels at the edge are not a gap
        return image
    mask = Image.new("L", image.size, 0)
    mp = mask.load()
    for x, y in empty:
        mp[x, y] = 255
    mask = mask.filter(ImageFilter.MaxFilter(3))  # include JPEG fringes at the edge
    mp = mask.load()
    ring = mask.filter(ImageFilter.MaxFilter(25))
    rp = ring.load()
    edge = [px[x, y] for y in range(0, h, 2) for x in range(0, w, 2) if rp[x, y] and not mp[x, y] and sum(px[x, y]) >= 30]
    if not edge:
        return image
    colour = tuple(sorted(c[i] for c in edge)[len(edge) // 2] for i in range(3))
    filled = image.copy()
    filled.paste(colour, mask=mask)
    return smooth_fill(filled, image, mask)


RECTANGLE = 0.8


def fill_flat(image):
    """Some NAIP tiles over open water are one flat colour that does not match the next tile
    (a dark square in Lake Michigan). A large texture-free patch that touches the frame edge
    and is close to a rectangle (a tile, not a shoreline) is blended into the water around it."""
    g = np.asarray(image.convert("L"), dtype=float)

    def box(a, r):
        k = 2 * r + 1
        c = np.cumsum(np.cumsum(np.pad(a, ((r + 1, r), (r + 1, r)), mode="edge"), 0), 1)
        return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)

    mean = box(g, 5)
    flat = np.sqrt(np.clip(box(g * g, 5) - mean * mean, 0, None)) < 0.6
    mask = Image.fromarray((flat * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))
    m = np.asarray(mask) > 0
    edge = np.zeros_like(m)
    edge[0, :] = m[0, :]; edge[-1, :] = m[-1, :]; edge[:, 0] = m[:, 0]; edge[:, -1] = m[:, -1]
    if m.sum() < 1500 or not edge.any():
        return image
    # Keep only flat regions connected to the frame edge.
    keep = edge.copy()
    while True:
        grown = keep.copy()
        grown[1:, :] |= keep[:-1, :]; grown[:-1, :] |= keep[1:, :]; grown[:, 1:] |= keep[:, :-1]; grown[:, :-1] |= keep[:, 1:]
        grown &= m
        if (grown == keep).all():
            break
        keep = grown
    if keep.sum() < 1500:
        return image
    mask = Image.fromarray((keep * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(27))  # and the seam around it
    inner = np.asarray(mask) > 0
    ring = (np.asarray(mask.filter(ImageFilter.MaxFilter(31))) > 0) & ~inner
    colour = tuple(int(v) for v in np.median(np.asarray(image)[ring], axis=0))
    rows, cols = np.nonzero(keep)
    fill_ratio = keep.sum() / ((rows.max() - rows.min() + 1) * (cols.max() - cols.min() + 1))
    if fill_ratio < RECTANGLE:  # open water along a natural shore, not a tile with straight seams
        return image
    filled = image.copy()
    filled.paste(colour, mask=mask)
    return smooth_fill(filled, image, mask)


def smooth_fill(filled, image, mask, rounds=60):
    """Grow the surrounding water into the masked block: blur, keep the real pixels, repeat.
    The block ends as a smooth blend of the colours around it instead of one flat patch."""
    for k in range(rounds):
        blurred = filled.filter(ImageFilter.GaussianBlur(24 if k < rounds // 2 else 6))
        filled = Image.composite(blurred, image, mask)
    soft = mask.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6))
    return Image.composite(filled, image, soft)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    views = json.loads((ROOT / "dist" / "cities" / "views.json").read_text())
    scenes, missing = {}, []
    stamp = time.strftime("%Y%m%d%H%M")
    for slug in views:
        xy = [merc(lon, lat) for lon, lat in land_points(slug)]
        xs, ys = [p[0] for p in xy], [p[1] for p in xy]
        half = max(max(xs) - min(xs), max(ys) - min(ys)) / 2 * 1.04
        # The square frame has spare room along the shorter side of the area. Try sliding it
        # to either end and keep the frame with the least missing imagery (open water).
        options = []
        for fx in (0.5, 0.0, 1.0):
            for fy in (0.5, 0.0, 1.0):
                cx = min(xs) + half + (max(xs) - min(xs) - 2 * half) * fx if 2 * half > max(xs) - min(xs) else (min(xs) + max(xs)) / 2
                cy = min(ys) + half + (max(ys) - min(ys) - 2 * half) * fy if 2 * half > max(ys) - min(ys) else (min(ys) + max(ys)) / 2
                options.append((round(cx), round(cy)))
        best = None
        for cx, cy in dict.fromkeys(options):
            image = fetch((cx - half, cy - half, cx + half, cy + half))
            if image is None:
                continue
            gaps = nodata_share(image)
            if best is None or gaps < best[0]:
                best = (gaps, image, (cx - half, cy - half, cx + half, cy + half))
            if gaps < 0.002:
                break
        image = best[1] if best else None
        if image is None or ImageStat.Stat(image).mean[0] < 10:
            print(slug, "no imagery")
            missing.append(slug)
            continue
        image = fill_flat(fill_nodata(image))
        image = ImageEnhance.Contrast(image).enhance(1.05)
        image.save(OUT / f"{slug}.jpg", quality=82, optimize=True, progressive=True)
        # Phones show two small cards a row: a 400 px copy is a quarter of the download.
        image.resize((400, 400), Image.LANCZOS).save(OUT / f"{slug}-400.jpg", quality=80, optimize=True, progressive=True)
        scenes[slug] = {"date": stamp, "frame": [round(v, 1) for v in best[2]]}
        print(slug, "ok")
    (OUT / "credits.json").write_text(json.dumps({"source": "USDA NAIP via USGS The National Map", "scenes": scenes}, indent=1))
    if missing:
        raise SystemExit("missing imagery: " + ", ".join(missing))


if __name__ == "__main__":
    main()
