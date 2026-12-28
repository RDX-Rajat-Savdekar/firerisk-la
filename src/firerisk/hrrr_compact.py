"""Compact LA-County HRRR day-ahead forecast fetcher & hourly partition builder.

For each local target day D, pulls the 18 UTC cycle of D-1 (leads 13..37, DST-aware) via Herbie
byte-range subsetting, extracts only the LA County HRRR grid points (1,320 mapped points + margin)
to Zstd Parquet in ``data/processed/hrrr_hourly/date=YYYY-MM-DD.parquet``, writes a JSON provenance
manifest in ``data/raw/hrrr_manifests/``, and discards the temp full-CONUS GRIB2.

Existing full-CONUS raw GRIB2 files in ``data/raw/hrrr/`` are NEVER modified and are imported
locally first without re-downloading.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

from firerisk.grid import CRS, build_grid, read_county
from firerisk.hourly import rotate
from firerisk.hrrr import (
    FIELDS,
    MAX_MAP_DIST_M,
    PROCESSED,
    RAW,
    SEARCH,
    aggregate,
    map_cells,
    read_fields,
    select_run,
    vpd_kpa,
)

HOURLY_DIR = PROCESSED / "hrrr_hourly"
POINTS_PATH = PROCESSED / "hrrr_points.parquet"
MANIFEST_DIR = RAW / "hrrr_manifests"
BOUNDARY_DEFAULT = RAW / "boundary" / "cb_2024_us_county_500k.zip"
WEATHER_DAILY_PATH = PROCESSED / "weather_daily.parquet"


def _load_grid(boundary: Path = BOUNDARY_DEFAULT):
    grid = build_grid(read_county(boundary))
    cent = grid.geometry.centroid
    return grid, cent.x.to_numpy(), cent.y.to_numpy()


def _extract_point_table(grib_path: Path, valid_utc: datetime, cell_x: np.ndarray, cell_y: np.ndarray) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict]:
    """Read one GRIB2 file and return hourly values for the unique LA County HRRR points."""
    arrays, lats, lons = read_fields(grib_path)
    tf = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    # HRRR longitudes are 0..360; wrap to -180..180 for pyproj consistency
    lons_w = (lons + 180.0) % 360.0 - 180.0

    # Crop a 2D box around LA County so rotate() has clean 2D axes
    inside = (lons_w > -119.2) & (lons_w < -117.3) & (lats > 32.5) & (lats < 35.1)
    r_in, c_in = np.where(inside)
    r0, r1 = max(0, r_in.min() - 2), min(lats.shape[0], r_in.max() + 3)
    c0, c1 = max(0, c_in.min() - 2), min(lats.shape[1], c_in.max() + 3)
    sub_lat = lats[r0:r1, c0:c1]
    sub_lon = lons_w[r0:r1, c0:c1]
    sub_x, sub_y = tf.transform(sub_lon, sub_lat)
    east2d, north2d = rotate(arrays["u10"][r0:r1, c0:c1].astype(np.float64),
                             arrays["v10"][r0:r1, c0:c1].astype(np.float64),
                             sub_x, sub_y)

    mapped_flat = map_cells(cell_x, cell_y, sub_x.ravel(), sub_y.ravel(), max_dist=MAX_MAP_DIST_M)
    uniq_flat = np.unique(mapped_flat)
    rr, cc = np.unravel_index(uniq_flat, sub_lat.shape)

    temp_c = arrays["t2m"][r0:r1, c0:c1][rr, cc].astype(np.float32) - np.float32(273.15)
    rh = np.clip(arrays["r2"][r0:r1, c0:c1][rr, cc].astype(np.float32), 0.0, 100.0)
    gust = arrays["gust"][r0:r1, c0:c1][rr, cc].astype(np.float32)
    e_east = east2d[rr, cc].astype(np.float32)
    e_north = north2d[rr, cc].astype(np.float32)
    vpd = vpd_kpa(temp_c.astype(np.float64), rh.astype(np.float64)).astype(np.float32)

    df = pd.DataFrame({
        "point_flat": uniq_flat.astype(np.int32),
        "temp_c": temp_c,
        "rh": rh,
        "wind_east_ms": e_east,
        "wind_north_ms": e_north,
        "gust_ms": gust,
        "vpd_kpa": vpd,
        "valid_utc": pd.Timestamp(valid_utc),
    })
    return df, uniq_flat.astype(np.int32), sub_lon[rr, cc].astype(np.float32), sub_lat[rr, cc].astype(np.float32), mapped_flat, {
        "valid_utc": valid_utc.isoformat(),
    }


def _save_points_if_missing(uniq_flat: np.ndarray, lon: np.ndarray, lat: np.ndarray, grid_cell_ids: np.ndarray, mapped_flat: np.ndarray) -> None:
    if POINTS_PATH.is_file():
        return
    tf = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    x3310, y3310 = tf.transform(lon.astype(np.float64), lat.astype(np.float64))
    point_id_map = {int(f): i for i, f in enumerate(uniq_flat)}
    pts = pd.DataFrame({
        "point_id": np.arange(len(uniq_flat), dtype=np.int16),
        "point_flat": uniq_flat.astype(np.int32),
        "lon": lon.astype(np.float32),
        "lat": lat.astype(np.float32),
        "x_3310": x3310.astype(np.float32),
        "y_3310": y3310.astype(np.float32),
    })
    cell_map = pd.DataFrame({
        "cell_id": grid_cell_ids.astype(np.int64),
        "point_id": np.array([point_id_map[int(f)] for f in mapped_flat], dtype=np.int16),
    })
    POINTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    pts.to_parquet(POINTS_PATH, index=False)
    cell_map.to_parquet(PROCESSED / "cell_hrrr_point.parquet", index=False)


def _write_day_partition(day: date, issued: datetime, dfs: list[pd.DataFrame], uniq_flat: np.ndarray, manifest: dict) -> Path:
    point_id_map = {int(f): i for i, f in enumerate(uniq_flat)}
    full = pd.concat(dfs, ignore_index=True)
    full["point_id"] = full["point_flat"].map(point_id_map).astype(np.int16)
    full["issued_utc"] = pd.Timestamp(issued)
    full["target_date"] = day.isoformat()
    full = full.drop(columns=["point_flat"])
    HOURLY_DIR.mkdir(parents=True, exist_ok=True)
    out = HOURLY_DIR / f"date={day.isoformat()}.parquet"
    tmp = out.with_suffix(".parquet.tmp")
    full.to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(out)

    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    mpath = MANIFEST_DIR / f"hrrr_{day.isoformat()}.meta.json"
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out


def import_local_raw(day: date, cell_x: np.ndarray, cell_y: np.ndarray, cell_ids: np.ndarray) -> Path | None:
    """If raw GRIB2 files already exist in data/raw/hrrr/ for target day, convert locally with 0 download."""
    issued, leads = select_run(day)
    raw_dir = RAW / "hrrr"
    stem = issued.strftime("hrrr_%Y%m%d_t%Hz")
    paths = [raw_dir / f"{stem}_f{lead:02d}.grib2" for lead in leads]
    if not all(p.is_file() for p in paths):
        return None
    dfs = []
    hashes = []
    uniq_flat = None
    for p, lead in zip(paths, leads):
        valid_utc = issued + timedelta(hours=lead)
        df, uf, lon, lat, mapped_flat, meta = _extract_point_table(p, valid_utc, cell_x, cell_y)
        dfs.append(df)
        uniq_flat = uf
        hashes.append({"lead": lead, "file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()[:16]})
        _save_points_if_missing(uf, lon, lat, cell_ids, mapped_flat)
    manifest = {
        "target_date": day.isoformat(),
        "issued_utc": issued.isoformat(),
        "source": "local_raw_grib2",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_hours": len(dfs),
        "n_points": int(len(uniq_flat)),
        "leads": leads,
        "files": hashes,
    }
    return _write_day_partition(day, issued, dfs, uniq_flat, manifest)


def _fetch_one_lead(issued: datetime, lead: int, cell_x: np.ndarray, cell_y: np.ndarray) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict]:
    from herbie import Herbie

    with tempfile.TemporaryDirectory() as tmp:
        h = Herbie(issued.replace(tzinfo=None), model="hrrr", product="sfc", fxx=lead, save_dir=tmp, verbose=False)
        path = h.download(SEARCH, verbose=False)
        raw_bytes = Path(path).read_bytes()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        src_url = str(getattr(h, "grib", ""))
        valid_utc = issued + timedelta(hours=lead)
        df, uf, lon, lat, mapped_flat, meta = _extract_point_table(Path(path), valid_utc, cell_x, cell_y)
        return df, uf, lon, lat, mapped_flat, {
            "lead": lead,
            "url": src_url,
            "grib_bytes": len(raw_bytes),
            "sha256": sha,
            "valid_utc": meta["valid_utc"],
        }


def fetch_day(day: date, cell_x: np.ndarray, cell_y: np.ndarray, cell_ids: np.ndarray, workers: int = 6, force: bool = False) -> tuple[str, Path]:
    out = HOURLY_DIR / f"date={day.isoformat()}.parquet"
    if out.is_file() and not force:
        return "cached", out
    local = import_local_raw(day, cell_x, cell_y, cell_ids)
    if local is not None and not force:
        return "local_raw", local

    issued, leads = select_run(day)
    dfs = []
    lead_meta = []
    uniq_flat = None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_fetch_one_lead, issued, lead, cell_x, cell_y): lead for lead in leads}
        for fut in as_completed(futs):
            df, uf, lon, lat, mapped_flat, meta = fut.result()
            dfs.append(df)
            lead_meta.append(meta)
            uniq_flat = uf
            _save_points_if_missing(uf, lon, lat, cell_ids, mapped_flat)

    lead_meta.sort(key=lambda m: m["lead"])
    manifest = {
        "target_date": day.isoformat(),
        "issued_utc": issued.isoformat(),
        "source": "herbie_hrrr_sfc_cropped",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_hours": len(dfs),
        "n_points": int(len(uniq_flat)),
        "total_transfer_bytes": sum(m["grib_bytes"] for m in lead_meta),
        "leads": lead_meta,
    }
    return "fetched", _write_day_partition(day, issued, dfs, uniq_flat, manifest)


def rebuild_weather_daily() -> Path:
    """Rebuild data/processed/weather_daily.parquet from all compact hrrr_hourly partitions."""
    parts = sorted(HOURLY_DIR.glob("date=*.parquet"))
    if not parts:
        raise FileNotFoundError(f"No partitions in {HOURLY_DIR}")
    cell_map = pd.read_parquet(PROCESSED / "cell_hrrr_point.parquet")
    daily_frames = []
    for p in parts:
        df = pd.read_parquet(p)
        # Aggregate per point_id first (only 1,320 rows!), then join to 10,995 cells — super fast!
        ws = np.hypot(df["wind_east_ms"], df["wind_north_ms"])
        df = df.assign(wind_ms=ws)
        g = df.groupby("point_id", as_index=False).agg(
            tmax_c=("temp_c", "max"),
            rh_min=("rh", "min"),
            wind_max_ms=("wind_ms", "max"),
            gust_max_ms=("gust_ms", "max"),
            vpd_max_kpa=("vpd_kpa", "max"),
        )
        m = cell_map.merge(g, on="point_id", how="left").drop(columns=["point_id"])
        m["target_date"] = pd.Timestamp(df["target_date"].iloc[0]).date()
        m["issued_utc"] = df["issued_utc"].iloc[0]
        daily_frames.append(m[["cell_id", "target_date", "issued_utc", "tmax_c", "rh_min", "wind_max_ms", "gust_max_ms", "vpd_max_kpa"]])
    out = pd.concat(daily_frames, ignore_index=True).sort_values(["target_date", "cell_id"]).reset_index(drop=True)
    tmp = WEATHER_DAILY_PATH.with_suffix(".parquet.tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(WEATHER_DAILY_PATH)
    return WEATHER_DAILY_PATH


def stratified_2025_dates(n_control: int = 30) -> list[date]:
    """Select all major fire-event days + lead-ins + evenly spaced quiet control days across 2025."""
    det = pd.read_parquet(PROCESSED / "detections_daily.parquet")
    grid_ids = set(pd.read_parquet(PROCESSED / "static_cells.parquet")["cell_id"])
    det = det[det["cell_id"].isin(grid_ids)]
    by_day = det.groupby("local_date")["cell_id"].count()
    # Event days: any day with >= 5 in-grid detections, plus 1-day lead-in & 1-day tail
    selected: set[date] = set()
    for d, cnt in by_day.items():
        dd = date.fromisoformat(str(d))
        if dd.year == 2025 and cnt >= 5:
            for offset in (-1, 0, 1):
                cand = dd + timedelta(days=offset)
                if cand.year == 2025:
                    selected.add(cand)
    # Add classic Jan 2025 outbreak days explicitly
    for day_i in range(6, 13):
        selected.add(date(2025, 1, day_i))
    # Evenly spaced control days across all 12 months (2-3 per month)
    all_2025 = [date(2025, 1, 1) + timedelta(days=i) for i in range(365)]
    step = max(1, len(all_2025) // n_control)
    for d in all_2025[::step]:
        selected.add(d)
    return sorted(selected)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dates", nargs="*", help="Explicit ISO dates YYYY-MM-DD")
    ap.add_argument("--stratified-2025", action="store_true", help="Fetch stratified 2025 fire+control benchmark")
    ap.add_argument("--n-control", type=int, default=30)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if args.stratified_2025:
        days = stratified_2025_dates(args.n_control)
    elif args.dates:
        days = sorted(date.fromisoformat(s) for s in args.dates)
    else:
        ap.error("Provide --stratified-2025 or --dates")

    if args.dry_run:
        print(f"Target days ({len(days)}): {days[0]} .. {days[-1]}")
        print(f"Dates: {[d.isoformat() for d in days]}")
        print(f"Estimated compact Parquet on disk: ~{len(days) * 1.1:.0f} MB (transfer ~{len(days) * 0.21:.1f} GB via Herbie)")
        return

    grid, cx, cy = _load_grid()
    cids = grid["cell_id"].to_numpy()
    for i, d in enumerate(days, 1):
        try:
            status, path = fetch_day(d, cx, cy, cids, workers=args.workers, force=args.force)
            sz_kb = path.stat().st_size / 1024
            print(f"[{i:02d}/{len(days)}] {d} -> {status} ({sz_kb:.0f} KB)", flush=True)
        except Exception as e:
            print(f"[{i:02d}/{len(days)}] {d} -> ERROR: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    daily = rebuild_weather_daily()
    print(f"Rebuilt {daily} ({daily.stat().st_size/1024/1024:.2f} MB)")


if __name__ == "__main__":
    main()
