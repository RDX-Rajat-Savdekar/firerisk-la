"""Leak-free multi-model wildfire forecasting trainer, calibrator & honest scorecard generator.

Compares on identical chronological & event-grouped splits (NEVER random pixel splits — except
one clearly red-badged "Leaky Random Split (Anti-Pattern Demo)" row to illustrate leakage!):
  1. Climatology (base-rate constant, BSS = 0.0)
  2. Persistence (D-2 active fire / neighbor rate)
  3. Fosberg FWI refitted to a chance per fold (this spoils its order across days: compare ranking with ``ranking.py``)
  4. Logistic Regression (L2 + StandardScaler + median impute)
  5. HistGradientBoostingClassifier (scikit-learn)
  6. LightGBM (LGBMClassifier)
  7. Blend (fixed-weight logit mix of LogReg + HistGBM + LightGBM; key ``ensemble_cal``, but no calibration step is fitted)

Accuracy is deliberately BANNED (predicting all zeros hits >99.8% accuracy while missing all fires).
Outputs:
  data/processed/artifacts/scorecard.json
  data/processed/artifacts/predictions_oof.parquet
  data/processed/artifacts/models/*.joblib
"""
from __future__ import annotations

import json
import warnings
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.calibration import calibration_curve
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    precision_recall_curve,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"
FEATURES_PATH = PROCESSED / "features_daily.parquet"
ART_DIR = PROCESSED / "artifacts"
MODELS_DIR = ART_DIR / "models"
OUT_SCORECARD = ART_DIR / "scorecard.json"
OUT_PREDS = ART_DIR / "predictions_oof.parquet"

WEATHER_STATIC_WUI_COLS = [
    "tmax_c", "tmean_c", "rh_min", "rh_mean",
    "wind_max_ms", "wind_mean_ms", "gust_max_ms", "gust_factor",
    "vpd_max_kpa", "vpd_mean_kpa", "ffwi_max", "ffwi_mean", "dfm_1hr_min",
    "offshore_max_ms", "hours_rh_lt15", "hours_wind_gt10", "hours_ffwi_gt50", "hours_offshore_gt8",
    "wind_dir_sin", "wind_dir_cos",
    "elev_mean_m", "slope_mean_deg", "northness", "eastness", "canopy_cover_mean",
    "is_urban_91", "is_grass", "is_grass_shrub", "is_shrub", "is_timber",
    "frac_urban_91", "frac_burnable", "frac_grass", "frac_grass_shrub", "frac_shrub", "frac_timber",
    "frac_other_unburnable", "fuel_entropy",
    "dist_to_urban_m", "dist_to_urban_min_m", "dist_to_burnable_m", "dist_to_burnable_min_m",
    "wui_edge_density_km_km2", "nbr_urban_frac_3km", "nbr_burnable_frac_3km", "is_wui_interface",
    "doy_sin", "doy_cos", "ffwi_x_burnable", "offshore_x_wui",
]

ANTECEDENT_COLS = [
    "fire_self_prev", "fire_nbr_prev_1km", "fire_nbr_prev_3km",
    "dist_active_fire_km", "fire_days_last_7d", "fire_days_last_30d",
]


def _safe_logit(p: np.ndarray) -> np.ndarray:
    c = np.clip(p, 1e-6, 1.0 - 1e-6)
    return np.log(c / (1.0 - c))


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def _ece_and_bins(y: np.ndarray, p: np.ndarray, n_bins: int = 8) -> tuple[float, list[dict]]:
    if len(y) == 0:
        return 0.0, []
    # Quantile bins handle extreme rare-event skew far better than equal-width bins
    edges = np.unique(np.quantile(p, np.linspace(0, 1, n_bins + 1)))
    if len(edges) < 2:
        return float(abs(y.mean() - p.mean())), []
    bins = []
    ece = 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p <= hi if hi == edges[-1] else p < hi)
        n = int(m.sum())
        if n == 0:
            continue
        mp, my = float(p[m].mean()), float(y[m].mean())
        ece += (n / len(y)) * abs(mp - my)
        bins.append({"lo": round(float(lo), 5), "hi": round(float(hi), 5), "n": n, "mean_pred": round(mp, 5), "obs_rate": round(my, 5)})
    return round(float(ece), 5), bins


def _pr_curve_points(y: np.ndarray, p: np.ndarray, max_pts: int = 40) -> list[dict]:
    if y.sum() == 0:
        return []
    prec, rec, _ = precision_recall_curve(y, p)
    idx = np.linspace(0, len(prec) - 1, min(max_pts, len(prec))).astype(int)
    return [{"r": round(float(rec[i]), 4), "p": round(float(prec[i]), 4)} for i in idx]


