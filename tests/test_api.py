from datetime import date

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import shape

from firerisk.api import LAYERS, WEB, create_app
from firerisk.grid import cell_id_for, cells_from_ids

A, B, C = (int(i) for i in cell_id_for([160_500, 161_500, 162_500], [-440_500, -440_500, -440_500]))
OUTSIDE = int(cell_id_for(170_500, -440_500))
SATELLITES = ("VIIRS_SNPP", "VIIRS_NOAA20")
FULL, PARTIAL, NRT, ABSENT = "2025-01-08", "2025-01-09", "2025-01-10", "2025-01-20"


def tables() -> dict[str, pd.DataFrame]:
    d = date.fromisoformat
    static = pd.DataFrame({
        "cell_id": [A, B, C], "fuel_model_mode": pd.array([145, None, 91], dtype="Int16"),
        "canopy_cover_mean": [0.0, 2.5, 1.0], "elev_mean_m": [100.0, 200.0, 300.0],
        "slope_mean_deg": [1.0, 2.0, 3.0], "northness": [0.1, 0.2, 0.3], "eastness": [0.0, 0.0, 0.0]})
    weather = pd.DataFrame({  # B has a null gust; C has no row at all
        "cell_id": [A, B], "target_date": d(FULL), "issued_utc": pd.Timestamp("2025-01-07 18:00", tz="UTC"),
        "tmax_c": [15.0, 16.0], "rh_min": [8.0, 9.0], "wind_max_ms": [14.0, 13.0],
        "gust_max_ms": [25.1234, None], "vpd_max_kpa": [1.6, 1.7]})
    detections = pd.DataFrame({"cell_id": [A, OUTSIDE, A], "local_date": [d(FULL), d(FULL), d(NRT)],
                               "n_detections": [3, 9, 1], "max_frp": [40.5, 99.0, 2.0]})
    coverage = pd.DataFrame([
        {"local_date": d(day), "satellite_id": s, "covered": ok, "stream": stream if ok else None, "complete": complete}
        for day, stream, covered, complete in [(FULL, "SP", (True, True), True), (PARTIAL, "SP", (True, False), False),
                                               (NRT, "NRT", (True, True), True)]
        for s, ok in zip(SATELLITES, covered)])
    return {"static_cells": static, "weather_daily": weather, "detections_daily": detections,
            "coverage_daily": coverage}


def app_for(directory, frames):
    for name, frame in frames.items():
        frame.to_parquet(directory / f"{name}.parquet", index=False)
    return create_app(directory)


@pytest.fixture
def client(tmp_path):
    return TestClient(app_for(tmp_path, tables()))


def layer(client, name, day):
    r = client.get("/cells", params={"layer": name, "date": day})
    assert r.status_code == 200
    body = r.json()
    return body, {f["id"]: (f["properties"]["value"], f["properties"]["status"]) for f in body["features"]}


