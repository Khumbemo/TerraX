"""Clear-sky share of a 20 x 20 km box centred on Kohima, per Sentinel-2 L2A scene (SCL band, 20 m)."""
import sys

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.windows import from_bounds

BASE = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/46/R/FP"
x, y = Transformer.from_crs(4326, 32646, always_xy=True).transform(94.108, 25.674)
half = 10_000
BOX = (x - half, y - half, x + half, y + half)
# SCL classes: 0 no data, 1 saturated, 2 dark, 3 cloud shadow, 4 vegetation, 5 bare, 6 water, 7 unclassified,
# 8 cloud medium, 9 cloud high, 10 thin cirrus, 11 snow.
CLEAR = [4, 5, 6]
for scene in sys.argv[1:]:
    ym = f"{scene[10:14]}/{int(scene[14:16])}"
    url = f"/vsicurl/{BASE}/{ym}/{scene}/SCL.tif"
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(url) as src:
        scl = src.read(1, window=from_bounds(*BOX, src.transform))
    clear, cloud, shadow, nodata = (100 * np.isin(scl, c).mean() for c in (CLEAR, [8, 9, 10], [3], [0]))
    print(f"{scene}  clear {clear:5.1f} %  cloud {cloud:5.1f} %  shadow {shadow:4.1f} %  nodata {nodata:5.1f} %")
