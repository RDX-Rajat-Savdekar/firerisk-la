"""Unit tests for Showcase v2 modules: storage backend, LF2024 vintage guard, SP-only guard, and new API routers."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from firerisk.features import _assert_lf2024_vintage, _assert_sp_only
from firerisk.storage import LocalStorage, storage_from_env
from firerisk.wui import _wui_class
import numpy as np


def test_local_storage_roundtrip_and_traversal_guard(tmp_path: Path):
    st = LocalStorage(tmp_path)
    st.write_bytes("artifacts/hello.json", json.dumps({"ok": True}).encode("utf-8"))
    assert st.exists("artifacts/hello.json")
    assert st.read_json("artifacts/hello.json") == {"ok": True}
    assert st.list_prefix("artifacts") == ["artifacts/hello.json"]
    info = st.stat("artifacts/hello.json")
    assert info is not None and info["size_bytes"] > 0 and info["backend"] == "local"

    with pytest.raises(ValueError, match="traversal"):
        st.read_bytes("../../etc/passwd")


def test_storage_from_env_defaults_to_local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("FIRERISK_STORAGE_URI", raising=False)
    st = storage_from_env(tmp_path)
    assert isinstance(st, LocalStorage)
    assert st.backend_name == "local"


def test_lf2024_vintage_guard_blocks_pre_2025():
    with pytest.raises(ValueError, match="LF2024"):
        _assert_lf2024_vintage([date(2024, 12, 31), date(2025, 1, 1)])
    # 2025+ passes cleanly
    _assert_lf2024_vintage([date(2025, 1, 1), date(2025, 12, 31)])


def test_sp_only_guard_drops_nrt_and_incomplete():
    cov = pd.DataFrame([
        {"local_date": "2025-01-01", "satellite_id": "SNPP", "stream": "SP", "complete": True},
        {"local_date": "2025-01-01", "satellite_id": "NOAA20", "stream": "SP", "complete": True},
        {"local_date": "2025-01-02", "satellite_id": "SNPP", "stream": "NRT", "complete": True},
        {"local_date": "2025-01-03", "satellite_id": "SNPP", "stream": "SP", "complete": False},
    ])
    kept, dropped = _assert_sp_only(cov, [date(2025, 1, 1), date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 4)])
    assert kept == [date(2025, 1, 1)]
    assert any("non_sp" in d for d in dropped)
    assert any("incomplete" in d for d in dropped)
    assert any("missing_coverage" in d for d in dropped)


def test_wui_class_assignment():
    classes = _wui_class(
        np.array([0.0, 0.35, 0.90, 0.02]),
        np.array([0.95, 0.55, 0.02, 0.05]),
        np.array([1500.0, 120.0, 800.0, 2000.0]),
    )
    assert classes == ["wildland", "wui_interface", "urban_core", "non_burnable"]


def test_ranking_shares_out_ties_and_splits_big_from_small_days():
    from firerisk.ranking import rank_one, top_share

    y = np.array([1, 0, 0, 0] * 5)
    assert top_share(y, np.zeros(20), 0.25) == pytest.approx(0.25)  # a constant score earns only its fair share
    assert top_share(y, y.astype(float), 0.25) == 1.0

    df = pd.DataFrame({"target_date": ["a"] * 4 + ["b"] * 4, "y_true": [1, 0, 0, 0, 1, 1, 0, 0],
                       "s": [9, 1, 2, 3, 0, 0, 5, 6]})
    got = rank_one(df, "s", big_day=2)
    assert (got["within_day_auc_small_days"], got["within_day_auc_big_days"]) == (1.0, 0.0)


def test_area_ratio_compares_new_ground_with_new_ground(tmp_path):
    import rasterio
    from firerisk.spread_diagnostics import compute_diagnostics

    fuel = tmp_path / "fuel.tif"
    with rasterio.open(fuel, "w", driver="GTiff", width=20, height=20, count=1, dtype="int16", crs="EPSG:5070",
                       transform=rasterio.Affine(30, 0, 0, 0, -30, 600)) as out:
        out.write(np.full((1, 20, 20), 122, dtype="int16"))
    start, seen, chance = np.zeros((20, 20), bool), np.zeros((20, 20), bool), np.zeros((20, 20), "float32")
    start[:10] = seen[:10] = True
    seen[10], chance[:12] = True, 1.0  # one new row seen, two new rows simulated
    np.savez(tmp_path / "ridge-1.npz", chance=chance, start=start, seen=seen, x0=0.0, y0=0.0)
    pd.DataFrame([{"window": "ridge-1", "hours": 12, "model_overlap": 0.5, "ring_overlap": 0.5}]).to_csv(tmp_path / "scores.csv", index=False)
    assert compute_diagnostics(tmp_path, fuel)["windows"][0]["area_ratio"] == 2.0
