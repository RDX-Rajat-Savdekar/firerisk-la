# Decisions

Status "proposed" means suggested by Claude and not yet confirmed by me.

## FIRMS confidence filter (status: proposed)
Choice: drop `l`, keep `n` and `h` (`--min-confidence`); where `type` exists (SP files) keep only 0 (vegetation fire). Raw keeps every row.
Alternatives: keep all; `h` only. Reason: low daytime pixels are often sun glint / weak anomalies; `h` only leaves very few positives.
Caveat: NRT has no `type`, so static heat sources (industry) remain in NRT days. Change if: they show up in the labels, or `l` improves held-out skill.

## FIRMS sources and counting (status: proposed)
Choice: SNPP, NOAA-20, NOAA-21; SP where data_availability covers it, NRT after; `n_detections` sums satellites; table rebuilt from all raw files, only for local days whose two UTC days were fetched.
Alternatives: SNPP only (consistent since 2012). Reason: more overpasses, fewer missed fires. Caveat: counts are not comparable across years with different satellite counts.
Change if: the model uses counts rather than a yes/no label.

## HRRR weather_daily
- Choice: the 18 UTC run of D-1 (leads 13-37 h). Alternatives: 12 UTC D-1 (older), 00 UTC D (D-1 evening local, 6 h fresher, f36 is enough so HRRRv3 from 2018-07-12 would work). Reason: D-1 in both UTC and local time. Limit: needs HRRRv4, so target dates start 2020-12-03. Would change if: we need 2018-2020 fire seasons, or predictions are issued in the evening. status: proposed
- Choice: daily max/min of hourly snapshots; VPD per hour (FAO-56) then max; speed from U/V without rotation. Alternative: HRRR hourly-max wind field, subhourly files. Reason: the five requested fields only. Would change if: peaks between hours matter for skill. status: proposed
- Choice: 1 km cell takes the nearest 3 km point (the containing HRRR cell). Alternatives: bilinear, terrain downscaling. Reason: adds no invented detail. Would change if: validation against stations shows terrain bias. status: proposed
- Choice: keep the five raw GRIB messages (full CONUS, about 210 MB per target day, about 77 GB per year). Alternative: crop to LA before storing (breaks "raw unmodified"). Would change if: disk is too small for the backfill. status: proposed

## Static layers: LF2024 fuels and canopy, LF2020 topography (static.py)
- choice: FBFM40 and CC from LF2024; Elev, SlpD, Asp from LF2020; cells reprojected to the raster CRS, exactextract coverage-weighted; flat aspect counts as 0 in northness/eastness; boundary = Census 1:500k county file.
- alternatives: LF2025 fuels; resampling rasters to EPSG:3310; dropping flat pixels; TIGER/Line (includes water).
- reason: LF2025 would include the Jan 2025 burn scars, which leaks labels into features; resampling alters categories.
- what would change it: labels dated before 2025 need LF2023 or older (LF2024 leaks for them too); live forecasting only would favour the newest fuels.
- not verified: whether LANDFIRE aspect is measured from true or grid north.
- status: proposed

## FIRMS completeness per satellite (status: proposed)
Choice: a local day is complete only if every satellite active on it has both UTC days; active dates are constants (SNPP 2012-01-20 to 2026-11-01, NOAA-20 from 2018-04-01, NOAA-21 from 2024-01-17).
Alternatives: union of files (the bug: a missing satellite looked like no fire); require all three always (drops every pre-2024 day); keep partial days and let the model use a satellite count.
Reason: a zero must mean the same thing across satellites. Not verified against the data_availability API; the SNPP end is from NOAA NESDIS update 4 (data ceased 2026-11-02 15:40 UTC, so 11-01 is the last whole local day). Outages inside a fetched day are not detected.
Change if: the API reports other dates, or too many days are lost.

## FIRMS one file per satellite and UTC day (status: proposed)
Choice: SP over NRT, then newest, chosen from the days a file covers, so later data can delete earlier detections.
Alternatives: one file per overpass minute (cannot delete); delete NRT raw files (raw must stay unmodified).
Reason: an empty result is information. Assumes a file is complete for every day in its name.
Change if: SP turns out to be partial on its last available day.

