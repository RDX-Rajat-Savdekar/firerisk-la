"""Out-of-fold ML fire probability predictions router."""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from firerisk.storage import StorageBackend


def make_predictions_router(storage: StorageBackend) -> APIRouter:
    r = APIRouter(prefix="/predictions", tags=["ML Predictions"])
    _cache: dict = {}

    def _load():
        if "df" not in _cache:
            if not storage.exists("artifacts/predictions_oof.parquet"):
                raise HTTPException(status_code=404, detail="predictions_oof.parquet not built yet (run python -m firerisk.train)")
            _cache["df"] = storage.read_parquet("artifacts/predictions_oof.parquet")
        return _cache["df"]

    @r.get("/models", summary="Available OOF models, targets, and scored dates")
    def models():
        df = _load()
        dates = sorted(df["target_date"].astype(str).unique().tolist())
        return {
            "targets": sorted(df["target"].unique().tolist()),
            "models": ["ensemble", "lightgbm", "logreg", "fosberg"],
            "n_dates": len(dates),
            "dates": dates,
            "note": "All probabilities are strictly out-of-fold (chronological block CV with 2-day embargo).",
        }

    @r.get("/map", summary="Out-of-fold probability map values for one target, model, and date")
    def pred_map(
        date: str = Query(..., description="ISO date YYYY-MM-DD"),
        target: str = Query("y_new_ignition"),
        model: str = Query("ensemble"),
    ):
        col_map = {"ensemble": "p_ensemble", "lightgbm": "p_lightgbm", "logreg": "p_logreg", "fosberg": "p_fosberg"}
        if model not in col_map:
            raise HTTPException(status_code=400, detail=f"model must be one of {sorted(col_map)}")
        df = _load()
        sub = df[(df["target"] == target) & (df["target_date"].astype(str) == date)]
        if sub.empty:
            raise HTTPException(status_code=404, detail=f"No OOF predictions for target={target}, date={date}")
        col = col_map[model]
        values = {str(int(c)): round(float(p), 5) for c, p in zip(sub["cell_id"], sub[col])}
        observed = [int(c) for c, y in zip(sub["cell_id"], sub["y_true"]) if int(y) == 1]
        return {
            "date": date,
            "target": target,
            "model": model,
            "n_cells": len(values),
            "n_observed_positive": len(observed),
            "observed_cells": observed,
            "max_prob": round(float(sub[col].max()), 5),
            "mean_prob": round(float(sub[col].mean()), 6),
            "values": values,
            "caveat": "Out-of-fold day-ahead probabilities from chronological CV; not for operational life-safety decisions.",
        }

    return r
