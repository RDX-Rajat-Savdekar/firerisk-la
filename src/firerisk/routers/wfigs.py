"""Official NIFC WFIGS LA County fire perimeters router."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

RAW_WFIGS = Path(__file__).resolve().parents[3] / "data" / "raw" / "wfigs" / "la_county_perimeters.geojson"


def make_wfigs_router(perimeters_path: Path = RAW_WFIGS) -> APIRouter:
    r = APIRouter(prefix="/wfigs", tags=["WFIGS Perimeters"])
    _cache: dict = {}

    def _load() -> dict:
        if "geojson" not in _cache:
            if not perimeters_path.is_file():
                raise HTTPException(status_code=404, detail="WFIGS perimeters GeoJSON not downloaded")
            _cache["geojson"] = json.loads(perimeters_path.read_text(encoding="utf-8"))
        return _cache["geojson"]

    @r.get("/perimeters", summary="Official NIFC WFIGS LA County fire perimeters (GeoJSON)")
    def perimeters(min_acres: float = Query(500.0, ge=0.0)):
        data = _load()
        feats = [
            f for f in data.get("features", [])
            if (f.get("properties", {}).get("poly_GISAcres") or 0.0) >= min_acres
        ]
        return {
            "type": "FeatureCollection",
            "source": "NIFC WFIGS Interagency Perimeters",
            "count": len(feats),
            "features": feats,
        }

    return r
