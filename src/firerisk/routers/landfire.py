"""LANDFIRE & Terrain microservice router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from firerisk.storage import StorageBackend

router = APIRouter(prefix="/landfire", tags=["LANDFIRE & Terrain"])


def make_landfire_router(storage: StorageBackend, tables) -> APIRouter:
    r = APIRouter(prefix="/landfire", tags=["LANDFIRE & Terrain"])

    @r.get("/summary", summary="LANDFIRE fuel and topography metadata & county stats")
    def summary():
        sc = tables.static
        fm = sc["fuel_model_mode"].dropna().astype(int)
        top_fuels = fm.value_counts().head(8).to_dict()
        return {
            "products": {
                "fuels_and_canopy": "LF2024_FBFM40 / LF2024_CC (30 m native, disturbance cutoff FY2024: 2024-09-30)",
                "topography": "LF2020_Elev / LF2020_SlpD / LF2020_Asp (30 m native)",
            },
            "vintage_guard": "Valid for target_date >= 2025-01-01; leaks pre-2025 burn scars.",
            "n_cells": int(len(sc)),
            "elev_range_m": [round(float(sc["elev_mean_m"].min()), 1), round(float(sc["elev_mean_m"].max()), 1)],
            "slope_range_deg": [round(float(sc["slope_mean_deg"].min()), 1), round(float(sc["slope_mean_deg"].max()), 1)],
            "canopy_mean_pct": round(float(sc["canopy_cover_mean"].mean()), 2),
            "urban_91_cells": int((fm == 91).sum()),
            "burnable_cells": int((fm >= 100).sum()),
            "top_fuel_modes": {str(k): int(v) for k, v in top_fuels.items()},
        }

    @r.get("/cell/{cell_id}", summary="Static fuel & terrain profile for one 1 km cell")
    def cell_landfire(cell_id: int):
        sc = tables.static
        row = sc[sc["cell_id"] == cell_id]
        if row.empty:
            raise HTTPException(status_code=404, detail=f"Unknown cell_id {cell_id}")
        rec = row.iloc[0].to_dict()
        out = {k: (None if rec[k] != rec[k] else rec[k]) for k in rec}
        if storage.exists("wui_cells.parquet"):
            w = storage.read_parquet("wui_cells.parquet")
            wr = w[w["cell_id"] == cell_id]
            if not wr.empty:
                wrec = wr.iloc[0].to_dict()
                out["subcell_30m"] = {
                    "frac_urban_91": round(float(wrec["frac_urban_91"]), 4),
                    "frac_burnable": round(float(wrec["frac_burnable"]), 4),
                    "frac_shrub": round(float(wrec["frac_shrub"]), 4),
                    "frac_grass": round(float(wrec["frac_grass"]), 4),
                    "frac_grass_shrub": round(float(wrec["frac_grass_shrub"]), 4),
                    "frac_timber": round(float(wrec["frac_timber"]), 4),
                    "fuel_entropy": round(float(wrec["fuel_entropy"]), 4),
                }
        return out

    return r
