from datetime import date, datetime, timezone

import eccodes
import numpy as np
import pandas as pd
import pytest

from firerisk.hrrr import (FIELDS, aggregate, map_cells, read_fields, select_run, vpd_kpa,
                           write_weather)


@pytest.mark.parametrize("day, first, last", [
    (date(2024, 1, 15), 14, 37),  # PST
    (date(2024, 7, 15), 13, 36),  # PDT
    (date(2024, 3, 10), 14, 36),  # spring forward, 23 h
    (date(2024, 11, 3), 13, 37),  # fall back, 25 h
])
def test_leads_cover_exactly_the_local_day(day, first, last):
    issued, leads = select_run(day)
    assert (issued.date(), issued.hour) == (date.fromordinal(day.toordinal() - 1), 18)
    assert leads == list(range(first, last + 1))


def test_target_dates_before_v4_are_refused():
    assert select_run(date(2020, 12, 3))[0] == datetime(2020, 12, 2, 18, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        select_run(date(2020, 12, 2))


def test_aggregate():
    t = np.array([[293.15, 303.15], [303.15, 293.15]])  # (hours, cells)
    rh = np.array([[50.0, 20.0], [10.0, 80.0]])
    u = np.array([[3.0, 0.0], [0.0, -6.0]])
    v = np.array([[4.0, 1.0], [2.0, 8.0]])
    out = aggregate(t, rh, u, v, np.array([[7.0, 1.0], [2.0, 12.0]]))
    np.testing.assert_allclose(out["tmax_c"], [30, 30])
    np.testing.assert_allclose(out["rh_min"], [10, 20])
    np.testing.assert_allclose(out["wind_max_ms"], [5, 10])
    np.testing.assert_allclose(out["gust_max_ms"], [7, 12])
    np.testing.assert_allclose(out["vpd_max_kpa"], [vpd_kpa(30, 10), vpd_kpa(30, 20)])
    assert vpd_kpa(20, 50) == pytest.approx(1.169, abs=0.001)  # es(20 C) = 2.338 kPa
    u[0, 0] = np.nan
    assert np.isnan(aggregate(t, rh, u, v, u)["wind_max_ms"][0])


def test_map_cells_takes_the_containing_3km_cell():
    sx, sy = np.meshgrid([0.0, 3000.0, 6000.0], [0.0, 3000.0])  # flat order: row major
    idx = map_cells([500, 1600, 5500], [500, 500, 2500], sx, sy)
    assert idx.tolist() == [0, 1, 5]
    with pytest.raises(ValueError):
        map_cells([20_000], [0], sx, sy)


def test_read_fields_from_synthetic_grib(tmp_path):
    path = tmp_path / "s.grib2"
    with path.open("wb") as f:
        for name, value in zip(("2t", "2r", "10u", "10v", "gust"), (300, 40, 3, 4, 9)):
            g = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
            eccodes.codes_set(g, "shortName", name)
            eccodes.codes_set_values(g, np.full(eccodes.codes_get_size(g, "values"), float(value)))
            eccodes.codes_write(g, f)
            eccodes.codes_release(g)
    fields, lat, lon = read_fields(path)
    assert set(fields) == set(FIELDS) and fields["gust"].shape == (lat.size, lon.size)  # regular grid here; HRRR has 2D lat/lon
    assert fields["t2m"].flat[0] == pytest.approx(300, abs=0.01)
    assert list(tmp_path.iterdir()) == [path]  # no index files beside raw data


def test_write_weather_replaces_only_the_rewritten_day(tmp_path):
    path = tmp_path / "w.parquet"
    row = lambda d, v: pd.DataFrame({"cell_id": [1], "target_date": [d], "tmax_c": [v]})
    write_weather(row(date(2024, 1, 1), 1.0), path)
    write_weather(row(date(2024, 1, 2), 2.0), path)
    write_weather(row(date(2024, 1, 1), 3.0), path)
    assert pd.read_parquet(path).tmax_c.tolist() == [3.0, 2.0]


def test_cli_boundary_uses_only_la_county_from_the_national_county_file(tmp_path, monkeypatch):
    import geopandas as gpd
    from shapely.geometry import box
    from firerisk import hrrr

    gpd.GeoDataFrame({"STATEFP": ["06", "48"], "COUNTYFP": ["037", "037"]},
                     geometry=[box(0, 0, 999, 999), box(50_000, 0, 59_999, 9999)],
                     crs="EPSG:3310").to_file(tmp_path / "us.geojson", driver="GeoJSON")
    seen = []
    monkeypatch.setattr(hrrr, "build_day", lambda day, cells: seen.append(len(cells)))
    monkeypatch.setattr(hrrr, "write_weather", lambda table: None)
    hrrr.main(["--start", "2025-01-07", "--end", "2025-01-07", "--boundary", str(tmp_path / "us.geojson")])
    assert seen == [1]
