"""Physics spread reliability, calibration, speed ratio, and WUI urban-gap diagnostics.

Reads existing ``data/processed/spread/*.npz`` + ``scores.csv``, ``LF2024_FBFM40_LAclip.tif``,
and optional ``data/raw/wfigs/la_county_perimeters.geojson``.
Writes ``data/processed/artifacts/spread_diagnostics.json``.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from scipy.ndimage import distance_transform_edt
from sklearn.metrics import brier_score_loss, average_precision_score

PROCESSED = Path(__file__).resolve().parents[2] / "data" / "processed"
SPREAD_DIR = PROCESSED / "spread"
FBFM_PATH = PROCESSED / "landfire" / "LF2024_FBFM40_LAclip.tif"
OUT_PATH = PROCESSED / "artifacts" / "spread_diagnostics.json"

BINS = [0.0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.01]


def _reliability_bins(probs: np.ndarray, obs: np.ndarray, bins: list[float] = BINS) -> list[dict]:
    out = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = (probs >= lo) & (probs < hi)
        n = int(m.sum())
        if n == 0:
            out.append({"bin_lo": lo, "bin_hi": min(hi, 1.0), "n": 0, "mean_pred": None, "obs_rate": None})
        else:
            out.append({
                "bin_lo": lo,
                "bin_hi": min(hi, 1.0),
                "n": n,
                "mean_pred": round(float(probs[m].mean()), 4),
                "obs_rate": round(float(obs[m].mean()), 4),
            })
    return out


def _centroid_angle_err(start: np.ndarray, model_mask: np.ndarray, seen_mask: np.ndarray) -> float | None:
    if start.sum() == 0 or model_mask.sum() == 0 or seen_mask.sum() == 0:
        return None
    sy, sx = np.mean(np.argwhere(start), axis=0)
    my, mx = np.mean(np.argwhere(model_mask), axis=0)
    oy, ox = np.mean(np.argwhere(seen_mask), axis=0)
    vm = np.array([mx - sx, -(my - sy)])
    vo = np.array([ox - sx, -(oy - sy)])
    nm, no = np.linalg.norm(vm), np.linalg.norm(vo)
    if nm < 1e-6 or no < 1e-6:
        return None
    cos_a = float(np.clip(np.dot(vm, vo) / (nm * no), -1.0, 1.0))
    return round(float(np.degrees(np.arccos(cos_a))), 1)


def compute_diagnostics(spread_dir: Path = SPREAD_DIR, fbfm_path: Path = FBFM_PATH) -> dict:
    scores_path = spread_dir / "scores.csv"
    if not scores_path.is_file():
        raise FileNotFoundError(f"Missing spread scores: {scores_path}")
    scores = pd.read_csv(scores_path)

    union_p, union_y = [], []
    aoi_p, aoi_y = [], []
    windows = []

    with rasterio.open(fbfm_path) as src:
        fbfm_full = src.read(1)
        px_x = abs(src.transform.a)
        px_y = abs(src.transform.e)
        full_transform = src.transform

    for row in scores.to_dict(orient="records"):
        wname = row["window"]
        npz_path = spread_dir / f"{wname}.npz"
        if not npz_path.is_file():
            continue
        z = np.load(npz_path)
        chance = z["chance"].astype(np.float64)
        start = z["start"].astype(bool)
        seen = z["seen"].astype(bool)

        # Match fuel sub-window using stored x0/y0 (EPSG:5070 origin of the saved .npz)
        if "x0" in z and "y0" in z:
            x0, y0 = float(z["x0"]), float(z["y0"])
            c0 = int(round((x0 - full_transform.c) / full_transform.a))
            # y0 in Landscape is the south edge (bottom); top row is y0 + h * pixel
            top_y = y0 + chance.shape[0] * px_y
            r0 = int(round((top_y - full_transform.f) / full_transform.e))
        elif "transform" in z:
            wt = rasterio.Affine(*z["transform"][:6])
            c0 = int(round((wt.c - full_transform.c) / full_transform.a))
            r0 = int(round((wt.f - full_transform.f) / full_transform.e))
        elif "window" in z:
            r0, c0 = int(z["window"][0]), int(z["window"][1])
        else:
            r0 = c0 = 0
        h, w = chance.shape
        fuel = fbfm_full[r0 : r0 + h, c0 : c0 + w] if (0 <= r0 and r0 + h <= fbfm_full.shape[0] and 0 <= c0 and c0 + w <= fbfm_full.shape[1]) else None

        # Union candidate set: ~start & ((chance > 0) | seen)
        u_mask = ~start & ((chance > 0) | seen)
        up = chance[u_mask]
        uy = seen[u_mask].astype(np.float64)
        union_p.append(up)
        union_y.append(uy)
        brier_u = float(brier_score_loss(uy, up)) if len(uy) > 0 else None

        # Unbiased fixed 5 km AOI buffer around start perimeter
        dist_start_m = distance_transform_edt(~start, sampling=(px_y, px_x))
        a_mask = ~start & (dist_start_m <= 5000.0)
        ap = chance[a_mask]
        ay = seen[a_mask].astype(np.float64)
        aoi_p.append(ap)
        aoi_y.append(ay)
        brier_a = float(brier_score_loss(ay, ap)) if len(ay) > 0 else None
        ap_score_a = float(average_precision_score(ay, ap)) if len(ay) > 0 and ay.sum() > 0 else None

        # Area / speed ratio
        seen_ha = float((seen & ~start).sum() * px_x * px_y / 1e4)  # new ground only, on both sides of the ratio
        model_ha = float(((chance >= 0.5) & ~start).sum() * px_x * px_y / 1e4)
        area_ratio = round(model_ha / seen_ha, 2) if seen_ha > 0 else None
        speed_ratio = round(float(np.sqrt(area_ratio)), 2) if area_ratio is not None and area_ratio >= 0 else None

        # Centroid direction error
        dir_err = _centroid_angle_err(start, (chance >= 0.5) & ~start, seen & ~start)

        # WUI urban gap breakdown on missed ground (seen & ~start & chance < 0.5)
        missed = seen & ~start & (chance < 0.5)
        n_missed = int(missed.sum())
        gap = {"missed_px": n_missed, "urban_91_pct": None, "other_unburn_pct": None, "burnable_near_wui_pct": None, "burnable_wildland_pct": None}
        if fuel is not None and n_missed > 0:
            mf = fuel[missed]
            urb_m = (mf == 91)
            oth_m = (mf > 0) & (mf < 100) & (mf != 91)
            dist_urb = distance_transform_edt(fuel != 91, sampling=(px_y, px_x))[missed]
            burn_near = (mf >= 100) & (dist_urb <= 300.0)
            burn_far = (mf >= 100) & (dist_urb > 300.0)
            gap = {
                "missed_px": n_missed,
                "urban_91_pct": round(100.0 * float(urb_m.mean()), 1),
                "other_unburn_pct": round(100.0 * float(oth_m.mean()), 1),
                "burnable_near_wui_pct": round(100.0 * float(burn_near.mean()), 1),
                "burnable_wildland_pct": round(100.0 * float(burn_far.mean()), 1),
            }

        windows.append({
            "window": wname,
            "hours": float(row.get("hours", 0)),
            "seen_ha": round(seen_ha, 1),
            "model_ha": round(model_ha, 1),
            "model_iou": round(float(row.get("overlap", row.get("model_overlap", 0))), 3),
            "ring_iou": round(float(row.get("ring", row.get("ring_overlap", 0))), 3),
            "iou_delta": round(float(row.get("overlap", row.get("model_overlap", 0))) - float(row.get("ring", row.get("ring_overlap", 0))), 3),
            "area_ratio": area_ratio,
            "speed_ratio": speed_ratio,
            "direction_err_deg": dir_err,
            "brier_union": round(brier_u, 4) if brier_u is not None else None,
            "brier_aoi_5km": round(brier_a, 4) if brier_a is not None else None,
            "pr_auc_aoi_5km": round(ap_score_a, 4) if ap_score_a is not None else None,
            "urban_gap": gap,
        })

    up_all = np.concatenate(union_p)
    uy_all = np.concatenate(union_y)
    ap_all = np.concatenate(aoi_p)
    ay_all = np.concatenate(aoi_y)

    # Check if we beat the ring
    n_better = sum(1 for w in windows if w["iou_delta"] > 0)
    mean_model_iou = float(np.mean([w["model_iou"] for w in windows])) if windows else 0.0
    mean_ring_iou = float(np.mean([w["ring_iou"] for w in windows])) if windows else 0.0

    # Summary note on pooled calibration
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "n_windows": len(windows),
        "n_fires": len({w["window"].split("-")[0] for w in windows}),
        "summary": {
            "mean_model_iou": round(mean_model_iou, 3),
            "mean_ring_iou": round(mean_ring_iou, 3),
            "windows_beating_ring": n_better,
            "pooled_brier_union": round(float(brier_score_loss(uy_all, up_all)), 4),
            "pooled_brier_aoi_5km": round(float(brier_score_loss(ay_all, ap_all)), 4),
            "pooled_pr_auc_aoi_5km": round(float(average_precision_score(ay_all, ap_all)), 4),
            "aoi_5km_base_rate": round(float(ay_all.mean()), 4),
            "union_n_pixels": int(len(uy_all)),
            "aoi_5km_n_pixels": int(len(ay_all)),
        },
        "reliability": {
            "union": _reliability_bins(up_all, uy_all),
            "aoi_5km": _reliability_bins(ap_all, ay_all),
        },
        "windows": windows,
        "caveats": [
            "Ensemble share is the fraction of 20 perturbed Rothermel runs, NOT a calibrated probability.",
            f"Only {len({w['window'].split('-')[0] for w in windows})} fires and {len(windows)} windows: insufficient to claim operational skill or calibrate cross-fire transfer.",
            "Surface fire only: no ember spotting, no structure-to-structure (WUI) burning, no firefighting suppression.",
            "The 'union' table leaves out ground that no run reached and that did not burn, so its lowest bin is misleading. Use 'aoi_5km'.",
            "Do NOT compare new-ground IoU with published total-area IoU (~0.79) that counts already-burned ground.",
        ],
    }


def main() -> None:
    d = compute_diagnostics()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(d, indent=2), encoding="utf-8")
    print(json.dumps(d["summary"], indent=2))
    print("\nReliability (union candidate pixels):")
    for b in d["reliability"]["union"]:
        print(f"  [{b['bin_lo']:.1f}, {b['bin_hi']:.1f}): n={b['n']:6d}  pred={b['mean_pred']}  obs={b['obs_rate']}")
    print(f"\nWrote {OUT_PATH}")


if __name__ == "__main__":
    main()
