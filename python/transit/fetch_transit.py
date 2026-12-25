"""Download the public transit and census data for the bus stop heat analysis, trimmed to the
Philadelphia study area, into analysis/data/transit/.

    python python/transit/fetch_transit.py

Runs on GitHub Actions (.github/workflows/transit-data.yml). Each source is fetched on its own: a
failure is logged, the other sources still run, and the script exits with status 1 at the end.

Sources (all public, no key needed)
  SEPTA GTFS, bus and trolley      summer 2026 release on github.com/septadev/GTFS (falls back to the
                                   current feed on www3.septa.org); one summer weekday is extracted
  SEPTA Bus Stop Summary           Summer 2025, average weekday boardings by stop (SEPTA open data)
  SEPTA Trolley Stop Summary       Summer 2025
  Bus transit shelters             City of Philadelphia and Intersection (OpenDataPhilly)
  ACS 2020-2024 5-year             Philadelphia County tracts: vehicles, poverty (people and families),
                                   age, commute mode, college enrollment
                                   (Census Data API; if it refuses, the table-based summary file)
  Cartographic boundary tracts     Census Bureau, 2024

Outputs (analysis/data/transit/)
  gtfs_stops.csv          stops inside the area's bounding box (plus a margin)
  gtfs_departures.csv     departures per stop, route, direction and hour on the chosen weekday
  ridership_<name>.csv    stop summary rows inside the box, all original columns, with lon/lat
  shelters.csv            shelters inside the box, all original columns, with lon/lat
  acs_tracts.csv          ACS estimates and margins of error for every Philadelphia County tract
  tracts.geojson          tract outlines that touch the box (EPSG:4326)
  sources.json            URLs, retrieval time, row counts, columns, feed version and chosen date
"""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

import pandas as pd
import requests

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "analysis" / "data" / "transit"
SLUG = "philadelphia"
MARGIN_DEG = 0.006  # roughly 500-650 m around the study area

GTFS_URLS = [
    # Release "Summer RR, Summer Bus-Metro" (August 2026): summer weekday bus service.
    "https://github.com/septadev/GTFS/releases/download/v202608091/gtfs_public.zip",
    "https://www3.septa.org/developer/gtfs_public.zip",
]
RIDERSHIP = {
    "bus_summer2025": "https://hub.arcgis.com/api/v3/datasets/82ba2e478c6c4ce2a9e24659f48ec437_0/downloads/data?format=geojson&spatialRefId=4326&where=1%3D1",
    "trolley_summer2025": "https://hub.arcgis.com/api/v3/datasets/7b31ef6b84744c1d8eba890a0456e5f0_0/downloads/data?format=geojson&spatialRefId=4326&where=1%3D1",
}
SHELTERS = "https://services.arcgis.com/fLeGjb7u4uXqeF9q/arcgis/rest/services/bus_transit_shelters/FeatureServer/0/query"
ACS_YEARS = (2024, 2023)
ACS_VARS = {
    "B08201_001": "households",
    "B08201_002": "households_no_vehicle",
    "B17001_001": "poverty_universe",
    "B17001_002": "below_poverty",
    "B01001_001": "population",
    **{f"B01001_0{n}": f"male_65plus_{n}" for n in range(20, 26)},
    **{f"B01001_0{n}": f"female_65plus_{n}" for n in range(44, 50)},
    "B08301_001": "workers",
    "B08301_010": "workers_public_transit",
    # Off-campus students count toward the poverty rate, so student areas look poor: these two
    # tables let the analysis flag student tracts and check the result with family poverty.
    "B14001_001": "population_3plus",
    "B14001_008": "college_undergrad",
    "B14001_009": "graduate_school",
    "B17010_001": "families",
    "B17010_002": "families_below_poverty",
}
TRACTS_URLS = [
    "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_42_tract_500k.zip",
    "https://www2.census.gov/geo/tiger/TIGER2024/TRACT/tl_2024_42_tract.zip",
]

session = requests.Session()
session.headers["User-Agent"] = "HeatScape research pipeline (GitHub Actions)"
sources: dict[str, dict] = {}


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, flush=True)


