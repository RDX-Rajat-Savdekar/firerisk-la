"""Read-only API over data/processed: inputs, observations, a published weather index and fire spread runs.
There is no trained model and no risk score.

Run: uv run uvicorn --factory firerisk.api:create_app   (map at http://127.0.0.1:8000, docs at /docs)

Every value has a status, so a missing number can never be read as zero:
  ok              a real value; for detections this includes a real 0 (all satellites covered the day)
  missing         value is null and `reason` says why
  not_applicable  value is null because nothing exists to measure (max_frp without a detection)
"""
import json
import re
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

import pandas as pd
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from firerisk.grid import cells_from_ids
from firerisk.hourly_api import router as hourly_router
from firerisk.landfire import SERVICES
from firerisk.routers.landfire import make_landfire_router
from firerisk.routers.metadata import make_metadata_router
from firerisk.routers.predictions import make_predictions_router
from firerisk.routers.scorecard import make_scorecard_router
from firerisk.routers.wfigs import make_wfigs_router
from firerisk.routers.wui import make_wui_router
from firerisk.spread_api import router as spread_router
from firerisk.static import PROCESSED
from firerisk.storage import LocalStorage, storage_from_env

WEB = Path(__file__).with_name("web")
LOCAL_TZ = "America/Los_Angeles"


class Layer(NamedTuple):
    group: str  # weather, detections or static
    unit: str
    label: str
    meaning: str
    landfire: str = ""  # key in landfire.SERVICES


LAYERS = {
    "tmax_c": Layer("weather", "degC", "Highest temperature", "highest hourly 2 m temperature"),
    "rh_min": Layer("weather", "%", "Lowest humidity", "lowest hourly 2 m relative humidity"),
    "wind_max_ms": Layer("weather", "m/s", "Strongest wind", "highest hourly 10 m wind speed"),
    "gust_max_ms": Layer("weather", "m/s", "Strongest gust", "highest hourly surface gust"),
    "vpd_max_kpa": Layer("weather", "kPa", "Air dryness (VPD)", "highest hourly vapour pressure deficit (dryness of the air)"),
    "n_detections": Layer("detections", "count", "Fire detections", "VIIRS fire detections, summed over satellites"),
    "max_frp": Layer("detections", "MW", "Fire strength (FRP)", "strongest fire radiative power among the detections"),
    "fuel_model_mode": Layer("static", "FBFM40 code", "Main fuel", "commonest fuel model; a category, not an amount", "FBFM40"),
    "canopy_cover_mean": Layer("static", "%", "Tree cover", "mean tree canopy cover", "CC"),
    "elev_mean_m": Layer("static", "m", "Elevation", "mean elevation", "Elev"),
    "slope_mean_deg": Layer("static", "deg", "Slope", "mean slope", "SlpD"),
    "northness": Layer("static", "-1..1", "Faces north", "mean cosine of aspect; 1 faces north", "Asp"),
    "eastness": Layer("static", "-1..1", "Faces east", "mean sine of aspect; 1 faces east", "Asp"),
}
LayerName = StrEnum("LayerName", {name: name for name in LAYERS})
SOURCES = {
    "weather": "NOAA HRRR day-ahead forecast, nearest 3 km grid point",
    "detections": "NASA FIRMS VIIRS 375 m active fire",
    "static": "LANDFIRE 30 m rasters, summarised per 1 km cell",
}
KEYS = {
    "static_cells": ["cell_id"],
    "weather_daily": ["cell_id", "target_date"],
    "detections_daily": ["cell_id", "local_date"],
    "coverage_daily": ["local_date", "satellite_id"],
}


