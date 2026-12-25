"""Bus stops in the sun: rider-minutes of waiting in direct sun on a July weekday.

The pieces, each kept separate so it can be checked on its own:

1. `stop_sun`: the shade model's 2 m grid at each stop, every 15 minutes. A rider waiting at a stop
   moves around a little, so a stop's sun share in a slot is the share of five points (the stop and
   points 2 m north, south, east and west of it) that are in direct sun. A stop whose mapped position
   falls inside a building footprint is first moved toward the nearest street centreline, in 0.5 m
   steps, until it is outside (the same rule as the sidewalk samples).
2. `expected_wait`: half the scheduled headway of the rider's route in that hour, capped (riders
   time their arrival for infrequent service), with the cap as a stated assumption.
3. `exposure`: weekday boardings spread over the hours in proportion to that route's scheduled
   departures at the stop, times the expected wait, times the stop's sun share in that hour.

Shelters and awnings are not in the shade model, so exposure at a sheltered stop is an upper bound.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import shapely

from .shade import STEP_DM, ShadeModel
from .sun import local_time, sun_position

SLOT_MIN = 15
CROSS = np.array([[0, 0], [2, 0], [-2, 0], [0, 2], [0, -2]], dtype=float)  # metres around the stop


def place_stops(model: ShadeModel, lonlat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Stop positions in the local frame, moved out of building footprints where needed.

    Returns (xy, moved_m): the positions used and how far each was moved (0 for most stops)."""
    city = model.city
    xy = city.xy(np.asarray(lonlat, dtype=float))
    footprints = model.footprint_grid()
    inside = footprints.hit(xy[:, 0], xy[:, 1])
    moved = np.zeros(len(xy))
    if inside.any():
        e = city.edge_xy
        lines = shapely.linestrings(np.stack([e[:, :2], e[:, 2:]], axis=1))
        tree = shapely.STRtree(lines)
        for i in np.flatnonzero(inside):
            p = shapely.Point(xy[i])
            j = tree.nearest(p)
            target = shapely.line_interpolate_point(lines[j], shapely.line_locate_point(lines[j], p))
            tx, ty = shapely.get_coordinates(target)[0]
            d = float(np.hypot(tx - xy[i, 0], ty - xy[i, 1]))
            if d == 0:
                continue
            ux, uy = (tx - xy[i, 0]) / d, (ty - xy[i, 1]) / d
            step = STEP_DM / 10
            k = 0
            x, y = xy[i]
            while footprints.hit(np.array([x]), np.array([y]))[0] and k * step < d:
                k += 1
                x, y = xy[i, 0] + ux * k * step, xy[i, 1] + uy * k * step
            moved[i] = min(k * step, d)
            xy[i] = (x, y)
    return xy, moved