## coverage_daily table (status: proposed)
Choice: data/processed/coverage_daily.parquet with local_date, satellite_id, covered, stream (SP/NRT/mixed), complete; absent date = not fetched.
Alternatives: zero rows for every cell and day in detections_daily (large, needs the grid); one row per day without satellite.
Reason: small, and says why a day is missing. Change if: the training table is built elsewhere and needs another shape.

## Raw sidecar write order (status: proposed)
Choice: sidecar first, both atomic; save_raw repairs a missing or truncated sidecar; load_raw falls back to file mtime.
Alternatives: fail loudly on load; one manifest file. Reason: a crash leaves at worst an unused sidecar.
Change if: provenance must be strict, then remove the mtime fallback.

## LANDFIRE from the public ImageServers (status: proposed)
Choice: exportImage in native EPSG:5070 snapped to the 30 m pixel grid, nearest neighbour, 3000 px tiles (large requests return HTTP 500), mosaicked into data/processed/landfire.
Alternatives: LFPS job (needs an email); full CONUS zips (about 28 GB). Reason: no account, 0.2 GB of downloads.
Checked: one elevation pixel equals the service identify value (19 m). Not compared against the full CONUS files.
Change if: values disagree with the official zips, or the service goes away.

## API: missing is never zero (status: proposed)
Choice: every value carries `ok`, `missing` or `not_applicable`; a detection count is 0 only when `coverage_daily` says every active satellite covered the day. A date with no data returns HTTP 200 with null values and a reason.
Alternatives: leave missing cells out; 404 for a date without data. Reason: a missing value drawn as 0 looks like "safe"; the cells exist, only the number does not.
Limit: 0 still means "none seen" (cloud, smoke, gaps between passes); the response says so. Change if: clients prefer an error for dates without data.

## API: tables in memory, no database (status: proposed)
Choice: read the four Parquet files once at start-up; stop if one is absent, has duplicate keys, or holds a forecast issued on or after its target date (Los Angeles time).
Alternatives: PostGIS; reading Parquet per request. Reason: 10,995 cells and under 1 MB of tables; a full layer took under 0.2 s locally. Limit: new data needs a restart.
Change if: years of data, several writers, or spatial queries such as "cells within this fire perimeter".

## API: whole grid as GeoJSON (status: proposed)
Choice: all cells in one response, longitude/latitude (EPSG:4326, the GeoJSON standard), 5 decimals, gzip: 2.75 MB, 0.23 MB on the wire. Squares are rebuilt from `cell_id`, so the API needs only data/processed (largest corner shift 0.7 m against the original grid).
Alternatives: vector tiles; geometry once and values separately. Reason: works in any map library with no tile server.
Change if: finer cells, a larger area, or slow drawing on a phone.

## API: inputs and observations only (status: proposed)
Choice: no risk score and no made-up index; `/health` says `model: null`. Forecast and detections are labelled as such, with issue time, satellite stream and LANDFIRE product. Warnings appear for NRT days (REVIEW.md finding 1) and for LF2024 fuels on dates before 2025.
Alternatives: a placeholder score. Reason: a number without a tested model would be read as a prediction. Change if: a model is evaluated on held-out days.
Limit: product names come from the code's settings, not from a record stored inside the tables.

## Label rule: SP days only (status: confirmed by owner, 2026-12-26)
Choice: train and evaluate only on days where `coverage_daily.stream` is SP for every satellite (OPTIONS_static_sources.md).
Alternatives: location mask from older SP history; land-cover filter; keep NRT as is. Reason: only SP says whether a hot spot is a vegetation fire. Ignoring `type` on January 2025 gives 905 fire cell-days instead of 611 (+48 %).
Limit: live predictions would be scored on NRT, which stays unsolved (REVIEW.md finding 1, test still xfail). No code trains yet, so nothing enforces the rule yet; the API and the map only label NRT days.
Change if: a mask built from years before the training cut-off is approved.

## Map screen: one plain web page served by the API (status: proposed)
Choice: HTML, CSS and one JavaScript file in `src/firerisk/web`, no framework or build step; MapLibre GL 6.23.1 (BSD) kept in the repo; street map from OpenFreeMap (no key). The page contains no AI feature.
Alternatives: React; Leaflet; React Native now. Reason: one screen, about 11,000 squares drawn by the graphics chip, one thing to run. MapLibre also has a React Native version, so the choice can carry over to a phone app.
Limit: the street map needs internet; without it the squares still draw on a plain background. Change if: several screens, or a real iOS/Android app.

