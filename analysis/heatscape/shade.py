"""Shade on the sidewalks for one sun position: a Python version of dist/engine.js.

The method (same as the website, written independently here so the two can be checked
against each other):

1. Every building footprint and tree crown is a prism of known height h. With the sun at
   altitude a and azimuth z, its shadow on flat ground is the footprint swept away from the
   sun by h / tan(a) metres (capped at 400 m), along (+sin z, +cos z).
2. Near-convex footprints (area at least 92% of their convex hull) and all crowns are swept
   as one convex hull of the footprint and its moved copy. Other footprints are swept as the
   footprint, the moved copy and one quadrilateral per wall, which is exact for any shape.
3. All shadow pieces are burned into a 2 m raster (a cell is shaded if its centre is inside
   a shadow), using rasterio.
4. Each street segment is sampled every 5 m on both sidewalks, offset from the centreline by
   the segment's modelled sidewalk distance. On narrow streets that distance can put a sample
   inside a building, where it would be shade at every hour, so each sample is moved back
   toward the centreline in 0.5 m steps until it is outside every building footprint.
   A side's sun share is the fraction of its samples that are not shaded.

Terrain is ignored (flat ground), as on the website.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np
import shapely
from rasterio import features
from rasterio.transform import Affine

from .citydata import City, polygons_from_rings
from .sun import sun_position

CELL = 2.0          # m, raster cell
SAMPLE_M = 5.0      # m between sidewalk samples
MAX_REACH = 400.0   # m, longest shadow drawn
PAD = 450.0         # m of margin around the data so long shadows fit
CONVEX_SHARE = 0.92
STEP_DM = 5         # 0.5 m, step when pulling a sidewalk sample out of a building


@dataclass
class ShadowGrid:
    """A north-up boolean raster in the city's local metric frame."""
    shaded: np.ndarray   # (rows, cols) bool, row 0 = north edge
    c0: int              # column index of the west edge, in CELL units from the frame origin
    r_top: int           # row index (CELL units, increasing north) just above the north edge

    @property
    def transform(self) -> Affine:
        return Affine(CELL, 0, self.c0 * CELL, 0, -CELL, self.r_top * CELL)

    def hit(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Shaded? for points in metres. Points outside the raster count as unshaded."""
        col = np.floor(np.asarray(x) / CELL).astype(np.int64) - self.c0
        row = self.r_top - 1 - np.floor(np.asarray(y) / CELL).astype(np.int64)
        rows, cols = self.shaded.shape
        ok = (row >= 0) & (row < rows) & (col >= 0) & (col < cols)
        out = np.zeros(np.shape(x), dtype=bool)
        out[ok] = self.shaded[row[ok], col[ok]]
        return out


class ShadeModel:
    """Shadows and sidewalk sun shares for one city."""

    def __init__(self, city: City, building_h: np.ndarray | None = None, tree_h: np.ndarray | None = None,
                 keep_samples_outside_buildings: bool = True):
        """keep_samples_outside_buildings=False places every sample at its nominal offset, as the
        website did before December 2026 (for before/after comparisons)."""
        self.city = city
        self.keep_samples_outside_buildings = keep_samples_outside_buildings
        self.building_h = np.asarray(city.building_h if building_h is None else building_h, dtype=float)
        self.tree_h = np.asarray(city.tree_h if tree_h is None else tree_h, dtype=float)
        self._b_rings = city.building_xy
        self._t_rings = city.tree_xy
        self._b_convex = self._convex_flags(self._b_rings)
        # Raster extent: everything (objects and streets) plus a 450 m margin.
        pts = [np.vstack(self._b_rings)] if self._b_rings else []
        pts += [np.vstack(self._t_rings)] if self._t_rings else []
        e = city.edge_xy
        pts += [e[:, :2], e[:, 2:]]
        allp = np.vstack(pts)
        x0, y0 = allp.min(axis=0) - PAD
        x1, y1 = allp.max(axis=0) + PAD
        self.c0 = int(np.floor(x0 / CELL))
        r0 = int(np.floor(y0 / CELL))
        self.cols = int(np.ceil(x1 / CELL)) - self.c0 + 1
        self.rows = int(np.ceil(y1 / CELL)) - r0 + 1
        self.r_top = r0 + self.rows
        self._samples = self._sidewalk_samples()

    # ---- set-up ----
    @staticmethod
    def _convex_flags(rings: list[np.ndarray]) -> np.ndarray:
        if not rings:
            return np.zeros(0, dtype=bool)
        polys = polygons_from_rings(rings)
        hull_area = shapely.area(shapely.convex_hull(polys))
        return shapely.area(polys) >= CONVEX_SHARE * hull_area

    def footprint_grid(self) -> ShadowGrid:
        """Building footprints alone on the shade grid (a cell is inside if its centre is)."""
        grid = ShadowGrid(np.zeros((self.rows, self.cols), dtype=bool), self.c0, self.r_top)
        if self._b_rings:
            burned = features.rasterize(((g, 1) for g in polygons_from_rings(self._b_rings)), out_shape=(self.rows, self.cols),
                                        transform=grid.transform, fill=0, dtype="uint8")
            grid.shaded[:] = burned.astype(bool)
        return grid

    def _sidewalk_samples(self):
        """Sample points every 5 m on both sides of every segment (left = left of a -> b).

        Offsets are handled in whole decimetres, as in dist/engine.js, so both versions place
        every sample at exactly the same point."""
        e = self.city.edge_xy
        dm0 = np.rint(self.city.edge_offset * 10).astype(np.int64)
        px, py, qx, qy = e.T
        length = np.hypot(qx - px, qy - py)
        k = np.maximum(1, np.ceil(length / SAMPLE_M)).astype(np.int64)
        with np.errstate(invalid="ignore", divide="ignore"):
            nx = np.where(length > 0, -(qy - py) / length, 0.0)
            ny = np.where(length > 0, (qx - px) / length, 0.0)
        edge = np.repeat(np.arange(len(k)), k)
        start = np.repeat(np.cumsum(k) - k, k)
        t = (np.arange(k.sum()) - start + 0.5) / k[edge]
        x = px[edge] + t * (qx - px)[edge]
        y = py[edge] + t * (qy - py)[edge]
        footprints = self.footprint_grid() if self.keep_samples_outside_buildings else None
        out = {"edge": edge, "k": k, "nominal_offset": dm0[edge] / 10}
        for side, sign in (("left", 1.0), ("right", -1.0)):
            sx, sy = sign * nx[edge], sign * ny[edge]
            dm = dm0[edge].copy()
            while footprints is not None:
                inside = (dm > 0) & footprints.hit(x + sx * (dm / 10), y + sy * (dm / 10))
                if not inside.any():
                    break
                dm[inside] = np.maximum(dm[inside] - STEP_DM, 0)
            out[side] = (x + sx * (dm / 10), y + sy * (dm / 10))
            out[f"{side}_offset"] = dm / 10
        return out

    # ---- shadows ----
    def _shadow_shapes(self, rings, heights, convex, dx, dy, tan_alt):
        """Shapely geometries of all shadow pieces for one set of objects."""
        if not rings:
            return []
        reach = np.minimum(MAX_REACH, heights / tan_alt)
        shapes = []
        idx = np.flatnonzero(convex)
        if len(idx):
            parts = [np.vstack([rings[i], rings[i] + (dx * reach[i], dy * reach[i])]) for i in idx]
            owner = np.repeat(np.arange(len(parts)), [len(p) for p in parts])
            mp = shapely.multipoints(np.vstack(parts), indices=owner)
            shapes.extend(shapely.convex_hull(mp))
        for i in np.flatnonzero(~convex):
            r = rings[i]
            moved = r + (dx * reach[i], dy * reach[i])
            nxt = np.roll(r, -1, axis=0)
            quads = np.stack([r, nxt, nxt + (moved - r), moved, r], axis=1)
            shapes.append(shapely.Polygon(np.vstack([r, r[:1]])))
            shapes.append(shapely.Polygon(np.vstack([moved, moved[:1]])))
            shapes.extend(shapely.polygons(quads))
        return shapes

    def shadow_grid(self, azimuth: float, altitude: float, with_trees: bool = True,
                    with_buildings: bool = True) -> ShadowGrid:
        """Rasterized shadows for a sun position (SunCalc conventions, radians)."""
        if altitude <= 0:
            return ShadowGrid(np.ones((self.rows, self.cols), dtype=bool), self.c0, self.r_top)
        tan_alt = np.tan(max(altitude, 0.02))
        dx, dy = np.sin(azimuth), np.cos(azimuth)
        shapes = []
        if with_buildings:
            shapes += self._shadow_shapes(self._b_rings, self.building_h, self._b_convex, dx, dy, tan_alt)
        if with_trees:
            shapes += self._shadow_shapes(self._t_rings, self.tree_h, np.ones(len(self._t_rings), bool), dx, dy, tan_alt)
        grid = ShadowGrid(np.zeros((self.rows, self.cols), dtype=bool), self.c0, self.r_top)
        if shapes:
            burned = features.rasterize(((g, 1) for g in shapes), out_shape=(self.rows, self.cols),
                                        transform=grid.transform, fill=0, dtype="uint8")
            grid.shaded[:] = burned.astype(bool)
        return grid

    # ---- sidewalks ----
    def sidewalk_sun(self, grid: ShadowGrid) -> tuple[np.ndarray, np.ndarray]:
        """Sunlit share (0-1) of each segment's left and right sidewalk."""
        s, n = self._samples, len(self.city.edge_length)
        out = []
        for side in ("left", "right"):
            sunny = ~grid.hit(*s[side])
            out.append(np.bincount(s["edge"], weights=sunny, minlength=n) / s["k"])
        return out[0], out[1]

    def at(self, when: datetime, with_trees: bool = True, lat: float | None = None, lon: float | None = None):
        """Shadow grid and sidewalk sun shares at a time (sun taken at the data centre)."""
        az, alt = sun_position(when, self.city.lat0 if lat is None else lat, self.city.lon0 if lon is None else lon)
        grid = self.shadow_grid(az, alt, with_trees)
        left, right = self.sidewalk_sun(grid)
        return grid, left, right, (az, alt)


def sun_share_by_length(model: ShadeModel, left: np.ndarray, right: np.ndarray, mask: np.ndarray | None = None) -> float:
    """Length-weighted share of sidewalk in direct sun (both sides count equally)."""
    length = model.city.edge_length
    m = np.ones(len(length), bool) if mask is None else mask
    return float(((left + right)[m] * length[m]).sum() / (2 * length[m].sum()))
