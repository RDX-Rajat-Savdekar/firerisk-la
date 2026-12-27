import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from firerisk.static import LAYERS, build_static_cells, main

# Two 1 km cells side by side; rasters are 100 m pixels in the grid CRS so answers are exact.
AREA = gpd.GeoDataFrame(geometry=[box(10, 10, 1990, 990)], crs="EPSG:3310")


def write(path, bands, crs="EPSG:3310", transform=from_origin(0, 1000, 100, 100)):
    bands = np.asarray(bands, dtype="int16")
    with rasterio.open(path, "w", driver="GTiff", width=bands.shape[2], height=bands.shape[1],
                       count=len(bands), dtype="int16", crs=crs, transform=transform, nodata=-9999) as dst:
        dst.write(bands)


def rasters():
    def two(west, east):
        a = np.empty((10, 20), dtype="int16")
        a[:, :10], a[:, 10:] = west, east
        return a

    r = {"Elev": two(100, 300), "SlpD": two(10, 20), "Asp": two(0, 90),
         "FBFM40": two(102, 147), "CC": two(40, -9999)}
    r["FBFM40"][:4, :10] = 91        # 40% minority in the west cell
    r["Elev"][:5, :10] = -9999       # half no-data: mean of the rest, not dragged down
    r["Asp"][:5, 10:] = -1           # half flat
    return r


def check(t):
    west, east = t.sort_values("cell_id").to_dict("records")
    assert (west["fuel_model_mode"], east["fuel_model_mode"]) == (102, 147)
    assert west["elev_mean_m"] == pytest.approx(100) and east["elev_mean_m"] == pytest.approx(300)
    assert (west["slope_mean_deg"], east["slope_mean_deg"]) == (pytest.approx(10), pytest.approx(20))
    assert west["canopy_cover_mean"] == pytest.approx(40) and pd.isna(east["canopy_cover_mean"])
    assert (west["northness"], west["eastness"]) == (pytest.approx(1), pytest.approx(0, abs=1e-6))
    assert (east["northness"], east["eastness"]) == (pytest.approx(0, abs=1e-6), pytest.approx(0.5))


def test_one_file_per_layer_and_cli(tmp_path):
    lf, bd = tmp_path / "landfire", tmp_path / "boundary"
    lf.mkdir(), bd.mkdir()
    for name, a in rasters().items():
        write(lf / f"LF2024_{name}_CONUS.tif", [a])
    AREA.to_file(bd / "county.geojson", driver="GeoJSON")
    out = tmp_path / "static_cells.parquet"
    main(["--boundary-dir", str(bd), "--landfire-dir", str(lf), "--out", str(out)])
    t = pd.read_parquet(out)
    assert list(t.columns) == ["cell_id", "fuel_model_mode", "canopy_cover_mean", "elev_mean_m",
                               "slope_mean_deg", "northness", "eastness"]
    assert t.cell_id.dtype == "int64"
    check(t)


def test_multiband_in_request_order(tmp_path):
    write(tmp_path / "job.tif", [rasters()[n] for n in LAYERS])
    check(build_static_cells(AREA, tmp_path))


def test_raster_in_another_crs(tmp_path):
    x0, y0, x1, y1 = AREA.to_crs("EPSG:5070").total_bounds
    values = dict(zip(LAYERS, (500, 15, 180, 122, 30)))
    write(tmp_path / "job.tif", [np.full((200, 200), values[n]) for n in LAYERS], crs="EPSG:5070",
          transform=from_origin((x0 + x1) / 2 - 3000, (y0 + y1) / 2 + 3000, 30, 30))
    t = build_static_cells(AREA, tmp_path)
    assert (t.fuel_model_mode == 122).all() and t.elev_mean_m.to_numpy() == pytest.approx(500)
    assert t.northness.to_numpy() == pytest.approx(-1)


def test_wrong_band_order_and_partial_coverage_fail(tmp_path):
    r = rasters()
    write(tmp_path / "job.tif", [r[n] for n in reversed(LAYERS)])
    with pytest.raises(SystemExit, match="is not"):
        build_static_cells(AREA, tmp_path)
    write(tmp_path / "job.tif", [r[n][:, :10] for n in LAYERS])
    with pytest.raises(SystemExit, match="does not cover"):
        build_static_cells(AREA, tmp_path)


def test_raster_that_covers_the_county_but_not_its_cells_fails(tmp_path):
    # Pixels stop at the county edge (x 100..1900), so both 1 km cells would be summarised from part of their area.
    write(tmp_path / "job.tif", [rasters()[n][:, 1:-1] for n in LAYERS], transform=from_origin(100, 1000, 100, 100))
    area = gpd.GeoDataFrame(geometry=[box(110, 10, 1890, 990)], crs="EPSG:3310")
    with pytest.raises(SystemExit, match="does not cover"):
        build_static_cells(area, tmp_path)