## Map colours (status: proposed)
Choice: fixed class limits per layer, the same on every date; one hue from light to dark (dark = more fire-prone for weather); humidity reversed; missing is hatched, "none seen" is white. Fuel models are grouped into 6 classes.
Alternatives: stretch the colours to each day; a rainbow scale. Reason: the same colour must mean the same number on Jan 7 and Jan 9, or days cannot be compared.
Limit: class limits were picked by hand from three January days, so summer heat would all fall in the top class. The fuel colours pass a colour-blindness check only with the written names beside them. Change if: more seasons are loaded.

## Fire spread: physics from pyretechnics (status: proposed)
Choice: pyretechnics 2026.12.23 (Rothermel surface fire, level-set front) on native 30 m LANDFIRE fuel and elevation, with hourly HRRR wind.
Alternatives: write Rothermel by hand; ELMFIRE (Fortran); FARSITE (Windows); a learned model. Reason: published physics, installs with uv, runs in seconds.
Limits: **licence** is EPL 2.0 plus Commons Clause: it may not be sold, so a company would need a commercial licence. It also holds rasterio at 1.4.x (static_cells rebuilt identically after the change).
Change if: commercial use, or crown fire and embers are needed.

## Fire spread: wind and slope in one grid (status: proposed)
Choice: wind is turned from HRRR's grid to the fuel map's grid (EPSG:5070); slope and facing are computed from elevation in that same grid, not from the LANDFIRE aspect file. Weather is the newest forecast issued at least 2 hours before the fire starts (the 2 hours are assumed).
Alternatives: use raw U/V (points the wrong way); LANDFIRE aspect (true north, 13 degrees off this grid). Reason: one meaning of north. Change if: the grid changes.

## Fire spread: 20 runs, not one (status: proposed)
Choice: vary wind speed (about 25 %), direction (15 degrees), dead fuel moisture (1 point) and shrub moisture (60-90 %); show the share of runs that burn each place. Clicked fires use 10 runs.
Alternatives: one run. Reason: one line looks certain and is not. Limit: the ranges are judgement and shrub moisture is assumed, not measured. The share is not a tested probability.
Change if: fuel moisture measurements are added, or enough fires exist to calibrate.

## Fire spread: the test (status: proposed)
Choice: start from what one group of satellite passes saw, score only the new ground at the next group, and compare with a ring of the same area. Settings were fixed before the first score and not changed after.
Alternatives: score total burned area (looks good because most of it was already burning); tune until it fits (two fires cannot support that).
Limits: VIIRS misses ground that burned and cooled, and marks weak "fire" in Santa Monica that is probably not the fire front. Change if: official fire perimeters are downloaded.

## Fire weather index: Fosberg (status: proposed)
Choice: show the Fosberg index hour by hour, from forecast temperature, humidity and wind. This changes "inputs and observations only": the app now shows one published formula, still no trained model.
Alternatives: train a model on three days; NFDRS or the Canadian index (need weeks of earlier weather and rain); Hot-Dry-Windy (needs upper-air data). Reason: published, simple enough to work out by hand, needs only what is loaded.
Limit: weather only, so cities and lakes score high too; capped at 100, which the county often reaches in these three days. Change if: longer weather history is loaded.

## Fire weather index: plain number classes (status: proposed)
Choice: five equal steps of 20, with no words such as "extreme". Alternatives: named danger levels. Reason: named levels sound official, and we have not tested where danger starts here. Change if: limits are set from years of local data.

## Hourly data: one value per forecast point (status: proposed)
Choice: the API sends 72 hours of values per 3 km forecast point, plus which point each square uses. Alternatives: a value per square and hour (several times larger); one request per hour (the play bar would stutter). Reason: nothing is lost, because neighbouring squares share a point anyway. Change if: many more days are shown at once.

## Fire spread: colour by arrival hour (status: proposed)
Choice: a clicked fire is coloured by the hour at least 9 in 10 runs have reached a place (dark = early); grey where at least half have. The tests on real fires keep the chance colours, because that is what is scored.
Alternatives: only the chance at one hour. Reason: "when does it get here" is the question people ask, and one still picture answers it. Limit: agreement between runs is not accuracy. Change if: the runs are calibrated on many fires.

