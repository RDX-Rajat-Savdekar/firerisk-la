"""Satellite retirement drill: what breaks when Suomi NPP VIIRS goes dark?

Suomi NPP VIIRS stopped producing new active-fire data on 2 November 2026 (NOAA NESDIS update 4).
This drill replays the real 2025 LA County FIRMS SP archive under three constellations:
  1. all_3: S-NPP + NOAA-20 + NOAA-21 (2025 historical baseline)
  2. no_snpp: NOAA-20 + NOAA-21 only (post-Nov 2026 operational reality)
  3. noaa21_only: single-satellite fallback

Writes ``data/processed/artifacts/snpp_drill.json``.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from firerisk import firms

PROCESSED = Path(__file__).resolve().parents[2] / "data" / "processed"
OUT_PATH = PROCESSED / "artifacts" / "snpp_drill.json"

# West, south, east, north + approximate ignition UTC
EVENTS = {
    "palisades": ((-118.75, 33.98, -118.45, 34.17), "2025-01-07 18:30", "2025-01-16 00:00"),
    "eaton": ((-118.20, 34.13, -117.98, 34.28), "2025-01-08 02:18", "2025-01-16 00:00"),
    "hughes": ((-118.68, 34.48, -118.45, 34.68), "2025-01-22 18:30", "2025-01-26 00:00"),
}

CONSTELLATIONS = {
    "all_3": ("SNPP", "NOAA20", "NOAA21"),
    "no_snpp": ("NOAA20", "NOAA21"),
    "noaa21_only": ("NOAA21",),
}


def _norm_sat(val: str) -> str:
    s = str(val).upper().replace("-", "").replace("_", "")
    if "20" in s or "N20" in s:
        return "NOAA20"
    if "21" in s or "N21" in s:
        return "NOAA21"
    return "SNPP"


def _event_stats(df: pd.DataFrame, began: pd.Timestamp) -> dict:
    if df.empty:
        return {"n_detections": 0, "n_passes": 0, "first_seen_utc": None, "delay_vs_all_min": None, "max_gap_hours": None}
    ts = sorted(df["t"].unique())
    gaps = [(b - a).total_seconds() / 3600.0 for a, b in zip(ts[:-1], ts[1:])]
    return {
        "n_detections": int(len(df)),
        "n_passes": int(len(ts)),
        "first_seen_utc": pd.Timestamp(ts[0]).isoformat(),
        "minutes_after_start": round(float((pd.Timestamp(ts[0]) - began).total_seconds() / 60.0), 1),
        "max_gap_hours": round(float(max(gaps)), 2) if gaps else 0.0,
    }


def run_drill() -> dict:
    df, _ = firms.load_raw()
    df = df[(df["type"] == 0) & df["confidence"].isin(["n", "h"])].copy()
    df["t"] = pd.to_datetime(
        df["acq_date"] + " " + df["acq_time"].astype(int).astype(str).str.zfill(4),
        format="%Y-%m-%d %H%M",
        utc=True,
    )
    df["sat_norm"] = df["satellite"].map(_norm_sat) if "satellite" in df.columns else "SNPP"
    # Restrict to 2025
    df = df[(df["t"] >= "2025-01-01") & (df["t"] < "2026-01-01")]

    sat_counts = df["sat_norm"].value_counts().to_dict()
    events_out = {}
    for name, ((w, s, e, n), start_s, end_s) in EVENTS.items():
        began = pd.Timestamp(start_s, tz="UTC")
        ended = pd.Timestamp(end_s, tz="UTC")
        sub = df[df["longitude"].between(w, e) & df["latitude"].between(s, n) & (df["t"] >= began) & (df["t"] <= ended)]
        stats = {}
        base_first = None
        base_n = None
        for cname, sats in CONSTELLATIONS.items():
            csub = sub[sub["sat_norm"].isin(sats)]
            st = _event_stats(csub, began)
            if cname == "all_3":
                base_first = pd.Timestamp(st["first_seen_utc"]) if st["first_seen_utc"] else None
                base_n = st["n_detections"]
                st["delay_vs_all_min"] = 0.0
                st["pct_detections_kept"] = 100.0
            else:
                cur_first = pd.Timestamp(st["first_seen_utc"]) if st["first_seen_utc"] else None
                st["delay_vs_all_min"] = (
                    round(float((cur_first - base_first).total_seconds() / 60.0), 1)
                    if (cur_first and base_first)
                    else None
                )
                st["pct_detections_kept"] = round(100.0 * st["n_detections"] / base_n, 1) if base_n else 0.0
            stats[cname] = st
        events_out[name] = stats

    total_2025 = int(len(df))
    no_snpp_2025 = int(df["sat_norm"].isin(["NOAA20", "NOAA21"]).sum())
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "context": "Suomi NPP VIIRS ceased new data on 2026-11-02 (NOAA NESDIS update 4). Replay of 2025 LA County SP archive.",
        "full_year_2025": {
            "total_detections": total_2025,
            "by_satellite": {str(k): int(v) for k, v in sat_counts.items()},
            "no_snpp_detections": no_snpp_2025,
            "pct_lost_without_snpp": round(100.0 * (total_2025 - no_snpp_2025) / max(1, total_2025), 1),
        },
        "events": events_out,
    }


def main() -> None:
    d = run_drill()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    print(json.dumps(d["full_year_2025"], indent=2))
    for ev, stats in d["events"].items():
        a, b = stats["all_3"], stats["no_snpp"]
        print(f"  {ev:10s}: all_3={a['n_detections']} dets (max gap {a['max_gap_hours']}h) -> no_snpp={b['n_detections']} ({b['pct_detections_kept']}%, delay +{b['delay_vs_all_min']}m, max gap {b['max_gap_hours']}h)")
    print(f"Wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
