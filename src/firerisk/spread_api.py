"""Fire spread endpoints: the scored tests on past fires, and a simulation from a clicked point."""
import atexit
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timezone
from functools import cache
from pathlib import Path
from threading import Lock

import geopandas as gpd
import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field
from rasterio.features import shapes
from rasterio.transform import from_origin
from shapely.geometry import shape

from firerisk.hourly import SIM_CRS
from firerisk.spread import PIXEL, Landscape, arrivals, ensemble, pick_weather, submit, to_sim

CHANCES = (0.1, 0.3, 0.5, 0.7, 0.9)
REACH_M = 15_000
MEMBERS = 10  # fewer than the scored tests (20), to answer in seconds
LIMITS = ["Buildings do not burn in this model, embers do not jump ahead, and nobody fights the fire.",
          "On two real fires it barely beat a plain ring of the same size. Do not use it for decisions."]


def outlines(masks: list[tuple[dict, np.ndarray]], x0: float, y0: float) -> dict:
    """GeoJSON polygons in longitude/latitude, one feature per mask that is not empty."""
    rows, found = [], []
    for properties, mask in masks:
        if not mask.any():
            continue
        top = from_origin(x0, y0 + mask.shape[0] * PIXEL, PIXEL, PIXEL)
        north_up = mask[::-1].astype("uint8")
        parts = [shape(g) for g, _ in shapes(north_up, mask=north_up == 1, transform=top)]
        found.append(gpd.GeoSeries(parts, crs=SIM_CRS).union_all().simplify(PIXEL))
        rows.append(properties)
    if not rows:
        return {"type": "FeatureCollection", "features": []}
    frame = gpd.GeoDataFrame(rows, geometry=found, crs=SIM_CRS).to_crs("EPSG:4326")
    frame.geometry = frame.geometry.set_precision(1e-5)
    return frame.__geo_interface__


@cache
def _pool() -> ProcessPoolExecutor:
    pool = ProcessPoolExecutor(6)
    atexit.register(pool.shutdown, wait=False, cancel_futures=True)
    return pool


class Fire(BaseModel):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    start: AwareDatetime
    hours: int = Field(6, ge=1, le=12)


def router(processed: Path) -> APIRouter:
    api = APIRouter(prefix="/spread")
    folder, busy = processed / "spread", Lock()

    def scores() -> pd.DataFrame:
        path = folder / "scores.csv"
        if not path.exists():
            raise HTTPException(404, "no spread tests yet: run python -m firerisk.backtest")
        return pd.read_csv(path)

    @cache
    def hourly() -> pd.DataFrame:
        path = processed / "weather_hourly.parquet"
        if not path.exists():
            raise HTTPException(404, "no hourly weather yet: run python -m firerisk.hourly")
        return pd.read_parquet(path)

    @api.get("/tests")
    def tests() -> dict:
        """Every scored test. `ring` is the rival: the same area added evenly around the start."""
        hours = hourly()
        table = scores()
        return {"limits": LIMITS, "tests": table.astype(object).where(table.notna(), None).to_dict("records"),
                "first_start": (hours.valid_utc.min()).isoformat(), "last_hour": hours.valid_utc.max().isoformat()}

    @api.get("/tests/{window}")
    def one_test(window: str) -> dict:
        """The start, the simulated chance and what satellites saw, as GeoJSON."""
        if window not in set(scores().window):  # also keeps the name from reaching the file system unchecked
            raise HTTPException(404, f"no test called {window}")
        with np.load(folder / f"{window}.npz") as f:
            chance, start, seen, x0, y0 = (f[k] for k in ("chance", "start", "seen", "x0", "y0"))
        return outlines([({"kind": "chance", "chance": c}, chance >= c - 1e-6) for c in CHANCES]
                        + [({"kind": "seen"}, seen), ({"kind": "start"}, start)], float(x0), float(y0))

    @api.post("")
    def simulate(fire: Fire) -> dict:
        """Start a small fire at a point; returns the hour each place is reached, and how many runs agree.

        `reached`, hour h: at least 90 % of the runs burned it by h, and not by h - 1.
        `half`, hour h: at least half of the runs burned it by h.
        """
        x, y = to_sim(fire.lon, fire.lat)
        start = fire.start.astimezone(timezone.utc)
        try:
            weather = pick_weather(hourly(), start, _bands(start, fire.hours))
            land = Landscape(x - REACH_M, y - REACH_M, x + REACH_M, y + REACH_M, processed / "landfire")
        except ValueError as problem:
            raise HTTPException(422, f"Cannot run: {problem}") from None
        row, col = (int(v) for v in land.cell(x, y))
        if not (2 <= row < land.shape[0] - 2 and 2 <= col < land.shape[1] - 2):
            raise HTTPException(422, "Cannot run: that point is outside the fuel map")
        if land.fuel[row, col] < 100:
            raise HTTPException(422, "Cannot run: that spot is urban, water, farm or bare ground, which this model "
                                     "treats as not burning. Pick a spot with grass, shrub or timber")
        burning = np.zeros(land.shape, bool)
        burning[row - 2:row + 3, col - 2:col + 3] = True
        if not busy.acquire(blocking=False):
            raise HTTPException(429, "Another fire is being simulated. Try again in a few seconds")
        try:
            times = arrivals(submit(_pool(), land, weather, burning, start, fire.hours * 60, ensemble(MEMBERS)))
        except BrokenProcessPool:
            _pool.cache_clear()  # one dead worker spoils the whole pool: the next request gets a new one
            raise HTTPException(503, "The simulation stopped unexpectedly. Try again") from None
        finally:
            busy.release()
        masks, before = [], np.zeros(land.shape, bool)
        area = {"nearly_all": [], "half": []}
        for hour in range(1, fire.hours + 1):
            chance = (times <= hour * 60).mean(axis=0)  # NaN (never reached) compares as False
            nearly_all, half = chance >= 0.9 - 1e-6, chance >= 0.5 - 1e-6
            masks += [({"kind": "half", "hour": hour}, half), ({"kind": "reached", "hour": hour}, nearly_all & ~before)]
            before = nearly_all
            for name, mask in (("nearly_all", nearly_all), ("half", half)):
                area[name].append(round(float(mask.sum()) * PIXEL**2 / 1e4, 1))
        burned = (times <= fire.hours * 60).any(axis=0)
        edge = burned[0].any() or burned[-1].any() or burned[:, 0].any() or burned[:, -1].any()
        return outlines(masks, land.x0, land.y0) | {
            "start": start.isoformat(), "hours": fire.hours, "runs": MEMBERS, "area_ha": area,
            "forecast_issued": sorted({w.issued_utc.iloc[0].isoformat() for w in weather}),
            "warnings": LIMITS + (["The fire reached the edge of the simulated box, so it is cut off."] if edge else [])}

    return api


def _bands(start: datetime, hours: int) -> int:
    """Whole clock hours the run touches."""
    return hours + (1 if start != start.replace(minute=0, second=0, microsecond=0) else 0)
