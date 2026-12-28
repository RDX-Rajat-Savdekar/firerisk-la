"""Wildland-Urban Interface (WUI) features from native 30 m LANDFIRE FBFM40.

Computes per-1-km-cell urban fraction, burnable fraction, distance to urban (fuel 91),
distance to burnable vegetation (urban penetration depth), shared 30 m interface edge density,
fuel heterogeneity (Shannon entropy), and 3 km neighborhood fuel fractions.

NOTE: LANDFIRE fuel code 91 (NB1) is a remote-sensing proxy for developed/urban land cover,
NOT parcel-level building footprints, roof material, or defensible-space inspections.
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import xy as rxy
from scipy.ndimage import distance_transform_edt, uniform_filter

from firerisk.grid import build_grid, cell_id_for

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"
BOUNDARY = ROOT / "data" / "raw" / "boundary" / "cb_2024_us_county_500k.zip"
FBFM_PATH = PROCESSED / "landfire" / "LF2024_FBFM40_LAclip.tif"
OUT_PATH = PROCESSED / "wui_cells.parquet"

# FBFM40 groups (Scott & Burgan 2005)
# 91 = Urban/Developed, 92 = Snow/Ice, 93 = Agriculture, 98 = Open Water, 99 = Barren
# 101-109 Grass, 121-124 Grass-Shrub, 141-149 Shrub, 161-165 Timber-Understory, 181-189 Timber Litter, 201-204 Slash


def _wui_class(frac_urban: np.ndarray, frac_burn: np.ndarray, dist_to_burn_m: np.ndarray) -> list[str]:
    out = []
    for fu, fb, db in zip(frac_urban, frac_burn, dist_to_burn_m):
        if np.isnan(fu) or np.isnan(fb):
            out.append("missing")
        elif fu >= 0.50 and fb < 0.15 and (np.isnan(db) or db > 300.0):
            out.append("urban_core")
        elif (0.05 <= fu < 0.85 and fb >= 0.15) or (fu >= 0.20 and not np.isnan(db) and db <= 300.0):
            out.append("wui_interface")
        elif fb >= 0.50:
            out.append("wildland")
        else:
            out.append("non_burnable")
    return out


def compute_wui(fbfm_path: Path = FBFM_PATH, boundary_path: Path = BOUNDARY) -> pd.DataFrame:
    """Aggregate native 30 m LANDFIRE FBFM40 into WUI metrics for each 1 km LA County grid cell."""
    if not fbfm_path.is_file():
        raise FileNotFoundError(f"Missing FBFM40 raster: {fbfm_path}")

    counties = gpd.read_file(boundary_path)
    if "STATEFP" in counties.columns and "COUNTYFP" in counties.columns:
        counties = counties[(counties["STATEFP"] == "06") & (counties["COUNTYFP"] == "037")]
    grid = build_grid(counties)
    cell_ids = grid["cell_id"].to_numpy()
    cell_to_idx = {int(cid): i for i, cid in enumerate(cell_ids)}
    n_cells = len(cell_ids)

    with rasterio.open(fbfm_path) as src:
        fuel = src.read(1)
        nodata = src.nodata
        transform = src.transform
        px_x = abs(transform.a)
        px_y = abs(transform.e)
        crs = src.crs

    valid = (fuel != nodata) & (fuel > 0) if nodata is not None else (fuel > 0)
    is_urban = valid & (fuel == 91)
    is_burn = valid & (fuel >= 100)
    is_grass = valid & (fuel >= 101) & (fuel <= 109)
    is_grsh = valid & (fuel >= 121) & (fuel <= 124)
    is_shrub = valid & (fuel >= 141) & (fuel <= 149)
    is_timber = valid & (fuel >= 161) & (fuel <= 204)

    # Distance transforms on native 30 m grid (in metres)
    # distance_transform_edt gives distance to nearest False pixel, so invert masks.
    dist_to_urban_m = distance_transform_edt(~is_urban, sampling=(px_y, px_x)).astype(np.float32)
    dist_to_burn_m = distance_transform_edt(~is_burn, sampling=(px_y, px_x)).astype(np.float32)

    # Shared 30 m pixel boundaries between urban (91) and burnable (>=100)
    h_edge = (is_urban[:, :-1] & is_burn[:, 1:]) | (is_burn[:, :-1] & is_urban[:, 1:])
    v_edge = (is_urban[:-1, :] & is_burn[1:, :]) | (is_burn[:-1, :] & is_urban[1:, :])
    edge_len_m = np.zeros(fuel.shape, dtype=np.float32)
    edge_len_m[:, :-1] += h_edge.astype(np.float32) * px_y
    edge_len_m[:-1, :] += v_edge.astype(np.float32) * px_x

    # Map every valid 30 m pixel center to its 1 km EPSG:3310 grid cell
    rows, cols = np.nonzero(valid)
    xs, ys = rxy(transform, rows, cols, offset="center")
    xs = np.asarray(xs, dtype=np.float64)
    ys = np.asarray(ys, dtype=np.float64)

    from pyproj import Transformer
    from firerisk.grid import CRS as GRID_CRS

    tf = Transformer.from_crs(crs, GRID_CRS, always_xy=True)
    gx, gy = tf.transform(xs, ys)
    cids = cell_id_for(gx, gy)

    # Fast vectorized mapping via sorted cell_ids
    order = np.argsort(cell_ids)
    sorted_ids = cell_ids[order]
    pos = np.searchsorted(sorted_ids, cids)
    in_bounds = pos < n_cells
    matched = np.zeros(len(cids), dtype=bool)
    matched[in_bounds] = sorted_ids[pos[in_bounds]] == cids[in_bounds]

    idx = order[pos[matched]]
    rr = rows[matched]
    cc = cols[matched]

    counts = np.bincount(idx, minlength=n_cells).astype(np.float64)
    urban_c = np.bincount(idx, weights=is_urban[rr, cc], minlength=n_cells)
    burn_c = np.bincount(idx, weights=is_burn[rr, cc], minlength=n_cells)
    grass_c = np.bincount(idx, weights=is_grass[rr, cc], minlength=n_cells)
    grsh_c = np.bincount(idx, weights=is_grsh[rr, cc], minlength=n_cells)
    shrub_c = np.bincount(idx, weights=is_shrub[rr, cc], minlength=n_cells)
    timber_c = np.bincount(idx, weights=is_timber[rr, cc], minlength=n_cells)
    edge_sum_m = np.bincount(idx, weights=edge_len_m[rr, cc], minlength=n_cells)
    d_urb_sum = np.bincount(idx, weights=dist_to_urban_m[rr, cc], minlength=n_cells)
    d_burn_sum = np.bincount(idx, weights=dist_to_burn_m[rr, cc], minlength=n_cells)

    # Minimum distance to burnable/urban per cell
    d_urb_min = np.full(n_cells, np.inf, dtype=np.float64)
    np.minimum.at(d_urb_min, idx, dist_to_urban_m[rr, cc])
    d_urb_min = np.where(np.isfinite(d_urb_min), d_urb_min, np.nan)

    d_burn_min = np.full(n_cells, np.inf, dtype=np.float64)
    np.minimum.at(d_burn_min, idx, dist_to_burn_m[rr, cc])
    d_burn_min = np.where(np.isfinite(d_burn_min), d_burn_min, np.nan)

    # Fractions
    with np.errstate(divide="ignore", invalid="ignore"):
        frac_urban = np.where(counts > 0, urban_c / counts, np.nan)
        frac_burn = np.where(counts > 0, burn_c / counts, np.nan)
        frac_grass = np.where(counts > 0, grass_c / counts, np.nan)
        frac_grsh = np.where(counts > 0, grsh_c / counts, np.nan)
        frac_shrub = np.where(counts > 0, shrub_c / counts, np.nan)
        frac_timber = np.where(counts > 0, timber_c / counts, np.nan)
        frac_other_unburn = np.where(counts > 0, np.clip(1.0 - frac_urban - frac_burn, 0.0, 1.0), np.nan)
        dist_urb_mean = np.where(counts > 0, d_urb_sum / counts, np.nan)
        dist_burn_mean = np.where(counts > 0, d_burn_sum / counts, np.nan)
        cell_area_km2 = np.where(counts > 0, counts * (px_x * px_y) / 1e6, np.nan)
        wui_edge_density = np.where(counts > 0, (edge_sum_m / 1000.0) / np.maximum(cell_area_km2, 0.05), np.nan)

    # Shannon fuel-group entropy inside each 1 km cell (heterogeneity proxy)
    p_stack = np.vstack([frac_urban, frac_grass, frac_grsh, frac_shrub, frac_timber, frac_other_unburn])
    with np.errstate(divide="ignore", invalid="ignore"):
        entropy = -np.nansum(np.where(p_stack > 1e-9, p_stack * np.log(np.maximum(p_stack, 1e-9)), 0.0), axis=0)
    entropy = np.where(counts > 0, entropy, np.nan)

    # 3 km (3x3 cell) neighborhood urban & burnable fractions on grid (row, col)
    g_row = grid["row"].to_numpy()
    g_col = grid["col"].to_numpy()
    r0, c0 = g_row.min(), g_col.min()
    H = int(g_row.max() - r0 + 1)
    W = int(g_col.max() - c0 + 1)
    urb_img = np.zeros((H, W), dtype=np.float64)
    burn_img = np.zeros((H, W), dtype=np.float64)
    mask_img = np.zeros((H, W), dtype=np.float64)
    valid_cell = counts > 0
    urb_img[g_row[valid_cell] - r0, g_col[valid_cell] - c0] = frac_urban[valid_cell]
    burn_img[g_row[valid_cell] - r0, g_col[valid_cell] - c0] = frac_burn[valid_cell]
    mask_img[g_row[valid_cell] - r0, g_col[valid_cell] - c0] = 1.0
    m_avg = uniform_filter(mask_img, size=3, mode="constant", cval=0.0)
    u_avg = uniform_filter(urb_img, size=3, mode="constant", cval=0.0)
    b_avg = uniform_filter(burn_img, size=3, mode="constant", cval=0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        nbr_urban = np.where(m_avg > 0, u_avg / m_avg, np.nan)[g_row - r0, g_col - c0]
        nbr_burn = np.where(m_avg > 0, b_avg / m_avg, np.nan)[g_row - r0, g_col - c0]

    wui_classes = _wui_class(frac_urban, frac_burn, dist_burn_mean)
    is_wui_if = np.array([c == "wui_interface" for c in wui_classes], dtype=np.int8)

    df = pd.DataFrame({
        "cell_id": cell_ids.astype(np.int64),
        "n_pixels_30m": counts.astype(np.int32),
        "frac_urban_91": frac_urban.astype(np.float32),
        "frac_burnable": frac_burn.astype(np.float32),
        "frac_grass": frac_grass.astype(np.float32),
        "frac_grass_shrub": frac_grsh.astype(np.float32),
        "frac_shrub": frac_shrub.astype(np.float32),
        "frac_timber": frac_timber.astype(np.float32),
        "frac_other_unburnable": frac_other_unburn.astype(np.float32),
        "fuel_entropy": entropy.astype(np.float32),
        "dist_to_urban_m": dist_urb_mean.astype(np.float32),
        "dist_to_urban_min_m": d_urb_min.astype(np.float32),
        "dist_to_burnable_m": dist_burn_mean.astype(np.float32),
        "dist_to_burnable_min_m": d_burn_min.astype(np.float32),
        "wui_edge_density_km_km2": wui_edge_density.astype(np.float32),
        "nbr_urban_frac_3km": nbr_urban.astype(np.float32),
        "nbr_burnable_frac_3km": nbr_burn.astype(np.float32),
        "is_wui_interface": is_wui_if,
        "wui_class": wui_classes,
    })
    return df


def main() -> None:
    df = compute_wui()
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(OUT_PATH, index=False)
    summary = {
        "n_cells": int(len(df)),
        "class_counts": df["wui_class"].value_counts().to_dict(),
        "total_30m_pixels": int(df["n_pixels_30m"].sum()),
        "mean_wui_edge_density": float(df["wui_edge_density_km_km2"].mean()),
        "proxy_note": "Derived from LANDFIRE LF2024 FBFM40 code 91 (urban/developed), not parcel-level building footprints.",
    }
    print(json.dumps(summary, indent=2))
    print(f"Wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
