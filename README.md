# HeatScape

**Find the shadier way.** HeatScape is a walking map that compares routes by how many minutes you spend in direct sun. In summer it finds the route that stays in the shade of buildings and trees; in winter, the one that stays in the sunshine. It covers one connected downtown in each of thirty large US cities.

**Website:** https://terryboxuanxu.github.io/Geospatial-Heatscape/dist/
**The story in ten slides:** https://terryboxuanxu.github.io/Geospatial-Heatscape/dist/story.html
**Repository:** https://github.com/terryboxuanxu/Geospatial-Heatscape

Final project for MUSA 5500 Geospatial Data Science in Python, University of Pennsylvania, Fall 2026.

## The question

Map apps optimize for the shortest or fastest walk. On a hot afternoon that can be the route with no shade at all. HeatScape asks: **if I accept a few extra minutes of walking, how much direct sun can I avoid?** It answers with three routes, the fastest, a balanced one and the shadiest within your time budget, each with its minutes in direct sun.

The same model also answers a planning question: across thirty downtowns, how much of the sidewalk network is in direct sun on a summer afternoon, and how much of the difference comes from buildings and how much from street trees?

## Using the site

1. **Home page:** slide through the thirty cities (arrows, swipe or trackpad) and open one.
2. **City map:** summer (seek shade) is the default; switch to winter (seek sun) in the route panel. Enter where you start and where you are going (a place, landmark or address, or pick a point on the map), choose how many extra minutes a better route is worth, and press *Compare routes*. You get the fastest route, a balanced one (about a minute extra) and the shadiest (or sunniest in winter) within your budget, with minutes in direct sun, a street-by-street list with the better sidewalk, and the best time to leave. Drag the time and date, or press play to watch the shadows move through the day. Links can be shared; they reopen the same route.
3. **The story** (`story.html`): ten full-screen slides on the problem, the evidence across thirty cities, the data, the model, how it was checked and its limits. Arrow keys, scroll or swipe; F for full screen.

Try Philadelphia, from **Rittenhouse Square** to **LOVE Park**, with 5 extra minutes.

HeatScape is a model, not a forecast. It shows where mapped buildings and trees cast shadows for a given sun position under a clear sky. It does not measure temperature, clouds, awnings or safety.

## Methods

Each city is built by one Python command, `python -m pipeline.build_city <city>`, which runs on GitHub Actions. The browser then computes shade and routes, so the website is static files on GitHub Pages with no backend.

