"""Provenance, freshness, storage backend, and data-contract metadata router."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter

from firerisk.storage import StorageBackend

RAW_DIR = Path(__file__).resolve().parents[3] / "data" / "raw"


def make_metadata_router(storage: StorageBackend, tables) -> APIRouter:
    r = APIRouter(prefix="/metadata", tags=["Provenance & Health"])

    @r.get("/provenance", summary="Raw source provenance audit, vintage guards, and coverage stats")
    def provenance_summary():
        sources = {}
        if RAW_DIR.is_dir():
            for sub in sorted(RAW_DIR.iterdir()):
                if not sub.is_dir():
                    continue
                sidecars = list(sub.glob("*.meta.json"))
                sources[sub.name] = {
                    "n_sidecars": len(sidecars),
                    "total_mb": round(sum(f.stat().st_size for f in sub.rglob("*") if f.is_file()) / 1e6, 2),
                }

        cov = tables.coverage
        streams = cov["stream"].value_counts().to_dict() if "stream" in cov.columns else {}
        complete_days = int(cov.groupby("local_date")["complete"].all().sum()) if "complete" in cov.columns else 0

        feat_manifest = storage.read_json("features_manifest.json") if storage.exists("features_manifest.json") else None
        return {
            "storage_backend": storage.backend_name,
            "raw_sources": sources,
            "firms_coverage": {
                "complete_local_days": complete_days,
                "stream_rows": {str(k): int(v) for k, v in streams.items()},
                "sp_only_enforced_for_ml": True,
            },
            "vintage_guards": {
                "fuels": "LF2024_FBFM40 (disturbances through 2024-09-30; valid >= 2025-01-01)",
                "topography": "LF2020 (30 m native)",
                "weather": "HRRRv4 18Z D-1 (leads 13..37, strict issued_utc < target_date)",
                "labels": "FIRMS VIIRS SP only (type == 0 vegetation fire; NRT excluded from training)",
            },
            "features_manifest": (
                {k: v for k, v in feat_manifest.items() if k != "columns"} if feat_manifest else None
            ),
            "licences": {
                "pyretechnics": "EPL 2.0 + Commons Clause (non-commercial showcase only)",
                "basemap": "MapLibre GL (BSD), OpenFreeMap / OpenStreetMap (ODbL)",
            },
        }

    return r
