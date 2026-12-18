"""NDVI change over 2018 forest in 4 km north-south bands, to look for haze in the 2025 image.

For each band: the median and 2nd percentile of NDVI(2025) - NDVI(2018) over pixels mapped as forest in 2018 (Stable
forest or Forest loss), and the share of those mapped as loss. A band whose median sits well below the others' suggests
a brightness or haze difference in one image rather than change on the ground.

Usage: python haze_bands.py change.tif red_nir_2018.tif red_nir_2025.tif
"""

import sys

import numpy as np
import rasterio
from pyproj import Transformer

change_tif, a_tif, b_tif = sys.argv[1:4]
with rasterio.open(change_tif) as c:
    cl, T, crs = c.read(1), c.transform, c.crs


def ndvi(path):
    with rasterio.open(path) as d:
        r, n = d.read(1), d.read(2)
    return (n - r) / (n + r)


d = ndvi(b_tif) - ndvi(a_tif)
tr = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
x_mid = T.c + T.a * cl.shape[1] / 2
step = 400  # rows of 10 m = 4 km
print("lat from - to   | forest 2018 px | median dNDVI | p2 dNDVI | mapped loss / forest 2018")
for r0 in range(0, cl.shape[0], step):
    r1 = min(cl.shape[0], r0 + step)
    f = np.isin(cl[r0:r1], [1, 2]) & np.isfinite(d[r0:r1])
    if f.sum() < 1000:
        continue
    x = d[r0:r1][f]
    lat0, lat1 = tr.transform(x_mid, T.f + T.e * r0)[1], tr.transform(x_mid, T.f + T.e * r1)[1]
    print(f"{lat0:.3f} - {lat1:.3f} | {f.sum():14d} | {np.median(x):+12.3f} | {np.percentile(x, 2):+8.3f} | "
          f"{100 * (cl[r0:r1] == 2).sum() / f.sum():.2f} %")