| Step | Code | What it does |
|---|---|---|
| Study areas | `python/city_zones.py`, `python/official_zones.py`, `python/prepare_city_views.py` | Each city's downtown and visitor zones use official boundaries: NYC Neighborhood Tabulation Areas, LA County statistical areas, city neighborhood layers (San Francisco, Seattle, Atlanta, Detroit), Philadelphia's Center City neighborhoods, and OpenStreetMap neighborhood and district boundaries elsewhere. GeoPandas clips them to land with Census cartographic boundaries. |
| Download | `python/pipeline/osm.py` | `requests` downloads OpenStreetMap from the official API in small tiles; a tile over the 50,000-node limit is split in four, and rate limits (HTTP 429) are retried. |
| Street network | `python/pipeline/network.py` | **OSMnx** builds the walking graph (`graph_from_xml`), keeps the largest connected component and reports `basic_stats`. Each segment gets a sidewalk offset from its road type, width and lanes, so shade is sampled on the two sidewalks, not on the centerline (footpaths are sampled where they are). |
| Buildings | `python/pipeline/buildings.py` | OSM footprints, including multipolygon relations (Shapely `polygonize`). Height priority: an OSM `height` tag, then LiDAR, then `building:levels` × 3.3 m, then the model below. |
| LiDAR | `python/pipeline/lidar.py` | **USGS 3DEP** point clouds (Entwine format on AWS; NOAA for Philadelphia and Miami) are read with `laspy` and gridded at 2 m with NumPy. Surveys are chosen by how much of the study area they cover (at least 97%, combining surveys where one is not enough). Per cell: lowest ground return (DTM), highest other return (DSM) and the **canopy height model** (CHM = DSM − DTM). A building's height is the 90th percentile of the CHM inside its footprint (zonal statistics with `rasterio.features.rasterize`). Tree crowns are CHM cells 2.5–45 m tall outside buildings (vegetation returns only, where the survey classifies them), labeled into connected pieces (`scipy.ndimage`), split into crowns of at most 30 m and polygonized with `rasterio.features.shapes`. |
| Missing heights | `python/pipeline/heights_ml.py` | A **scikit-learn random forest** (200 trees) predicts heights for buildings with no tag and no LiDAR, from footprint area, perimeter, compactness, number of corners, building type and the mean and maximum known height within 60 m. Error is measured with 5-fold cross-validation and reported per city; from the next rebuild the report also gives two simple baselines on the same folds (the median height, and the mean known height within 60 m). |
| Places | `python/pipeline/places.py` | Searchable landmarks and streets, plus places to cool off in summer or warm up in winter (parks, libraries, stations, water). |
| Shade | `dist/engine.js` in a Web Worker | For each 15-minute slot after departure, the sun position (SunCalc) sweeps every building and crown away from the sun by height ÷ tan(elevation) into a 2 m shade grid. Each street is sampled every 5 m on both sidewalks; a sample that would fall inside a building (narrow streets) is moved back toward the street until it is outside. |
| Routing | `dist/engine.js` | A time-dependent Dijkstra search with edge cost = length × (1 + penalty × sunny share of the better sidewalk), where the shade used is the slot in which the walker reaches the street. Seven penalty levels suggest detours; a detour replaces part of the fastest route only if it lowers exposure and the total extra time stays within the budget. Walking speed is 3 mph. |
| Analysis | `analysis/` | A separate Python implementation of the shade model (`analysis/heatscape`, shapely and rasterio) for checks and city-wide analysis; scripts that write the tables in `analysis/data/`; three notebooks (below). |
| Site | `dist/` | Plain HTML, CSS and JavaScript with MapLibre; no framework or build step. |

Each city writes a report (`dist/data/<city>-report.json`) with its data sources, LiDAR point counts, network statistics, height sources and model error.

## Checking the model

Three notebooks in `analysis/notebooks/` check the model. The slow computations are scripts in `analysis/scripts/` that write the tables in `analysis/data/`, which the notebooks read.

- **`01_shade_model_check.ipynb`: does the website compute what the method says?** The Python implementation and the website engine give the same sunlit share on every one of 1.29 million sidewalk comparisons (three cities, four sun positions). SunCalc stays within 0.1° of NREL's Solar Position Algorithm in altitude and 0.25° in direction, which moves a shadow by less than half a metre when the sun is above 20° (the shade grid is 2 m).
- **`02_data_quality.ipynb`: are the inputs good enough?** The audit found and fixed two problems. (1) In Miami and Atlanta the LiDAR survey covered only 27% and 57% of the study area, so many trees were missing; Miami looked like the sunniest of the thirty downtowns (87% of sidewalk in sun at 3 PM) and is really 11th (58%). (2) On narrow streets the default sidewalk offset put sample points inside buildings, where they were shade at every hour: 11% of Philadelphia's points and 8% of Boston's. Fixing it raised their 3 PM sun share by 4.1 and 2.4 points (median across cities: 0.8). The notebook also shows where heights and crowns come from, which inputs matter (crown outlines 1 m off move the result by about 6 points, building heights 10% off by under 1), and ranks the remaining issues.
- **`03_field_validation.ipynb`: is it right on the street?** A field kit (`analysis/scripts/field_sample.py`, `analysis/field/PROTOCOL.md`) picks 40 stratified sidewalk points around Rittenhouse Square with a walking order and a recording sheet. The notebook sizes the check and scores the model once observations are recorded; no field observations have been made yet.

## Results

Across the 30 downtowns (696 km²) the pipeline read about **18.6 billion LiDAR points** and produced:

- **2.58 million** walking-network nodes and **57,000 km** of streets and paths
- **738,639** buildings, **389,437** of them with heights measured from LiDAR and **10,168** predicted by the random forest (the rest from OSM tags)
- **1.73 million** tree crowns

