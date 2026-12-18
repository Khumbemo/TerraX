"""Red (B04), NIR (B08) and SCL over Kohima district's bounding box from tiles 46REP and 46RFP of one day, mosaicked on
one 10 m UTM 46N grid (both tiles are in zone 46 on the same 10 m lattice, so values are copied, not resampled; SCL is
20 m, nearest). Where the tiles overlap, the first tile with data is kept.

Usage: python fetch_district.py YYYYMMDD S2A|S2B out.npz [EP-version FP-version]
(the archive's version suffix per tile, default 0; ESA's reprocessed scenes are _1 or _2)
"""
import json
import sys

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_geom
from shapely.geometry import shape

BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs"
day, sat, out = sys.argv[1], sys.argv[2], sys.argv[3]
version = dict(zip(("46/R/EP", "46/R/FP"), sys.argv[4:6] or ("0", "0")))
with open("district/kohima_district.geojson") as f:
    district = json.load(f)["features"][0]["geometry"]
x0, y0, x1, y1 = shape(transform_geom("EPSG:4326", "EPSG:32646", district)).bounds
x0, y1 = 10 * np.floor(x0 / 10) - 100, 10 * np.ceil(y1 / 10) + 100
w, h = int(np.ceil((x1 + 100 - x0) / 10)), int(np.ceil((y1 - (y0 - 100)) / 10))
dst_t = from_origin(x0, y1, 10, 10)
ym = f"{day[:4]}/{int(day[4:6])}"
arrays = {b: np.zeros((h, w), dtype="uint16") for b in ("B04", "B08")}
arrays["SCL"] = np.zeros((h, w), dtype="uint8")
used = []
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    for tile in ("46/R/EP", "46/R/FP"):
        name = f"{sat}_{tile.replace('/', '')[:2]}{tile[3]}{tile[5:]}_{day}_{version[tile]}_L2A"
        used.append(name)
        for b, arr in arrays.items():
            with rasterio.open(f"/vsicurl/{BUCKET}/{tile}/{ym}/{name}/{b}.tif") as src:
                tmp = np.zeros_like(arr)
                reproject(rasterio.band(src, 1), tmp, dst_transform=dst_t, dst_crs="EPSG:32646", resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
            fill = (arr == 0) & (tmp != 0)
            arr[fill] = tmp[fill]
np.savez_compressed(out, red=arrays["B04"], nir=arrays["B08"], scl=arrays["SCL"], transform=np.array(dst_t)[:6], scenes=np.array(used))
print(day, used, (h, w), "with data %.1f %%" % (100 * (arrays["B04"] > 0).mean()))
