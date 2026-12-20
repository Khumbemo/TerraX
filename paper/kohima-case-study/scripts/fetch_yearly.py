"""Red, green, blue, NIR and SCL over Kohima district's box for one date, for the yearly labelling views: both tiles
(46REP, 46RFP), the latest processing version of each, on the same 10 m grid as the main images.

Usage: python fetch_yearly.py YYYYMMDD out.npz
"""
import re
import sys
import urllib.request

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import Resampling
from rasterio.warp import reproject
from rasterio.windows import from_bounds

BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
day, out = sys.argv[1], sys.argv[2]
ref = np.load("dl/district_20180104.npz")
dst_t = Affine(*ref["transform"])
h, w = ref["red"].shape
box = (dst_t.c, dst_t.f + h * dst_t.e, dst_t.c + w * dst_t.a, dst_t.f)
ym = f"{day[:4]}/{int(day[4:6])}"
arrays = {b: np.zeros((h, w), dtype="uint16") for b in ("B04", "B03", "B02", "B08")}
arrays["SCL"] = np.zeros((h, w), dtype="uint8")
used = []
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    for tile in ("46/R/EP", "46/R/FP"):
        xml = urllib.request.urlopen(f"{BUCKET}/?list-type=2&prefix=sentinel-s2-l2a-cogs/{tile}/{ym}/&delimiter=/").read().decode()
        name = max(n for n in set(re.findall(r"S2[AB]_46R[EF]P_\d{8}_\d_L2A", xml)) if n[10:18] == day)
        used.append(name)
        for b, arr in arrays.items():
            with rasterio.open(f"/vsicurl/{BUCKET}/sentinel-s2-l2a-cogs/{tile}/{ym}/{name}/{b}.tif") as src:
                win = from_bounds(*box, src.transform).intersection(rasterio.windows.Window(0, 0, src.width, src.height))
                tmp = np.zeros_like(arr)
                reproject(src.read(1, window=win), tmp, src_transform=src.window_transform(win), src_crs=src.crs, dst_transform=dst_t,
                          dst_crs=src.crs, resampling=Resampling.nearest, src_nodata=0, dst_nodata=0)
            fill = (arr == 0) & (tmp != 0)
            arr[fill] = tmp[fill]
np.savez_compressed(out, red=arrays["B04"], green=arrays["B03"], blue=arrays["B02"], nir=arrays["B08"], scl=arrays["SCL"], scenes=np.array(used))
print(day, used, "clear %.1f %%" % (100 * np.isin(arrays["SCL"], [4, 5, 6]).mean()))
