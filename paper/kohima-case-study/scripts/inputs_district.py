"""Two-band (red, NIR) reflectance GeoTIFFs over Kohima district's box: value / 10,000 (offset already removed in this
archive for baseline 05.xx; checked on the pixels), NaN where SCL is not vegetation (4), bare soil (5) or water (6).

Usage: python inputs_district.py                         (the two main dates, from dl/district_YYYYMMDD.npz)
       python inputs_district.py 20190124 20200114 ...    (yearly images in between, from dl/year_YYYYMMDD.npz)
"""
import sys

import numpy as np
import rasterio
from affine import Affine

days = sys.argv[1:] or ["20180104", "20250102"]
for day in days:
    d = np.load(f"dl/year_{day}.npz" if sys.argv[1:] else f"dl/district_{day}.npz")
    keep = np.isin(d["scl"], [4, 5, 6]) & (d["red"] > 0) & (d["nir"] > 0)
    out = np.where(keep, np.stack([d["red"], d["nir"]]) / 10_000.0, np.nan).astype("float32")
    h, w = d["red"].shape
    grid = d if "transform" in d else np.load("dl/district_20180104.npz")  # the yearly files share the main grid
    prof = {"driver": "GTiff", "width": w, "height": h, "count": 2, "dtype": "float32", "crs": "EPSG:32646",
            "transform": Affine(*grid["transform"]), "nodata": float("nan"), "compress": "deflate", "tiled": True}
    name = f"inputs/kohima_district_s2_{day}_red_nir.tif"
    with rasterio.open(name, "w", **prof) as dst:
        dst.write(out)
        dst.set_band_description(1, "red (B04) reflectance")
        dst.set_band_description(2, "nir (B08) reflectance")
    print(name, "kept %.1f %% of the box" % (100 * keep.mean()))