def get(url: str, attempts: int = 4, timeout: int = 180, **kwargs) -> requests.Response:
    for i in range(attempts):
        try:
            r = session.get(url, timeout=timeout, **kwargs)
            if r.status_code in (429, 500, 502, 503, 504) and i < attempts - 1:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as e:
            if i == attempts - 1:
                raise
            log(f"  retry {i + 1} after {e}")
            time.sleep(5 * 2 ** i)
    raise RuntimeError("unreachable")


def area_bbox(slug: str = SLUG) -> tuple[float, float, float, float]:
    """Bounding box of the study area's land layer, plus a margin."""
    gj = json.loads((REPO / "dist" / "cities" / f"{slug}.geojson").read_text())
    land = next(f for f in gj["features"] if f["properties"].get("layer") == "land")
    xs, ys = [], []

    def walk(c):
        if isinstance(c[0], (int, float)):
            xs.append(c[0]); ys.append(c[1])
        else:
            for p in c:
                walk(p)
    walk(land["geometry"]["coordinates"])
    return min(xs) - MARGIN_DEG, min(ys) - MARGIN_DEG, max(xs) + MARGIN_DEG, max(ys) + MARGIN_DEG


def in_box(lon, lat, box) -> pd.Series:
    w, s, e, n = box
    return (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)


# ---------------------------------------------------------------------------------------- GTFS
def _read(z: zipfile.ZipFile, name: str, **kw) -> pd.DataFrame:
    with z.open(name) as f:
        return pd.read_csv(f, dtype=str, skipinitialspace=True, **kw)


def _inner(z: zipfile.ZipFile, prefer: str = "bus") -> zipfile.ZipFile:
    """SEPTA's gtfs_public.zip holds google_bus.zip and google_rail.zip; open the bus one."""
    names = z.namelist()
    if "stops.txt" in names:
        return z
    inner = [n for n in names if n.endswith(".zip") and prefer in n.lower()]
    if not inner:
        raise ValueError(f"no {prefer} feed in {names}")
    return zipfile.ZipFile(io.BytesIO(z.read(inner[0])))


def active_services(day: dt.date, cal: pd.DataFrame, cal_dates: pd.DataFrame) -> set[str]:
    d = int(day.strftime("%Y%m%d"))
    weekday = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][day.weekday()]
    s = set()
    if len(cal):
        s = set(cal.loc[(cal.start_date <= d) & (cal.end_date >= d) & (cal[weekday] == "1"), "service_id"])
    if len(cal_dates):
        exc = cal_dates[cal_dates.date == d]
        s |= set(exc.loc[exc.exception_type == "1", "service_id"])
        s -= set(exc.loc[exc.exception_type == "2", "service_id"])
    return s


def choose_weekday(cal: pd.DataFrame, cal_dates: pd.DataFrame, trips: pd.DataFrame) -> tuple[dt.date, set[str]]:
    """A typical summer Wednesday: the first Wednesday in June-August with at least 90% of the
    busiest Wednesday's trips (any Wednesday if the feed has none in summer)."""
    days = []
    if len(cal):
        days += [cal.start_date.min(), cal.end_date.max()]
    if len(cal_dates):
        days += [cal_dates.date.min(), cal_dates.date.max()]
    first = dt.datetime.strptime(str(min(days)), "%Y%m%d").date()
    last = dt.datetime.strptime(str(max(days)), "%Y%m%d").date()
    per_service = trips.service_id.value_counts()
    weds = []
    day = first + dt.timedelta(days=(2 - first.weekday()) % 7)
    while day <= last:
        services = active_services(day, cal, cal_dates)
        weds.append((day, services, int(per_service.reindex(list(services)).fillna(0).sum())))
        day += dt.timedelta(days=7)
    if not weds:
        raise ValueError("the feed covers no Wednesday")
    busiest = max(n for _, _, n in weds)
    good = [(d, s) for d, s, n in weds if n >= .9 * busiest]
    summer = [(d, s) for d, s in good if d.month in (6, 7, 8)]
    return (summer or good)[0]


