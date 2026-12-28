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

## Results so far

- **Trained models did not beat a simple index when it mattered.** On held-out dates in 2025, the plain Fosberg fire weather index had
  58% of newly burning squares in its riskiest 5%; the best trained model had about 15%. On the six days with ten or more newly
  burning squares, the index ranked squares at 0.70 and the models at 0.54 to 0.56 (0.5 is a coin toss). On small days the models were
  better, 0.75 to 0.81 against 0.39; part of that is places where fire was already seen in the past month (0.72 alone).
- **How far to trust that:** 75 days of one year, picked partly because they had fires, and 56% of the newly burning squares fall on
  two days. "Newly burning" includes a known fire growing into a new square.
- **Random splits lie:** splitting squares at random made LightGBM look about ten times better (0.028 against 0.003 average precision).
- **Fire spread, nine windows from three fires:** overlap with new ground 0.11, against 0.09 for a plain ring; better in 6 of 9. Where
  nearly every run burned the ground, satellites saw fire on only 12% of it, so the share of runs is not a chance.
- **Towns:** 27% of the missed ground in Palisades 1 and 59% in Eaton 1 is mapped as city, which this model cannot burn.
- **Forecast wind against 11 weather stations:** 2.9 m/s too low in hours when stations measured 8 m/s or more. Part of that is
  expected from sorting by the measured wind.

Numbers and limits: [RESULTS.md](RESULTS.md). Slides: [docs/slides.html](docs/slides.html).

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
