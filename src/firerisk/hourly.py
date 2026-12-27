"""Hourly HRRR points around the county -> data/processed/weather_hourly.parquet.

Run: python -m firerisk.hourly   (reads only the raw GRIB files already in data/raw/hrrr)

Rows stay on HRRR's own 3 km points. Wind is stored as east/north components in the EPSG:5070 grid that the
LANDFIRE rasters use, because the raw U/V follow HRRR's Lambert grid and would point the wrong way there.
"""
import argparse
import re
import warnings
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

from firerisk.hrrr import read_fields, vpd_kpa
from firerisk.provenance import RAW

SIM_CRS = "EPSG:5070"
BOX = (-119.1, 32.6, -117.4, 35.0)  # west, south, east, north: the county with a margin
OUT = RAW.parent / "processed" / "weather_hourly.parquet"


def run_and_lead(path: Path) -> tuple[datetime, int]:
    day, hour, lead = re.fullmatch(r"hrrr_(\d{8})_t(\d\d)z_f(\d\d)\.grib2", path.name).groups()
    return datetime.strptime(day + hour, "%Y%m%d%H").replace(tzinfo=timezone.utc), int(lead)


def rotate(u, v, x, y):
    """Wind along a model grid -> wind along the axes of x and y (the grid points' target coordinates).

    The model's own axes are read off the points: one step along a row is the U direction, one step along a
    column is the V direction. Speed is kept.
    """
    def unit(axis):
        dx, dy = np.gradient(x, axis=axis), np.gradient(y, axis=axis)
        length = np.hypot(dx, dy)
        return dx / length, dy / length

    (ux, uy), (vx, vy) = unit(1), unit(0)
    east, north = u * ux + v * vx, u * uy + v * vy
    fix = np.hypot(u, v) / np.maximum(np.hypot(east, north), 1e-9)
    return east * fix, north * fix


def read_hour(path: Path) -> pd.DataFrame:
    warnings.filterwarnings("ignore", category=FutureWarning)
    issued, lead = run_and_lead(path)
    f, lat, lon = read_fields(path)
    lon = (lon + 180) % 360 - 180
    inside = (lon > BOX[0]) & (lon < BOX[2]) & (lat > BOX[1]) & (lat < BOX[3])
    rows, cols = np.where(inside)
    part = np.s_[rows.min():rows.max() + 1, cols.min():cols.max() + 1]
    x, y = Transformer.from_crs("EPSG:4326", SIM_CRS, always_xy=True).transform(lon[part], lat[part])
    east, north = rotate(f["u10"][part], f["v10"][part], x, y)
    temp, rh = f["t2m"][part] - 273.15, f["r2"][part]
    return pd.DataFrame({"valid_utc": pd.Timestamp(issued + timedelta(hours=lead)), "issued_utc": pd.Timestamp(issued)}
                        | {name: np.ravel(v) for name, v in dict(
                            x=x, y=y, temp_c=temp, rh=rh, wind_east_ms=east, wind_north_ms=north,
                            gust_ms=f["gust"][part], vpd_kpa=vpd_kpa(temp, rh)).items()})


def main(argv=None) -> None:
    argparse.ArgumentParser(prog="python -m firerisk.hourly", description=__doc__.split("\n")[0]).parse_args(argv)
    paths = sorted((RAW / "hrrr").glob("*.grib2"))
    with ProcessPoolExecutor(6) as pool:
        table = pd.concat(pool.map(read_hour, paths), ignore_index=True)
    tmp = OUT.with_name(OUT.name + ".tmp")
    table.to_parquet(tmp, index=False)
    tmp.replace(OUT)
    print(f"{OUT}: {table.valid_utc.nunique()} hours, {len(table)} rows, {table.isna().sum().sum()} nulls")


if __name__ == "__main__":
    main()