class Tables:
    """The four processed tables, read once. Bad or absent tables stop the start-up."""

    def __init__(self, processed: Path):
        found = {}
        for name, key in KEYS.items():
            path = processed / f"{name}.parquet"
            if not path.exists():
                raise RuntimeError(f"{path} not found: build the tables first")
            found[name] = pd.read_parquet(path)
            if found[name].duplicated(key).any():
                raise RuntimeError(f"{name}: more than one row for the same {key}")
        self.static = found["static_cells"].set_index("cell_id")
        self.weather, self.detections = found["weather_daily"], found["detections_daily"]
        self.coverage = found["coverage_daily"]
        issued = pd.to_datetime(self.weather.issued_utc, utc=True).dt.tz_convert(LOCAL_TZ).dt.date
        if (issued >= self.weather.target_date).any():
            raise RuntimeError("weather_daily: a forecast was issued on or after its target date (leakage)")

        cells = cells_from_ids(self.static.index)
        # GeoJSON is always longitude/latitude (RFC 7946); 5 decimals is about 1 m.
        rings = cells.to_crs("EPSG:4326").geometry
        self.rings = [[[round(x, 5), round(y, 5)] for x, y in g.exterior.coords] for g in rings]
        centres = cells.geometry.centroid.to_crs("EPSG:4326")
        self.centres = {i: {"lon": round(p.x, 5), "lat": round(p.y, 5)} for i, p in zip(cells.cell_id, centres)}

    def satellites(self, day: date) -> list[dict]:
        rows = self.coverage[self.coverage.local_date == day]
        return [{"satellite_id": r.satellite_id, "covered": bool(r.covered),
                 "stream": r.stream if isinstance(r.stream, str) else None} for r in rows.itertuples()]

    def provenance(self, group: str, day: date) -> dict:
        """Where a group's numbers for this day come from, and why they are missing if they are."""
        out = {"source": SOURCES[group], "status": "ok", "reason": None}
        if group == "weather":
            issued = self.weather.issued_utc[self.weather.target_date == day]
            out |= {"kind": "forecast", "target_date": day.isoformat(),
                    "issued_utc": issued.iloc[0].isoformat() if len(issued) else None}
            if issued.empty:
                out |= {"status": "missing", "reason": f"no forecast stored for {day}"}
        elif group == "detections":
            satellites = self.satellites(day)
            out |= {"kind": "observation", "local_date": day.isoformat(), "satellites": satellites}
            if not satellites:
                out |= {"status": "missing", "reason": f"satellite data for {day} was not fetched"}
            elif not self.coverage.complete[self.coverage.local_date == day].all():
                gaps = ", ".join(s["satellite_id"] for s in satellites if not s["covered"])
                out |= {"status": "missing", "reason": f"satellite data for {day} is incomplete: {gaps}"}
        else:
            out |= {"kind": "static", "products": {n: SERVICES[l.landfire].split("/")[1]
                                                   for n, l in LAYERS.items() if l.group == "static"}}
        return out

    def values(self, name: str, day: date) -> pd.Series:
        """One layer for every grid cell, in grid order; NaN where there is no number."""
        group = LAYERS[name].group
        if group == "static":
            return self.static[name]
        table, key = (self.weather, "target_date") if group == "weather" else (self.detections, "local_date")
        found = table[table[key] == day].set_index("cell_id")[name].reindex(self.static.index)
        if name == "n_detections" and self.provenance(group, day)["status"] == "ok":
            found = found.fillna(0)  # every satellite covered the day, so no row means none seen
        return found

    def warnings(self, group: str, day: date) -> list[str]:
        out = []
        if group == "detections":
            if any(s["stream"] in ("NRT", "mixed") for s in self.satellites(day)):
                out.append("Near-real-time data has no fire type, so industrial heat sources can be counted as fire.")
            out.append("0 detections means none was seen, not that there was no fire: cloud, smoke and "
                       "the hours between satellite passes hide fires.")
        if group == "static":
            for layer in ("FBFM40", "CC"):
                product = SERVICES[layer].split("/")[1]
                if day.year <= int(re.match(r"LF(\d{4})", product)[1]):
                    out.append(f"{product} may describe land after {day}: do not use it to train on this date.")
        return out


def described(name: str, value, group_status: str) -> dict:
    """A value and its status. The only place where a null gets its meaning."""
    if group_status == "ok" and pd.notna(value):
        whole = name in ("n_detections", "fuel_model_mode")
        return {"value": int(value) if whole else round(float(value), 3), "status": "ok"}
    if group_status == "ok" and name == "max_frp":
        return {"value": None, "status": "not_applicable"}
    return {"value": None, "status": "missing"}