def process_gtfs(content: bytes, box) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    z = _inner(zipfile.ZipFile(io.BytesIO(content)))
    names = z.namelist()
    stops = _read(z, "stops.txt")
    stops["stop_lat"] = stops.stop_lat.astype(float)
    stops["stop_lon"] = stops.stop_lon.astype(float)
    stops = stops[in_box(stops.stop_lon, stops.stop_lat, box)].copy()
    keep = set(stops.stop_id)

    cal = _read(z, "calendar.txt") if "calendar.txt" in names else pd.DataFrame()
    if len(cal):
        cal["start_date"] = cal.start_date.astype(int)
        cal["end_date"] = cal.end_date.astype(int)
    cal_dates = _read(z, "calendar_dates.txt") if "calendar_dates.txt" in names else pd.DataFrame()
    if len(cal_dates):
        cal_dates["date"] = cal_dates.date.astype(int)
    trips = _read(z, "trips.txt")
    routes = _read(z, "routes.txt")
    day, services = choose_weekday(cal, cal_dates, trips)
    trips = trips[trips.service_id.isin(services)]
    if "direction_id" not in trips:
        trips["direction_id"] = ""
    trips = trips.merge(routes[["route_id", "route_short_name", "route_type"]], on="route_id", how="left")
    trip_info = trips.set_index("trip_id")[["route_short_name", "route_type", "direction_id"]]

    parts = []
    with z.open("stop_times.txt") as f:
        for chunk in pd.read_csv(f, dtype=str, usecols=["trip_id", "departure_time", "stop_id"],
                                 skipinitialspace=True, chunksize=1_000_000):
            chunk = chunk[chunk.stop_id.isin(keep) & chunk.trip_id.isin(trip_info.index)]
            parts.append(chunk)
    st = pd.concat(parts, ignore_index=True)
    st["hour"] = st.departure_time.str.strip().str.split(":").str[0].astype(int)
    st = st.join(trip_info, on="trip_id")
    dep = (st.groupby(["stop_id", "route_short_name", "route_type", "direction_id", "hour"])
             .size().rename("departures").reset_index())
    served = st.groupby("stop_id").route_short_name.agg(lambda r: "|".join(sorted(set(r), key=lambda x: (len(x), x))))
    stops["routes"] = stops.stop_id.map(served).fillna("")
    stops["departures_day"] = stops.stop_id.map(st.groupby("stop_id").size()).fillna(0).astype(int)
    cols = [c for c in ["stop_id", "stop_code", "stop_name", "stop_lat", "stop_lon", "location_type",
                        "parent_station", "wheelchair_boarding", "routes", "departures_day"] if c in stops]
    info = {}
    if "feed_info.txt" in names:
        fi = _read(z, "feed_info.txt").iloc[0].to_dict()
        info = {k: fi.get(k) for k in ("feed_version", "feed_start_date", "feed_end_date") if k in fi}
    meta = {"service_date": day.isoformat(), "weekday": day.strftime("%A"), "service_ids": sorted(services),
            "trips_that_day": int(len(trips)), **info}
    return stops[cols], dep, meta


def fetch_gtfs(box):
    errors = []
    for url in GTFS_URLS:
        try:
            log("GTFS", url)
            r = get(url, timeout=300)
            stops, dep, meta = process_gtfs(r.content, box)
            stops.to_csv(OUT / "gtfs_stops.csv", index=False)
            dep.to_csv(OUT / "gtfs_departures.csv", index=False)
            sources["gtfs"] = {"url": url, "bytes": len(r.content), "stops_in_box": int(len(stops)),
                               "departure_rows": int(len(dep)), **meta}
            log(f"  {len(stops)} stops in the box, service date {meta['service_date']}, {meta['trips_that_day']} trips")
            return
        except Exception as e:  # try the next source
            errors.append(f"{url}: {e}")
            log("  failed:", e)
    raise RuntimeError("; ".join(errors))


# ---------------------------------------------------------------------------------- ridership
def features_to_frame(features: list[dict]) -> pd.DataFrame:
    rows = []
    for f in features:
        p = dict(f.get("properties") or {})
        g = f.get("geometry") or {}
        if g.get("type") == "Point":
            p["lon"], p["lat"] = g["coordinates"][:2]
        rows.append(p)
    return pd.DataFrame(rows)


