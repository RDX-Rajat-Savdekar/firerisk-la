"""static_cells: terrain and fuel per 1 km cell from LANDFIRE rasters.

Run: python -m firerisk.static  (writes data/processed/static_cells.parquet)

INPUTS (placed by hand; endpoints and sizes checked 2026-12-25)

1. data/raw/boundary/ - US Census 2024 cartographic county file (1:500k, clipped to shoreline).
   https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip  (11,626,066 bytes)
   Leave it zipped. LA County (STATEFP 06, COUNTYFP 037) is selected here.

2. data/processed/landfire/ - built by `python -m firerisk.landfire` (route C below). LANDFIRE FBFM40 and canopy cover (LF2024), elevation, slope degrees and
   aspect (LF2020). Extract any zip so the .tif files are on disk.

   Route A, LANDFIRE Product Service (only the LA area, one 5-band GeoTIFF):
     Guide: https://lfps.usgs.gov/LFProductsServiceUserGuide.pdf ; layer names: https://lfps.usgs.gov/api/products
     Submit (your own email is required; keep this layer order; URL-encode the spaces):
       https://lfps.usgs.gov/api/job/submit?Email=YOU
         &Layer_List=LF2020_Elev;LF2020_SlpD;LF2020_Asp;LF2024_FBFM40;LF2024_CC
         &Area_of_Interest=-119.0 32.7 -117.6 34.9          (W S E N, WGS84)
     Poll https://lfps.usgs.gov/api/job/status?JobId=<jobId> until Succeeded, download <jobId>.zip
     within 6 hours. Size: roughly 400 MB uncompressed (estimate from pixel count, not measured).
     CAVEAT: the guide states a 50 km2 area limit, far below this box; the web form's code only
     rejects when area > 50 AND layers > 15. Not tested. If the job is refused, use route B.

   Route B, full CONUS zips from https://www.landfire.gov/data/FullExtentDownloads (about 28.4 GB),
     prefix https://www.landfire.gov/data-downloads/
       CONUS_Topo_LF2020/LF2020_Elev_CONUS.zip   9,012,617,642 bytes
       CONUS_Topo_LF2020/LF2020_SlpD_CONUS.zip   5,213,368,733 bytes
       CONUS_Topo_LF2020/LF2020_Asp_CONUS.zip    8,839,412,404 bytes
       CONUS_LF2024/LF2024_FBFM40_CONUS.zip      3,358,372,323 bytes
       CONUS_LF2024/LF2024_CC_CONUS.zip          1,986,573,231 bytes

   Route C (used; firerisk.landfire): public ImageServers, no email, native 30 m pixels clipped to the county.
     https://lfps.usgs.gov/arcgis/rest/services/{Landfire_Topo,Landfire_LF2024}/<layer>_CONUS/ImageServer

METHOD: rasters are never resampled; cells are reprojected to each raster's CRS and summarised with
exactextract (coverage-weighted). Mode for FBFM40; mean for canopy cover, elevation, slope;
northness = mean cos(aspect), eastness = mean sin(aspect), flat pixels (-1) counting as 0.
No-data pixels are ignored; a cell with no valid pixel gets a null.
"""
import argparse
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from exactextract import exact_extract
from exactextract.raster import NumPyRasterSource
from rasterio.windows import Window, from_bounds

from firerisk.grid import build_grid, read_county
from firerisk.provenance import RAW

PROCESSED = RAW.parent / "processed"
# Order matches the Layer_List in the route A request above.
LAYERS = ("Elev", "SlpD", "Asp", "FBFM40", "CC")
VALID_RANGE = {"Elev": (-500, 5000), "SlpD": (0, 90), "Asp": (-1, 360), "FBFM40": (91, 204), "CC": (0, 100)}
FILL = (-9999, -32768, 32767)  # LANDFIRE fill values, masked even if the file declares only one


def load_boundary(directory: Path) -> gpd.GeoDataFrame:
    files = sorted(p for p in directory.glob("*") if p.suffix.lower() in {".zip", ".shp", ".gpkg", ".geojson"})
    if len(files) != 1:
        raise SystemExit(f"expected exactly one boundary file in {directory}, found {[f.name for f in files]}")
    return read_county(files[0])