**In 26 of 30 downtowns, trees give more afternoon shade than buildings.** At 3 PM on July 15, buildings alone leave a median of **87%** of sidewalk length in direct sun; with LiDAR trees the median is **51%**, from 25% in Portland and 27% in Chicago to 74% in St. Louis. Buildings give more shade than trees only in New York, Boston, Philadelphia and Baltimore (`analysis/data/sun_share.csv`; see Limits for what counts as a tree).

Four Philadelphia walks on July 15 at 3 PM, allowing up to 5 extra minutes (buildings and LiDAR trees; `node analysis/readme_walks.cjs`):

| Walk | Fastest | Sun (fastest) | Shadiest | Sun (shadiest) |
|---|---:|---:|---:|---:|
| Museum of Art → Liberty Bell | 45.4 min | 15.7 min | 49.0 min | **6.7 min** |
| 30th Street Station → Reading Terminal Market | 27.9 min | 9.8 min | 32.8 min | **4.7 min** |
| Rittenhouse Square → LOVE Park | 13.2 min | 2.2 min | 15.1 min | **1.0 min** |
| City Hall → Kimmel Center | 10.2 min | 0.6 min | 10.6 min | **0.2 min** |

On the longest walk the shadiest route cuts direct sun by 57% for 3.6 extra minutes, and the first 1.8 extra minutes already cut it by more than half (story page). When the fastest route is already shaded, as on City Hall → Kimmel Center, the detour buys almost nothing. These are model outputs, not field measurements.

### City summary

| City | Area (km²) | Network nodes | Buildings | LiDAR heights | Tree crowns | Height model MAE (m) |
|---|---:|---:|---:|---:|---:|---:|
| Atlanta | 33.9 | 116,308 | 20,240 | 15,686 | 72,941 | 8.2 |
| Baltimore | 10.1 | 45,680 | 27,359 | 26,578 | 23,245 | 1.8 |
| Boston | 21.4 | 137,105 | 23,039 | 20,299 | 58,248 | 4.9 |
| Charlotte | 20.4 | 105,994 | 10,102 | 8,629 | 55,925 | 7.4 |
| Chicago | 29.7 | 119,931 | 41,645 | 40,595 | 80,961 | 5.5 |
| Cincinnati | 10.1 | 34,123 | 11,064 | 9,348 | 28,109 | 4.3 |
| Cleveland | 22.5 | 49,066 | 10,273 | 10,118 | 54,137 | 4.4 |
| Dallas | 22.5 | 75,439 | 13,835 | 13,267 | 56,980 | 4.2 |
| Denver | 8.4 | 45,116 | 16,157 | 5,634 | 23,739 | 7.1 |
| Detroit | 24.7 | 61,507 | 10,649 | 10,301 | 60,718 | 3.8 |
| Houston | 22.0 | 66,590 | 15,826 | 15,415 | 54,084 | 4.0 |
| Indianapolis | 15.0 | 39,735 | 10,711 | 10,291 | 35,541 | 3.5 |
| Kansas City | 18.1 | 55,982 | 13,068 | 12,611 | 41,384 | 4.2 |
| Los Angeles | 58.4 | 224,285 | 69,007 | 2,670 | 153,548 | 2.3 |
| Miami | 37.3 | 116,183 | 29,466 | 2,091 | 66,891 | 2.9 |
| Milwaukee | 12.2 | 59,057 | 12,890 | 10,544 | 34,655 | 4.9 |
| Minneapolis | 13.2 | 63,172 | 9,842 | 9,605 | 49,502 | 4.8 |
| Nashville | 15.2 | 57,391 | 6,935 | 6,598 | 36,119 | 4.5 |
| New York | 57.0 | 257,888 | 59,632 | 1,216 | 116,138 | 11.8 |
| Philadelphia | 31.0 | 74,238 | 93,565 | 9,639 | 46,854 | 2.3 |
| Phoenix | 9.8 | 35,900 | 6,231 | 5,991 | 27,831 | 2.8 |
| Pittsburgh | 8.9 | 35,895 | 4,692 | 4,223 | 23,984 | 5.3 |
| Portland | 13.1 | 41,249 | 7,772 | 6,842 | 47,523 | 6.0 |
| Salt Lake City | 8.6 | 45,774 | 7,641 | 7,114 | 31,443 | 4.2 |
| San Diego | 30.1 | 64,229 | 30,012 | 29,192 | 77,615 | 2.4 |
| San Francisco | 55.2 | 162,471 | 78,662 | 12,153 | 134,579 | 2.7 |
| San Jose | 8.7 | 30,788 | 12,607 | 659 | 27,662 | 2.2 |
| Seattle | 20.7 | 106,368 | 23,677 | 22,304 | 79,509 | 4.5 |
| St. Louis | 16.7 | 52,362 | 5,884 | 5,640 | 31,470 | 3.9 |
| Washington | 40.5 | 198,978 | 56,156 | 54,184 | 103,478 | 2.3 |

