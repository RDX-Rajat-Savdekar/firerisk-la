# Results in short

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

# Results: real-data run, target dates 2025-01-07 to 2025-01-09

## Inputs (data/raw, each with provenance sidecar)
- Boundary: Census cb_2024_us_county_500k.zip (11,626,066 bytes).
- HRRR: 72 forecast hours, 18 UTC run of D-1 (dry-run 646 MB).
- LANDFIRE: USGS public ImageServers, clipped to the county at native 30 m (tiles in data/raw/landfire_tiles, mosaics in data/processed/landfire). No full CONUS zips.
- FIRMS: VIIRS SP, S-NPP + NOAA-20 + NOAA-21, local days 2025-01-01 to 2025-01-31 (all 31 complete).

## Grid and static layers
- 10,995 cells of 1 km (cells touching the county, islands included); 0 nulls in static_cells.
- Elevation -1 to 2930 m; mean slope 0 to 41 deg; canopy cover 0 to 57 % (county mean 3.6 %).
- Commonest fuel: 91 urban 3436 cells, 122 grass-shrub 2206, 145 shrub 1655.

## Weather (weather_daily: 32,985 rows = 10,995 x 3, no nulls), min / median / max over cells

| date | wind m/s | gust m/s | VPD kPa | RH min % | Tmax C |
|---|---|---|---|---|---|
| 01-07 | 3.3 / 11.7 / 24.8 | 9.0 / 21.2 / 34.8 | 0.26 / 1.42 / 2.42 | 7 / 13 / 67 | -2.6 / 14.8 / 23.0 |
| 01-08 | 6.3 / 14.0 / 24.6 | 12.9 / 25.1 / 38.0 | 0.35 / 1.61 / 2.84 | 1 / 8 / 37 | -2.4 / 15.6 / 24.6 |
| 01-09 | 2.5 / 9.5 / 28.3 | 3.6 / 14.8 / 39.3 | 0.46 / 1.80 / 3.17 | 1 / 10 / 68 | -0.4 / 17.7 / 25.8 |

Jan 7 cells near the fire areas (day-ahead forecast): Palisades gust 23.7 m/s, VPD 1.95 kPa, RH 10 %; Eaton gust 33.0 m/s, VPD 1.06 kPa, RH 16 %.

## Detections joined to the grid (confidence n and h, vegetation type only)

| date | cells with a detection | detections | max FRP MW | dropped outside grid (cell-days) | median gust in those cells m/s | median VPD kPa |
|---|---|---|---|---|---|---|
| 01-07 | 18 | 130 | 404 | 0 | 23.7 | 1.95 |
| 01-08 | 229 | 2954 | 767 | 1 | 31.3 | 2.03 |
| 01-09 | 130 | 1198 | 418 | 1 | 17.0 | 2.29 |

- Whole month: 622 cell-days, 611 inside the grid.
- Fuel in fire cells: mostly 145 (shrub) and 91 (urban, i.e. structures or mixed cells).

## Fosberg fire weather index (hourly forecast, highest value of each local day)

Median over squares that later showed fire, against all squares with vegetation, and the share of each at 50 or more:

| date | fire squares | all vegetated | fire squares at 50+ | all at 50+ |
|---|---|---|---|---|
| 01-07 | 74.1 | 65.8 | 1.00 | 0.84 |
| 01-08 | 98.6 | 85.5 | 1.00 | 1.00 |
| 01-09 | 66.7 | 64.4 | 0.79 | 0.83 |

The index was high nearly everywhere, so it hardly separates the squares that burned. Description only, not skill.

## Limits
- Three days of one extreme event: no model, no skill claim.
- Detections are not ignitions; cells with fire on D-1 should be separated from new fire before training.
- Weather was not compared with station observations.

# Results: fire spread against VIIRS, January 2025

`python -m firerisk.backtest`: 20 runs per test, new ground only. Overlap = shared area / combined area.

| Test | Hours | New ground seen, ha | Model burned, ha | Model overlap | Ring overlap | Model found | Of model, right |
|---|---|---|---|---|---|---|---|
| Palisades 1 | 13.2 | 9,340 | 1,562 | 0.17 | 0.13 | 17 % | 100 % |
| Palisades 2 | 11.3 | 304 | 3,311 | 0.06 | 0.05 | 70 % | 6 % |
| Palisades 3 | 12.8 | 415 | 4,952 | 0.08 | 0.08 | 94 % | 8 % |
| Palisades 4 | 10.9 | 527 | 4,890 | 0.10 | 0.09 | 92 % | 10 % |
| Eaton 1 | 10.4 | 1,729 | 1,790 | 0.22 | 0.21 | 37 % | 36 % |
| Eaton 2 | 13.7 | 430 | 4,440 | 0.09 | 0.10 | 97 % | 9 % |
| Eaton 3 | 10.9 | 986 | 3,308 | 0.22 | 0.16 | 78 % | 23 % |

- Weak: average overlap 0.13 against 0.12 for a plain ring; better in five tests, slightly worse in two (Palisades 3, Eaton 2). Seven windows from two fires are not independent.
- During the wind-driven first night it burned about a sixth of the ground seen. No embers, no burning buildings and smooth 3 km wind are likely reasons; none was tested.
- Later it burned far too much. Nobody fights the fire in this model, which is a likely reason; not tested.
- 35 % of the missed ground in Palisades 1, and 66 % in Eaton 1, is fuel code 91 (urban), which cannot burn here. This is the gap town fire models are made for.

# Results: trained models, 75 days of 2025

Rebuild, in this order: `firerisk.hrrr_compact --stratified-2025` (transfers about 15 GB), then `firerisk.wui`, `firerisk.features`, `firerisk.train`, `firerisk.ranking`.
824,625 square-days, 478 newly burning. Predictions are for dates the model did not train on (four blocks of dates).

| Score, newly burning squares | In riskiest 5% of the year | Ranking within small days (47) | Ranking within big days (6) |
|---|---|---|---|
| Fosberg index, untouched | 58 % | 0.39 | 0.70 |
| Fire seen here in the last 30 days | 15 % | 0.72 | 0.50 |
| Logistic regression | 9 % | 0.74 | 0.54 |
| LightGBM | 15 % | 0.80 | 0.56 |
| Blend of the three | 14 % | 0.81 | 0.54 |

- Ranking is the chance that a burning square scores above another square on the same day; 0.5 is a coin toss.
- The first version of this table compared the models with an index refitted in every fold. That spoiled its order across days (0.4 % in the top 5 %) and made the models look better than it.
- Leaving one period out gives the same answer: refitted index 0.0062 average precision, LightGBM 0.0028, blend 0.0037.
- The 75 days include every 2025 day with five or more burning squares, plus the days around them. The base rate is therefore higher than in a normal year, and the stated chances do not carry over.
- Two days (January 8 and 22) hold 56 % of the newly burning squares. Blocks are not forward in time: a model may train on later dates.
- The blend is a fixed mix. No calibration step is fitted.

# Results: fire spread with Hughes added

`python -m firerisk.spread_diagnostics`. Nine windows, three fires. Mean overlap 0.106 against 0.092 for the ring; better in 6 of 9.

- Hughes: overlap below 0.01 in both windows. Little new ground was seen (30 and 40 ha) and the model burned over 7,400 ha each time.
- Ground within 5 km of the starting fire, 4.2 % of which burned: where 99.6 % of runs burned it, 12 % burned; where almost none did, 2.8 % did.
- Missed ground means burned but reached by fewer than half the runs. City share: Palisades 1 27 %, Eaton 1 59 %. The table above counts ground reached by under 10 % of runs, so its shares differ (35 % and 66 %).
