"""Blue (B02) and green (B03) over Kohima district's box, same grid and scenes as fetch_district.py, for the labelling
aids. Reads only the window over the box from each tile.

Usage: python fetch_rgb.py YYYYMMDD S2A|S2B out.npz EP-version FP-version
"""
import sys

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.warp import reproject
from rasterio.windows import from_bounds

BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs"
day, sat, out, vep, vfp = sys.argv[1:6]
ref = np.load(f"dl/district_{day}.npz")
dst_t = Affine(*ref["transform"])
h, w = ref["red"].shape
box = (dst_t.c, dst_t.f + h * dst_t.e, dst_t.c + w * dst_t.a, dst_t.f)
ym = f"{day[:4]}/{int(day[4:6])}"
arrays = {b: np.zeros((h, w), dtype="uint16") for b in ("B02", "B03")}
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    for tile, v in (("46/R/EP", vep), ("46/R/FP", vfp)):
        name = f"{sat}_46R{tile[-2:]}_{day}_{v}_L2A"
        for b, arr in arrays.items():
            with rasterio.open(f"/vsicurl/{BUCKET}/{tile}/{ym}/{name}/{b}.tif") as src:
                win = from_bounds(*box, src.transform).intersection(rasterio.windows.Window(0, 0, src.width, src.height))
                data = src.read(1, window=win)
                tmp = np.zeros_like(arr)
                reproject(data, tmp, src_transform=src.window_transform(win), src_crs=src.crs, dst_transform=dst_t, dst_crs=src.crs,
                          resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
            fill = (arr == 0) & (tmp != 0)
            arr[fill] = tmp[fill]
np.savez_compressed(out, blue=arrays["B02"], green=arrays["B03"])
print(day, "with data %.1f %%" % (100 * (arrays["B02"] > 0).mean()))