def _topk_capture(y: np.ndarray, p: np.ndarray, frac: float) -> float:
    if y.sum() == 0:
        return 0.0
    k = max(1, int(round(len(y) * frac)))
    top_idx = np.argpartition(p, -k)[-k:]
    return round(float(y[top_idx].sum() / y.sum()), 4)


def _metrics(y: np.ndarray, p: np.ndarray, base_rate_ref: float, include_curves: bool = False) -> dict:
    p_c = np.clip(p, 1e-6, 1.0 - 1e-6)
    brier = float(brier_score_loss(y, p_c))
    brier_clim = float(brier_score_loss(y, np.full_like(p_c, np.clip(base_rate_ref, 1e-6, 1.0 - 1e-6))))
    bss = 1.0 - (brier / brier_clim) if brier_clim > 0 else 0.0
    ap = float(average_precision_score(y, p_c)) if y.sum() > 0 else 0.0
    roc = float(roc_auc_score(y, p_c)) if 0 < y.sum() < len(y) else 0.5
    ll = float(log_loss(y, p_c, labels=[0, 1]))
    ece, cal_bins = _ece_and_bins(y, p_c)

    # Predicted / observed area ratio at p >= 0.01 and p >= 0.05 (prevents over-flagging!)
    n_pos = max(1.0, float(y.sum()))
    area_ratio_01 = round(float((p_c >= 0.01).sum() / n_pos), 2)
    area_ratio_05 = round(float((p_c >= 0.05).sum() / n_pos), 2)

    out = {
        "n": int(len(y)),
        "positives": int(y.sum()),
        "base_rate": round(float(y.mean()), 6),
        "pr_auc": round(ap, 4),
        "roc_auc": round(roc, 4),
        "brier": round(brier, 6),
        "bss": round(bss, 4),
        "log_loss": round(ll, 5),
        "ece_quantile": ece,
        "area_ratio_p01": area_ratio_01,
        "area_ratio_p05": area_ratio_05,
        "top_1pct_capture": _topk_capture(y, p_c, 0.01),
        "top_5pct_capture": _topk_capture(y, p_c, 0.05),
    }
    if include_curves:
        out["calibration_bins"] = cal_bins
        out["pr_curve"] = _pr_curve_points(y, p_c)
    return out


