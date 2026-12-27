"""The physics library is trusted; these tests check that wind, slope, fuel and time are handed to it the right way."""
import os
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest
import rasterio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import shape

from firerisk import spread, spread_api
from firerisk.backtest import even_growth, footprint, pass_groups, score
from firerisk.hourly import rotate
from firerisk.spread import BLOCK, PIXEL, Landscape, Member, dead_moisture, ensemble, pick_weather, run, slope_aspect

START = pd.Timestamp("2025-01-07 21:30", tz="UTC")
X0, Y0, N = -2_000_000, 1_450_000, 5 * BLOCK  # 4.5 km square


def landscape(tmp_path, fuel=102, elev=None):
    fuel = np.broadcast_to(np.asarray(fuel, "int16"), (N, N))  # north-up, as in a file
    elev = np.zeros((N, N), "int16") if elev is None else elev.astype("int16")
    for name, data in (("LF2024_FBFM40_LAclip", fuel), ("LF2020_Elev_LAclip", elev)):
        with rasterio.open(tmp_path / f"{name}.tif", "w", driver="GTiff", width=N, height=N, count=1, dtype="int16",
                           crs="EPSG:5070", transform=from_origin(X0, Y0 + N * PIXEL, PIXEL, PIXEL)) as dst:
            dst.write(data, 1)
    return Landscape(X0, Y0, X0 + N * PIXEL, Y0 + N * PIXEL, tmp_path)


def weather(east=0.0, north=0.0, hours=2, rh=10.0):
    x, y = (a.ravel() for a in np.meshgrid(X0 + np.arange(0, 6000, 3000), Y0 + np.arange(0, 6000, 3000)))
    return pd.concat([pd.DataFrame({
        "valid_utc": START.floor("h") + timedelta(hours=h), "issued_utc": START.floor("h") - timedelta(hours=3),
        "x": x, "y": y, "temp_c": 20.0, "rh": rh, "wind_east_ms": east, "wind_north_ms": north}) for h in range(hours)])


def burn(land, table, minutes=30, member=Member()):
    """How far the fire went (pixels) to the north, south, east and west of a small start in the middle."""
    burning, mid = np.zeros(land.shape, bool), N // 2
    burning[mid - 1:mid + 2, mid - 1:mid + 2] = True
    arrival = run(land, pick_weather(table, START, 2), burning, START, minutes, member)
    assert (arrival[burning] == 0).all() and np.nanmax(arrival) <= minutes
    rows, cols = np.where(np.isfinite(arrival))
    return rows.max() - mid, mid - rows.min(), cols.max() - mid, mid - cols.min()


def test_fire_runs_with_the_wind(tmp_path):
    land = landscape(tmp_path)
    n, s, e, w = burn(land, weather(north=-5))  # blowing towards the south
    assert s > 3 * n and abs(e - w) <= 1
    n, s, e, w = burn(land, weather(east=5))
    assert e > 3 * w and abs(n - s) <= 1


def test_turning_the_wind_clockwise_turns_the_fire(tmp_path):
    # wind from the north, turned 90 degrees clockwise, comes from the east
    n, s, e, w = burn(landscape(tmp_path), weather(north=-5), member=Member(wind_turn_deg=90))
    assert w > 3 * e and abs(n - s) <= 1


def test_fire_runs_uphill(tmp_path):
    north_is_high = np.repeat(np.arange(N)[::-1, None] * PIXEL * 0.5, N, axis=1)
    n, s, e, w = burn(landscape(tmp_path, elev=north_is_high), weather(), minutes=60)
    assert n > 2 * s


def test_slope_and_the_way_it_faces():
    rises_to_the_east = np.tile(np.arange(10) * PIXEL * 0.5, (10, 1))
    slope, aspect = slope_aspect(rises_to_the_east)
    assert np.allclose(slope, 0.5) and np.allclose(aspect, 270)  # it faces west


