"""HRRR day-ahead forecast -> data/processed/weather_daily.parquet.

For local day D (America/Los_Angeles) we use one run: the 18 UTC cycle of D-1, which is on D-1 in
both UTC and local time. HRRR runs 00/06/12/18 UTC reach 48 h (18 h for other cycles); since
HRRRv4 (2020-12-02) that covers all of D, which needs leads 13..37. HRRRv3 stopped at 36 h.
  https://www.nco.ncep.noaa.gov/pmb/products/hrrr/
  https://www.emc.ncep.noaa.gov/emc/pages/numerical_forecast_systems/hrrr.php

Daily values are the max/min over hourly snapshots, so short peaks between hours are missed.
Wind speed is sqrt(u^2 + v^2). HRRR U/V are relative to the model's Lambert grid; rotating them to
east/north changes direction only, never speed, so no rotation is done (direction is not output).

3 km -> 1 km: each 1 km cell takes the value of the HRRR grid point nearest its centroid, i.e.
the 3 km cell it sits in. No interpolation or terrain downscaling: neighbouring 1 km cells often
share identical weather.
"""
import argparse
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer

from firerisk.grid import CRS, build_grid, read_county
from firerisk.provenance import RAW, save_raw

LOCAL = ZoneInfo("America/Los_Angeles")
CYCLE_HOUR = 18
MAX_LEAD = 48
V4_START = datetime(2020, 12, 2, 12, tzinfo=timezone.utc)  # first HRRRv4 cycle
SEARCH = r":(?:TMP|RH):2 m above ground:|:(?:UGRD|VGRD):10 m above ground:|:GUST:surface:"
FIELDS = ("t2m", "r2", "u10", "v10", "gust")  # cfgrib names: K, %, m/s, m/s, m/s
MAX_MAP_DIST_M = 2200  # half-diagonal of a 3 km cell is 2121 m
PROCESSED = RAW.parent / "processed"


# ---------------------------------------------------------------- pure functions