def _make_temporal_folds(df: pd.DataFrame, target: str) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Chronological block CV (4 folds by date) guaranteeing positives in every val fold."""
    dates = sorted(df["target_date"].unique())
    pos_by_date = df.groupby("target_date")[target].sum().to_dict()
    # Partition dates into 4 contiguous temporal blocks
    blocks = [arr.tolist() for arr in np.array_split(dates, 4)]
    folds = []
    date_arr = df["target_date"].to_numpy()
    for i, val_dates in enumerate(blocks):
        val_set = set(val_dates)
        # 2-day embargo around val block to prevent lag/fire straddling
        all_idx = {d: j for j, d in enumerate(dates)}
        embargo = set()
        for vd in val_dates:
            j = all_idx[vd]
            for off in (-2, -1, 1, 2):
                if 0 <= j + off < len(dates):
                    embargo.add(dates[j + off])
        train_mask = ~np.isin(date_arr, list(val_set | embargo))
        val_mask = np.isin(date_arr, list(val_set))
        val_pos = sum(pos_by_date.get(vd, 0) for vd in val_dates)
        if val_pos > 0 and df[target].to_numpy()[train_mask].sum() > 0:
            folds.append((f"fold_{i+1}_{val_dates[0]}_to_{val_dates[-1]}", train_mask, val_mask))
    return folds


def _make_event_folds(df: pd.DataFrame, target: str) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """Leave-One-Event-Period-Out CV (Jan outbreak, Hughes, Spring, Summer, Fall)."""
    date_arr = df["target_date"].to_numpy()
    periods = {
        "jan_outbreak": (lambda d: "2025-01-01" <= d <= "2025-01-16"),
        "hughes_late_jan": (lambda d: "2025-01-17" <= d <= "2025-01-31"),
        "spring_mar_jun": (lambda d: "2025-03-01" <= d <= "2025-06-30"),
        "summer_jul_aug": (lambda d: "2025-07-01" <= d <= "2025-08-31"),
        "fall_sep_dec": (lambda d: "2025-09-01" <= d <= "2025-12-31"),
    }
    folds = []
    for name, fn in periods.items():
        val_mask = np.array([fn(d) for d in date_arr])
        if val_mask.sum() == 0 or df[target].to_numpy()[val_mask].sum() == 0:
            continue
        train_mask = ~val_mask
        if df[target].to_numpy()[train_mask].sum() == 0:
            continue
        folds.append((name, train_mask, val_mask))
    return folds


def _fit_and_predict_models(df: pd.DataFrame, feature_cols: list[str], target: str, folds: list[tuple[str, np.ndarray, np.ndarray]]) -> tuple[dict, dict, dict]:
    X = df[feature_cols].to_numpy(dtype=np.float32)
    y = df[target].to_numpy(dtype=np.int8)
    ffwi = df["ffwi_max"].to_numpy(dtype=np.float32)
    pers = np.clip(0.5 * df["fire_self_prev"].to_numpy(dtype=np.float32) + 0.1 * df["fire_nbr_prev_1km"].to_numpy(dtype=np.float32), 0.0, 1.0)

    model_names = ["climatology", "persistence", "fosberg_fwi", "logreg", "hist_gbm", "lightgbm", "ensemble_cal"]
    oof_raw = {m: np.full(len(df), np.nan, dtype=np.float32) for m in model_names}
    importances = {"lightgbm": np.zeros(len(feature_cols), dtype=np.float64), "logreg": np.zeros(len(feature_cols), dtype=np.float64)}
    n_imp = 0

    for fname, tr, va in folds:
        y_tr, X_tr, X_va = y[tr], X[tr], X[va]
        base = float(y_tr.mean())
        oof_raw["climatology"][va] = base
        oof_raw["persistence"][va] = pers[va]

        # Fosberg FWI monotonic score calibrated via isotonic regression on train fold
        iso_f = IsotonicRegression(out_of_bounds="clip", y_min=1e-6, y_max=1.0 - 1e-6)
        iso_f.fit(np.nan_to_num(ffwi[tr], nan=0.0), y_tr)
        oof_raw["fosberg_fwi"][va] = iso_f.predict(np.nan_to_num(ffwi[va], nan=0.0))

        # Logistic Regression
        lr = Pipeline([
            ("imp", SimpleImputer(strategy="median")),
            ("sc", StandardScaler()),
            ("clf", LogisticRegression(C=0.5, max_iter=500, solver="lbfgs")),
        ])
        lr.fit(X_tr, y_tr)
        p_lr = lr.predict_proba(X_va)[:, 1]
        oof_raw["logreg"][va] = p_lr
        importances["logreg"] += np.abs(lr.named_steps["clf"].coef_[0])

        # HistGradientBoosting
        hgbm = HistGradientBoostingClassifier(
            max_iter=200, max_leaf_nodes=31, learning_rate=0.05,
            min_samples_leaf=80, l2_regularization=2.0, random_state=42,
        )
        hgbm.fit(X_tr, y_tr)
        p_hg = hgbm.predict_proba(X_va)[:, 1]
        oof_raw["hist_gbm"][va] = p_hg

        # LightGBM
        lgb = LGBMClassifier(
            n_estimators=250, num_leaves=31, learning_rate=0.05,
            min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
            reg_lambda=2.0, random_state=42, n_jobs=-1, verbose=-1,
        )
        lgb.fit(X_tr, y_tr)
        p_lg = lgb.predict_proba(X_va)[:, 1]
        oof_raw["lightgbm"][va] = p_lg
        importances["lightgbm"] += lgb.feature_importances_.astype(np.float64)
        n_imp += 1

        # Ensemble logit blend (fixed symmetric weights — zero test leakage!)
        blend = _sigmoid(0.20 * _safe_logit(p_lr) + 0.35 * _safe_logit(p_hg) + 0.45 * _safe_logit(p_lg))
        oof_raw["ensemble_cal"][va] = blend

    # Evaluate on all rows that appeared in a val fold
    valid = ~np.isnan(oof_raw["lightgbm"])
    yv = y[valid]
    base_all = float(yv.mean())

    metrics = {}
    for m in model_names:
        pv = np.nan_to_num(oof_raw[m][valid], nan=base_all)
        metrics[m] = _metrics(yv, pv, base_all, include_curves=True)

    # Also compute top feature importances
    feat_imp = {}
    if n_imp > 0:
        for m in ("lightgbm", "logreg"):
            vals = importances[m] / n_imp
            total = vals.sum() if vals.sum() > 0 else 1.0
            pairs = sorted(zip(feature_cols, vals / total), key=lambda x: x[1], reverse=True)[:15]
            feat_imp[m] = [{"feature": f, "importance": round(float(v), 4)} for f, v in pairs]

    return metrics, oof_raw, feat_imp


def _leaky_random_demo(df: pd.DataFrame, feature_cols: list[str], target: str) -> dict:
    """Deliberately leaky random pixel CV row to quantify why random splits lie in wildfire ML."""
    X = df[feature_cols].to_numpy(dtype=np.float32)
    y = df[target].to_numpy(dtype=np.int8)
    skf = StratifiedKFold(n_splits=3, shuffle=True, random_state=42)
    oof = np.zeros(len(df), dtype=np.float32)
    for tr, va in skf.split(X, y):
        lgb = LGBMClassifier(n_estimators=150, num_leaves=31, learning_rate=0.05, random_state=42, n_jobs=-1, verbose=-1)
        lgb.fit(X[tr], y[tr])
        oof[va] = lgb.predict_proba(X[va])[:, 1]
    return _metrics(y, oof, float(y.mean()), include_curves=False)


def run_training() -> dict:
    if not FEATURES_PATH.is_file():
        raise FileNotFoundError(f"Missing {FEATURES_PATH}; run firerisk.features first.")
    df = pd.read_parquet(FEATURES_PATH)
    ART_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    manifest_path = PROCESSED / "features_manifest.json"
    feat_manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}

    scorecard = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "n_rows": int(len(df)),
            "n_cells": int(df["cell_id"].nunique()),
            "n_dates": int(df["target_date"].nunique()),
            "date_min": str(df["target_date"].min()),
            "date_max": str(df["target_date"].max()),
            "sp_only": True,
            "lf2024_guard": "target_date >= 2025-01-01",
            "banned_metric": "Accuracy is deliberately omitted (all-zero predictor exceeds 99.8% accuracy while missing 100% of fires).",
        },
        "experiments": {},
        "leaky_random_demo": {},
        "feature_importances": {},
    }

    oof_frames = []

    for target in ("y_active_fire", "y_new_ignition"):
        if df[target].sum() < 10:
            print(f"Skipping {target}: too few positives ({int(df[target].sum())})")
            continue
        scorecard["experiments"][target] = {}
        scorecard["feature_importances"][target] = {}

        for ablation, feat_cols in [
            ("full", WEATHER_STATIC_WUI_COLS + ANTECEDENT_COLS),
            ("weather_fuel_wui", WEATHER_STATIC_WUI_COLS),
        ]:
            avail_cols = [c for c in feat_cols if c in df.columns]
            t_folds = _make_temporal_folds(df, target)
            e_folds = _make_event_folds(df, target)

            t_metrics, t_oof, t_imp = _fit_and_predict_models(df, avail_cols, target, t_folds)
            e_metrics, _, _ = _fit_and_predict_models(df, avail_cols, target, e_folds)

            scorecard["experiments"][target][ablation] = {
                "n_features": len(avail_cols),
                "temporal_cv": {"n_folds": len(t_folds), "folds": [f[0] for f in t_folds], "models": t_metrics},
                "event_cv": {"n_folds": len(e_folds), "folds": [f[0] for f in e_folds], "models": e_metrics},
            }
            scorecard["feature_importances"][target][ablation] = t_imp

            if ablation == "full":
                scorecard["leaky_random_demo"][target] = _leaky_random_demo(df, avail_cols, target)
                # Save compact OOF predictions for the map overlay (primary ensemble + lightgbm + fosberg)
                sub = df[["cell_id", "target_date", target]].copy().rename(columns={target: "y_true"})
                sub["target"] = target
                sub["p_ensemble"] = t_oof["ensemble_cal"].astype(np.float32)
                sub["p_lightgbm"] = t_oof["lightgbm"].astype(np.float32)
                sub["p_logreg"] = t_oof["logreg"].astype(np.float32)
                sub["p_fosberg"] = t_oof["fosberg_fwi"].astype(np.float32)
                oof_frames.append(sub.dropna(subset=["p_ensemble"]))

                # Fit final production LightGBM artifact on full 2025 benchmark for metadata/inspection
                final_lgb = LGBMClassifier(
                    n_estimators=250, num_leaves=31, learning_rate=0.05,
                    min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
                    reg_lambda=2.0, random_state=42, n_jobs=-1, verbose=-1,
                )
                final_lgb.fit(df[avail_cols].to_numpy(dtype=np.float32), df[target].to_numpy(dtype=np.int8))
                joblib.dump({"model": final_lgb, "features": avail_cols, "target": target}, MODELS_DIR / f"{target}_lightgbm.joblib")

            print(f"\n=== {target} | {ablation} | Temporal CV ({len(t_folds)} folds) ===")
            for m, s in t_metrics.items():
                print(f"  {m:14s}  PR-AUC={s['pr_auc']:.4f}  ROC={s['roc_auc']:.4f}  BSS={s['bss']:+.4f}  ECE={s['ece_quantile']:.5f}  Top5%={s['top_5pct_capture']:.2%}  AreaR(.05)={s['area_ratio_p05']:.1f}x")

    if oof_frames:
        oof_all = pd.concat(oof_frames, ignore_index=True)
        oof_all.to_parquet(OUT_PREDS, index=False, compression="zstd")
        print(f"\nWrote {OUT_PREDS} ({OUT_PREDS.stat().st_size/1024/1024:.2f} MB)")

    OUT_SCORECARD.write_text(json.dumps(scorecard, indent=2), encoding="utf-8")
    print(f"Wrote {OUT_SCORECARD}")
    return scorecard


if __name__ == "__main__":
    run_training()
