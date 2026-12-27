import geopandas as gpd
import pytest
from shapely.geometry import box

from firerisk import landfire
from firerisk.landfire import ORIGIN, PIXEL, export_params, tiles


def test_export_window_sits_on_the_native_pixel_grid_so_nothing_is_resampled():
    p = export_params((-2_000_010.5, 1_500_001.0, -1_999_000.0, 1_501_000.2))
    x0, y0, x1, y1 = map(int, p["bbox"].split(","))
    assert x0 <= -2_000_010.5 and y0 <= 1_500_001.0 and x1 >= -1_999_000.0 and y1 >= 1_501_000.2
    assert (x0 - ORIGIN[0]) % PIXEL == 0 and (y0 - ORIGIN[1]) % PIXEL == 0
    width, height = map(int, p["size"].split(","))
    assert (width * PIXEL, height * PIXEL) == (x1 - x0, y1 - y0)
    assert p["interpolation"] == "RSP_NearestNeighbor" and p["bboxSR"] == p["imageSR"] == 5070


def test_tiles_cover_the_window_once_and_stay_under_the_size_the_server_accepts():
    p = export_params((ORIGIN[0] + 5, ORIGIN[1] + 5, ORIGIN[0] + 4515 * PIXEL - 5, ORIGIN[1] + 7694 * PIXEL - 5))
    parts = tiles(p, 3000)
    area = 0
    for t in parts:
        x0, y0, x1, y1 = map(int, t["bbox"].split(","))
        w, h = map(int, t["size"].split(","))
        assert (w * PIXEL, h * PIXEL) == (x1 - x0, y1 - y0) and w <= 3000 and h <= 3000
        area += w * h
    assert len(parts) == 6 and area == 4515 * 7694
    assert len({t["bbox"] for t in parts}) == 6


def test_interrupted_mosaic_is_not_left_behind_to_be_reused(tmp_path, monkeypatch):
    def half_written(paths, dst_path, **kwargs):
        dst_path.write_bytes(b"II*\x00 half")
        raise KeyboardInterrupt

    area = gpd.GeoDataFrame(geometry=[box(0, 0, 999, 999)], crs="EPSG:3310")
    monkeypatch.setattr(landfire, "OUT", tmp_path)
    monkeypatch.setattr(landfire, "load_boundary", lambda directory: area)
    monkeypatch.setattr(landfire, "_tile", lambda *a: tmp_path / "tile")
    monkeypatch.setattr(landfire, "merge", half_written)
    with pytest.raises(KeyboardInterrupt):
        landfire.main()
    assert not list(tmp_path.glob("*.tif"))