def fetch_ridership(box):
    failed = []
    for name, url in RIDERSHIP.items():
        try:
            log("ridership", name)
            r = get(url, timeout=300)
            df = features_to_frame(r.json()["features"])
            total = len(df)
            df = df[in_box(df.lon.astype(float), df.lat.astype(float), box)]
            df.to_csv(OUT / f"ridership_{name}.csv", index=False)
            sources[f"ridership_{name}"] = {"url": url, "rows_citywide": int(total), "rows_in_box": int(len(df)),
                                            "columns": list(df.columns)}
            log(f"  {total} rows citywide, {len(df)} in the box; columns: {list(df.columns)}")
            log(df.head(3).to_string())
        except Exception as e:
            failed.append(f"{name}: {e}")
            log("  failed:", e)
    if failed:
        raise RuntimeError("; ".join(failed))


# ----------------------------------------------------------------------------------- shelters
def fetch_shelters(box):
    features, offset = [], 0
    while True:
        r = get(SHELTERS, params={"where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
                                  "resultOffset": offset, "resultRecordCount": 1000})
        page = r.json().get("features", [])
        features += page
        if len(page) < 1000:
            break
        offset += len(page)
    df = features_to_frame(features)
    total = len(df)
    df = df[in_box(df.lon.astype(float), df.lat.astype(float), box)]
    df.to_csv(OUT / "shelters.csv", index=False)
    sources["shelters"] = {"url": SHELTERS, "rows_citywide": int(total), "rows_in_box": int(len(df)),
                           "columns": list(df.columns)}
    log(f"shelters: {total} citywide, {len(df)} in the box; columns: {list(df.columns)}")


# ---------------------------------------------------------------------------------------- ACS
def _acs_frame(df: pd.DataFrame, year: int, method: str, url: str) -> None:
    """Rename the ACS columns, write acs_tracts.csv and record the source."""
    df = df.rename(columns={f"{v}{s}": f"{name}_{s.lower()}" for v, name in ACS_VARS.items() for s in ("E", "M")})
    df = df.sort_values("GEOID").reset_index(drop=True)
    df.to_csv(OUT / "acs_tracts.csv", index=False)
    sources["acs"] = {"url": url, "year": year, "survey": f"ACS {year - 4}-{year} 5-year", "method": method,
                      "tracts": int(len(df)), "variables": ACS_VARS}
    log(f"ACS {year} ({method}): {len(df)} tracts")


def acs_from_api(year: int) -> None:
    """The Census Data API. Without a key it allows a limited number of calls per IP and day, and
    GitHub's runners share IPs, so a refusal here is expected now and then."""
    url = f"https://api.census.gov/data/{year}/acs/acs5"
    variables = [f"{v}{s}" for v in ACS_VARS for s in ("E", "M")]
    params = {"get": "NAME," + ",".join(variables), "for": "tract:*", "in": "state:42 county:101"}
    r = get(url, params=params)
    try:
        rows = r.json()
    except ValueError:
        raise RuntimeError(f"HTTP {r.status_code}, {r.headers.get('content-type')}, {len(r.content)} bytes: "
                           f"{r.text[:300]!r}") from None
    df = pd.DataFrame(rows[1:], columns=rows[0])
    df["GEOID"] = df.state + df.county + df.tract
    _acs_frame(df[["GEOID", "NAME", *variables]], year, "Census Data API", url)


SUMMARY_FILE = ("https://www2.census.gov/programs-surveys/acs/summary_file/{year}/table-based-SF/data/5YRData/"
                "acsdt5y{year}-{table}.dat")
TRACT_PREFIX = "1400000US42101"  # summary level 140 (tract), Pennsylvania (42), Philadelphia County (101)