def create_app(processed: Path = PROCESSED) -> FastAPI:
    tables = Tables(processed)
    storage = LocalStorage(processed) if processed != PROCESSED else storage_from_env(processed)
    app = FastAPI(title="firerisk-la", description="Fire weather, fuels, WUI analysis, detections, "
                  "calibrated ML forecasting, and physics spread validation per 1 km cell in Los Angeles County.")
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.get("/health")
    def health() -> dict:
        """The service is up, and which dates it holds."""
        def span(days) -> dict:
            days = sorted(set(days))
            return {"days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None}

        coverage = tables.coverage
        model_name = "ensemble_oof_calibrated" if storage.exists("artifacts/scorecard.json") else None
        return {"status": "ok", "model": model_name, "storage_backend": storage.backend_name,
                "cells": len(tables.static),
                "weather": span(tables.weather.target_date),
                "detections": span(coverage.local_date[coverage.complete.astype(bool)])}

    @app.get("/layers")
    def layers() -> dict:
        """What can be asked for: every layer, and the dates that have complete data."""
        coverage = tables.coverage
        return {"layers": [{"name": n, "label": l.label, "group": l.group, "unit": l.unit, "meaning": l.meaning}
                           for n, l in LAYERS.items()],
                "days": {"weather": sorted(set(tables.weather.target_date)),
                         "detections": sorted(set(coverage.local_date[coverage.complete.astype(bool)]))}}

    @app.get("/cells", response_class=Response,
             responses={200: {"content": {"application/geo+json": {}}, "description": "GeoJSON FeatureCollection"}})
    def cells(layer: LayerName, date: date) -> Response:
        """Every grid cell as GeoJSON with one layer. `date` is a Los Angeles calendar date."""
        info = LAYERS[layer]
        source = tables.provenance(info.group, date)
        if "products" in source:
            source["products"] = {layer.value: source["products"][layer]}
        features = [{"type": "Feature", "id": cell_id,
                     "geometry": {"type": "Polygon", "coordinates": [ring]},
                     "properties": {"cell_id": cell_id, **described(layer, value, source["status"])}}
                    for (cell_id, value), ring in zip(tables.values(layer, date).items(), tables.rings)]
        body = {"type": "FeatureCollection", "layer": layer, "date": date.isoformat(), "unit": info.unit,
                "meaning": info.meaning, "provenance": source, "warnings": tables.warnings(info.group, date),
                "features": features}
        # allow_nan=False: a NaN that slipped through is an error, not invalid JSON
        return Response(json.dumps(body, allow_nan=False, separators=(",", ":")), media_type="application/geo+json")

    @app.get("/cells/{cell_id}")
    def cell(cell_id: int, date: date) -> dict:
        """Everything known about one cell on one Los Angeles calendar date."""
        if cell_id not in tables.centres:
            raise HTTPException(404, f"cell {cell_id} is not in the grid")
        out = {"cell_id": cell_id, "date": date, "timezone": LOCAL_TZ, "centre": tables.centres[cell_id]}
        for group in SOURCES:
            source = tables.provenance(group, date)
            out[group] = {"provenance": source, "warnings": tables.warnings(group, date), "values": {
                name: described(name, tables.values(name, date)[cell_id], source["status"])
                | {"unit": layer.unit, "meaning": layer.meaning}
                for name, layer in LAYERS.items() if layer.group == group}}
        return out

    app.include_router(hourly_router(processed, tables.static.index))
    app.include_router(spread_router(processed))
    app.include_router(make_landfire_router(storage, tables))
    app.include_router(make_wui_router(storage))
    app.include_router(make_predictions_router(storage))
    app.include_router(make_scorecard_router(storage))
    app.include_router(make_wfigs_router())
    app.include_router(make_metadata_router(storage, tables))
    app.mount("/", StaticFiles(directory=WEB, html=True))  # the map screen; last, so it cannot hide the API
    return app
