"""Wildland fire spread on the 30 m LANDFIRE grid, driven by hourly HRRR forecasts.

Physics comes from pyretechnics (Rothermel surface fire, level-set front). This module prepares its inputs and
runs an ensemble: the same fire with the uncertain inputs changed, so the answer is "burned in 14 of 20 runs"
and not one confident line.

Not modelled: burning buildings (fuel 91 stops the fire), embers jumping ahead, firefighting, wind bending
around canyons (the wind is 3 km), and crown fire (no canopy height data here).
"""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from pyproj import Transformer
from rasterio.windows import Window
from scipy.spatial import cKDTree

from firerisk.hourly import SIM_CRS
from firerisk.provenance import RAW

PROCESSED = RAW.parent / "processed"
PIXEL = 30
BLOCK = 30  # weather is constant over 30 x 30 pixels (900 m), finer than its own 3 km spacing
PUBLISH_DELAY = timedelta(hours=2)  # assumed time from HRRR issue to being usable
# Assumed, not measured: cured grass and drought-stressed shrubs. The ensemble varies the shrub value.
LIVE_HERB, LIVE_WOODY = 0.30, 0.70


@dataclass(frozen=True)
class Member:
    """One set of changes to the uncertain inputs."""
    wind_factor: float = 1.0
    wind_turn_deg: float = 0.0
    dead_moisture_add: float = 0.0
    live_woody: float = LIVE_WOODY


def ensemble(n: int = 20, seed: int = 0) -> list[Member]:
    """The unchanged run, then n-1 random ones. Spreads are judgement, not fitted to any fire."""
    rng = np.random.default_rng(seed)
    return [Member()] + [Member(float(np.exp(rng.normal(0, 0.25))), float(rng.normal(0, 15)),
                                float(rng.normal(0, 0.01)), float(rng.uniform(0.6, 0.9))) for _ in range(n - 1)]


def equilibrium_moisture(temp_c, rh):
    """Moisture that fine dead fuel settles at, in % (Simard 1968, used by the US fire danger system)."""
    t, h = np.asarray(temp_c) * 9 / 5 + 32, np.asarray(rh)
    return np.select([h < 10, h <= 50], [0.03229 + 0.281073 * h - 0.000578 * h * t,
                                           2.22749 + 0.160107 * h - 0.01478 * t],
                     21.0606 + 0.005565 * h**2 - 0.00035 * h * t - 0.483199 * h)


def dead_moisture(temp_c, rh):
    """The same as a fraction, at least 1 % so the spread model never gets a dry-as-nothing fuel."""
    return np.maximum(equilibrium_moisture(temp_c, rh), 1.0) / 100


def slope_aspect(elev):
    """Slope as rise/run, and the grid azimuth the land faces (downhill). Rows run south to north.

    Taken from elevation in the simulation grid, so slope, aspect and wind share one meaning of north.
    """
    north, east = np.gradient(elev, PIXEL)
    return np.hypot(east, north), np.degrees(np.arctan2(-east, -north)) % 360


