"""Raw red (B04), NIR (B08) and SCL for the 20 x 20 km box, as stored (no scaling), SCL resampled to 10 m (nearest)."""
import sys

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.windows import from_bounds

BASE = "https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/46/R/FP"
x, y = Transformer.from_crs(4326, 32646, always_xy=True).transform(94.108, 25.674)
# Snap the box to the 10 m grid (tile origin is a multiple of 10 m), 2,000 x 2,000 cells.
x0, y1 = 10 * round((x - 10_000) / 10), 10 * round((y + 10_000) / 10)
BOX = (x0, y1 - 20_000, x0 + 20_000, y1)
scene, out = sys.argv[1], sys.argv[2]
ym = f"{scene[10:14]}/{int(scene[14:16])}"
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    bands = {}
    for b in ("B04", "B08"):
        with rasterio.open(f"/vsicurl/{BASE}/{ym}/{scene}/{b}.tif") as src:
            w = from_bounds(*BOX, src.transform)
            bands[b] = src.read(1, window=w)
            transform = src.window_transform(w)
            crs = src.crs
    with rasterio.open(f"/vsicurl/{BASE}/{ym}/{scene}/SCL.tif") as src:
        scl = src.read(1, window=from_bounds(*BOX, src.transform), out_shape=bands["B04"].shape, resampling=Resampling.nearest)
np.savez_compressed(out, red=bands["B04"], nir=bands["B08"], scl=scl, transform=np.array(transform)[:6], crs=str(crs), box=np.array(BOX))
print(scene, bands["B04"].shape, transform.c, transform.f, crs)