def test_health_reports_the_dates_held_and_no_model(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["model"] is None and body["cells"] == 3
    assert body["weather"] == {"days": 1, "first": FULL, "last": FULL}
    assert body["detections"] == {"days": 2, "first": FULL, "last": NRT}  # the partial day is not counted


def test_geojson_squares_are_lon_lat_and_match_the_cell_ids(client):
    r = client.get("/cells", params={"layer": "elev_mean_m", "date": FULL})
    assert r.headers["content-type"] == "application/geo+json"
    features = r.json()["features"]
    assert [f["id"] for f in features] == [A, B, C]
    expected = cells_from_ids([A, B, C]).to_crs("EPSG:4326").geometry
    for feature, want in zip(features, expected):
        got = shape(feature["geometry"])
        assert got.is_valid and got.exterior.is_ccw
        assert -119 < got.centroid.x < -117 and 33 < got.centroid.y < 35
        assert got.symmetric_difference(want).area < want.area * 0.01


def test_cell_ids_round_trip_through_their_squares():
    centres = cells_from_ids([A, B, C]).geometry.centroid
    assert list(cell_id_for(centres.x, centres.y)) == [A, B, C]


def test_no_detection_is_zero_only_on_a_fully_covered_day(client):
    body, got = layer(client, "n_detections", FULL)
    assert got == {A: (3, "ok"), B: (0, "ok"), C: (0, "ok")}  # and the row outside the grid is not served
    for day, word in ((PARTIAL, "VIIRS_NOAA20"), (ABSENT, "not fetched")):
        body, got = layer(client, "n_detections", day)
        assert set(got.values()) == {(None, "missing")}
        assert word in body["provenance"]["reason"]


def test_max_frp_without_a_detection_is_not_applicable(client):
    assert layer(client, "max_frp", FULL)[1] == {
        A: (40.5, "ok"), B: (None, "not_applicable"), C: (None, "not_applicable")}


def test_missing_weather_and_static_values_stay_null(client):
    assert layer(client, "gust_max_ms", FULL)[1] == {A: (25.123, "ok"), B: (None, "missing"), C: (None, "missing")}
    body, got = layer(client, "gust_max_ms", PARTIAL)
    assert set(got.values()) == {(None, "missing")} and "no forecast stored" in body["provenance"]["reason"]
    assert layer(client, "fuel_model_mode", FULL)[1] == {A: (145, "ok"), B: (None, "missing"), C: (91, "ok")}
    assert layer(client, "canopy_cover_mean", FULL)[1][A] == (0.0, "ok")  # a real zero stays a zero


def test_cell_detail_has_values_dates_and_sources(client):
    body = client.get(f"/cells/{A}", params={"date": FULL}).json()
    assert body["weather"]["values"]["tmax_c"]["value"] == 15.0
    assert body["weather"]["provenance"]["issued_utc"] == "2025-01-07T18:00:00+00:00"
    assert body["detections"]["values"]["n_detections"]["value"] == 3
    assert body["detections"]["provenance"]["satellites"] == [
        {"satellite_id": s, "covered": True, "stream": "SP"} for s in SATELLITES]
    assert body["static"]["provenance"]["products"]["fuel_model_mode"] == "LF2024_FBFM40_CONUS"
    assert "risk" not in str(body).lower()


@pytest.mark.parametrize("day", [FULL, PARTIAL, NRT, ABSENT])
def test_the_map_and_the_detail_agree(client, day):
    for cell_id in (A, B, C):
        detail = client.get(f"/cells/{cell_id}", params={"date": day}).json()
        for name, info in LAYERS.items():
            got = detail[info.group]["values"][name]
            assert layer(client, name, day)[1][cell_id] == (got["value"], got["status"])


def test_warnings_for_near_real_time_labels_and_leaking_fuels(client):
    assert not any("industrial" in w for w in layer(client, "n_detections", FULL)[0]["warnings"])
    assert any("industrial" in w for w in layer(client, "n_detections", NRT)[0]["warnings"])
    assert not layer(client, "fuel_model_mode", FULL)[0]["warnings"]
    assert layer(client, "fuel_model_mode", "2024-12-31")[0]["warnings"]


def test_bad_requests(client):
    assert client.get("/cells", params={"layer": "risk", "date": FULL}).status_code == 422
    assert client.get("/cells", params={"layer": "tmax_c", "date": "2025-13-01"}).status_code == 422
    assert client.get("/cells", params={"layer": "tmax_c"}).status_code == 422
    assert client.get(f"/cells/{OUTSIDE}", params={"date": FULL}).status_code == 404


def test_start_up_stops_on_bad_tables(tmp_path):
    with pytest.raises(RuntimeError, match="build the tables first"):
        create_app(tmp_path)
    frames = tables()
    frames["detections_daily"] = pd.concat([frames["detections_daily"]] * 2)
    with pytest.raises(RuntimeError, match="more than one row"):
        app_for(tmp_path, frames)
    frames = tables()  # 2025-01-08 08:00 UTC is midnight of the target date in Los Angeles
    frames["weather_daily"]["issued_utc"] = pd.Timestamp("2025-01-08 08:00", tz="UTC")
    with pytest.raises(RuntimeError, match="leakage"):
        app_for(tmp_path, frames)


def test_layers_lists_every_layer_and_only_complete_days(client):
    body = client.get("/layers").json()
    assert [l["name"] for l in body["layers"]] == list(LAYERS)
    assert body["days"] == {"weather": [FULL], "detections": [FULL, NRT]}


def test_the_map_screen_is_served_and_has_a_scale_for_every_layer(client):
    page = client.get("/")
    assert page.status_code == 200 and "app.js" in page.text
    script = (WEB / "app.js").read_text().split("const SCALES")[1].split("};")[0]
    assert all(f"  {name}: {{" in script for name in LAYERS)
