"""Compare HRRR day-ahead wind forecasts against 2025 LA County ASOS surface station observations.

Tests the published HRRR bias (Seto et al. 2025, Weather & Forecasting): HRRR overpredicts light
winds and underpredicts strong downslope / Santa Ana winds.
Writes ``data/processed/artifacts/asos_wind_bias.json``.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

from firerisk.grid import CRS

ROOT = Path(__file__).resolve().parents[2]
ASOS_PATH = ROOT / "data" / "raw" / "asos" / "la_asos_2025.csv"
PROCESSED = ROOT / "data" / "processed"
OUT_PATH = PROCESSED / "artifacts" / "asos_wind_bias.json"

# Official ASOS station coordinates (WGS84 lon, lat) & terrain regime
STATIONS = {
    "LAX": (-118.4081, 33.9382, "coastal"),
    "SMO": (-118.4513, 34.0158, "coastal"),
    "HHR": (-118.3352, 33.9228, "basin"),
    "TOA": (-118.3396, 33.8034, "coastal"),
    "LGB": (-118.1516, 33.8177, "basin"),
    "BUR": (-118.3587, 34.2007, "valley_lee"),
    "VNY": (-118.4899, 34.2098, "valley_lee"),
    "WHP": (-118.4134, 34.2593, "canyon_foothill"),
    "POC": (-117.7819, 34.0917, "foothill"),
    "PMD": (-118.0846, 34.6294, "high_desert"),
    "WJF": (-118.2186, 34.7411, "high_desert"),
}


def compute_asos_bias() -> dict:
    if not ASOS_PATH.is_file():
        raise FileNotFoundError(f"Missing ASOS CSV: {ASOS_PATH}")
    pts_path = PROCESSED / "hrrr_points.parquet"
    hourly_dir = PROCESSED / "hrrr_hourly"
    if not pts_path.is_file() or not hourly_dir.is_dir():
        raise FileNotFoundError("Missing compact HRRR hourly tables; run firerisk.hrrr_compact first.")

    pts = pd.read_parquet(pts_path)
    tf = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    tree = shapely.STRtree(shapely.points(pts["x_3310"].to_numpy(), pts["y_3310"].to_numpy()))

    stn_rows = []
    for code, (lon, lat, regime) in STATIONS.items():
        sx, sy = tf.transform(lon, lat)
        idx = int(tree.nearest(shapely.points(sx, sy)))
        stn_rows.append({"station": code, "lon": lon, "lat": lat, "regime": regime, "point_id": int(pts.iloc[idx]["point_id"])})
    stn_df = pd.DataFrame(stn_rows)

    obs = pd.read_csv(ASOS_PATH, na_values=["M", "T", ""])
    obs = obs[obs["station"].isin(STATIONS)].copy()
    obs["valid_utc"] = pd.to_datetime(obs["valid"], utc=True)
    obs["hour_utc"] = obs["valid_utc"].dt.round("h")
    obs["obs_wind_ms"] = pd.to_numeric(obs["sknt"], errors="coerce") * 0.514444
    obs["obs_gust_ms"] = pd.to_numeric(obs["gust"], errors="coerce") * 0.514444
    obs_h = obs.groupby(["station", "hour_utc"], as_index=False).agg(
        obs_wind_ms=("obs_wind_ms", "mean"),
        obs_gust_ms=("obs_gust_ms", "max"),
    )

    parts = sorted(hourly_dir.glob("date=*.parquet"))
    pids = set(stn_df["point_id"].tolist())
    hrrr_list = []
    for p in parts:
        d = pd.read_parquet(p, columns=["valid_utc", "point_id", "wind_east_ms", "wind_north_ms", "gust_ms"])
        d = d[d["point_id"].isin(pids)].copy()
        d["hrrr_wind_ms"] = np.hypot(d["wind_east_ms"], d["wind_north_ms"])
        d["hour_utc"] = pd.to_datetime(d["valid_utc"], utc=True)
        hrrr_list.append(d[["hour_utc", "point_id", "hrrr_wind_ms", "gust_ms"]].rename(columns={"gust_ms": "hrrr_gust_ms"}))
    hrrr_df = pd.concat(hrrr_list, ignore_index=True)

    m = obs_h.merge(stn_df, on="station", how="inner").merge(hrrr_df, on=["point_id", "hour_utc"], how="inner")
    m = m.dropna(subset=["obs_wind_ms", "hrrr_wind_ms"])
    m["err_wind"] = m["hrrr_wind_ms"] - m["obs_wind_ms"]

    # Stratify by observed wind regime (light <3 m/s, mod 3-8 m/s, strong >=8 m/s)
    regimes = []
    for label, lo, hi in [("light (<3 m/s)", 0.0, 3.0), ("moderate (3-8 m/s)", 3.0, 8.0), ("strong (>=8 m/s)", 8.0, 100.0)]:
        sub = m[(m["obs_wind_ms"] >= lo) & (m["obs_wind_ms"] < hi)]
        if len(sub) == 0:
            continue
        regimes.append({
            "regime": label,
            "n_obs": int(len(sub)),
            "bias_ms": round(float(sub["err_wind"].mean()), 2),
            "mae_ms": round(float(sub["err_wind"].abs().mean()), 2),
            "obs_mean_ms": round(float(sub["obs_wind_ms"].mean()), 2),
            "hrrr_mean_ms": round(float(sub["hrrr_wind_ms"].mean()), 2),
        })

    by_station = []
    for code, grp in m.groupby("station"):
        by_station.append({
            "station": code,
            "regime": STATIONS[code][2],
            "n_obs": int(len(grp)),
            "bias_ms": round(float(grp["err_wind"].mean()), 2),
            "mae_ms": round(float(grp["err_wind"].abs().mean()), 2),
            "p95_obs_ms": round(float(grp["obs_wind_ms"].quantile(0.95)), 2),
            "p95_hrrr_ms": round(float(grp["hrrr_wind_ms"].quantile(0.95)), 2),
        })

    # Sample scatter points (max 400 evenly spaced for crisp SVG)
    scat = m.sample(n=min(400, len(m)), random_state=42) if len(m) > 0 else m
    scatter = [
        {"obs": round(float(r.obs_wind_ms), 2), "hrrr": round(float(r.hrrr_wind_ms), 2), "stn": r.station}
        for r in scat.itertuples()
    ]

    result = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_days_matched": len(parts),
        "n_pairs": int(len(m)),
        "overall_bias_ms": round(float(m["err_wind"].mean()), 2) if len(m) else None,
        "overall_mae_ms": round(float(m["err_wind"].abs().mean()), 2) if len(m) else None,
        "overall_rmse_ms": round(float(np.sqrt(np.mean(m["err_wind"] ** 2))), 2) if len(m) else None,
        "by_wind_speed": regimes,
        "by_station": sorted(by_station, key=lambda x: abs(x["bias_ms"]), reverse=True),
        "scatter": scatter,
        "note": "Compares nearest 3 km HRRR day-ahead 18Z D-1 forecast to hourly-averaged IEM CA_ASOS 10 m wind.",
    }
    return result


def main() -> None:
    d = compute_asos_bias()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    print(f"Matched {d['n_pairs']} station-hours across {d['n_days_matched']} days")
    print(f"Overall bias={d['overall_bias_ms']} m/s, MAE={d['overall_mae_ms']} m/s, RMSE={d['overall_rmse_ms']} m/s")
    for r in d["by_wind_speed"]:
        print(" ", r)


if __name__ == "__main__":
    main()