## Delivery: Docker and GitHub Actions (status: proposed)
Choice: every pull request runs the tests and builds the image; the image holds code only, and data is mounted. The browser check runs by hand, because it needs the data.
Alternatives: data inside the image (about 1 GB, and harder to update); no automation. Reason: a clean machine proves the project does not depend on this laptop. Change if: it is deployed.

## Compact HRRR backfill (status: proposed)
Choice: keep the three raw Jan 7–9 2025 CONUS GRIB2 files (616 MB) unmodified; store subsequent 2025 stratified backfill days as cropped LA-County Zstd Parquet (~0.7 MB/day across the 1,320 unique HRRR 3 km points that map to the 10,995 cells) with per-day JSON provenance manifests in `data/raw/hrrr_manifests/`.
Alternatives: store full CONUS GRIB2s (~210 MB/day = ~77 GB/year); drop provenance metadata. Reason: 300× smaller on disk while keeping source URLs, SHA-256 hashes, valid times, and issued times for every lead. Change if: a wider California domain is needed.

## Storage backend abstraction (status: proposed)
Choice: `firerisk.storage.StorageBackend` Protocol with `LocalStorage` (atomic write + traversal guard, default) and lazy `GCSStorageAdapter` selected via `FIRERISK_STORAGE_URI=gs://bucket/prefix`.
Alternatives: hardcode local `Path` everywhere; bundle `google-cloud-storage` unconditionally. Reason: cloud-ready architecture with zero fake credentials and zero unused core dependencies.

## WUI features from 30 m LANDFIRE code 91 (status: proposed)
Choice: compute per-cell urban fraction, burnable fraction, Euclidean distance to urban/burnable pixels, shared 30 m interface edge density, fuel entropy, and 3 km neighborhood fractions from `LF2024_FBFM40_LAclip.tif`.
Alternatives: ignore urban cells entirely; download parcel-level building footprints immediately. Reason: zero extra download, quantifies the exact urban-interface gap where Rothermel halts (35–89% of missed fire ground across Jan 2025 windows). Clearly documented as a remote-sensing land-cover proxy, not building-level fuel or roof data.

## Multi-model ML evaluation & banned accuracy (status: proposed)
Choice: enforce SP-only labels (`stream == "SP"`, `complete == True`), `LF2024` vintage guard (`>= 2025-01-01`), conservative D-2 antecedent fire cutoff, separate `y_active_fire` vs `y_new_ignition` targets, chronological block CV with 2-day embargo + Leave-One-Event-Out CV. (The blocks are held out in turn, so training can include later dates; leaving one event out has no gap between periods.) Report PR-AUC, ROC-AUC, Brier, BSS, quantile ECE, Top-K% capture, and Predicted/Observed Area Ratio. Ban accuracy. Include one clearly labeled leaky random-split row strictly as an anti-pattern comparison.
Alternatives: random pixel k-fold; accuracy; tuned class weights without recalibration. Reason: rare-event wildfires make accuracy meaningless and random splits hide spatial/temporal leakage.

## Docker runtime OpenMP library (status: proposed)
Choice: add `libgomp1` to `Dockerfile` runtime stage so `lightgbm` imports cleanly on `python:3.13-slim`.
Alternatives: omit LightGBM from container. Reason: container smoke checks should cover the full modeling stack.

## Compare trained models with the untouched index (status: proposed)
Choice: `firerisk.ranking` ranks the raw Fosberg index beside the models, across the year and within each day, with small and big fire days apart.
Alternatives: only the refitted index; one number for the whole year. Reason: refitting per fold spoiled the index's order and hid that it does better on big days. Change if: more years give more big days.

## Which ground counts when scoring the spread chances (status: proposed)
Choice: all ground within 5 km of the starting fire. Alternatives: only ground that burned or that some run reached. Reason: the second leaves out correct "will not burn" ground, so low chances look wrong about 80 % of the time. Change if: fires jump further than 5 km.

## The public page is a fixed copy (status: proposed)
Choice: `firerisk.export_site` writes the page and its answers as files (45 MB), and the same page reads them. Alternatives: run the API on a server all day.
Reason: the data does not change, and a small server has no memory for it. Cost: the spread from a clicked point needs the API, so the public copy leaves it out. Change if: the data becomes live.
