"""Model scorecard, calibration curves, spread diagnostics, and ASOS wind-bias router."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from firerisk.storage import StorageBackend


def make_scorecard_router(storage: StorageBackend) -> APIRouter:
    r = APIRouter(prefix="/scorecard", tags=["Scorecard & Calibration"])

    @r.get("", summary="Full ML leaderboard, calibration bins, PR curves, and leaky-split anti-pattern")
    def get_scorecard():
        if not storage.exists("artifacts/scorecard.json"):
            raise HTTPException(status_code=404, detail="scorecard.json not built yet (run python -m firerisk.train)")
        return storage.read_json("artifacts/scorecard.json")

    @r.get("/ranking", summary="Do the trained models rank squares better than the plain Fosberg index?")
    def get_ranking():
        if not storage.exists("artifacts/ranking_check.json"):
            raise HTTPException(status_code=404, detail="ranking_check.json not built yet (run python -m firerisk.ranking)")
        return storage.read_json("artifacts/ranking_check.json")

    @r.get("/spread", summary="Physics spread ensemble reliability, speed ratio, and WUI urban-gap diagnostics")
    def get_spread_diagnostics():
        if not storage.exists("artifacts/spread_diagnostics.json"):
            raise HTTPException(status_code=404, detail="spread_diagnostics.json not built yet")
        return storage.read_json("artifacts/spread_diagnostics.json")

    @r.get("/wind-bias", summary="HRRR day-ahead forecast vs 2025 LA County ASOS station observations")
    def get_wind_bias():
        if not storage.exists("artifacts/asos_wind_bias.json"):
            raise HTTPException(status_code=404, detail="asos_wind_bias.json not built yet (run python -m firerisk.asos_eval)")
        return storage.read_json("artifacts/asos_wind_bias.json")

    @r.get("/snpp-drill", summary="Satellite retirement drill: 2025 LA fires with S-NPP removed (post-Nov 2026 reality)")
    def get_snpp_drill():
        if not storage.exists("artifacts/snpp_drill.json"):
            raise HTTPException(status_code=404, detail="snpp_drill.json not built yet (run python -m firerisk.snpp_drill)")
        return storage.read_json("artifacts/snpp_drill.json")

    return r
