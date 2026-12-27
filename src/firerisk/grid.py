"""The 1 km analysis grid in California Albers (EPSG:3310)."""
import geopandas as gpd
import numpy as np
from shapely import box as box_array
from shapely.geometry import box

CRS = "EPSG:3310"
SIZE = 1000
_OFFSET, _STRIDE = 10_000, 100_000  # keeps row/col positive and ids unique anywhere in California


def cell_id_for(x, y):
    """Cell id(s) for EPSG:3310 coordinates. A cell owns its west and south edges."""
    col = np.floor(np.asarray(x) / SIZE).astype("int64")
    row = np.floor(np.asarray(y) / SIZE).astype("int64")
    return (row + _OFFSET) * _STRIDE + (col + _OFFSET)


def cells_from_ids(cell_ids) -> gpd.GeoDataFrame:
    """The squares behind cell ids (the inverse of cell_id_for), so no boundary file is needed."""
    ids = np.asarray(cell_ids, dtype="int64")
    x, y = (ids % _STRIDE - _OFFSET) * SIZE, (ids // _STRIDE - _OFFSET) * SIZE
    return gpd.GeoDataFrame({"cell_id": ids}, geometry=box_array(x, y, x + SIZE, y + SIZE), crs=CRS)


def read_county(path) -> gpd.GeoDataFrame:
    """The LA County feature of a boundary file; the Census file holds every US county."""
    gdf = gpd.read_file(path)
    if {"STATEFP", "COUNTYFP"} <= set(gdf.columns):
        gdf = gdf[(gdf.STATEFP == "06") & (gdf.COUNTYFP == "037")]
    if len(gdf) != 1:
        raise SystemExit(f"expected one LA County feature in {path}, got {len(gdf)}")
    return gdf


def build_grid(boundary: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Every cell that intersects the boundary."""
    area = boundary.to_crs(CRS).union_all()
    x0, y0, x1, y1 = (int(np.floor(v / SIZE)) for v in area.bounds)
    cols, rows = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
    cols, rows = cols.ravel(), rows.ravel()
    cells = gpd.GeoDataFrame(
        {"cell_id": cell_id_for(cols * SIZE, rows * SIZE), "row": rows, "col": cols},
        geometry=[box(c * SIZE, r * SIZE, (c + 1) * SIZE, (r + 1) * SIZE) for c, r in zip(cols, rows)],
        crs=CRS,
    )
    return cells[cells.intersects(area)].reset_index(drop=True)
