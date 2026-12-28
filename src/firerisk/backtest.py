"""Does the spread model beat a dumb rule? Palisades and Eaton, January 2025, scored against VIIRS.

Run: python -m firerisk.backtest   (writes data/processed/spread/scores.csv and one .npz per window)

Each test starts from everything satellites had seen burning by one group of passes, and is scored on the
NEW ground seen by the end of the next group. The rival, "even growth", adds the same area as a plain ring
around the start. Beating it means the model knows something about direction, not just size.

VIIRS sees heat at the moment it passes, in 375 m pixels. Ground that burned and cooled between passes is
never seen, so "observed" is a lower limit and a model that is right there is marked wrong.
"""
from concurrent.futures import ProcessPoolExecutor
from datetime import timedelta
from itertools import pairwise

import numpy as np
import pandas as pd
from scipy import ndimage

from firerisk import firms
from firerisk.spread import (PIXEL, PROCESSED, Landscape, arrivals, ensemble, pick_weather, submit, to_sim)

OUT = PROCESSED / "spread"
FOOTPRINT_M = 375
# west, south, east, north of the detections that belong to each fire, and when it began (UTC)
FIRES = {"palisades": ((-118.75, 33.98, -118.45, 34.17), "2025-01-07 18:30"),
         "eaton": ((-118.20, 34.13, -117.98, 34.28), "2025-01-08 02:18"),
         "hughes": ((-118.68, 34.48, -118.45, 34.68), "2025-01-22 18:30")}
MARGIN_M = 9000
WORKERS = 8


def detections(name: str) -> pd.DataFrame:
    (w, s, e, n), began = FIRES[name]
    df, _ = firms.load_raw()
    df = df[(df["type"] == 0) & df.confidence.isin(["n", "h"]) & df.longitude.between(w, e) & df.latitude.between(s, n)]
    t = pd.to_datetime(df.acq_date + " " + df.acq_time.astype(int).astype(str).str.zfill(4), format="%Y-%m-%d %H%M",
                       utc=True)
    x, y = to_sim(df.longitude.to_numpy(), df.latitude.to_numpy())
    df = df.assign(t=t, x=x, y=y)
    return df[df.t >= pd.Timestamp(began, tz="UTC")].sort_values("t").reset_index(drop=True)


def pass_groups(times: pd.Series, gap=timedelta(hours=3)) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """(first, last) of each cluster of satellite passes."""
    t = pd.Series(sorted(times.unique()))
    return [(g.iloc[0], g.iloc[-1]) for _, g in t.groupby((t.diff() > gap).cumsum())]


def footprint(land: Landscape, x, y) -> np.ndarray:
    """Pixels inside any detection's 375 m square, with gaps narrower than a detection closed."""
    row, col = land.cell(x, y)
    ok = (row >= 0) & (row < land.shape[0]) & (col >= 0) & (col < land.shape[1])
    seen = np.zeros(land.shape, bool)
    seen[row[ok], col[ok]] = True
    side = 2 * round(FOOTPRINT_M / PIXEL / 2) + 1
    seen = ndimage.maximum_filter(seen, size=side)
    return ndimage.binary_closing(np.pad(seen, side), np.ones((side, side)))[side:-side, side:-side] | seen


def even_growth(start: np.ndarray, pixels: int) -> np.ndarray:
    """The start plus the `pixels` nearest pixels around it."""
    distance = ndimage.distance_transform_edt(~start)
    order = np.argsort(distance, axis=None, kind="stable")
    grown = start.copy()
    grown.flat[order[:int(start.sum()) + pixels]] = True
    return grown


def score(start, seen, guess) -> dict:
    """Agreement on new ground only."""
    new, said = seen & ~start, guess & ~start
    hit = int((new & said).sum())
    return {"overlap": hit / max(1, int((new | said).sum())), "found": hit / max(1, int(new.sum())),
            "right": hit / int(said.sum()) if said.any() else np.nan}


def windows(hourly: pd.DataFrame, pool, members) -> list[dict]:
    """Every test with a forecast on disk, its runs already queued."""
    out = []
    for name in FIRES:
        d = detections(name)
        land = Landscape(d.x.min() - MARGIN_M, d.y.min() - MARGIN_M, d.x.max() + MARGIN_M, d.y.max() + MARGIN_M)
        for i, ((_, t0), (_, t1)) in enumerate(pairwise(pass_groups(d.t)), 1):
            if t1 > hourly.valid_utc.max() + timedelta(hours=1):
                continue
            start, seen = (footprint(land, *d.loc[d.t <= t, ["x", "y"]].to_numpy().T) for t in (t0, t1))
            weather = pick_weather(hourly, t0, int(np.ceil((t1 - t0.floor("h")).total_seconds() / 3600)))
            minutes = (t1 - t0).total_seconds() / 60
            near = pd.concat(weather)
            near = near[(near.x - d.x.mean()).abs().lt(6000) & (near.y - d.y.mean()).abs().lt(6000)]
            out.append({"name": f"{name}-{i}", "land": land, "t0": t0, "t1": t1, "start": start, "seen": seen,
                        "hours": minutes / 60, "wind": np.hypot(near.wind_east_ms, near.wind_north_ms).mean(),
                        "jobs": submit(pool, land, weather, start, t0, minutes, members)})
    return out


def judge(w: dict) -> dict:
    land, start, seen, ha = w["land"], w["start"], w["seen"], PIXEL**2 / 1e4
    chance = np.isfinite(arrivals(w["jobs"])).mean(axis=0)
    guess, new = chance >= 0.5, seen & ~start
    missed = new & ~guess
    model, ring = score(start, seen, guess), score(start, seen, even_growth(start, int((guess & ~start).sum())))
    np.savez_compressed(OUT / f"{w['name']}.npz", chance=chance.astype("float32"), start=start, seen=seen,
                        x0=land.x0, y0=land.y0)
    return {"window": w["name"], "start_utc": w["t0"], "end_utc": w["t1"], "hours": w["hours"], "wind_ms": w["wind"],
            "start_ha": start.sum() * ha, "seen_new_ha": new.sum() * ha, "model_new_ha": (guess & ~start).sum() * ha,
            **{f"model_{k}": v for k, v in model.items()}, **{f"ring_{k}": v for k, v in ring.items()},
            "missed_in_urban": (missed & (land.fuel == 91)).sum() / max(1, missed.sum()),
            "seen_with_any_chance": (chance[new] >= 0.1).mean()}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    hourly = pd.read_parquet(PROCESSED / "weather_hourly.parquet")
    with ProcessPoolExecutor(WORKERS) as pool:
        table = pd.DataFrame([judge(w) for w in windows(hourly, pool, ensemble())])
    table.to_csv(OUT / "scores.csv", index=False)
    print(table.drop(columns=["start_utc", "end_utc"]).round(2).to_string(index=False))


if __name__ == "__main__":
    main()
