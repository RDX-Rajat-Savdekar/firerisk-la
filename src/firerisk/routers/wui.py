"""Wildland-Urban Interface (WUI) & SWUIFT-concept urban-gap router."""
from __future__ import annotations

import numpy as np
from fastapi import APIRouter, HTTPException

from firerisk.storage import StorageBackend


def make_wui_router(storage: StorageBackend) -> APIRouter:
    r = APIRouter(prefix="/wui", tags=["WUI & Interface"])

    @r.get("/summary", summary="County-wide 30 m WUI classification and proxy caveats")
    def summary():
        if not storage.exists("wui_cells.parquet"):
            raise HTTPException(status_code=404, detail="wui_cells.parquet not built yet (run python -m firerisk.wui)")
        df = storage.read_parquet("wui_cells.parquet")
        return {
            "n_cells": int(len(df)),
            "total_30m_pixels": int(df["n_pixels_30m"].sum()),
            "class_counts": df["wui_class"].value_counts().to_dict(),
            "mean_wui_edge_density_km_km2": round(float(df["wui_edge_density_km_km2"].mean()), 3),
            "max_wui_edge_density_km_km2": round(float(df["wui_edge_density_km_km2"].max()), 3),
            "median_dist_to_burnable_urban_m": round(
                float(df.loc[df["wui_class"] == "urban_core", "dist_to_burnable_m"].median()), 1
            ) if (df["wui_class"] == "urban_core").any() else None,
            "proxy_note": (
                "Derived from LANDFIRE LF2024 FBFM40 code 91 (urban/developed), NOT parcel-level "
                "building footprints, roof materials, or defensible space. Highlights where surface "
                "wildland models (Rothermel) halt and structure-to-structure models (e.g. SWUIFT) are needed."
            ),
        }

    @r.get("/cells", summary="Per-cell WUI metrics keyed by cell_id for map overlay")
    def cells(variable: str = "wui_class"):
        allowed = {"wui_class", "frac_urban_91", "wui_edge_density_km_km2", "dist_to_burnable_m", "fuel_entropy"}
        if variable not in allowed:
            raise HTTPException(status_code=400, detail=f"variable must be one of {sorted(allowed)}")
        if not storage.exists("wui_cells.parquet"):
            raise HTTPException(status_code=404, detail="wui_cells.parquet not built yet")
        df = storage.read_parquet("wui_cells.parquet")
        values = {}
        for cid, v in zip(df["cell_id"].astype(int), df[variable]):
            if isinstance(v, (float, np.floating)) and np.isnan(v):
                values[str(cid)] = None
            elif isinstance(v, (float, np.floating)):
                values[str(cid)] = round(float(v), 4)
            else:
                values[str(cid)] = str(v)
        return {"variable": variable, "n_cells": len(values), "values": values}

    @r.get("/urban-gap", summary="Share of missed fire ground in fuel 91 (urban) across backtest windows")
    def urban_gap():
        if not storage.exists("artifacts/spread_diagnostics.json"):
            raise HTTPException(status_code=404, detail="spread_diagnostics.json not built yet")
        d = storage.read_json("artifacts/spread_diagnostics.json")
        return {
            "n_windows": d["n_windows"],
            "windows": [
                {
                    "window": w["window"],
                    "seen_ha": w["seen_ha"],
                    "model_ha": w["model_ha"],
                    "urban_gap": w["urban_gap"],
                }
                for w in d["windows"]
            ],
            "note": "Rothermel surface fire treats fuel code 91 (urban) as unburnable. House-to-house spotting/radiation models are required beyond this boundary.",
        }

    return r