def slot_times(date: str, utc_offset: str, start_hour: int = 5, end_hour: int = 22) -> list[datetime]:
    """Start of every 15-minute slot from start_hour to end_hour, local clock time (e.g. '-04:00')."""
    t0 = local_time(date, start_hour, utc_offset)
    return [t0 + timedelta(minutes=SLOT_MIN * k) for k in range((end_hour - start_hour) * 60 // SLOT_MIN)]


def stop_sun(model: ShadeModel, xy: np.ndarray, times: list[datetime], with_trees: bool = True) -> np.ndarray:
    """Sun share (0-1) at each stop for each time: shape (stops, times). Sun taken at the data centre.

    The sun position is taken at the middle of each slot."""
    city = model.city
    out = np.zeros((len(xy), len(times)))
    px = (xy[:, None, 0] + CROSS[None, :, 0]).ravel()
    py = (xy[:, None, 1] + CROSS[None, :, 1]).ravel()
    for k, t in enumerate(times):
        az, alt = sun_position(t + timedelta(minutes=SLOT_MIN / 2), city.lat0, city.lon0)
        if alt <= 0:
            continue
        grid = model.shadow_grid(az, alt, with_trees)
        out[:, k] = (~grid.hit(px, py)).reshape(len(xy), len(CROSS)).mean(axis=1)
    return out


def expected_wait(departures_per_hour: np.ndarray, cap: float = 10.0) -> np.ndarray:
    """Expected wait in minutes: half the headway, at most `cap`; NaN where nothing departs."""
    d = np.asarray(departures_per_hour, dtype=float)
    with np.errstate(divide="ignore"):
        half = np.where(d > 0, 30.0 / d, np.nan)
    return np.minimum(half, cap)


def hourly_sun(sun: np.ndarray, times: list[datetime]) -> pd.DataFrame:
    """Average the 15-minute sun shares into hours: columns are local clock hours."""
    hours = np.array([t.hour for t in times])
    return pd.DataFrame({h: sun[:, hours == h].mean(axis=1) for h in sorted(set(hours))})


def exposure_matrices(boardings: pd.Series, departures: pd.DataFrame, sun_by_hour: pd.DataFrame,
                      cap: float = 10.0) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Riders, rider-minutes of waiting and rider-minutes of waiting in direct sun, per row and hour.

    boardings: weekday boardings per row (a stop and route), index = row id.
    departures: scheduled departures per row (same index) and hour (columns = hours).
    sun_by_hour: sun share per row (same index) and hour (columns = hours); hours missing count as 0.

    Boardings are spread over the hours in proportion to the row's departures (scheduled service
    as a stand-in for demand)."""
    dep = departures.reindex(index=boardings.index).fillna(0)
    total = dep.sum(axis=1)
    share = dep.div(total.where(total > 0), axis=0).fillna(0)
    riders = share.mul(boardings, axis=0)
    wait = pd.DataFrame(expected_wait(dep.to_numpy(), cap), index=dep.index, columns=dep.columns).fillna(0)
    sun = sun_by_hour.reindex(index=boardings.index, columns=dep.columns).fillna(0)
    waiting = riders * wait
    return riders, waiting, waiting * sun


def exposure(boardings: pd.Series, departures: pd.DataFrame, sun_by_hour: pd.DataFrame, cap: float = 10.0,
             hourly: bool = False):
    """Rider-minutes of waiting, and of waiting in direct sun, per row (with hourly=True, also the
    totals over all rows by hour, as a second frame). See exposure_matrices for the inputs."""
    riders, waiting, in_sun = exposure_matrices(boardings, departures, sun_by_hour, cap)
    rows = pd.DataFrame({
        "boardings": boardings,
        "departures": departures.reindex(index=boardings.index).fillna(0).sum(axis=1),
        "rider_minutes_waiting": waiting.sum(axis=1),
        "rider_minutes_in_sun": in_sun.sum(axis=1),
        "rider_minutes_in_sun_noon_to_6pm": in_sun[[h for h in in_sun.columns if 12 <= h < 18]].sum(axis=1),
    })
    if not hourly:
        return rows
    by_hour = pd.DataFrame({"boardings": riders.sum(), "rider_minutes_waiting": waiting.sum(),
                            "rider_minutes_in_sun": in_sun.sum()})
    return rows, by_hour


def nearest_within(a_xy: np.ndarray, b_xy: np.ndarray, radius: float) -> tuple[np.ndarray, np.ndarray]:
    """For each point in a, the index of the nearest point in b within radius (-1 if none) and the distance."""
    if len(b_xy) == 0:
        return np.full(len(a_xy), -1), np.full(len(a_xy), np.inf)
    tree = shapely.STRtree(shapely.points(b_xy))
    idx, dist = tree.query_nearest(shapely.points(a_xy), max_distance=radius, return_distance=True, all_matches=False)
    j = np.full(len(a_xy), -1)
    d = np.full(len(a_xy), np.inf)
    j[idx[0]] = idx[1]
    d[idx[0]] = dist
    return j, d
