"""Does the trained model rank squares better than something simple? Reads the held-out predictions, trains nothing.

Two different questions, because one number hides the answer:
- across all days: are the riskiest square-days of the year near the top? (which day, and where)
- within one day: on a given day, are the squares that burned ranked above the rest? (only where)

The raw Fosberg index is ranked as it is. In ``train.py`` it is refitted to a chance in every fold, which puts
the folds on different scales and spoils its order across days.

Writes ``data/processed/artifacts/ranking_check.json``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

PROCESSED = Path(__file__).resolve().parents[2] / "data" / "processed"
OUT_PATH = PROCESSED / "artifacts" / "ranking_check.json"
BIG_DAY = 10  # squares
SCORES = {"ffwi_max": "Fosberg index, untouched", "fire_days_last_30d": "Fire seen here in the last 30 days",
          "p_logreg": "Logistic regression", "p_lightgbm": "LightGBM", "p_ensemble": "Blend of three models"}


def top_share(y: np.ndarray, score: np.ndarray, frac: float = 0.05) -> float:
    """Share of the positives inside the top ``frac`` of rows. Ties are shared out evenly, not by row order."""
    k = max(1, int(round(len(y) * frac)))
    cut = np.partition(score, -k)[-k]
    above, tied = score > cut, score == cut
    return float((y[above].sum() + y[tied].sum() * (k - above.sum()) / tied.sum()) / y.sum())


def rank_one(df: pd.DataFrame, score: str, big_day: int = BIG_DAY) -> dict:
    y, s = df["y_true"].to_numpy(), df[score].to_numpy(dtype=float)
    small, big = [], []
    for _, day in df.groupby("target_date"):
        n = int(day["y_true"].sum())
        if 0 < n < len(day):
            (big if n >= big_day else small).append(roc_auc_score(day["y_true"], day[score]))
    mean = lambda v: round(float(np.mean(v)), 3) if v else None
    return {"top_5pct_all_days": round(top_share(y, s), 3), "pr_auc_all_days": round(float(average_precision_score(y, s)), 4),
            "within_day_auc_small_days": mean(small), "within_day_auc_big_days": mean(big),
            "n_small_days": len(small), "n_big_days": len(big)}


def main() -> None:
    preds = pd.read_parquet(PROCESSED / "artifacts" / "predictions_oof.parquet")
    feats = pd.read_parquet(PROCESSED / "features_daily.parquet", columns=["cell_id", "target_date", "ffwi_max", "fire_days_last_30d"])
    out = {"big_day_squares": BIG_DAY, "targets": {}}
    for target, part in preds.groupby("target"):
        df = part.merge(feats, on=["cell_id", "target_date"], validate="one_to_one")
        by_day = df.groupby("target_date")["y_true"].sum().sort_values(ascending=False)
        out["targets"][target] = {
            "positives": int(by_day.sum()), "top_2_days_share": round(float(by_day.head(2).sum() / by_day.sum()), 2),
            "scores": {s: {"label": label, **rank_one(df, s)} for s, label in SCORES.items()}}
    OUT_PATH.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
