"""LiDAR: bare earth, canopy height model, building heights and tree crowns.

For each part of a city's study area:
  1. find Entwine (EPT) point clouds that cover it: a configured source (NOAA for
     Philadelphia and Miami), otherwise the densest USGS 3DEP survey on AWS that covers the
     part; where no single survey covers 97% of it, several surveys are combined (coverage_plan);
  2. pick the shallowest EPT depth whose points reach about 8 per square meter;
  3. grid points at 2 m: lowest ground return (class 2) and highest non-ground return;
  4. canopy height model (CHM) = highest return minus interpolated ground;
  5. building height = 90th percentile of the CHM inside each footprint (at least 3 cells);
  6. tree crowns = CHM 2.5-45 m outside buildings (vegetation classes when the survey has
     them), split into connected pieces within 30 m tiles, polygonized with rasterio.
"""
import io
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor

import laspy
import numpy as np
import requests
from pyproj import CRS, Transformer
from rasterio.features import rasterize, shapes
from rasterio.transform import from_origin
from scipy import ndimage
from shapely.geometry import box, mapping, shape
from shapely.ops import transform, unary_union

from .common import RAW, log, parts

RESOLUTION = 2.0
TARGET_DENSITY = 8.0  # points per square meter
USGS_INDEX = [
    "https://raw.githubusercontent.com/hobu/usgs-lidar/master/boundaries/resources.geojson",
    "https://raw.githubusercontent.com/hobu/usgs-lidar/main/boundaries/resources.geojson",
]
USGS_BUCKET = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public/"
# Sources chosen by hand where a better survey than 3DEP exists.
OVERRIDES = {
    "philadelphia": ["https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/entwine/geoid18/9848/"],
    "new-york": ["https://s3-us-west-2.amazonaws.com/usgs-lidar-public/NY_NewYorkCity/"],
    # The only 3DEP survey indexed over Miami is a coastal topobathy survey that covers 27% of
    # the study area; NOAA's 2021 Miami-Dade County survey covers all of it, with vegetation classes.
    "miami": ["https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/entwine/geoid18/10338/"],
}
# Year flown for override surveys whose URL has no year in it (from the file names in the bucket).
OVERRIDE_YEARS = {"geoid18/9848/": 2022, "geoid18/10338/": 2021}
MIN_COVERAGE = 0.97
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "HeatScape course project"


def get(url, timeout=60, retries=4):
    for attempt in range(retries):
        try:
            response = SESSION.get(url, timeout=timeout)
            response.raise_for_status()
            return response
        except requests.RequestException as error:
            if attempt == retries - 1:
                raise
            log("  retry", url, error)


def usgs_resources():
    """[(ept url, name, count, lon/lat footprint)] for USGS 3DEP point clouds."""
    cache = RAW / "lidar" / "usgs-resources.geojson"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not cache.exists():
        for url in USGS_INDEX:
            try:
                cache.write_bytes(get(url, timeout=120).content)
                break
            except requests.RequestException:
                continue
    out = []
    if cache.exists():
        for f in json.loads(cache.read_text())["features"]:
            p = f["properties"]
            url = p.get("url") or (USGS_BUCKET + p["name"] + "/ept.json")
            out.append((url.rsplit("ept.json", 1)[0], p["name"], p.get("count", 0), shape(f["geometry"])))
    return out


def survey_year(name):
    for key, year in OVERRIDE_YEARS.items():
        if key in name:
            return year
    years = [int(y) for y in re.findall(r"(?:19|20)\d\d", name)]
    return max(years) if years else 0


def coverage_plan(slug, part):
    """How to cover one part of a study area (lon/lat polygon) with LiDAR.

    Returns (steps, coverage): steps are (sub-area, EPT base url, skip) to process in order,
    where `skip` is the area an earlier step already covers (crowns found there by this step
    are duplicates and are dropped); coverage is the share of the part covered by the
    surveys' published footprints (1.0 for hand-picked overrides).

    Normally one survey covers the whole part: among surveys covering at least 97% of it, the
    densest wins (newer breaks ties). Density is points per square degree of footprint,
    corrected for latitude, so a big statewide survey does not win over a dense city survey
    just by covering more. When no survey covers 97% (Atlanta in 2026), the survey covering
    most of the part goes first and the next one fills what is left, until 97% is covered.
    """
    if slug in OVERRIDES:
        return [(part, OVERRIDES[slug][0], None)], 1.0
    area = part.buffer(0)
    candidates = []
    for url, name, count, footprint in usgs_resources():
        fp = footprint.buffer(0)
        if not fp.intersects(area):
            continue
        density = count / max(fp.area * math.cos(math.radians(fp.centroid.y)), 1e-9)
        candidates.append({"url": url, "name": name, "fp": fp, "density": density, "year": survey_year(name),
                           "share": fp.intersection(area).area / area.area})
    if not candidates:
        return [], 0.0
    full = [c for c in candidates if c["share"] >= MIN_COVERAGE]
    if full:
        best = max(full, key=lambda c: (c["density"], c["year"]))
        log(f"  LiDAR source: {best['name']} ({best['year'] or 'year unknown'}), covers {best['share']:.0%}")
        return [(part, best["url"], None)], best["share"]
    steps, remaining, covered = [], area, None
    while candidates and remaining.area > (1 - MIN_COVERAGE) * area.area:
        gain = lambda c: c["fp"].intersection(remaining).area
        best = max(candidates, key=lambda c: (gain(c), c["density"], c["year"]))
        if gain(best) < 0.01 * area.area:
            break
        candidates.remove(best)
        sub = best["fp"].intersection(remaining).buffer(0)
        steps.append((sub, best["url"], covered))
        log(f"  LiDAR source: {best['name']} ({best['year'] or 'year unknown'}) for {sub.area / area.area:.0%} of the part")
        remaining = remaining.difference(best["fp"]).buffer(0)
        covered = best["fp"] if covered is None else unary_union([covered, best["fp"]])
    coverage = 1 - remaining.area / area.area
    if coverage < MIN_COVERAGE:
        log(f"  warning: LiDAR covers only {coverage:.0%} of this part; trees and measured heights are missing elsewhere")
    return steps, coverage


