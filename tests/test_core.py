import hashlib
import json
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import box

from firerisk.grid import build_grid, cell_id_for
from firerisk.provenance import save_raw


def test_grid_covers_boundary_and_ids_match():
    b = gpd.GeoDataFrame(geometry=[box(100, 100, 2900, 1900)], crs="EPSG:3310")
    g = build_grid(b)
    assert len(g) == 6 and g.cell_id.is_unique
    c = g.geometry.iloc[0].centroid
    assert cell_id_for(c.x, c.y) == g.cell_id.iloc[0]


def test_save_raw_is_rerun_safe(tmp_path):
    a = save_raw("s", "f.csv", b"1", "u", root=tmp_path)
    assert save_raw("s", "f.csv", b"1", "u", root=tmp_path) == a
    changed = save_raw("s", "f.csv", b"2", "u", root=tmp_path)
    assert changed != a and a.read_bytes() == b"1"


def test_save_raw_survives_a_crash_right_after_the_data_lands(tmp_path, monkeypatch):
    real = Path.replace

    def crash_after_data(self, target):
        real(self, target)
        if Path(target).name == "f.csv":
            raise KeyboardInterrupt

    monkeypatch.setattr(Path, "replace", crash_after_data)
    with pytest.raises(KeyboardInterrupt):
        save_raw("s", "f.csv", b"1", "u", root=tmp_path)
    assert (tmp_path / "s" / "f.csv.meta.json").exists()  # data never appears without its sidecar


@pytest.mark.parametrize("broken", [None, '{"url": "u", "fet'])
def test_save_raw_repairs_a_missing_or_truncated_sidecar(tmp_path, broken):
    path = save_raw("s", "f.csv", b"1", "u", root=tmp_path)
    meta = path.parent / "f.csv.meta.json"
    meta.unlink() if broken is None else meta.write_text(broken)
    assert save_raw("s", "f.csv", b"1", "u", root=tmp_path) == path
    assert json.loads(meta.read_text())["sha256"] == hashlib.sha256(b"1").hexdigest()
