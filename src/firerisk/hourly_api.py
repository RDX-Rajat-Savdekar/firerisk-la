"""Hour-by-hour forecast weather and the Fosberg Fire Weather Index, for the time bar and the charts.

Values stay on HRRR's 3 km points. The response sends each point once, plus the point that every cell uses, so
all hours fit in one small answer and nobody is told the weather is known per 1 km.
"""
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException
from pyproj import Transformer

from firerisk.grid import cells_from_ids
from firerisk.hourly import SIM_CRS
from firerisk.hrrr import map_cells
from firerisk.spread import equilibrium_moisture

MPH = 2.23694  # per m/s
VARIABLES = {
    "ffwi": ("index", "Fire weather index", "Fosberg index from temperature, humidity and wind; 0 to 100. Weather only: "
             "it does not know about fuel, terrain or what could start a fire"),
    "gust_ms": ("m/s", "Gust", "surface gust"),
    "wind_ms": ("m/s", "Wind", "10 m wind speed"),
    "rh": ("%", "Humidity", "2 m relative humidity"),
    "temp_c": ("degC", "Temperature", "2 m temperature"),
}


def fosberg(temp_c, rh, wind_ms) -> np.ndarray:
    """Fosberg (1978) Fire Weather Index: how fast fine dead fuel would burn, from the weather alone.

    100 is 30 mph wind with bone-dry fuel; higher values are cut to 100, as in the original.
    """
    m = np.clip(equilibrium_moisture(temp_c, rh), 0, 30) / 30
    damping = 1 - 2 * m + 1.5 * m**2 - 0.5 * m**3
    return np.clip(damping * np.sqrt(1 + (np.asarray(wind_ms) * MPH) ** 2) / 0.3002, 0, 100)


def wind_from(east, north, x, y) -> np.ndarray:
    """Compass direction the wind comes from (0 = true north), for wind along the EPSG:5070 axes at x, y."""
    lon, lat = Transformer.from_crs(SIM_CRS, "EPSG:4326", always_xy=True).transform(x, y)
    x2, y2 = Transformer.from_crs("EPSG:4326", SIM_CRS, always_xy=True).transform(lon, np.asarray(lat) + 0.01)
    true_north = np.degrees(np.arctan2(x2 - np.asarray(x), y2 - np.asarray(y)))  # seen from the grid's own north
    return (np.degrees(np.arctan2(-np.asarray(east), -np.asarray(north))) - true_north) % 360


class Hours:
    """The hourly table cut down to the points the grid uses, as one hours x points array per variable."""

    def __init__(self, path: Path, cell_ids):
        table = pd.read_parquet(path)
        if table.duplicated(["valid_utc", "x", "y"]).any():
            raise RuntimeError("weather_hourly: two forecasts for the same hour and point")
        points = table[["x", "y"]].drop_duplicates().reset_index(drop=True)
        x, y = Transformer.from_crs(SIM_CRS, "EPSG:3310", always_xy=True).transform(points.x, points.y)
        centres = cells_from_ids(cell_ids).geometry.centroid
        nearest = map_cells(centres.x.to_numpy(), centres.y.to_numpy(), x, y)
        used, self.point = np.unique(nearest, return_inverse=True)
        self.row = {int(c): i for i, c in enumerate(cell_ids)}
        points = points.iloc[used].reset_index(drop=True)
        # Every hour from first to last; one that is not in the table stays NaN instead of being skipped.
        self.times = pd.date_range(table.valid_utc.min(), table.valid_utc.max(), freq="h")
        index = pd.MultiIndex.from_product([self.times, points.index], names=["valid_utc", "point"])
        table = table.merge(points.assign(point=points.index), on=["x", "y"]).set_index(["valid_utc", "point"])
        shape = (len(self.times), len(points))
        get = lambda name: table[name].reindex(index).to_numpy("float64").reshape(shape)
        east, north = get("wind_east_ms"), get("wind_north_ms")
        self.values = {"temp_c": get("temp_c"), "rh": get("rh"), "gust_ms": get("gust_ms"), "wind_ms": np.hypot(east, north)}
        self.values["ffwi"] = fosberg(self.values["temp_c"], self.values["rh"], self.values["wind_ms"])
        self.wind_from = wind_from(east, north, points.x.to_numpy(), points.y.to_numpy())
        issued = table.groupby(level="valid_utc").issued_utc.max().reindex(self.times)
        self.issued = [None if pd.isna(t) else t.isoformat() for t in issued]


def numbers(values, digits=1) -> list:
    """JSON numbers; a missing one is null, never 0."""
    return [None if np.isnan(v) else round(float(v), digits) for v in values]


def router(processed: Path, cell_ids) -> APIRouter:
    api = APIRouter(prefix="/hourly")

    @cache
    def hours() -> Hours:
        path = processed / "weather_hourly.parquet"
        if not path.exists():
            raise HTTPException(404, "no hourly weather yet: run python -m firerisk.hourly")
        return Hours(path, cell_ids)

    def about(name: str) -> dict:
        unit, label, meaning = VARIABLES[name]
        return {"name": name, "unit": unit, "label": label, "meaning": meaning}

    @api.get("/variables")
    def variables() -> list[dict]:
        return [about(name) for name in VARIABLES]

    @api.get("")
    def every_hour(variable: str) -> dict:
        """One variable for all hours. The value of a cell is `values[hour][point[i]]`, i being its place in `cells`."""
        if variable not in VARIABLES:
            raise HTTPException(422, f"variable must be one of {', '.join(VARIABLES)}")
        h = hours()
        return about(variable) | {
            "source": "NOAA HRRR forecast, nearest 3 km point", "cells": list(h.row), "point": h.point.tolist(),
            "times_utc": [t.isoformat() for t in h.times], "issued_utc": h.issued,
            "values": [numbers(row) for row in h.values[variable]]}

    @api.get("/cells/{cell_id}")
    def one_cell(cell_id: int) -> dict:
        """All variables for one cell through time, with the direction the wind comes from (true north)."""
        h = hours()
        if cell_id not in h.row:
            raise HTTPException(404, f"cell {cell_id} is not in the grid")
        p = h.point[h.row[cell_id]]
        return {"cell_id": cell_id, "times_utc": [t.isoformat() for t in h.times], "issued_utc": h.issued,
                "wind_from_deg": numbers(h.wind_from[:, p], 0)} | {n: numbers(h.values[n][:, p]) for n in VARIABLES}

    return api
