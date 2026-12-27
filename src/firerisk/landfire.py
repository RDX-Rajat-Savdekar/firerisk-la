"""Clipped LANDFIRE layers from the public USGS ImageServers (no account, no email).

Run: python -m firerisk.landfire  (tiles as received in data/raw/landfire_tiles/, one mosaic per layer
in data/processed/landfire/)

The request is in the service's native CRS (EPSG:5070) and snapped to its 30 m pixel grid,
so the pixels returned are the stored ones, not resampled.
"""
import math
from pathlib import Path

import requests
from rasterio.merge import merge
from requests.adapters import HTTPAdapter, Retry

from firerisk.grid import build_grid
from firerisk.provenance import RAW, save_raw
from firerisk.static import LAYERS, PROCESSED, load_boundary

BASE = "https://lfps.usgs.gov/arcgis/rest/services"
SERVICES = {"Elev": "Landfire_Topo/LF2020_Elev_CONUS", "SlpD": "Landfire_Topo/LF2020_SlpD_CONUS",
            "Asp": "Landfire_Topo/LF2020_Asp_CONUS", "FBFM40": "Landfire_LF2024/LF2024_FBFM40_CONUS",
            "CC": "Landfire_LF2024/LF2024_CC_CONUS"}
ORIGIN, PIXEL = (-2362425, 221265), 30  # lower-left corner of the service rasters
MARGIN_M = 300
TILE_PX = 3000
OUT = PROCESSED / "landfire"
HTTP = requests.Session()  # the service answers some exports with a passing HTTP 500
HTTP.mount("https://", HTTPAdapter(max_retries=Retry(total=6, backoff_factor=3, status_forcelist=[500, 502, 503, 504])))


def export_params(bounds) -> dict:
    """exportImage parameters for the smallest native-pixel window containing `bounds` (EPSG:5070)."""
    low = [o + math.floor((v - o) / PIXEL) * PIXEL for v, o in zip(bounds[:2], ORIGIN)]
    high = [o + math.ceil((v - o) / PIXEL) * PIXEL for v, o in zip(bounds[2:], ORIGIN)]
    return {"bbox": ",".join(map(str, low + high)), "bboxSR": 5070, "imageSR": 5070,
            "size": ",".join(str((h - l) // PIXEL) for l, h in zip(low, high)),
            "format": "tiff", "pixelType": "S16", "noData": -9999,
            "interpolation": "RSP_NearestNeighbor", "renderingRule": '{"rasterFunction":"None"}', "f": "image"}


def tiles(params: dict, side: int = TILE_PX) -> list[dict]:
    """The same window cut into requests of at most side x side pixels (large exports return HTTP 500)."""
    x0, y0, x1, y1 = map(int, params["bbox"].split(","))
    step = side * PIXEL
    return [params | {"bbox": f"{x},{y},{min(x + step, x1)},{min(y + step, y1)}",
                      "size": f"{(min(x + step, x1) - x) // PIXEL},{(min(y + step, y1) - y) // PIXEL}"}
            for y in range(y0, y1, step) for x in range(x0, x1, step)]


def _tile(layer: str, stem: str, i: int, params: dict) -> Path:
    path = RAW / "landfire_tiles" / f"{stem}_t{i}.tif"
    if path.exists():
        return path
    r = HTTP.get(f"{BASE}/{SERVICES[layer]}/ImageServer/exportImage", params=params, timeout=600)
    r.raise_for_status()
    if r.content[:4] not in (b"II*\x00", b"MM\x00*"):  # errors come back as JSON with HTTP 200
        raise RuntimeError(f"{layer}: not a TIFF: {r.content[:300]!r}")
    return save_raw("landfire_tiles", path.name, r.content, r.url)


def main() -> None:
    cells = build_grid(load_boundary(RAW / "boundary"))
    x0, y0, x1, y1 = cells.to_crs("EPSG:5070").total_bounds
    params = export_params((x0 - MARGIN_M, y0 - MARGIN_M, x1 + MARGIN_M, y1 + MARGIN_M))
    OUT.mkdir(parents=True, exist_ok=True)
    for layer in LAYERS:
        stem = f"{SERVICES[layer].split('/')[1].removesuffix('_CONUS')}_LAclip"
        out = OUT / f"{stem}.tif"
        if not out.exists():
            paths = [_tile(layer, stem, i, t) for i, t in enumerate(tiles(params))]
            tmp = out.with_name(out.name + ".tmp")  # an interrupted merge must not pass for a finished mosaic
            merge(paths, dst_path=tmp, nodata=-9999, dst_kwds={"driver": "GTiff", "compress": "deflate"})
            tmp.replace(out)
        print(f"{out.name}: {out.stat().st_size / 1e6:.1f} MB, {params['size']} px")


if __name__ == "__main__":
    main()