MAE is the random forest's mean absolute error under 5-fold cross-validation. It is higher in cities with many tall towers, such as New York, and only applies to the buildings the model fills in (1.4% of all buildings; 19% in Atlanta).

## Who did what

HeatScape is Terry's project. He chose the question and the scope, decides what is built, which analyses and fixes go in and what is published, and is responsible for the conclusions. Much of the code was written with Claude Code, an AI coding assistant, working from his instructions; he reviews the results, screenshots and recordings before changes are merged. The checks in `analysis/` are there so that every number can be traced and verified, whoever wrote the code.

## Repository contents

| Path | Contents |
|---|---|
| `dist/` | The website (GitHub Pages): pages, styles, the shade and routing engine (`engine.js`, `shade-worker.js`) and map libraries in `vendor/` |
| `dist/data/` | Processed data for each city: walking network, buildings, tree crowns (`<city>.js`), searchable places (`<city>-places.js`) and the build report (`<city>-report.json`) |
| `dist/cities/` | Study-area boundaries (GeoJSON) and city views |
| `python/pipeline/` | The city data pipeline (`build_city.py` and its steps) |
| `python/` | Study-area preparation and helper scripts; `requirements.txt` |
| `analysis/` | Python shade model (`heatscape/`), scripts, result tables (`data/`), figures, notebooks and the field kit (`field/`); `requirements.txt` |
| `tests/` | Routing engine checks |
| `research/` | Quarto write-up from an earlier, Philadelphia-only version of the project (course deliverable; its methods are out of date) |
| `.github/workflows/` | GitHub Actions that build the data, run the tests and deploy |

## Reproduce

View the site locally:

```sh
python -m http.server 8000
# open http://localhost:8000/dist/
```

Run the engine checks (Node.js): `node tests/engine.test.cjs`

Rebuild a city's data (needs network access and about 4 GB of memory for larger cities):

```sh
pip install -r python/requirements.txt
cd python && python -m pipeline.build_city philadelphia
```

Re-run the analysis (Python 3.13; Node 18+ for the engine comparisons):

```sh
pip install -r analysis/requirements.txt
python analysis/scripts/sun_share.py          # 30 cities, about 45 minutes
jupyter nbconvert --to notebook --execute --inplace analysis/notebooks/*.ipynb
```

Or put city slugs (one per line) in `python/pipeline/run.txt` and push, or run the *City shade data* workflow by hand. The workflows: `city-pipeline.yml` builds city data, `city-data.yml` rebuilds the study areas, `thumbnails.yml` makes the city thumbnails, `tests.yml` checks the routing engine, and `stamp-versions.yml` refreshes cache-busting versions after each deploy.

## Data sources

All inputs are public: OpenStreetMap contributors (ODbL) · USGS 3D Elevation Program · NOAA Office for Coastal Management · US Census Bureau cartographic boundaries · NYC Department of City Planning · Los Angeles County eGIS · City and County of San Francisco · City of Seattle · City of Atlanta · City of Detroit · City of Philadelphia · Photon geocoder (komoot) · Esri basemaps and imagery (visual context only).

## Limits

Shade comes from mapped buildings and trees only, for a clear sky. Tree crowns come from the LiDAR survey year (2014–2022 where the year is recorded), so new or removed trees are not reflected; surveys are often flown leaf-off (Philadelphia's in March), and 22 of 30 do not classify vegetation, so anything tall that OpenStreetMap does not map as a building counts as a tree. Sidewalk positions are estimated from street type, width and lanes. Hills, such as in Seattle and San Francisco, awnings, arcades and transit shelters are not modeled. Routes have not yet been validated with field observations (`analysis/notebooks/02_data_quality.ipynb` ranks the open issues).
