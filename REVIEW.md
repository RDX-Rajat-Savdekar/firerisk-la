# Code and data review (2026-12-26)

Tests: 39 pass, 1 strict xfail (finding 1). No downloads, no model, no commits.

## Findings

| # | Severity | Finding | State |
|---|---|---|---|
| 1 | High | **The label changes meaning at the SP to NRT switch.** NRT files have no `type`, so static and offshore sources count as fire (`src/firerisk/firms.py:135`). On January 2025 data, the same rows without `type` give **905** in-grid cell-days instead of **611** (+48%). Type 2 (static) alone covers 306 cell-days in 32 cells; type 3 (offshore) 26 in 24 cells. | **Open**, xfail in `tests/test_firms.py` |
| 2 | Low | Re-fetching content A, B, then A again left B winning, because the unchanged file kept its old `fetched_at_utc` (`src/firerisk/provenance.py:29`). | Fixed |
| 3 | Low | The LANDFIRE coverage check used the county outline, not the grid cells, so edge cells could be averaged from part of their area without an error (`src/firerisk/static.py:89`). | Fixed |
| 4 | Low | An interrupted mosaic left a half-written `.tif` that the next run reused (`src/firerisk/landfire.py:72`). | Fixed |

Each of 2-4 had a failing test before the fix. None affected the current tables: `static_cells` rebuilds identically, and detections and weather rebuild identically from raw.

**Finding 1, what to decide.** Options: (a) train and evaluate on SP days only (`coverage_daily.stream == "SP"`); (b) mask NRT detections at locations SP has flagged type 2, built only from years before the training cut-off, or it leaks; (c) use an independent list of industrial sites. DECISIONS.md mentions the caveat but not its size. Live predictions will be scored against NRT, so this has to be settled before modelling.

## Checked on the real data, no bug found
- HRRR: every GRIB message has the expected run (18 UTC D-1) and valid time; each target day covers local hours 00-23.
- FIRMS: coverage is complete for all 31 local days, all SP. All raw sha256 values match their sidecars.
- Grid: weather and static cell ids equal the grid's 10,995 ids; no cell falls outside the FIRMS request box (the east margin is only about 25 m).
- Units: slope is in degrees (file / recomputed = 0.97); elevation is in metres; no gust is below the sustained wind by more than 0.5 m/s.
- Aspect is **true north**, which closes the "not verified" item in DECISIONS.md: file minus 5070 grid aspect is -13.41 deg, and the grid azimuth of true north is +13.41 deg.
- RESULTS.md: detection counts, FRP, weather ranges and the Palisades point reproduce. The Eaton values match cells near 34.20 N, 118.07 W, but the point used is not stated, and cells about 1 km away differ (VPD 1.46 against 1.06).

## Limits and traps (not fixed, no test)
- A zero means "no detection", not "no fire": cloud, smoke, gaps between overpasses and outages inside a fetched day are not recorded.
- January detections fall only in local hours 00-02 and 11-14.
- `detections_daily` holds 11 cell-days outside the grid. Left-join from the grid.
- Persistence: 103 of 130 fire cells on 01-09 were already detected on 01-08 (18 of 229 on 01-08).
- S-NPP rows from 2026-11-02 (partial day) would still be counted, although S-NPP is no longer required that day.
- LF2024 leaks for target dates before 2025, and nothing in the code prevents that join. Whether LF2024 was published before January 2025 was not checked.

## 15 likely questions

1. **Why 1 km cells in EPSG:3310?** Equal-area metres for California, so cells are comparable. 1 km is finer than the weather (3 km), so it adds no weather detail. `src/firerisk/grid.py:6`
2. **Why keep cells that only partly touch the county?** So no county land is dropped. Edge cells include some neighbouring land, and I do not weight them by area. `src/firerisk/grid.py:39`
3. **Why the Los Angeles date and not UTC?** A user's "tomorrow" is local. In the January data the two dates happen to agree for every kept row, so the tests carry the boundary cases. `src/firerisk/firms.py:140`
4. **Why the 18 UTC run of D-1?** It is D-1 in both clocks and its 48 h reach covers all of D. It is 10:00 PST, so any D-1 feature must use only what was known by the time the run is published, which excludes D-1 afternoon detections. `src/firerisk/hrrr.py:34`
5. **Is there weather leakage?** Not in the weather: only forecasts from D-1 are used, and I checked run and valid times in the GRIB files. Publication delay is not modelled. `src/firerisk/hrrr.py:52`
6. **Why does the data start on 2020-12-03?** HRRRv4 is the first version with 48 h runs. This loses the 2018-2020 fire seasons. `src/firerisk/hrrr.py:36`
7. **Why nearest point and not bilinear?** It invents no detail. Neighbouring cells share values and can jump at 3 km edges; I have not compared with stations. `src/firerisk/hrrr.py:81`
8. **Why compute VPD hourly and then take the max?** Tmax and RHmin may occur at different hours, so combining them can overstate VPD. Hourly snapshots can still miss short peaks. `src/firerisk/hrrr.py:77`
9. **Why not rotate U and V?** Only speed is output, and rotation does not change speed. If you add wind direction (Santa Ana), you must rotate. `src/firerisk/hrrr.py:75`
10. **Why drop low confidence and keep only type 0?** Low is often glint or weak anomalies; type removes static sources, but only in SP. See finding 1. `src/firerisk/firms.py:135`
11. **Why sum detections across three satellites?** More overpasses miss fewer fires. Counts are not comparable across years, so the target should be yes/no. `src/firerisk/firms.py:146`
12. **How do you tell zero from missing?** A local day is complete only if every active satellite has both UTC days; others are left out of the detections table. It does not detect cloud or outages. `src/firerisk/firms.py:154`
13. **Is a detection a new fire?** No. It is any active-fire pixel centre in the cell, so ongoing fires dominate. New ignitions need the D-1 cells separated, using only what was known at issue time. `src/firerisk/firms.py:127`
14. **Why LF2024 fuels and LF2020 topography?** LF2025 would include the January 2025 burn scars. LF2024 is still wrong for training on 2021-2024. `src/firerisk/landfire.py:19`
15. **What can you claim from these results?** Only that the pipeline joins correctly on three days of one extreme event. No skill: on 01-09 fire cells had median gust 17.0 m/s against 14.8 county-wide, and many were already burning. `RESULTS.md:35`
