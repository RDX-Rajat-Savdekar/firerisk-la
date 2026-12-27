# Shared brief (all agents read this first)

**Question:** for each 1 km grid cell in Los Angeles County, how likely is a VIIRS fire detection tomorrow?

## Working rules (from the owner's other sessions)
- Use existing libraries and official tools before writing your own. Check what is installed first.
- A quirk: look up the standard fix after at most two failed attempts.
- Verify with numbers; report failures plainly. Report in <= 8 lines.
- Do NOT download datasets, sign up for keys, commit or push. Unit tests use small synthetic data built in the test.
  Reading documentation pages is fine. Installing Python packages with uv is fine.
- Touch only the files you were assigned.

## Project contract
- Python 3.13 via `uv`; package `src/firerisk/`; tests in `tests/` (pytest). Dependencies are already in pyproject.toml.
- Grid: EPSG:3310, 1000 m, origin snapped to multiples of 1000. `firerisk.grid` owns it:
  `build_grid(boundary) -> GeoDataFrame[cell_id:int64, row, col, geometry]`, `cell_id_for(x, y)`.
- Time: store UTC; `local_date` = date in America/Los_Angeles.
- Raw inputs stay unmodified in `data/raw/<source>/`; each has a sidecar `<name>.meta.json` (url, fetched_at_utc, sha256).
  Use `firerisk.provenance.save_raw(source, name, content: bytes, url) -> Path` (rerun-safe).
- Tables are Parquet in `data/processed/`:
  - `detections_daily`: cell_id, local_date, n_detections, max_frp
  - `weather_daily`: cell_id, target_date, issued_utc, tmax_c, rh_min, wind_max_ms, gust_max_ms, vpd_max_kpa
  - `static_cells`: cell_id, fuel_model_mode, canopy_cover_mean, elev_mean_m, slope_mean_deg, northness, eastness
- No leakage: weather for target_date D must come from a forecast issued on D-1.
- `DECISIONS.md`: append one short entry per real choice: choice, alternatives, reason, what would change it,
  and `status: proposed` (the owner confirms or changes it).
