# Run it yourself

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
data, so it runs on a developer's machine. Every choice is written in [DECISIONS.md](../DECISIONS.md) with its alternatives.
