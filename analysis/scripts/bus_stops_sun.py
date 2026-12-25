"""Bus stops in the sun: Philadelphia's study-area bus and surface trolley stops ranked by
rider-minutes of waiting in direct sun on a July weekday, with shelters and tract-level census context.

    python analysis/scripts/bus_stops_sun.py      # about 15 minutes (two shade runs)

Reads analysis/data/transit/ (written by python/transit/fetch_transit.py on GitHub Actions) and
writes, in analysis/data/:
  bus_stops_sun.csv           one row per stop
  bus_stops_sun_hourly.csv    rider-minutes waiting and in sun, all stops together, by hour
  bus_stops_sun_by_hour.csv   riders, waiting and waiting in sun per stop and hour (main assumptions)
  bus_stops_sun_share_by_hour.csv   sun share per stop and hour, with and without trees
                                    (`--reuse-sun` reads it back instead of running the shade model)
  bus_stops_sun_summary.json  totals, matching counts, sensitivity and the rules applied
The method is in analysis/heatscape/transit.py; the notebook 04_bus_stops_in_the_sun.ipynb
walks through it.

Rules, each stated in the summary:
  - Trolley stations in the tunnel under Center City and University City are left out (no sun).
  - Stops on Market Street from 46th Street west are left out: the Market-Frankford Line runs
    overhead there, and the shade model has no elevated structures.
  - A shelter belongs to a stop when the shelter's stop id is that stop's id; a shelter without
    a usable id belongs to the nearest stop within SHELTER_M metres.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from heatscape import ShadeModel, city_view, load_city  # noqa: E402
from heatscape import transit as T  # noqa: E402
from heatscape.citydata import study_area  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
IN = DATA / "transit"
SLUG = "philadelphia"
DATE = "2026-07-15"
CAPS = (5.0, 10.0, 15.0)   # expected-wait caps in minutes; 10 is the main result
SHELTER_M = 15.0            # shelters without a usable stop id: nearest stop within this distance
MATCH_M = 30.0              # ridership stop to GTFS stop, when the ids do not match
# Stations of the trolley tunnel (Juniper/13th St to 37th St), as named in the stop summary.
TUNNEL_STATIONS = {"13th St", "15th St/City Hall", "19th St", "22nd St", "Drexel Station at 30th St",
                   "33rd St", "36th-Sansom", "37th-Spruce"}
EL_WEST_OF_LON = -75.2130   # 46th St: the Market-Frankford Line is elevated over Market St west of here
# Center City, Vine Street to South Street and river to river, drawn as a box (west, south, east, north).
CENTER_CITY = (-75.1800, 39.9410, -75.1400, 39.9580)


def pick(df: pd.DataFrame, *candidates: str, required: bool = True) -> str | None:
    """The first column whose name matches a candidate (case and punctuation ignored)."""
    norm = {c.lower().replace("_", "").replace(" ", ""): c for c in df.columns}
    for cand in candidates:
        key = cand.lower().replace("_", "").replace(" ", "")
        if key in norm:
            return norm[key]
    if required:
        raise KeyError(f"none of {candidates} in columns {list(df.columns)}")
    return None


def route_key(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.upper().str.replace(r"\.0$", "", regex=True)


def load_ridership(name: str, mode: str) -> tuple[pd.DataFrame, dict]:
    rid = pd.read_csv(IN / f"ridership_{name}.csv", dtype=str)
    c_stop = pick(rid, "Stop_ID", "StopId", "stop_id", "Stop_Code", "StopCode")
    c_route = pick(rid, "Route", "Route_", "RouteName", "Route_Name", "LineAbbr", required=False)
    # Weekdays_O is "Weekdays_On" cut to 10 characters by the shapefile format ("Weekdays_1" is offs).
    c_board = pick(rid, "Weekdays_On", "Weekdays_O", "Weekday_Boards", "Weekday_Boardings", "WeekdayBoards", "Ons")
    c_name = pick(rid, "Stop", "Stop_Name", "StopName", "Stop_Nam", required=False)
    c_dir = pick(rid, "Direction", "Dir", required=False)
    out = pd.DataFrame({
        "stop_id": rid[c_stop].astype(str).str.strip().str.replace(r"\.0$", "", regex=True),
        "route": route_key(rid[c_route]) if c_route else "ALL",
        "boardings": pd.to_numeric(rid[c_board], errors="coerce").fillna(0),
        "name": rid[c_name].fillna("") if c_name else "",
        "direction": rid[c_dir].fillna("") if c_dir else "",
        "lon": rid.lon.astype(float), "lat": rid.lat.astype(float),
        "mode": mode,
    })
    return out, {"stop": c_stop, "route": c_route, "boardings": c_board, "name": c_name}


def load_inputs():
    bus, cols = load_ridership("bus_summer2025", "bus")
    trolley, _ = load_ridership("trolley_summer2025", "trolley")
    rid = pd.concat([bus, trolley], ignore_index=True)
    stops = pd.read_csv(IN / "gtfs_stops.csv", dtype={"stop_id": str})
    dep = pd.read_csv(IN / "gtfs_departures.csv", dtype={"stop_id": str, "route_short_name": str})
    dep["route"] = route_key(dep.route_short_name)
    shelters = pd.read_csv(IN / "shelters.csv", dtype={"stopid": str})
    acs = pd.read_csv(IN / "acs_tracts.csv", dtype={"GEOID": str})
    tracts = json.loads((IN / "tracts.geojson").read_text())
    sources = json.loads((IN / "sources.json").read_text())
    return rid, stops, dep, shelters, acs, tracts, sources, cols


def left_out(rid: pd.DataFrame) -> pd.Series:
    """Why a ridership row is left out of the sun analysis ('' = kept)."""
    why = pd.Series("", index=rid.index)
    why[(rid["mode"] == "trolley") & rid.name.isin(TUNNEL_STATIONS)] = "trolley tunnel station"
    why[rid.name.str.contains("Market St", na=False) & (rid.lon <= EL_WEST_OF_LON)] = "under the elevated line"
    return why


def assign_shelters(per_stop: pd.DataFrame, shelters: pd.DataFrame) -> pd.DataFrame:
    """Shelter count and match type per stop: by stop id, else the nearest stop within SHELTER_M."""
    sid = shelters.stopid.fillna("").str.replace(r"^SEPTA", "", regex=True).str.strip()
    by_id = sid.isin(per_stop.index)
    count = sid[by_id].value_counts().reindex(per_stop.index, fill_value=0)
    rest = shelters[~by_id]
    lat0 = float(per_stop.lat.mean())
    sx = 111320 * np.cos(np.radians(lat0))
    j, d = T.nearest_within(np.column_stack([rest.lon * sx, rest.lat * 111320]),
                            np.column_stack([per_stop.lon * sx, per_stop.lat * 111320]), SHELTER_M)
    near = pd.Series(per_stop.index[j[j >= 0]]).value_counts().reindex(per_stop.index, fill_value=0)
    out = pd.DataFrame({"shelters": count + near}, index=per_stop.index)
    out["shelter_match"] = np.where(count > 0, "stop id", np.where(near > 0, f"within {SHELTER_M:g} m", ""))
    out.attrs = {"shelters_in_box": int(len(shelters)), "matched_by_id": int(by_id.sum()),
                 "matched_by_distance": int((j >= 0).sum()), "not_matched": int(len(rest) - (j >= 0).sum())}
    return out


def match_gtfs(rid: pd.DataFrame, stops: pd.DataFrame, dep: pd.DataFrame) -> pd.DataFrame:
    """GTFS stop id for each ridership row: the same id where it exists and serves the route,
    else the nearest GTFS stop within MATCH_M metres that serves the route."""
    served = dep.groupby("stop_id").route.agg(set)
    rid = rid.copy()
    same = np.array([s in served.index and (r == "ALL" or r in served[s]) for s, r in zip(rid.stop_id, rid.route)], dtype=bool)
    rid["gtfs_stop_id"] = np.where(same, rid.stop_id, None)
    rid["match"] = np.where(same, "id", "")
    todo = rid.index[~same]
    if len(todo):
        lat0 = float(stops.stop_lat.mean())
        sx = 111320 * np.cos(np.radians(lat0))
        sxy = np.column_stack([stops.stop_lon * sx, stops.stop_lat * 111320])
        tree = shapely.STRtree(shapely.points(sxy))
        for i in todo:
            p = shapely.Point(rid.at[i, "lon"] * sx, rid.at[i, "lat"] * 111320)
            for j in tree.query(p.buffer(MATCH_M)):
                sid = stops.stop_id.iat[j]
                if rid.at[i, "route"] == "ALL" or rid.at[i, "route"] in served.get(sid, set()):
                    rid.at[i, "gtfs_stop_id"] = sid
                    rid.at[i, "match"] = "nearby"
                    break
    return rid


def main() -> None:
    rid, stops, dep, shelters, acs, tracts, sources, cols = load_inputs()
    area = study_area(SLUG)
    shapely.prepare(area)
    rid = rid[shapely.contains_xy(area, rid.lon, rid.lat) & (rid.boardings > 0)].reset_index(drop=True)
    why = left_out(rid)
    dropped = rid[why != ""].assign(reason=why[why != ""])
    rid = rid[why == ""].reset_index(drop=True)
    rid = match_gtfs(rid, stops, dep)
    unmatched = rid[rid.gtfs_stop_id.isna()]
    rid = rid[rid.gtfs_stop_id.notna()].reset_index(drop=True)

    # Departures per ridership row and hour (both directions of the route at that stop).
    per_route = dep.groupby(["stop_id", "route", "hour"]).departures.sum().unstack("hour", fill_value=0)
    all_routes = dep.groupby(["stop_id", "hour"]).departures.sum().unstack("hour", fill_value=0)
    rows = []
    for _, r in rid.iterrows():
        key = (r.gtfs_stop_id, r.route)
        rows.append(per_route.loc[key] if r.route != "ALL" and key in per_route.index else all_routes.loc[r.gtfs_stop_id])
    departures = pd.DataFrame(rows, index=rid.index).fillna(0)
    departures = departures[[h for h in departures.columns if 0 <= h <= 27]]

    # Sun at each stop (the ridership position, which is where riders wait), with and without trees.
    # The hourly sun shares are saved, and `--reuse-sun` reads them back instead of running the
    # shade model again (for changes downstream of the sun, such as the wait cap).
    uniq = rid.drop_duplicates("gtfs_stop_id").set_index("gtfs_stop_id")
    cache = DATA / "bus_stops_sun_share_by_hour.csv"
    if "--reuse-sun" in sys.argv and cache.exists():
        c = pd.read_csv(cache, dtype={"stop_id": str}).set_index(["model", "stop_id"])
        moved = c.loc["trees", "moved_m"].reindex(uniq.index).to_numpy()
        sun = {k: c.loc[k].drop(columns="moved_m").rename(columns=int).reindex(uniq.index) for k in ("trees", "buildings")}
    else:
        city = load_city(SLUG)
        model = ShadeModel(city)
        xy, moved = T.place_stops(model, uniq[["lon", "lat"]].to_numpy())
        times = T.slot_times(DATE, city_view(SLUG)["tz"]["summer"])
        sun = {k: T.hourly_sun(T.stop_sun(model, xy, times, with_trees=k == "trees"), times).set_axis(uniq.index)
               for k in ("trees", "buildings")}
        pd.concat({k: v.assign(moved_m=moved) for k, v in sun.items()}, names=["model", "stop_id"]).round(4).to_csv(cache)

    out, hourly = {}, {}
    for cap in CAPS:
        for k, s in sun.items():
            e, h = T.exposure(rid.boardings, departures, s.reindex(rid.gtfs_stop_id).set_axis(rid.index), cap,
                              hourly=True)
            out[(cap, k)] = e.groupby(rid.gtfs_stop_id).sum()
            hourly[(cap, k)] = h
    main_e = out[(10.0, "trees")]
    per_stop = uniq[["name", "lon", "lat"]].copy()
    per_stop["mode"] = rid.groupby("gtfs_stop_id")["mode"].agg(lambda m: "|".join(sorted(set(m))))
    per_stop["routes"] = rid.groupby("gtfs_stop_id").route.agg(lambda r: "|".join(sorted(set(r), key=lambda x: (len(x), x))))
    per_stop["direction"] = rid.groupby("gtfs_stop_id").direction.agg(lambda d: "|".join(sorted(set(d) - {""})))
    per_stop["moved_m"] = moved
    w, so, e, n = CENTER_CITY
    per_stop["center_city"] = per_stop.lon.between(w, e) & per_stop.lat.between(so, n)
    per_stop = per_stop.join(main_e[["boardings", "departures", "rider_minutes_waiting", "rider_minutes_in_sun",
                                     "rider_minutes_in_sun_noon_to_6pm"]])
    per_stop["share_of_wait_in_sun"] = per_stop.rider_minutes_in_sun / per_stop.rider_minutes_waiting.where(per_stop.rider_minutes_waiting > 0)
    per_stop["rider_minutes_in_sun_buildings_only"] = out[(10.0, "buildings")].rider_minutes_in_sun
    for cap in (5.0, 15.0):
        per_stop[f"rider_minutes_in_sun_cap{int(cap)}"] = out[(cap, "trees")].rider_minutes_in_sun
    noon6 = [h for h in sun["trees"].columns if 12 <= h < 18]
    per_stop["sun_share_noon_to_6pm"] = sun["trees"][noon6].mean(axis=1)
    per_stop["sun_share_noon_to_6pm_buildings_only"] = sun["buildings"][noon6].mean(axis=1)

    # Shelters.
    sh = assign_shelters(per_stop, shelters)
    per_stop = per_stop.join(sh)
    per_stop["has_shelter"] = per_stop.shelters > 0

    # Census tract context (ACS 5-year estimates; tract margins of error are large).
    polys = [shapely.geometry.shape(f["geometry"]) for f in tracts["features"]]
    geoids = [f["properties"]["GEOID"] for f in tracts["features"]]
    tree = shapely.STRtree(polys)
    pts = shapely.points(per_stop[["lon", "lat"]].to_numpy())
    hit = tree.query(pts, predicate="within")
    per_stop["tract"] = None
    per_stop.iloc[hit[0], per_stop.columns.get_loc("tract")] = [geoids[k] for k in hit[1]]
    ctx = tract_context(acs)
    per_stop = per_stop.join(ctx, on="tract")
    per_stop.index.name = "stop_id"
    per_stop = per_stop.sort_values("rider_minutes_in_sun", ascending=False)
    per_stop.round(4).to_csv(DATA / "bus_stops_sun.csv")

    # Per stop and hour, main assumptions (trees, 10-minute cap): riders, waiting, waiting in sun.
    r_, w_, s_ = T.exposure_matrices(rid.boardings, departures, sun["trees"].reindex(rid.gtfs_stop_id).set_axis(rid.index), 10.0)
    by_stop_hour = pd.concat({"riders": r_.groupby(rid.gtfs_stop_id).sum(), "rider_minutes_waiting": w_.groupby(rid.gtfs_stop_id).sum(),
                              "rider_minutes_in_sun": s_.groupby(rid.gtfs_stop_id).sum()}, names=["measure", "stop_id"])
    by_stop_hour = by_stop_hour.loc[:, [h for h in by_stop_hour.columns if by_stop_hour[h].sum() > 0]]
    by_stop_hour.round(2).to_csv(DATA / "bus_stops_sun_by_hour.csv")

    hours = pd.DataFrame({f"{'waiting' if m == 'rider_minutes_waiting' else 'in_sun'}_{k}_cap{int(c)}": h[m]
                          for (c, k), h in hourly.items() for m in ("rider_minutes_waiting", "rider_minutes_in_sun")
                          if m == "rider_minutes_in_sun" or k == "trees"})
    hours.index.name = "hour"
    hours.round(1).to_csv(DATA / "bus_stops_sun_hourly.csv")

    top = lambda c, n=20: set(per_stop.sort_values(c, ascending=False).index[:n])  # noqa: E731

    def area_numbers(d):
        return {"stops": int(len(d)), "weekday_boardings": float(d.boardings.sum()),
                "afternoon_sun_share": float(np.average(d.sun_share_noon_to_6pm, weights=d.boardings)),
                "share_of_wait_in_sun": float(d.rider_minutes_in_sun.sum() / d.rider_minutes_waiting.sum()),
                "boardings_at_sheltered_stops": float(d.boardings[d.has_shelter].sum() / d.boardings.sum())}
    summary = {
        "date": DATE, "wait_cap_min": 10, "wait_caps_tested": list(CAPS), "shelter_radius_m": SHELTER_M,
        "columns_used": cols, "sources": {k: v for k, v in sources.items() if k != "_run"},
        "left_out": {r: {"rows": int((dropped.reason == r).sum()), "weekday_boardings": float(dropped.boardings[dropped.reason == r].sum()),
                         "stops": sorted(set(dropped.name[dropped.reason == r]))} for r in sorted(set(dropped.reason))},
        "ridership_rows_kept": int(len(rid) + len(unmatched)), "ridership_rows_unmatched": int(len(unmatched)),
        "weekday_boardings_unmatched": float(unmatched.boardings.sum()),
        "match": rid.match.value_counts().to_dict(), "stops": int(len(per_stop)),
        "stops_by_mode": per_stop["mode"].value_counts().to_dict(),
        "stops_with_shelter": int(per_stop.has_shelter.sum()), "shelter_matching": sh.attrs,
        "stops_moved_out_of_buildings": int((per_stop.moved_m > 0).sum()),
        "weekday_boardings": float(per_stop.boardings.sum()),
        "rider_minutes_waiting": float(per_stop.rider_minutes_waiting.sum()),
        "rider_minutes_in_sun": float(per_stop.rider_minutes_in_sun.sum()),
        "rider_minutes_in_sun_buildings_only": float(per_stop.rider_minutes_in_sun_buildings_only.sum()),
        "rider_minutes_in_sun_by_cap": {int(c): float(out[(c, "trees")].rider_minutes_in_sun.sum()) for c in CAPS},
        "top20_overlap_cap5_vs_cap10": len(top("rider_minutes_in_sun_cap5") & top("rider_minutes_in_sun")),
        "top20_overlap_cap15_vs_cap10": len(top("rider_minutes_in_sun_cap15") & top("rider_minutes_in_sun")),
        "top20_overlap_buildings_only_vs_trees": len(top("rider_minutes_in_sun_buildings_only") & top("rider_minutes_in_sun")),
        "center_city_box": CENTER_CITY,
        "center_city": area_numbers(per_stop[per_stop.center_city]),
        "outside_center_city": area_numbers(per_stop[~per_stop.center_city]),
    }
    (DATA / "bus_stops_sun_summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "sources"}, indent=1, default=str))


def tract_context(acs: pd.DataFrame) -> pd.DataFrame:
    """Tract shares from ACS 5-year estimates, with a flag for estimates too uncertain to rank on
    (coefficient of variation of the numerator above 40%)."""
    a = acs.set_index("GEOID")
    num = lambda c: pd.to_numeric(a[c], errors="coerce").where(lambda v: v >= 0)  # noqa: E731
    old_cols = [f"male_65plus_{n}" for n in range(20, 26)] + [f"female_65plus_{n}" for n in range(44, 50)]
    older = sum(num(f"{c}_e") for c in old_cols)
    older_m = np.sqrt(sum(num(f"{c}_m") ** 2 for c in old_cols))  # Census approximation for a sum
    ctx = pd.DataFrame({
        "tract_households": num("households_e"),
        "no_vehicle_share": num("households_no_vehicle_e") / num("households_e"),
        "poverty_share": num("below_poverty_e") / num("poverty_universe_e"),
        "age65_share": older / num("population_e"),
        "transit_commute_share": num("workers_public_transit_e") / num("workers_e"),
    })
    # Off-campus college students count toward the poverty rate; these flag student areas and give
    # a second measure (families below poverty) that students living with roommates do not enter.
    if "college_undergrad_e" in a:
        ctx["student_share"] = (num("college_undergrad_e") + num("graduate_school_e")) / num("population_3plus_e")
        ctx["family_poverty_share"] = num("families_below_poverty_e") / num("families_e")
    cv = lambda e, m: (m / 1.645) / e.where(e > 0)  # noqa: E731
    ctx["no_vehicle_cv"] = cv(num("households_no_vehicle_e"), num("households_no_vehicle_m"))
    ctx["poverty_cv"] = cv(num("below_poverty_e"), num("below_poverty_m"))
    ctx["age65_cv"] = cv(older, older_m)
    if "families_below_poverty_e" in a:
        ctx["family_poverty_cv"] = cv(num("families_below_poverty_e"), num("families_below_poverty_m"))
    return ctx


if __name__ == "__main__":
    main()
