"""NASA FIRMS VIIRS 375 m detections -> detections_daily (cell_id, local_date, n_detections, max_frp).

API: https://firms.modaps.eosdis.nasa.gov/api/area/  (DAY_RANGE 1..5; DATE is the first UTC day)
"""
import argparse
import io
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests
from pyproj import Transformer

from firerisk import provenance
from firerisk.grid import CRS, cell_id_for

API = "https://firms.modaps.eosdis.nasa.gov/api"
LA_BBOX = "-118.95,32.75,-117.64,34.85"  # west,south,east,north: county incl. islands, with margin
MAX_DAYS = 5
SATELLITES = ("VIIRS_SNPP", "VIIRS_NOAA20", "VIIRS_NOAA21")
# (first, last) local day a satellite is required to count as complete. S-NPP data ceased 2026-11-02 15:40 UTC
# (NOAA NESDIS update 4), so 11-01 is its last whole day. The other dates are not checked against the API.
ACTIVE = {"VIIRS_SNPP": (date(2012, 1, 20), date(2026, 11, 1)),
          "VIIRS_NOAA20": (date(2018, 4, 1), date.max),
          "VIIRS_NOAA21": (date(2024, 1, 17), date.max)}
CONFIDENCE = {"l": 0, "n": 1, "h": 2}
REQUIRED = ["latitude", "longitude", "acq_date", "acq_time", "confidence", "frp"]
PROCESSED = Path(__file__).resolve().parents[2] / "data" / "processed"


def _get(path: str, key: str) -> bytes:
    """GET API/path, where path holds the literal MAP_KEY. Errors never contain the key."""
    try:
        r = requests.get(f"{API}/{path.replace('MAP_KEY', key)}", timeout=120)
    except requests.RequestException as e:
        raise RuntimeError(f"FIRMS request failed ({type(e).__name__}): {API}/{path}") from None
    if not r.ok:
        raise RuntimeError(f"FIRMS HTTP {r.status_code}: {API}/{path}")
    return r.content


def _read_csv(content: bytes, required: list[str], key: str = "") -> pd.DataFrame:
    """FIRMS can answer errors as plain text, so check the header before trusting the body."""
    header = content.split(b"\n", 1)[0].decode(errors="replace").strip()
    if not set(required) <= set(header.split(",")):
        message = header.replace(key, "MAP_KEY") if key else header
        raise RuntimeError(f"Unexpected FIRMS response: {message[:200]!r}")
    return pd.read_csv(io.BytesIO(content), dtype={"confidence": str, "version": str})


def availability(key: str) -> dict[str, tuple[date, date]]:
    cols = ["data_id", "min_date", "max_date"]
    df = _read_csv(_get("data_availability/csv/MAP_KEY/all", key), cols, key)
    return {r.data_id: (date.fromisoformat(r.min_date), date.fromisoformat(r.max_date))
            for r in df[cols].itertuples()}


def plan(start: date, end: date, available: dict, last_complete: date) -> list[tuple[str, date, int]]:
    """(source, first UTC day, n_days) requests. Standard processing (SP) wherever it exists, NRT after.

    Local days start..end need UTC days start..end+1. Unfinished UTC days are never requested,
    so every raw file covers only complete days.
    """
    last = min(end + timedelta(days=1), last_complete)
    chunks = []
    for satellite in SATELLITES:
        first = start
        for source in (f"{satellite}_SP", f"{satellite}_NRT"):
            if source not in available:
                continue
            low, high = available[source]
            day, stop = max(first, low), min(last, high)
            while day <= stop:
                n = min(MAX_DAYS, (stop - day).days + 1)
                chunks.append((source, day, n))
                day += timedelta(days=n)
            if source.endswith("_SP"):
                first = max(first, high + timedelta(days=1))
    return chunks


def fetch(start: date, end: date, key: str, root: Path = provenance.RAW) -> list[Path]:
    last_complete = (datetime.now(timezone.utc) - timedelta(hours=3)).date() - timedelta(days=1)  # NRT latency
    paths = []
    for source, day, n in plan(start, end, availability(key), last_complete):
        path = f"area/csv/MAP_KEY/{source}/{LA_BBOX}/{n}/{day}"
        content = _get(path, key)
        _read_csv(content, REQUIRED, key)  # never save an error page as data
        paths.append(provenance.save_raw("firms", f"{source}_{day}_{n}d.csv", content, f"{API}/{path}", root=root))
    return paths


def load_raw(root: Path = provenance.RAW) -> tuple[pd.DataFrame, dict[tuple[str, date], str]]:
    """Detections from all raw files, and which stream (SP or NRT) covers each (satellite, UTC day).

    One file wins per satellite and UTC day (SP over NRT, then newest), chosen by the days a file covers
    and not by the rows it holds, so a newer file can delete detections it no longer has.
    """
    frames, best = [], {}
    for path in sorted((root / "firms").glob("*.csv")):
        satellite_source, day, n = path.name.split(".")[0].rsplit("_", 2)
        satellite, stream = satellite_source.rsplit("_", 1)
        first = date.fromisoformat(day)
        try:
            fetched = json.loads(path.with_name(path.name + ".meta.json").read_text())["fetched_at_utc"]
        except (FileNotFoundError, json.JSONDecodeError):  # left by a crash under the old write order
            fetched = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
        rank = (stream == "SP", fetched, path.name)
        for i in range(int(n[:-1])):
            key = (satellite, first + timedelta(days=i))
            best[key] = max(rank, best.get(key, rank))
        df = _read_csv(path.read_bytes(), REQUIRED)
        frames.append(df.assign(satellite_id=satellite, file=path.name))
    covered = {key: "SP" if rank[0] else "NRT" for key, rank in best.items()}
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=REQUIRED + ["satellite_id"]), covered
    df = pd.concat(frames, ignore_index=True)
    winner = [best.get((s, date.fromisoformat(d)), (None, None, None))[2]
              for s, d in zip(df.satellite_id, df.acq_date)]
    df = df[df.file == winner].drop_duplicates(["satellite_id", "acq_date", "acq_time", "latitude", "longitude"])
    return df.reset_index(drop=True), covered