def nodes_for(base, metadata, bounds_native):
    """EPT node keys intersecting the bounds, up to the depth that reaches TARGET_DENSITY."""
    xmin, ymin, _, xmax, _, _ = metadata["bounds"]
    edge = xmax - xmin
    west, south, east, north = bounds_native
    area = max(1.0, (east - west) * (north - south))
    by_depth = {}

    def walk(page):
        hierarchy = get(base + f"ept-hierarchy/{page}.json").json()
        for key, count in hierarchy.items():
            depth, ix, iy, _ = map(int, key.split("-"))
            size = edge / 2 ** depth
            x, y = xmin + ix * size, ymin + iy * size
            if x > east or y > north or x + size < west or y + size < south or depth > 14:
                continue
            if count == -1 and key != page:
                walk(key)
            elif count > 0:
                by_depth.setdefault(depth, []).append((key, count))

    walk("0-0-0-0")
    chosen, total = [], 0
    for depth in sorted(by_depth):
        for key, count in by_depth[depth]:
            # Count only the share of each node that overlaps the area.
            d, ix, iy, _ = map(int, key.split("-"))
            size = edge / 2 ** d
            x, y = xmin + ix * size, ymin + iy * size
            overlap = max(0, min(x + size, east) - max(x, west)) * max(0, min(y + size, north) - max(y, south))
            total += count * overlap / (size * size)
            chosen.append(key)
        if total / area >= TARGET_DENSITY:
            break
    return chosen, total / area