def parse_summary_file(lines, cells: list[str]) -> pd.DataFrame:
    """Read one table of the ACS table-based summary file (one row per geography, delimited text with
    GEO_ID and columns like B08201_E002 / B08201_M002) and keep the Philadelphia County tracts.
    `lines` yields bytes; `cells` are variables such as "B08201_002"."""
    lines = iter(lines)
    header = next(lines).decode("utf-8-sig").strip()
    delim = "|" if "|" in header else ","
    cols = [c.strip().upper() for c in header.split(delim)]
    geo = cols.index("GEO_ID")
    pick = {}
    for v in cells:
        table, line = v.split("_")
        for s in ("E", "M"):
            names = [f"{table}_{s}{line.zfill(3)}", f"{table}_{line.zfill(3)}{s}"]
            found = [cols.index(n) for n in names if n in cols]
            if not found:
                raise KeyError(f"{v}{s} not in the summary file header ({cols[:6]} ...)")
            pick[f"{v}{s}"] = found[0]
    prefix = TRACT_PREFIX.encode()
    rows = []
    for raw in lines:
        if prefix not in raw:
            continue
        parts = raw.decode("utf-8", "replace").rstrip("\r\n").split(delim)
        if parts[geo].startswith(TRACT_PREFIX):
            rows.append([parts[geo], *(parts[i].strip() for i in pick.values())])
    df = pd.DataFrame(rows, columns=["GEO_ID", *pick])
    return df.set_index("GEO_ID")


def acs_from_summary_file(year: int) -> None:
    """The ACS table-based summary file on www2.census.gov: one national file per table, streamed
    and filtered to Philadelphia County tracts. No key or call limit."""
    tables = sorted({v.split("_")[0] for v in ACS_VARS})
    frames, urls = [], []
    for table in tables:
        url = SUMMARY_FILE.format(year=year, table=table.lower())
        cells = [v for v in ACS_VARS if v.split("_")[0] == table]
        for i in range(3):
            try:
                with session.get(url, stream=True, timeout=600) as r:
                    r.raise_for_status()
                    frames.append(parse_summary_file(r.iter_lines(chunk_size=1 << 20), cells))
                break
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as e:
                if i == 2:
                    raise
                log(f"  retry {table} after {e}")
                time.sleep(10 * 2 ** i)
        urls.append(url)
        log(f"  {table}: {len(frames[-1])} Philadelphia tracts")
    df = pd.concat(frames, axis=1).reset_index()
    df["GEOID"] = df.GEO_ID.str[-11:]
    df = df.drop(columns="GEO_ID")
    _acs_frame(df[["GEOID", *[c for c in df.columns if c != "GEOID"]]], year, "table-based summary file",
               SUMMARY_FILE.format(year=year, table="<table>"))


def fetch_acs():
    last = None
    for year in ACS_YEARS:
        for method in (acs_from_api, acs_from_summary_file):
            try:
                method(year)
                return
            except Exception as e:
                last = e
                log(f"  ACS {year} {method.__name__} failed: {type(e).__name__}: {e}")
    raise RuntimeError(str(last))


def fetch_tracts(box):
    import geopandas as gpd
    from shapely.geometry import box as make_box
    last = None
    for url in TRACTS_URLS:
        try:
            r = get(url, timeout=300)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "tracts.zip"
                path.write_bytes(r.content)
                g = gpd.read_file(f"zip://{path}")
            g = g[g.COUNTYFP == "101"].to_crs(4326)
            g = g[g.intersects(make_box(*box))]
            keep = [c for c in ["GEOID", "NAME", "NAMELSAD", "ALAND", "AWATER", "geometry"] if c in g]
            (OUT / "tracts.geojson").write_text(g[keep].to_json(drop_id=True))
            sources["tracts"] = {"url": url, "tracts_in_box": int(len(g))}
            log(f"tracts: {len(g)} touch the box")
            return
        except Exception as e:
            last = e
            log("  tracts failed:", url, e)
    raise RuntimeError(str(last))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    box = area_bbox()
    log("box", [round(v, 5) for v in box])
    steps = {"gtfs": lambda: fetch_gtfs(box), "ridership": lambda: fetch_ridership(box),
             "shelters": lambda: fetch_shelters(box), "acs": fetch_acs, "tracts": lambda: fetch_tracts(box)}
    failed = []
    for name, step in steps.items():
        try:
            step()
        except Exception as e:
            failed.append(name)
            sources.setdefault(name, {})["error"] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
    sources["_run"] = {"retrieved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                       "box": [round(v, 6) for v in box], "failed": failed}
    (OUT / "sources.json").write_text(json.dumps(sources, indent=1, default=str) + "\n")
    log("failed:", failed or "none")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
