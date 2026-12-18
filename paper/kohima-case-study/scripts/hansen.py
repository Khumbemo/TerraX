"""Hansen GFC v1.13 loss year and data mask, warped (nearest) onto the 10 m UTM grid of a TerraX input.

Usage: python hansen.py [reference.tif] [out.npz]   (defaults: the 20 km box)
"""
import sys

import numpy as np
import rasterio
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import from_bounds

URL = "/vsicurl/https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/Hansen_GFC-2025-v1.13_{}_30N_090E.tif"
REF = sys.argv[1] if len(sys.argv) > 1 else "inputs/kohima_s2_20190119_red_nir.tif"
OUT = sys.argv[2] if len(sys.argv) > 2 else "dl/hansen_on_grid.npz"
with rasterio.open(REF) as ref:
    dst_t, dst_crs, shape = ref.transform, ref.crs, (ref.height, ref.width)
    w, s, e, n = transform_bounds(ref.crs, "EPSG:4326", *ref.bounds, densify_pts=21)
out = {}
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    for layer in ("lossyear", "datamask"):
        with rasterio.open(URL.format(layer)) as src:
            win = from_bounds(w - 0.01, s - 0.01, e + 0.01, n + 0.01, src.transform).round_offsets().round_lengths()
            a = src.read(1, window=win)
            dst = np.zeros(shape, dtype=a.dtype)
            reproject(a, dst, src_transform=src.window_transform(win), src_crs=src.crs, dst_transform=dst_t, dst_crs=dst_crs, resampling=Resampling.nearest)
            out[layer] = dst
            print(layer, src.res, a.shape, np.unique(a)[:30])
np.savez_compressed(OUT, **out)
