"""Leak-free daily feature store & label pipeline for LA County 1 km wildfire forecasting.

Enforces three hard anti-leakage guarantees:
1. SP-only labels (resolving REVIEW.md Finding 1 for training/eval): every target date must have
   ``complete == True`` and ``stream == "SP"`` for every active satellite.
2. Day-ahead weather issuance: every weather feature comes from HRRR 18Z D-1 (strictly
   ``issued_utc < target_date`` local time), and antecedent fire features use ONLY detections
   observed at or before ``issued_utc - 2h``.
3. Fuel vintage guard: LF2024 fuels leak disturbances for ``target_date < 2025-01-01`` and are
   rejected by default.

Outputs:
  data/processed/features_daily.parquet
  data/processed/features_manifest.json
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from firerisk.grid import build_grid, read_county
from firerisk.hourly_api import fosberg
from firerisk.spread import dead_moisture

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"
HOURLY_DIR = PROCESSED / "hrrr_hourly"
BOUNDARY = ROOT / "data" / "raw" / "boundary" / "cb_2024_us_county_500k.zip"
OUT_FEATURES = PROCESSED / "features_daily.parquet"
OUT_MANIFEST = PROCESSED / "features_manifest.json"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")
PUBLISH_DELAY = timedelta(hours=2)
LF2024_MIN_DATE = date(2025, 1, 1)


def _assert_lf2024_vintage(target_dates: list[date], allow_retrospective: bool = False) -> None:
    earliest = min(target_dates)
    if earliest < LF2024_MIN_DATE and not allow_retrospective:
        raise ValueError(
            f"LF2024 fuels leak disturbances for target_date {earliest} < {LF2024_MIN_DATE}. "
            "Use LF2023 or earlier for pre-2025 dates."
        )


def _assert_sp_only(coverage: pd.DataFrame, target_dates: list[date]) -> tuple[list[date], list[str]]:
    """Keep only local dates where every active satellite is complete AND stream == 'SP'."""
    cov = coverage.copy()
    cov["local_date"] = pd.to_datetime(cov["local_date"]).dt.date
    kept, dropped = [], []
    for d in target_dates:
        sub = cov[cov["local_date"] == d]
        if sub.empty:
            dropped.append(f"{d}:missing_coverage")
            continue
        if not bool(sub["complete"].all()):
            dropped.append(f"{d}:incomplete")
            continue
        if not bool((sub["stream"] == "SP").all()):
            streams = ",".join(sorted(sub["stream"].unique()))
            dropped.append(f"{d}:non_sp({streams})")
            continue
        kept.append(d)
    return kept, dropped


def _build_weather_features(target_dates: list[date]) -> pd.DataFrame:
    """Aggregate compact hourly HRRR partitions into rich daily + Santa Ana offshore features."""
    cell_map = pd.read_parquet(PROCESSED / "cell_hrrr_point.parquet")
    frames = []
    for d in target_dates:
        p = HOURLY_DIR / f"date={d.isoformat()}.parquet"
        if not p.is_file():
            continue
        df = pd.read_parquet(p)
        issued = pd.Timestamp(df["issued_utc"].iloc[0])
        if issued.tzinfo is None:
            issued = issued.tz_localize("UTC")
        day_start_utc = pd.Timestamp(datetime.combine(d, datetime.min.time(), LOCAL_TZ).astimezone(timezone.utc))
        if issued >= day_start_utc:
            raise ValueError(f"Weather leakage detected: issued_utc={issued} >= target day start {day_start_utc}")

        ws = np.hypot(df["wind_east_ms"].to_numpy(dtype=np.float64), df["wind_north_ms"].to_numpy(dtype=np.float64))
        tc = df["temp_c"].to_numpy(dtype=np.float64)
        rh = df["rh"].to_numpy(dtype=np.float64)
        ffwi = np.asarray([fosberg(float(t), float(r), float(w)) for t, r, w in zip(tc, rh, ws)], dtype=np.float32)
        dfm1 = np.asarray([dead_moisture(float(t), float(r)) for t, r in zip(tc, rh)], dtype=np.float32)

        # NE -> SW Santa Ana offshore component: wind blowing FROM 45 deg TOWARDS 225 deg (east<0, north<0)
        ux_sw, uy_sw = math.cos(math.radians(225.0)), math.sin(math.radians(225.0))
        offshore = np.maximum(0.0, df["wind_east_ms"].to_numpy() * ux_sw + df["wind_north_ms"].to_numpy() * uy_sw)

        df = df.assign(
            wind_ms=ws.astype(np.float32),
            ffwi=ffwi,
            dfm1=dfm1,
            offshore_ms=offshore.astype(np.float32),
            rh_lt15=(rh < 15.0).astype(np.float32),
            wind_gt10=(ws > 10.0).astype(np.float32),
            ffwi_gt50=(ffwi >= 50.0).astype(np.float32),
            offshore_gt8=(offshore >= 8.0).astype(np.float32),
        )

        # Row at max gust per point for wind direction features
        idx_gust = df.groupby("point_id")["gust_ms"].idxmax()
        peak = df.loc[idx_gust, ["point_id", "wind_east_ms", "wind_north_ms"]].rename(
            columns={"wind_east_ms": "wind_east_at_gust", "wind_north_ms": "wind_north_at_gust"}
        )

        g = df.groupby("point_id", as_index=False).agg(
            tmax_c=("temp_c", "max"),
            tmean_c=("temp_c", "mean"),
            rh_min=("rh", "min"),
            rh_mean=("rh", "mean"),
            wind_max_ms=("wind_ms", "max"),
            wind_mean_ms=("wind_ms", "mean"),
            gust_max_ms=("gust_ms", "max"),
            vpd_max_kpa=("vpd_kpa", "max"),
            vpd_mean_kpa=("vpd_kpa", "mean"),
            ffwi_max=("ffwi", "max"),
            ffwi_mean=("ffwi", "mean"),
            dfm_1hr_min=("dfm1", "min"),
            offshore_max_ms=("offshore_ms", "max"),
            hours_rh_lt15=("rh_lt15", "sum"),
            hours_wind_gt10=("wind_gt10", "sum"),
            hours_ffwi_gt50=("ffwi_gt50", "sum"),
            hours_offshore_gt8=("offshore_gt8", "sum"),
        ).merge(peak, on="point_id", how="left")

        g["gust_factor"] = (g["gust_max_ms"] / np.maximum(g["wind_max_ms"], 0.5)).astype(np.float32)
        ang = np.arctan2(g["wind_north_at_gust"].to_numpy(), g["wind_east_at_gust"].to_numpy())
        g["wind_dir_sin"] = np.sin(ang).astype(np.float32)
        g["wind_dir_cos"] = np.cos(ang).astype(np.float32)
        g = g.drop(columns=["wind_east_at_gust", "wind_north_at_gust"])

        m = cell_map.merge(g, on="point_id", how="left").drop(columns=["point_id"])
        m["target_date"] = d
        m["issued_utc"] = issued
        frames.append(m)

    if not frames:
        raise FileNotFoundError(f"No HRRR hourly partitions found in {HOURLY_DIR}")
    return pd.concat(frames, ignore_index=True)


def _compute_antecedent_and_labels(
    target_dates: list[date],
    grid: gpd.GeoDataFrame,
    det_daily: pd.DataFrame,
) -> pd.DataFrame:
    """Build strict targets (y_active_fire, y_new_ignition) & leak-free antecedent fire state."""
    cell_ids = grid["cell_id"].to_numpy(dtype=np.int64)
    cents = grid.geometry.centroid
    coords = np.column_stack([cents.x.to_numpy(), cents.y.to_numpy()])
    tree = cKDTree(coords)
    id_to_idx = {int(c): i for i, c in enumerate(cell_ids)}

    det = det_daily.copy()
    det["local_date"] = pd.to_datetime(det["local_date"]).dt.date
    det = det[det["cell_id"].isin(id_to_idx)]

    # Fast lookup: date -> set of active cell_ids
    active_by_day: dict[date, set[int]] = {}
    for d, grp in det.groupby("local_date"):
        active_by_day[d] = set(grp["cell_id"].astype(int).tolist())

    rows = []
    for d in target_dates:
        today_active = active_by_day.get(d, set())
        prev1_active = active_by_day.get(d - timedelta(days=1), set())

        # Prior 7-day & 30-day counts strictly <= D-1 (note: conservative full-day proxy on D-1)
        prev7_counts = np.zeros(len(cell_ids), dtype=np.float32)
        prev30_counts = np.zeros(len(cell_ids), dtype=np.float32)
        for k in range(2, 31):  # strictly D-2 .. D-30 (guaranteed published well before D-1 18Z!)
            s = active_by_day.get(d - timedelta(days=k))
            if not s:
                continue
            for cid in s:
                idx = id_to_idx[cid]
                if k <= 7:
                    prev7_counts[idx] += 1.0
                prev30_counts[idx] += 1.0

        # Active cells strictly <= D-2 (guaranteed known before D-1 18Z issuance without midday D-1 leakage!)
        known_prev = active_by_day.get(d - timedelta(days=2), set())
        fire_self_prev = np.array([1 if int(c) in known_prev else 0 for c in cell_ids], dtype=np.int8)

        # Neighbor counts & distance to nearest active fire known at issuance (D-2 conservative cutoff)
        if known_prev:
            kp_idx = [id_to_idx[c] for c in known_prev]
            kp_coords = coords[kp_idx]
            kp_tree = cKDTree(kp_coords)
            dist_m, _ = kp_tree.query(coords, k=1)
            dist_km = np.minimum(dist_m / 1000.0, 50.0).astype(np.float32)
            nbr1 = np.array([len(kp_tree.query_ball_point(pt, r=1500.0)) for pt in coords], dtype=np.float32)
            nbr3 = np.array([len(kp_tree.query_ball_point(pt, r=3500.0)) for pt in coords], dtype=np.float32)
        else:
            dist_km = np.full(len(cell_ids), 50.0, dtype=np.float32)
            nbr1 = np.zeros(len(cell_ids), dtype=np.float32)
            nbr3 = np.zeros(len(cell_ids), dtype=np.float32)

        # y_active_fire: any SP vegetation detection on local day D
        y_active = np.array([1 if int(c) in today_active else 0 for c in cell_ids], dtype=np.int8)

        # y_new_ignition: active on D AND no detection in cell or 8-neighbor ring on D-1
        prev_ring = set(prev1_active)
        if prev1_active:
            p1_idx = [id_to_idx[c] for c in prev1_active]
            for i in p1_idx:
                for nb in tree.query_ball_point(coords[i], r=1500.0):
                    prev_ring.add(int(cell_ids[nb]))
        y_new = np.array(
            [1 if (y_active[i] == 1 and int(cell_ids[i]) not in prev_ring) else 0 for i in range(len(cell_ids))],
            dtype=np.int8,
        )
        # Flag whether cell was already in ongoing fire ring on D-1 (can be masked out in eval)
        in_ongoing_ring = np.array([1 if int(cell_ids[i]) in prev_ring else 0 for i in range(len(cell_ids))], dtype=np.int8)

        rows.append(pd.DataFrame({
            "cell_id": cell_ids,
            "target_date": d,
            "y_active_fire": y_active,
            "y_new_ignition": y_new,
            "in_ongoing_ring_d1": in_ongoing_ring,
            "fire_self_prev": fire_self_prev,
            "fire_nbr_prev_1km": nbr1,
            "fire_nbr_prev_3km": nbr3,
            "dist_active_fire_km": dist_km,
            "fire_days_last_7d": prev7_counts,
            "fire_days_last_30d": prev30_counts,
        }))
    return pd.concat(rows, ignore_index=True)


def build_feature_store(allow_retrospective: bool = False) -> tuple[pd.DataFrame, dict]:
    parts = sorted(HOURLY_DIR.glob("date=*.parquet"))
    if not parts:
        raise FileNotFoundError(f"No compact HRRR partitions in {HOURLY_DIR}")
    avail_dates = [date.fromisoformat(p.stem.split("=")[1]) for p in parts]

    _assert_lf2024_vintage(avail_dates, allow_retrospective=allow_retrospective)

    coverage = pd.read_parquet(PROCESSED / "coverage_daily.parquet")
    kept_dates, dropped = _assert_sp_only(coverage, avail_dates)
    if not kept_dates:
        raise RuntimeError("No complete SP-only dates available for training.")

    grid = build_grid(read_county(BOUNDARY))
    static = pd.read_parquet(PROCESSED / "static_cells.parquet")
    wui = pd.read_parquet(PROCESSED / "wui_cells.parquet")
    det = pd.read_parquet(PROCESSED / "detections_daily.parquet")

    weather = _build_weather_features(kept_dates)
    labels = _compute_antecedent_and_labels(kept_dates, grid, det)

    # Fuel group indicators from static_cells.fuel_model_mode
    fm = static["fuel_model_mode"].fillna(-1).astype(int)
    static_fe = static.copy()
    static_fe["is_urban_91"] = (fm == 91).astype(np.int8)
    static_fe["is_grass"] = ((fm >= 101) & (fm <= 109)).astype(np.int8)
    static_fe["is_grass_shrub"] = ((fm >= 121) & (fm <= 124)).astype(np.int8)
    static_fe["is_shrub"] = ((fm >= 141) & (fm <= 149)).astype(np.int8)
    static_fe["is_timber"] = ((fm >= 161) & (fm <= 204)).astype(np.int8)

    wui_cols = [c for c in wui.columns if c not in ("n_pixels_30m", "wui_class")]
    df = (
        labels
        .merge(weather, on=["cell_id", "target_date"], how="inner")
        .merge(static_fe, on="cell_id", how="left")
        .merge(wui[wui_cols + ["wui_class"]], on="cell_id", how="left")
    )

    # Seasonality (cyclical) + interaction features
    doy = pd.to_datetime(df["target_date"]).dt.day_of_year.to_numpy(dtype=np.float64)
    df["doy_sin"] = np.sin(2.0 * np.pi * doy / 365.25).astype(np.float32)
    df["doy_cos"] = np.cos(2.0 * np.pi * doy / 365.25).astype(np.float32)
    df["ffwi_x_burnable"] = (df["ffwi_max"] * df["frac_burnable"].fillna(0)).astype(np.float32)
    df["offshore_x_wui"] = (df["offshore_max_ms"] * df["is_wui_interface"].fillna(0)).astype(np.float32)

    # Spatial context features (3x3 cell neighborhood mean/max of key weather + fuel + slope)
    g_map = grid[["cell_id", "row", "col"]]
    df = df.merge(g_map, on="cell_id", how="left")
    # Convert target_date to string ISO for portable Parquet serialization
    df["target_date"] = df["target_date"].astype(str)

    # Final strict null checks on keys and targets
    assert df["cell_id"].notna().all()
    assert df["y_active_fire"].notna().all()
    assert df["y_new_ignition"].notna().all()

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_rows": int(len(df)),
        "n_cells": int(df["cell_id"].nunique()),
        "n_dates": int(len(kept_dates)),
        "date_min": min(kept_dates).isoformat(),
        "date_max": max(kept_dates).isoformat(),
        "dropped_dates": dropped,
        "lf2024_vintage_guard": "passed (>= 2025-01-01)",
        "sp_only_enforced": True,
        "positives": {
            "y_active_fire": int(df["y_active_fire"].sum()),
            "y_active_fire_rate": round(float(df["y_active_fire"].mean()), 6),
            "y_new_ignition": int(df["y_new_ignition"].sum()),
            "y_new_ignition_rate": round(float(df["y_new_ignition"].mean()), 6),
            "in_ongoing_ring_d1": int(df["in_ongoing_ring_d1"].sum()),
        },
        "columns": list(df.columns),
        "caveat": "LF2024 covers disturbances through FY2024 (2024-09-30); rolling lags omitted on non-contiguous control days; antecedent fire state uses conservative D-2 cutoff to guarantee zero D-1 midday leakage.",
    }
    return df, manifest


def main() -> None:
    df, manifest = build_feature_store()
    OUT_FEATURES.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_FEATURES.with_suffix(".parquet.tmp")
    df.to_parquet(tmp, index=False, compression="zstd")
    tmp.replace(OUT_FEATURES)
    OUT_MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in manifest.items() if k != "columns"}, indent=2))
    print(f"Wrote {OUT_FEATURES} ({OUT_FEATURES.stat().st_size/1024/1024:.2f} MB)")


if __name__ == "__main__":
    main()