def survey(slug, area_ll, buildings):
    """Run the LiDAR steps. Returns (building heights by id, tree crowns, summary)."""
    heights, trees, summaries = {}, [], []
    for index, whole in enumerate(parts(area_ll)):
        steps, coverage = coverage_plan(slug, whole)
        if not steps:
            log(f"  part {index}: no LiDAR coverage found")
            summaries.append({"part": index, "source": None, "coverage": 0.0})
            continue
        for step, (part, base, skip) in enumerate(steps):
            metadata = get(base + "ept.json").json()
            crs = CRS.from_user_input(metadata["srs"].get("wkt") or f"EPSG:{metadata['srs']['horizontal']}")
            to_native = Transformer.from_crs(4326, crs, always_xy=True).transform
            to_ll = Transformer.from_crs(crs, 4326, always_xy=True).transform
            native_part = transform(to_native, part)
            unit = crs.axis_info[0].unit_conversion_factor or 1.0  # survey feet -> meters where needed
            cell = RESOLUTION / unit
            west, south, east, north = native_part.bounds
            west, south, east, north = math.floor(west), math.floor(south), math.ceil(east), math.ceil(north)
            keys, density = nodes_for(base, metadata, (west, south, east, north))
            grid = (math.ceil((north - south) / cell), math.ceil((east - west) / cell))
            affine = from_origin(west, north, cell, cell)
            log(f"  part {index}: {len(keys)} EPT nodes, ~{density * unit * unit:.1f} pts/m², grid {grid}")
            ground = np.full(grid, np.inf, dtype="float32")
            top = np.full(grid, -np.inf, dtype="float32")
            veg = np.zeros(grid, dtype="uint16")
            bld = np.zeros(grid, dtype="uint16")
            points = 0
            classes = {}

            def read(key):
                return laspy.read(io.BytesIO(get(base + f"ept-data/{key}.laz", timeout=120).content))

            def clouds():
                # Bounded batches: map() would queue every download at once and hold the decoded
                # clouds in memory faster than they are gridded (Chicago ran out of memory).
                with ThreadPoolExecutor(max_workers=12) as pool:
                    for start in range(0, len(keys), 48):
                        yield from pool.map(read, keys[start:start + 48])

            if True:
                for cloud in clouds():
                    x, y, z = np.asarray(cloud.x), np.asarray(cloud.y), np.asarray(cloud.z)
                    row = np.floor((north - y) / cell).astype(np.int64)
                    col = np.floor((x - west) / cell).astype(np.int64)
                    ok = (row >= 0) & (col >= 0) & (row < grid[0]) & (col < grid[1])
                    row, col, z = row[ok], col[ok], (z[ok] * unit).astype("float32")
                    cls = np.asarray(cloud.classification)[ok]
                    for code, count in zip(*np.unique(cls, return_counts=True)):
                        classes[int(code)] = classes.get(int(code), 0) + int(count)
                    points += len(z)
                    g = cls == 2
                    np.minimum.at(ground, (row[g], col[g]), z[g])
                    above = ~np.isin(cls, [2, 7, 9, 17, 18])
                    np.maximum.at(top, (row[above], col[above]), z[above])
                    v = np.isin(cls, [3, 4, 5])
                    np.add.at(veg, (row[v], col[v]), 1)
                    b = cls == 6
                    np.add.at(bld, (row[b], col[b]), 1)
                    del cloud, x, y, z, row, col, cls
            if not np.isfinite(ground).any():
                log(f"  part {index}: no ground returns")
                continue
            gaps, nearest = ndimage.distance_transform_edt(~np.isfinite(ground), return_indices=True)
            ground_filled = ground[tuple(nearest)]
            chm = np.where(np.isfinite(top) & (gaps * RESOLUTION <= 30), top - ground_filled, np.nan).astype("float32")

            # Building heights from the CHM inside each footprint.
            native = [(i, transform(to_native, b["polygon"])) for i, b in enumerate(buildings)]
            native = [(i, g) for i, g in native if g.intersects(native_part.buffer(200 / unit))]
            footprint = rasterize([(g, i + 1) for i, g in native], out_shape=grid, transform=affine, dtype="int32") if native else np.zeros(grid, "int32")
            ids = footprint.ravel()
            values = chm.ravel()
            good = (ids > 0) & np.isfinite(values) & (values > 1.5)
            order = np.argsort(ids[good], kind="stable")
            sorted_ids, sorted_vals = ids[good][order], values[good][order]
            starts = np.flatnonzero(np.r_[True, sorted_ids[1:] != sorted_ids[:-1]])
            ends = np.r_[starts[1:], len(sorted_ids)]
            for s, e in zip(starts, ends):
                if e - s >= 3:
                    building_id = buildings[sorted_ids[s] - 1]["id"]
                    if step == 0 or building_id not in heights:
                        heights[building_id] = float(np.percentile(sorted_vals[s:e], 90))

            # Tree crowns.
            has_veg = classes and sum(classes.get(c, 0) for c in (3, 4, 5)) > .01 * max(1, points)
            near_building = ndimage.binary_dilation(footprint > 0, iterations=1)
            mask = np.isfinite(chm) & (chm >= 2.5) & (chm <= 45) & ~near_building
            mask &= (veg > 0) if has_veg else (bld == 0)
            mask = ndimage.binary_opening(mask, iterations=1)
            labels, count = ndimage.label(mask, structure=np.ones((3, 3)))
            if count:
                tile = 15  # 15 cells x 2 m = 30 m: long canopies become several crowns
                rows, cols = np.indices(grid)
                tile_id = (rows // tile) * (grid[1] // tile + 1) + cols // tile
                combined = np.where(labels > 0, labels.astype(np.int64) * 100000 + tile_id, 0)
                uniq, inverse = np.unique(combined, return_inverse=True)
                crowns = inverse.reshape(grid).astype("int32")  # 0 stays 0 (smallest value)
                sizes = np.bincount(crowns.ravel())
                crown_h = ndimage.labeled_comprehension(chm, crowns, np.arange(1, len(uniq)), lambda a: np.nanpercentile(a, 90), float, np.nan)
                polygons = {}
                for geom, value in shapes(crowns, mask=crowns > 0, transform=affine):
                    polygons.setdefault(int(value), []).append(shape(geom))
                for value, pieces in polygons.items():
                    if sizes[value] < 3 or not np.isfinite(crown_h[value - 1]):
                        continue
                    geom = unary_union(pieces).simplify(1.0 / unit, preserve_topology=True)
                    geom_ll = transform(to_ll, geom)
                    if skip is not None and skip.contains(geom_ll.representative_point()):
                        continue
                    if geom_ll.intersects(part.buffer(.002)):
                        trees.append({"h": round(float(crown_h[value - 1]), 1), "geometry": geom_ll})
            summaries.append({"part": index, "source": base, "survey_year": survey_year(base), "points": points,
                              "density_pts_m2": round(density * unit * unit, 1), "classes": classes,
                              "vegetation_classes": bool(has_veg), "coverage": round(coverage, 3)})
            log(f"  part {index}: {points:,} points, {len(heights):,} building heights, {len(trees):,} crowns so far")
    return heights, trees, summaries