def test_urban_ground_stops_the_fire(tmp_path):
    fuel = np.full((N, N), 102)
    fuel[N // 2 + 10:] = 91  # north-up file: the southern half is town
    n, s, e, w = burn(landscape(tmp_path, fuel), weather(north=-10))
    assert s <= 10


def test_damp_air_slows_the_fire(tmp_path):
    assert dead_moisture(20, 80) > dead_moisture(20, 30) > dead_moisture(20, 8) >= 0.01
    land = landscape(tmp_path)
    assert burn(land, weather(north=-5, rh=5))[1] > burn(land, weather(north=-5, rh=70))[1]


def test_only_published_forecasts_are_used():
    old, new = weather(east=1), weather(east=9)
    new["issued_utc"] = START - timedelta(minutes=30)  # issued before the fire, but not published yet
    assert (pd.concat(pick_weather(pd.concat([old, new]), START, 2)).wind_east_ms == 1).all()
    new["issued_utc"] = START - timedelta(hours=2)
    assert (pd.concat(pick_weather(pd.concat([old, new]), START, 2)).wind_east_ms == 9).all()
    with pytest.raises(ValueError, match="no forecast"):
        pick_weather(old, START, 5)


def test_wind_is_turned_from_the_model_grid():
    i, j = np.meshgrid(np.arange(5.0), np.arange(5.0))
    a = np.radians(30)  # model grid turned 30 degrees anticlockwise
    x, y = i * np.cos(a) - j * np.sin(a), i * np.sin(a) + j * np.cos(a)
    east, north = rotate(np.full((5, 5), 10.0), np.zeros((5, 5)), x, y)
    assert np.allclose(east, 10 * np.cos(a)) and np.allclose(north, 10 * np.sin(a))


def test_ensemble_is_repeatable_and_starts_unchanged():
    assert ensemble(5) == ensemble(5) and ensemble(5)[0] == Member() and len(set(ensemble(5))) == 5


def test_scores_count_new_ground_only():
    start, seen, guess = (np.zeros((1, 10), bool) for _ in range(3))
    start[0, :4], seen[0, :8], guess[0, 2:6] = True, True, True
    assert score(start, seen, guess) == {"overlap": 0.5, "found": 0.5, "right": 1.0}
    assert np.isnan(score(start, seen, start)["right"])
    ring = even_growth(start, 3)
    assert ring.sum() == 7 and ring[0, :7].all()


def test_passes_are_grouped_and_detections_become_squares(tmp_path):
    t = pd.Series(pd.to_datetime(["2025-01-08 09:00", "2025-01-08 10:40", "2025-01-08 20:20"], utc=True))
    assert pass_groups(t) == [(t[0], t[1]), (t[2], t[2])]
    land = landscape(tmp_path)
    seen = footprint(land, np.array([X0 + 2250, X0 - 9000]), np.array([Y0 + 2250, Y0]))
    assert seen.sum() == 13 * 13  # one 375 m square; the detection outside is ignored


def test_simulation_endpoint(tmp_path, monkeypatch):
    (tmp_path / "landfire").mkdir()
    fuel = np.full((N, N), 102)
    fuel[:20] = 91
    landscape(tmp_path / "landfire", fuel)
    weather(north=-5, hours=3).to_parquet(tmp_path / "weather_hourly.parquet")
    monkeypatch.setattr(spread_api, "MEMBERS", 3)
    app = FastAPI()
    app.include_router(spread_api.router(tmp_path))
    client = TestClient(app)

    def post(x, y, **change):
        lon, lat = Transformer.from_crs(5070, 4326, always_xy=True).transform(x, y)
        return client.post("/spread", json={"lon": lon, "lat": lat, "start": START.isoformat(), "hours": 2} | change)

    middle = X0 + 2250, Y0 + 2250
    body = post(*middle).json()
    half, nearly_all = body["area_ha"]["half"], body["area_ha"]["nearly_all"]
    assert body["runs"] == 3 and half[1] > half[0] > 0 and nearly_all[1] > nearly_all[0] > 0
    assert all(h >= n for h, n in zip(half, nearly_all))  # fewer places have nearly every run agreeing
    shapes = {(f["properties"]["kind"], f["properties"]["hour"]): shape(f["geometry"]) for f in body["features"]}
    assert set(shapes) == {("half", 1), ("half", 2), ("reached", 1), ("reached", 2)}
    first, second = shapes["reached", 1], shapes["reached", 2]
    assert first.intersection(second).area < 0.1 * first.area  # each place belongs to the hour it was reached
    assert "urban" in post(X0 + 2250, Y0 + N * PIXEL - 200).json()["detail"]
    assert "no forecast" in post(*middle, hours=9).json()["detail"]
    assert post(*middle, hours=99).status_code == 422 and post(0, 0).status_code == 422
    assert client.get("/spread/tests").status_code == 404
    spread_api._pool().submit(os._exit, 1).exception()  # a worker dies: one clear refusal, then back to work
    assert post(*middle).status_code == 503
    assert post(*middle).status_code == 200


def test_a_run_ending_on_the_hour_stays_inside_the_table(tmp_path):
    # The library looks up hour 2 when a two-hour run ends; without a spare hour it read random memory and crashed.
    cubes, shape = spread._cubes(landscape(tmp_path), pick_weather(weather(), START, 2), Member())
    assert shape[0] == 3
    for cube in cubes.values():
        assert int(2 / cube.t_repetitions) < cube.data.shape[0]
