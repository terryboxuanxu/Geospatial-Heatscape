"""Load the processed city data that the website uses (dist/data/<slug>.js).

The pipeline (python/pipeline/build_city.py) writes each city as one packed JSON object
(format 3, see python/pack_city_data.py):

- coordinates are integers: degrees x 1,000,000 relative to an origin;
- nodes are a flat [x0, y0, x1, y1, ...] list;
- edges are a flat list of 4 numbers each: node a, node b, sidewalk offset (decimetres),
  street-name index;
- buildings and tree crowns are flat lists of rings: height (decimetres), number of
  points, then the points as deltas from the previous point.

This module turns that back into plain numpy arrays and GeoDataFrames in a local metric
frame, the same frame the browser engine (dist/engine.js) uses, so the two can be compared
number for number.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "dist" / "data"
VIEWS = REPO / "dist" / "cities" / "views.json"
M_PER_DEG = 111320.0  # metres per degree of latitude; longitude is scaled by cos(lat)


def city_slugs() -> list[str]:
    """The 30 cities, in the order of dist/cities/views.json."""
    return list(json.loads(VIEWS.read_text())) if VIEWS.exists() else []


def city_view(slug: str) -> dict:
    """Name, bounds, time-zone offsets and study-area name of one city."""
    return json.loads(VIEWS.read_text())[slug]


def read_packed(slug: str, text: str | None = None) -> dict:
    """The raw packed object from dist/data/<slug>.js (strips `window.CITYDATA=` and `;`).

    Pass `text` to read another copy of the file, e.g. an older version from git history."""
    text = (DATA / f"{slug}.js").read_text() if text is None else text
    return json.loads(text[text.index("{"): text.rstrip().rstrip(";").rindex("}") + 1])


def polygons_from_rings(rings: list[np.ndarray]):
    """Shapely polygons from unclosed (n, 2) rings, built in one vectorized call."""
    import shapely
    if not rings:
        return np.array([], dtype=object)
    closed = [np.vstack([r, r[:1]]) for r in rings]
    idx = np.repeat(np.arange(len(closed)), [len(r) for r in closed])
    return shapely.polygons(shapely.linearrings(np.vstack(closed), indices=idx))


def _rings(flat: list[int], ox: float, oy: float, q: int):
    """Decode a packed ring list into (heights in m, list of (n, 2) lon/lat arrays)."""
    heights, rings, i = [], [], 0
    flat = np.asarray(flat, dtype=np.int64)
    while i < len(flat):
        h, n = flat[i] / 10.0, int(flat[i + 1])
        deltas = flat[i + 2: i + 2 + 2 * n].reshape(n, 2)
        pts = np.cumsum(deltas, axis=0) / q + (ox, oy)
        heights.append(h)
        rings.append(pts)
        i += 2 + 2 * n
    return np.array(heights), rings


@dataclass
class City:
    """One city's network, buildings and tree crowns.

    Local frame: metres east (x) and north (y) of the centre of the data bounds, with
    x = (lon - lon0) * 111320 * cos(lat0) and y = (lat - lat0) * 111320, exactly as in
    dist/engine.js. Over a downtown (under 20 km) this equirectangular frame is accurate
    to well under 1%, and it keeps the comparison with the browser exact.
    """

    slug: str
    meta: dict
    lon0: float
    lat0: float
    node_ll: np.ndarray              # (N, 2) lon/lat
    edge_nodes: np.ndarray           # (E, 2) node indices a, b
    edge_offset: np.ndarray          # (E,) sidewalk offset from the centreline, m
    edge_name: np.ndarray            # (E,) street-name index, -1 for none
    names: list[str]
    building_h: np.ndarray           # (B,) m
    building_ll: list[np.ndarray]    # rings, lon/lat, not closed
    tree_h: np.ndarray               # (T,) m
    tree_ll: list[np.ndarray]
    pois: list = field(default_factory=list)

    # ---- frame ----
    @property
    def sx(self) -> float:
        return M_PER_DEG * np.cos(np.radians(self.lat0))

    def xy(self, lonlat: np.ndarray) -> np.ndarray:
        lonlat = np.asarray(lonlat, dtype=float)
        return np.column_stack([(lonlat[..., 0] - self.lon0) * self.sx, (lonlat[..., 1] - self.lat0) * M_PER_DEG]) \
            if lonlat.ndim == 2 else np.array([(lonlat[0] - self.lon0) * self.sx, (lonlat[1] - self.lat0) * M_PER_DEG])

    def ll(self, xy: np.ndarray) -> np.ndarray:
        xy = np.asarray(xy, dtype=float)
        return np.column_stack([xy[..., 0] / self.sx + self.lon0, xy[..., 1] / M_PER_DEG + self.lat0])

    # ---- derived geometry in metres ----
    @cached_property
    def node_xy(self) -> np.ndarray:
        return self.xy(self.node_ll)

    @cached_property
    def edge_xy(self) -> np.ndarray:
        """(E, 4) start x, start y, end x, end y."""
        a, b = self.edge_nodes[:, 0], self.edge_nodes[:, 1]
        return np.hstack([self.node_xy[a], self.node_xy[b]])

    @cached_property
    def edge_length(self) -> np.ndarray:
        e = self.edge_xy
        return np.hypot(e[:, 2] - e[:, 0], e[:, 3] - e[:, 1])

    @cached_property
    def building_xy(self) -> list[np.ndarray]:
        return [self.xy(r) for r in self.building_ll]

    @cached_property
    def tree_xy(self) -> list[np.ndarray]:
        return [self.xy(r) for r in self.tree_ll]

    def street_name(self, edge: int) -> str:
        k = int(self.edge_name[edge])
        return self.names[k] if 0 <= k < len(self.names) else ""

    # ---- GeoDataFrames (lon/lat, EPSG:4326) for maps and joins ----
    def buildings_gdf(self):
        import geopandas as gpd
        return gpd.GeoDataFrame({"height_m": self.building_h}, geometry=polygons_from_rings(self.building_ll), crs=4326)

    def trees_gdf(self):
        import geopandas as gpd
        return gpd.GeoDataFrame({"height_m": self.tree_h}, geometry=polygons_from_rings(self.tree_ll), crs=4326)

    def edges_gdf(self):
        import geopandas as gpd
        from shapely import linestrings
        a, b = self.edge_nodes[:, 0], self.edge_nodes[:, 1]
        coords = np.stack([self.node_ll[a], self.node_ll[b]], axis=1)
        return gpd.GeoDataFrame({"u": a, "v": b, "length_m": self.edge_length, "sidewalk_offset_m": self.edge_offset,
                                 "name": [self.street_name(i) for i in range(len(a))]},
                                geometry=linestrings(coords), crs=4326)


def load_city(slug: str, text: str | None = None) -> City:
    """Read dist/data/<slug>.js into a City (or `text`, another version of that file)."""
    d = read_packed(slug, text)
    if d.get("v") != 3:
        raise ValueError(f"{slug}: expected packed format 3, got {d.get('v')}")
    ox, oy = d["origin"]
    q = d["q"]
    node_ll = np.asarray(d["nodes"], dtype=float).reshape(-1, 2) / q + (ox, oy)
    edges = np.asarray(d["edges"], dtype=np.int64).reshape(-1, 4)
    bh, bll = _rings(d["buildings"], ox, oy, q)
    th, tll = _rings(d["trees"], ox, oy, q)
    w, s, e, n = d["meta"]["bounds"]
    return City(slug=slug, meta=d["meta"], lon0=(w + e) / 2, lat0=(s + n) / 2, node_ll=node_ll,
                edge_nodes=edges[:, :2], edge_offset=edges[:, 2] / 10.0, edge_name=edges[:, 3],
                names=d.get("names") or [], building_h=bh, building_ll=bll, tree_h=th, tree_ll=tll,
                pois=d.get("pois") or [])


def study_area(slug: str):
    """The city's study area (the 'land' layer of dist/cities/<slug>.geojson), lon/lat."""
    import shapely
    from shapely.geometry import shape
    gj = json.loads((REPO / "dist" / "cities" / f"{slug}.geojson").read_text())
    land = next(f for f in gj["features"] if f["properties"].get("layer") == "land")
    return shapely.make_valid(shape(land["geometry"]))


def edges_inside(city: City, area) -> np.ndarray:
    """Segments whose midpoint lies inside the study area (the site's 'inArea' test)."""
    import shapely
    a, b = city.edge_nodes[:, 0], city.edge_nodes[:, 1]
    mid = (city.node_ll[a] + city.node_ll[b]) / 2
    shapely.prepare(area)
    return shapely.contains_xy(area, mid[:, 0], mid[:, 1])
