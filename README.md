# firerisk-la

Fire weather, satellite fire detections and a fire spread simulator for Los Angeles County, on one map.
The long-term question: **for each 1 km square, how likely is a satellite fire detection tomorrow?**

That question is not answered yet. There is no trained model here, because only three days of weather are loaded and
three days of one event cannot show skill. What works today is everything such a model needs around it: clean inputs,
a map to inspect them, a physics simulator, and an honest test.

![Fire weather index over the county at noon on January 8, 2025, with the squares where fire was seen outlined](docs/hours.png)

| Screen | What it shows |
|---|---|
| Hour by hour | Fosberg fire weather index, wind, gust, humidity and temperature for 72 hours, with a play bar, and two charts for any square |
| Daily data | The day's extremes, fires seen by satellite, fuel and terrain |
| Fire spread | Click a spot: 10 simulated fires, coloured by the hour nearly all of them arrive. Below it, seven tests on real fires |

![A simulated 12 hour fire near Topanga, dark where it arrives first](docs/spread.png)

## How it fits together

```mermaid
flowchart LR
  A[NOAA HRRR forecast<br>made the day before] --> P[(Parquet tables<br>data/processed)]
  B[NASA FIRMS<br>VIIRS detections] --> P
  C[LANDFIRE<br>fuel and terrain] --> P
  P --> API[FastAPI]
  P --> S[Spread simulator<br>pyretechnics]
  S --> API
  API --> W[Map page]
  P --> T[Backtest against<br>real fires] --> API
```

## Showcase v2 results (2025 SP-only benchmark, 75 stratified days)

Every metric is measured out-of-fold with zero leakage (`issued_utc < target_date`, conservative D-2 fire history, `LF2024` vintage guard, SP-only vegetation labels). **Accuracy is deliberately banned** because predicting all zeros exceeds 99.8% accuracy while missing every fire.

- **ML forecasting (`y_active_fire`, full features, temporal block CV):** Ensemble (Cal) achieves **PR-AUC `0.0137`** (**17×** climatology `0.0008`, **6.8×** Fosberg FWI `0.0020`), **BSS `+0.0044`**, **Top-5% capture `22.5%`**, and `ECE = 0.00081`.
- **New ignitions only (`y_new_ignition`, excluding D-1 active ring):** Persistence collapses (`PR-AUC 0.0008`, `BSS -1.2670`), while LightGBM reaches **`PR-AUC 0.0029–0.0031`** (**6×** base rate, nearly **2×** Fosberg FWI `0.0017`) and HistGBM captures **`15.5–16.7%`** of new ignitions in the top 5% riskiest cells.
- **Why random splits lie (anti-pattern demo):** Random pixel k-fold inflates LightGBM PR-AUC **7.4×** on active fire (`0.0873` vs `0.0118`) and **9.8×** on new ignitions (`0.0283` vs `0.0029`) via spatial/temporal autocorrelation leakage.
- **Physics spread reliability (7 real windows, Palisades & Eaton):** Mean new-ground IoU **`0.134`** vs equal-area ring **`0.117`** (better in 5 of 7). Pooled union **Brier `0.6556`**: when **99.5%** of runs agree a pixel burns, only **20.1%** burned in VIIRS (**5× overconfident**); `<10%` predicted burned **84.1%** of the time.
- **WUI / urban gap (`fuel == 91`, 12.2M native 30 m pixels):** **34.6%** of missed ground in Palisades 1 and **66.1%** in Eaton 1 is classified urban (unburnable in Rothermel), highlighting where house-to-house spread models are needed.
- **HRRR vs ASOS wind bias (`16,998` station-hours across 11 LA stations):** Reproduces published downslope bias — HRRR **overpredicts light winds** (`+0.63 m/s` at `<3 m/s`) and **underpredicts strong winds** (`-2.90 m/s` at `≥8 m/s`).

Interactive single-file interview slide deck (generated directly from JSON artifacts): [docs/slides.html](docs/slides.html).

## Rules the code keeps

- **No peeking at the future.** Weather for a day comes from a forecast issued the day before.
- **Missing is never zero.** A gap is hatched on the map and `null` in the API.
- **Raw files are never changed.** Each has a note beside it with its source, time and checksum.

Known leak: fuel maps are from 2024, so they must not be used to train on earlier years. More in [REVIEW.md](REVIEW.md).

## Run it

Needs [uv](https://docs.astral.sh/uv/) and a C compiler.

```bash
uv sync
uv run pytest -q
```

The data is not in the repository (about 0.9 GB). To rebuild it you need the
[2024 US county boundary file](https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip) in
`data/raw/boundary/` and a free [FIRMS key](https://firms.modaps.eosdis.nasa.gov/api/map_key/) in `.env` as `FIRMS_MAP_KEY=...`.

```bash
set -a; . ./.env; set +a
uv run python -m firerisk.landfire                                        # fuel and terrain, 260 MB
uv run python -m firerisk.static                                          # one row per square
uv run python -m firerisk.firms --start 2025-01-01 --end 2025-01-31       # detections, 1 MB
uv run python -m firerisk.hrrr --start 2025-01-07 --end 2025-01-09 \
  --boundary data/raw/boundary/cb_2024_us_county_500k.zip                 # forecasts, 616 MB
uv run python -m firerisk.hourly                                          # hourly table, no download
uv run python -m firerisk.backtest                                        # spread tests, about 2 minutes
uv run uvicorn --factory firerisk.api:create_app                          # http://127.0.0.1:8000, API at /docs
```

Or in a container, with the same `data/` folder:

```bash
docker build -t firerisk . && docker run --rm -p 8000:8000 -v "$PWD/data:/app/data:ro" firerisk
```

## How changes get in

Branch, build, test, review, merge. GitHub runs the tests and builds the image on every pull request.
`.claude/skills/verify-firerisk` drives the real page in a browser and compares what it shows with the API; it needs the
data, so it runs on a developer's machine. Every choice is written in [DECISIONS.md](DECISIONS.md) with its alternatives.

## Limits and licences

Not for safety decisions. The simulator does not burn buildings, throw embers or model firefighting.
It uses [pyretechnics](https://pypi.org/project/pyretechnics/) under EPL 2.0 with the Commons Clause, which does not allow selling it.
Map: MapLibre GL, OpenFreeMap, © OpenMapTiles, data from OpenStreetMap.
