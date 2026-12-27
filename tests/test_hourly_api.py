import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pyproj import Transformer

from firerisk.grid import cell_id_for
from firerisk.hourly_api import fosberg, router, wind_from

A, B = (int(i) for i in cell_id_for([160_500, 163_500], [-440_500, -440_500]))
POINT_A, POINT_B = Transformer.from_crs("EPSG:3310", "EPSG:5070", always_xy=True).transform([160_600, 163_400], [-440_400] * 2)
T0 = pd.Timestamp("2025-01-07 08:00", tz="UTC")


def table() -> pd.DataFrame:
    """Three hours at two points; the middle hour is not in the table and B has no humidity at the last hour."""
    rows = []
    for hour in (0, 2):
        for n, (x, y) in enumerate(zip(POINT_A, POINT_B)):
            rows.append({"valid_utc": T0 + pd.Timedelta(hours=hour), "issued_utc": T0 - pd.Timedelta(hours=14), "x": x, "y": y,
                         "temp_c": 20.0 + n, "rh": np.nan if (hour, n) == (2, 1) else 10.0, "gust_ms": 12.0,
                         "wind_east_ms": 3.0 + n, "wind_north_ms": 4.0})
    return pd.DataFrame(rows)


@pytest.fixture
def client(tmp_path):
    table().to_parquet(tmp_path / "weather_hourly.parquet")
    app = FastAPI()
    app.include_router(router(tmp_path, [A, B]))
    return TestClient(app)


def by_cell(body, hour):
    return {c: body["values"][hour][p] for c, p in zip(body["cells"], body["point"])}


def test_index_is_100_at_30_mph_with_dry_fuel_and_low_when_damp():
    assert fosberg(20, 0, 30 / 2.23694) == pytest.approx(100, abs=0.5)
    assert fosberg(20, 100, 0) < 3


def test_index_rises_with_wind_and_falls_with_humidity():
    assert (np.diff(fosberg(20, 20, np.arange(0, 12, 2))) > 0).all()
    assert (np.diff(fosberg(20, np.array([5, 15, 30, 60, 90]), 5)) < 0).all()


def test_every_cell_gets_its_nearest_point(client):
    body = client.get("/hourly", params={"variable": "wind_ms"}).json()
    assert by_cell(body, 0) == {A: 5.0, B: pytest.approx(5.7, abs=0.05)}


def test_an_absent_hour_and_an_absent_value_are_null_not_zero_or_skipped(client):
    body = client.get("/hourly", params={"variable": "ffwi"}).json()
    assert len(body["times_utc"]) == len(body["values"]) == 3
    assert by_cell(body, 1) == {A: None, B: None} and body["issued_utc"][1] is None
    last = by_cell(body, 2)
    assert last[B] is None and last[A] > 0


def test_one_cell_agrees_with_the_map(client):
    cell = client.get(f"/hourly/cells/{A}").json()
    for name in ("ffwi", "temp_c", "rh", "wind_ms", "gust_ms"):
        body = client.get("/hourly", params={"variable": name}).json()
        assert cell[name] == [by_cell(body, h)[A] for h in range(3)]


def test_wind_direction_is_from_true_north():
    lon, lat = -118.2, 34.1
    to_grid = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True).transform
    (x, y), (x2, y2) = to_grid(lon, lat), to_grid(lon, lat - 0.01)
    south = np.array([x2 - x, y2 - y]) / np.hypot(x2 - x, y2 - y)  # air moving towards true south
    assert abs((wind_from(*(south * 5), x, y) + 180) % 360 - 180) < 0.1


def test_bad_requests(client, tmp_path):
    assert client.get("/hourly", params={"variable": "risk"}).status_code == 422
    assert client.get("/hourly/cells/1").status_code == 404
    (tmp_path / "weather_hourly.parquet").unlink()
    app = FastAPI()
    app.include_router(router(tmp_path, [A, B]))
    assert "firerisk.hourly" in TestClient(app).get("/hourly?variable=rh").json()["detail"]