def local_hours_utc(day: date) -> list[datetime]:
    """Every whole hour of local day `day`, in UTC: 24 of them, or 23/25 on DST change days."""
    start, end = (datetime.combine(d, time(), LOCAL).astimezone(timezone.utc)
                  for d in (day, day + timedelta(days=1)))
    return [start + timedelta(hours=h) for h in range(int((end - start).total_seconds() // 3600))]


def select_run(day: date) -> tuple[datetime, list[int]]:
    """(issue time in UTC, lead hours) of the run that supplies target day `day`."""
    issued = datetime.combine(day - timedelta(days=1), time(CYCLE_HOUR), timezone.utc)
    if issued < V4_START:
        raise ValueError(f"{day}: needs HRRRv4 (48 h runs); earliest target date is 2020-12-03")
    leads = [int((t - issued).total_seconds() // 3600) for t in local_hours_utc(day)]
    assert 0 < leads[0] and leads[-1] <= MAX_LEAD
    return issued, leads


def vpd_kpa(temp_c, rh_pct):
    """Vapour pressure deficit; saturation pressure from FAO-56 eq. 11."""
    es = 0.6108 * np.exp(17.27 * temp_c / (temp_c + 237.3))
    return es * (1 - np.clip(rh_pct, 0, 100) / 100)


def aggregate(t2m_k, r2, u10, v10, gust) -> dict[str, np.ndarray]:
    """Arrays shaped (hours, cells) -> daily values per cell. A missing hour (NaN) gives NaN."""
    temp_c = np.asarray(t2m_k) - 273.15
    rh = np.asarray(r2)
    return {
        "tmax_c": temp_c.max(axis=0),
        "rh_min": rh.min(axis=0),
        "wind_max_ms": np.hypot(u10, v10).max(axis=0),
        "gust_max_ms": np.asarray(gust).max(axis=0),
        "vpd_max_kpa": vpd_kpa(temp_c, rh).max(axis=0),  # max of hourly VPD, not VPD(tmax, rhmin)
    }


def map_cells(cell_x, cell_y, src_x, src_y, max_dist=MAX_MAP_DIST_M) -> np.ndarray:
    """For each cell centre, the flat index of the nearest source point (both in EPSG:3310)."""
    cell_x, cell_y = np.ravel(cell_x), np.ravel(cell_y)
    src_x, src_y = np.ravel(src_x), np.ravel(src_y)
    near = np.flatnonzero((src_x >= cell_x.min() - max_dist) & (src_x <= cell_x.max() + max_dist)
                          & (src_y >= cell_y.min() - max_dist) & (src_y <= cell_y.max() + max_dist))
    tree = shapely.STRtree(shapely.points(src_x[near], src_y[near]))
    cell, src = tree.query_nearest(shapely.points(cell_x, cell_y), max_distance=max_dist,
                                   all_matches=False)
    if len(cell) != len(cell_x):
        raise ValueError(f"{len(cell_x) - len(cell)} cells have no HRRR point within {max_dist} m")
    out = np.empty(len(cell_x), dtype="int64")
    out[cell] = near[src]
    return out


def raw_name(issued: datetime, lead: int) -> str:
    return f"hrrr_{issued:%Y%m%d}_t{issued:%H}z_f{lead:02d}.grib2"


# ---------------------------------------------------------------- network and files

def _herbie(issued: datetime, lead: int, save_dir: str):
    """(Herbie object, inventory of the wanted messages). Reads only the .idx file."""
    from herbie import Herbie

    h = Herbie(issued.replace(tzinfo=None), model="hrrr", product="sfc", fxx=lead,
               priority=["aws", "google"], save_dir=save_dir, verbose=False)
    if h.grib is None or h.idx is None:
        raise FileNotFoundError(f"not in archive: {issued:%Y-%m-%d %HZ} f{lead:02d}")
    inv = h.inventory(SEARCH)
    if len(inv) != len(FIELDS):
        raise ValueError(f"{h.grib}: expected {len(FIELDS)} messages, found {len(inv)}")
    return h, inv


def _size(inv: pd.DataFrame) -> int:
    return int((inv.end_byte - inv.start_byte + 1).sum())


def fetch(issued: datetime, lead: int) -> Path:
    """The five GRIB messages of one forecast hour, stored unmodified in data/raw/hrrr/."""
    path = RAW / "hrrr" / raw_name(issued, lead)
    if path.exists():
        return path
    with tempfile.TemporaryDirectory() as tmp:
        h, inv = _herbie(issued, lead, tmp)
        content = Path(h.download(SEARCH, errors="raise", verbose=False)).read_bytes()
        if len(content) != _size(inv):
            raise IOError(f"{h.grib}: got {len(content)} bytes, expected {_size(inv)}")
        return save_raw("hrrr", path.name, content, h.grib)


def read_fields(path: Path) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    """(field -> 2D array, latitude, longitude) from one raw subset."""
    import cfgrib

    fields, lat, lon = {}, None, None
    for ds in cfgrib.open_datasets(str(path), backend_kwargs={"indexpath": ""}):
        for name in set(FIELDS) & set(ds.data_vars):
            fields[name] = np.asarray(ds[name].values, dtype="float32")
            lat, lon = ds.latitude.values, ds.longitude.values
    if missing := set(FIELDS) - set(fields):
        raise ValueError(f"{path.name}: missing {sorted(missing)}")
    return fields, lat, lon


def build_day(day: date, cells) -> pd.DataFrame:
    """weather_daily rows for one target date. Any missing hour raises; no partial days."""
    issued, leads = select_run(day)
    with ThreadPoolExecutor(8) as pool:
        paths = list(pool.map(lambda f: fetch(issued, f), leads))
    index, hourly = None, {name: [] for name in FIELDS}
    for path in paths:
        fields, lat, lon = read_fields(path)
        if index is None:
            x, y = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform(lon, lat)
            centre = cells.geometry.centroid
            index = map_cells(centre.x, centre.y, x, y)
        for name in FIELDS:
            hourly[name].append(fields[name].ravel()[index])
    values = aggregate(*(np.stack(hourly[name]) for name in FIELDS))
    return pd.DataFrame({"cell_id": cells.cell_id.to_numpy(), "target_date": day,
                         "issued_utc": pd.Timestamp(issued), **values})


def write_weather(new: pd.DataFrame, path: Path = PROCESSED / "weather_daily.parquet") -> None:
    """Replace the target dates in `new`, keep the rest. Rerun-safe."""
    if path.exists():
        old = pd.read_parquet(path)
        new = pd.concat([old[~old.target_date.isin(set(new.target_date))], new])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    new.sort_values(["target_date", "cell_id"]).to_parquet(tmp, index=False)
    tmp.replace(path)


def dry_run(days: list[date]) -> int:
    """Print each file and its subset size, from the .idx files only. Returns the number missing."""
    jobs = [(issued, lead) for issued, leads in map(select_run, days) for lead in leads]
    with tempfile.TemporaryDirectory() as tmp:
        def look(job):
            try:
                h, inv = _herbie(*job, tmp)
                return h.grib, _size(inv)
            except Exception as error:  # report every missing file, not just the first
                return f"MISSING {raw_name(*job)}: {error}", None

        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(look, jobs))
    total, missing, cached = 0, 0, 0
    for job, (label, size) in zip(jobs, results):
        have = (RAW / "hrrr" / raw_name(*job)).exists()
        cached += have
        missing += size is None
        total += 0 if have or size is None else size
        note = "" if size is None else f"  {size / 1e6:.1f} MB{' (already in data/raw)' if have else ''}"
        print(label + note)
    print(f"{len(jobs)} files, {cached} cached, {missing} missing; to download: {total / 1e6:.0f} MB")
    return missing


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m firerisk.hrrr", description=__doc__.split("\n")[0])
    p.add_argument("--start", type=date.fromisoformat, required=True, help="first target date")
    p.add_argument("--end", type=date.fromisoformat, required=True, help="last target date, inclusive")
    p.add_argument("--boundary", type=Path, help="county boundary vector file (not needed for --dry-run)")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    days = [d.date() for d in pd.date_range(args.start, args.end)]
    if not days:
        p.error("--end is before --start")
    try:
        for d in days:
            select_run(d)
    except ValueError as error:
        p.error(str(error))
    if args.dry_run:
        return 1 if dry_run(days) else 0
    if args.boundary is None:
        p.error("--boundary is required unless --dry-run")

    cells = build_grid(read_county(args.boundary))
    failed = []
    for d in days:
        try:
            write_weather(build_day(d, cells))
            print(f"{d}: ok, {len(cells)} cells")
        except Exception as error:  # one bad day must not stop a backfill
            failed.append(d)
            print(f"{d}: FAILED {error}", file=sys.stderr)
    print(f"{len(days) - len(failed)}/{len(days)} days written")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