def to_daily(df: pd.DataFrame, min_confidence: str = "n") -> pd.DataFrame:
    """Filter, assign cell and Los Angeles date, aggregate. Satellites are summed."""
    if min_confidence not in CONFIDENCE:
        raise ValueError(f"min_confidence must be one of {list(CONFIDENCE)}")
    rank = df.confidence.map(CONFIDENCE)
    if rank.isna().any():
        raise ValueError(f"unknown VIIRS confidence values: {sorted(df.confidence[rank.isna()].astype(str).unique())}")
    df = df[rank >= CONFIDENCE[min_confidence]]
    if "type" in df:  # SP only: keep 0 = presumed vegetation fire; NRT rows have no type
        df = df[df["type"].isna() | (df["type"] == 0)]
    if df.empty:
        return pd.DataFrame({"cell_id": pd.Series(dtype="int64"), "local_date": pd.Series(dtype=object),
                             "n_detections": pd.Series(dtype="int64"), "max_frp": pd.Series(dtype="float64")})
    utc = pd.to_datetime(df.acq_date + " " + df.acq_time.astype(int).astype(str).str.zfill(4),
                         format="%Y-%m-%d %H%M", utc=True)
    x, y = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform(
        df.longitude.to_numpy(), df.latitude.to_numpy())
    df = df.assign(cell_id=cell_id_for(x, y), local_date=utc.dt.tz_convert("America/Los_Angeles").dt.date)
    return df.groupby(["cell_id", "local_date"], as_index=False).agg(
        n_detections=("frp", "size"), max_frp=("frp", "max"))


def expected(day: date, satellites=SATELLITES) -> set[str]:
    """Satellites that should have data on this day."""
    return {s for s in satellites if ACTIVE[s][0] <= day <= ACTIVE[s][1]}


def coverage_table(covered: dict, satellites=SATELLITES) -> pd.DataFrame:
    """One row per (local_date, satellite): were both UTC days fetched, and is the whole date complete.

    A cell with no row in detections_daily means "no fire seen" only where `complete` is true.
    Dates absent from this table were not fetched.
    """
    one = timedelta(days=1)
    local_days = sorted({d for _, utc in covered for d in (utc - one, utc)})
    rows = []
    for d in local_days:
        mine = []
        for satellite in sorted(expected(d, satellites)):
            streams = {covered.get((satellite, d)), covered.get((satellite, d + one))}
            ok = None not in streams
            stream = (streams.pop() if len(streams) == 1 else "mixed") if ok else None
            mine.append({"local_date": d, "satellite_id": satellite, "covered": ok, "stream": stream})
        complete = bool(mine) and all(r["covered"] for r in mine)
        rows += [r | {"complete": complete} for r in mine]
    return pd.DataFrame(rows, columns=["local_date", "satellite_id", "covered", "stream", "complete"])


def _write_parquet(df: pd.DataFrame, path: Path) -> None:
    tmp = path.with_name(path.name + ".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(path)


def build(min_confidence: str = "n", root: Path = provenance.RAW, out: Path = PROCESSED,
          satellites=SATELLITES) -> Path:
    """Rebuild both tables from all raw files; detections only for local days every active satellite covers."""
    df, covered = load_raw(root)
    coverage = coverage_table(covered, satellites)
    complete = set(coverage.local_date[coverage.complete.astype(bool)])
    daily = to_daily(df, min_confidence)
    daily = daily[daily.local_date.isin(complete)].reset_index(drop=True)
    out.mkdir(parents=True, exist_ok=True)
    _write_parquet(coverage, out / "coverage_daily.parquet")
    path = out / "detections_daily.parquet"
    _write_parquet(daily, path)
    print(f"{path}: {len(daily)} cell-days; {len(complete)} complete local days"
          + (f" ({min(complete)}..{max(complete)})" if complete else ""))
    return path


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m firerisk.firms", description=__doc__.splitlines()[0])
    p.add_argument("--start", type=date.fromisoformat, required=True, help="first Los Angeles date")
    p.add_argument("--end", type=date.fromisoformat, required=True, help="last Los Angeles date (inclusive)")
    p.add_argument("--min-confidence", choices=list(CONFIDENCE), default="n",
                   help="lowest VIIRS confidence kept: l(ow), n(ominal, default), h(igh)")
    args = p.parse_args(argv)
    if args.end < args.start:
        p.error("--end is before --start")
    key = os.environ.get("FIRMS_MAP_KEY")
    if not key:
        p.error("set FIRMS_MAP_KEY")
    print(f"fetched {len(fetch(args.start, args.end, key))} chunks")
    build(args.min_confidence)


if __name__ == "__main__":
    main()