class Landscape:
    """Fuel, slope and aspect around a box. Arrays run south to north, as pyretechnics wants."""

    def __init__(self, west: float, south: float, east: float, north: float, folder: Path = PROCESSED / "landfire"):
        with rasterio.open(folder / "LF2024_FBFM40_LAclip.tif") as src:
            left, top = src.bounds.left, src.bounds.top
            col0, col1 = max(0, int((west - left) // PIXEL)), min(src.width, int((east - left) // PIXEL))
            row0, row1 = max(0, int((top - north) // PIXEL)), min(src.height, int((top - south) // PIXEL))
            width, height = (col1 - col0) // BLOCK * BLOCK, (row1 - row0) // BLOCK * BLOCK
            if width <= 0 or height <= 0:
                raise ValueError("the box is outside the fuel map")
            window = Window(col0, row0, width, height)
            fuel = src.read(1, window=window)
        with rasterio.open(folder / "LF2020_Elev_LAclip.tif") as src:
            elev = src.read(1, window=window).astype("float32")
        fuel[(fuel < 91) | (elev < -500)] = 98  # no data cannot burn
        elev[elev < -500] = 0
        self.x0, self.y0 = left + col0 * PIXEL, top - (row0 + height) * PIXEL  # south-west corner
        self.shape = (height, width)
        self.fuel = fuel[::-1].copy()
        self.slope, self.aspect = slope_aspect(elev[::-1])

    def cell(self, x, y):
        """(row, col) of a point; may fall outside."""
        return (np.floor((np.asarray(y) - self.y0) / PIXEL).astype(int),
                np.floor((np.asarray(x) - self.x0) / PIXEL).astype(int))


def pick_weather(hourly: pd.DataFrame, start: datetime, hours: int) -> list[pd.DataFrame]:
    """One table of points per hour, each from the newest forecast already published when the fire starts."""
    usable = hourly[hourly.issued_utc + PUBLISH_DELAY <= start]
    out = []
    for t in pd.date_range(pd.Timestamp(start).floor("h"), periods=hours, freq="h"):
        rows = usable[usable.valid_utc == t]
        if rows.empty:
            raise ValueError(f"no forecast for {t:%Y-%m-%d %H:%M} UTC was available at the start time")
        out.append(rows[rows.issued_utc == rows.issued_utc.max()])
    return out


def _cubes(land: Landscape, weather: list[pd.DataFrame], m: Member) -> tuple[dict, tuple]:
    from pyretechnics.space_time_cube import SpaceTimeCube

    # The library looks up the hour a run ends in. A run ending on the last full hour would read past the
    # table (random memory, sometimes a crash), so the last hour is repeated once.
    weather = [*weather, weather[-1]]
    rows, cols = land.shape
    ys = land.y0 + (np.arange(rows // BLOCK) + 0.5) * BLOCK * PIXEL
    xs = land.x0 + (np.arange(cols // BLOCK) + 0.5) * BLOCK * PIXEL
    centres = np.column_stack([a.ravel() for a in np.meshgrid(xs, ys)])
    stack = {name: [] for name in ("speed", "from", "dead", "temp")}
    for w in weather:
        near = w.iloc[cKDTree(w[["x", "y"]].to_numpy()).query(centres)[1]]
        speed = np.hypot(near.wind_east_ms, near.wind_north_ms) * 3.6 * m.wind_factor
        source = np.degrees(np.arctan2(-near.wind_east_ms, -near.wind_north_ms)) + m.wind_turn_deg
        dead = np.maximum(dead_moisture(near.temp_c, near.rh) + m.dead_moisture_add, 0.01)
        for name, values in zip(stack, (speed, source % 360, dead, near.temp_c)):
            stack[name].append(np.asarray(values, dtype="float32").reshape(len(ys), len(xs)))
    w = {name: np.stack(v) for name, v in stack.items()}
    shape = (len(weather), rows, cols)
    base = {
        "slope": land.slope, "aspect": land.aspect, "fuel_model": land.fuel,
        "canopy_cover": 0, "canopy_height": 0, "canopy_base_height": 0, "canopy_bulk_density": 0,
        "wind_speed_10m": w["speed"], "upwind_direction": w["from"],
        "fuel_moisture_dead_1hr": w["dead"], "fuel_moisture_dead_10hr": w["dead"] + 0.01,
        "fuel_moisture_dead_100hr": w["dead"] + 0.02,
        "fuel_moisture_live_herbaceous": LIVE_HERB, "fuel_moisture_live_woody": m.live_woody, "foliar_moisture": 0.9,
    }
    return {k: SpaceTimeCube(shape, np.asarray(v, dtype="float32") if np.ndim(v) else v) for k, v in base.items()}, shape


def run(land: Landscape, weather: list[pd.DataFrame], burning: np.ndarray, start: datetime, minutes: float,
        member: Member = Member()) -> np.ndarray:
    """Minutes from the start until each pixel burns; 0 where already burning, NaN where the fire never came."""
    from pyretechnics.eulerian_level_set import SpreadState, spread_fire_with_phi_field

    cubes, shape = _cubes(land, weather, member)
    offset = (pd.Timestamp(start) - pd.Timestamp(start).floor("h")).total_seconds() / 60
    state = SpreadState(shape).ignite_cells((0, 0), np.where(burning, -1, 1).astype("float32"))
    result = spread_fire_with_phi_field(cubes, state, (60, PIXEL, PIXEL), offset, minutes)
    arrival = result["spread_state"].get_full_matrices(["time_of_arrival"])["time_of_arrival"] - offset
    return np.where(burning, 0, arrival).astype("float32")


def submit(pool: ProcessPoolExecutor, land, weather, burning, start, minutes, members) -> list:
    """One job per member; collect with `arrivals`."""
    return [pool.submit(run, land, weather, burning, start, minutes, m) for m in members]


def arrivals(jobs: list) -> np.ndarray:
    """Arrival times stacked by member."""
    return np.stack([j.result() for j in jobs])


def to_sim(lon, lat):
    return Transformer.from_crs("EPSG:4326", SIM_CRS, always_xy=True).transform(lon, lat)