def find_layers(directory: Path) -> dict[str, tuple[Path, int]]:
    """layer -> (file, band). Either one file per layer (name contains _<layer>) or one 5-band file."""
    tifs = sorted(directory.rglob("*.tif"))
    if len(tifs) == 1:
        with rasterio.open(tifs[0]) as src:
            if src.count == len(LAYERS):
                names = [(d or "").lower() for d in src.descriptions]
                found = {l: i + 1 for l in LAYERS for i, d in enumerate(names) if f"_{l.lower()}" in d}
                if len(set(found.values())) != len(LAYERS):  # unnamed bands: trust the request order
                    found = {l: i + 1 for i, l in enumerate(LAYERS)}
                return {l: (tifs[0], b) for l, b in found.items()}
    out = {}
    for layer in LAYERS:
        match = [p for p in tifs if f"_{layer.lower()}_" in f"_{p.stem.lower()}_"]
        if len(match) != 1:
            raise SystemExit(f"need exactly one {layer} GeoTIFF in {directory}, found {[p.name for p in match]}")
        out[layer] = (match[0], 1)
    return out


def read_window(path: Path, band: int, cells: gpd.GeoDataFrame, layer: str):
    """The part of one band under the cells, as float with NaN for no-data."""
    with rasterio.open(path) as src:
        if src.crs is None:
            raise SystemExit(f"{path.name} has no CRS")
        x0, y0, x1, y1 = cells.to_crs(src.crs).total_bounds
        b = src.bounds
        if x0 < b.left or y0 < b.bottom or x1 > b.right or y1 > b.top:
            raise SystemExit(f"{path.name} does not cover the whole county grid")
        win = from_bounds(x0, y0, x1, y1, transform=src.transform)
        col, row = int(np.floor(win.col_off)), int(np.floor(win.row_off))
        win = Window(col, row, int(np.ceil(win.col_off + win.width)) - col, int(np.ceil(win.row_off + win.height)) - row)
        win = win.intersection(Window(0, 0, src.width, src.height))
        data = src.read(band, window=win, masked=True).astype("float32").filled(np.nan)
        bounds = rasterio.windows.bounds(win, src.transform)
        crs = src.crs
    data[np.isin(data, FILL)] = np.nan
    valid = data[~np.isnan(data)]
    lo, hi = VALID_RANGE[layer]
    if valid.size and (valid.min() < lo or valid.max() > hi):
        raise SystemExit(f"{path.name} band {band} is not {layer}: values {valid.min()}..{valid.max()}, expected {lo}..{hi}")
    return data, bounds, crs


def zonal(data, bounds, crs, cells: gpd.GeoDataFrame, stat: str) -> np.ndarray:
    xmin, ymin, xmax, ymax = bounds
    source = NumPyRasterSource(data, xmin, ymin, xmax, ymax, nodata=np.nan, srs_wkt=crs.to_wkt())
    # densify first so 1 km edges stay faithful after reprojection
    polys = gpd.GeoDataFrame(geometry=cells.geometry.segmentize(100), crs=cells.crs).to_crs(crs)
    return exact_extract(source, polys, [stat], output="pandas")[stat].to_numpy(dtype="float64")


def build_static_cells(boundary: gpd.GeoDataFrame, landfire_dir: Path) -> pd.DataFrame:
    cells = build_grid(boundary)
    layers = find_layers(landfire_dir)
    out = pd.DataFrame({"cell_id": cells.cell_id.astype("int64")})

    def stat(layer, how, transform=None):
        data, bounds, crs = read_window(*layers[layer], cells, layer)
        return zonal(transform(data) if transform else data, bounds, crs, cells, how)

    def aspect_part(fn):
        return lambda a: np.where(a < 0, 0.0, fn(np.radians(a))).astype("float32")  # NaN stays NaN

    out["fuel_model_mode"] = pd.array(stat("FBFM40", "mode"), dtype="Float64").astype("Int16")
    out["canopy_cover_mean"] = stat("CC", "mean")
    out["elev_mean_m"] = stat("Elev", "mean")
    out["slope_mean_deg"] = stat("SlpD", "mean")
    out["northness"] = stat("Asp", "mean", aspect_part(np.cos))
    out["eastness"] = stat("Asp", "mean", aspect_part(np.sin))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build static_cells.parquet")
    ap.add_argument("--boundary-dir", type=Path, default=RAW / "boundary")
    ap.add_argument("--landfire-dir", type=Path, default=PROCESSED / "landfire")
    ap.add_argument("--out", type=Path, default=PROCESSED / "static_cells.parquet")
    args = ap.parse_args(argv)
    table = build_static_cells(load_boundary(args.boundary_dir), args.landfire_dir)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_name(args.out.name + ".tmp")
    table.to_parquet(tmp, index=False)
    tmp.replace(args.out)
    print(f"{len(table)} cells -> {args.out}; null cells per column: {table.isna().sum().to_dict()}")


if __name__ == "__main__":
    main()
