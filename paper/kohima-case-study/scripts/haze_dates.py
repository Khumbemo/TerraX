"""South-north NDVI gap against 2018-01-04, for candidate dates.

For each date: median NDVI change against the 2018-01-04 image over the first run's stable forest (class 1 in the
WorldCover run's change map), south and north of 25.63 N, at 40 m (every 4th 10 m cell; the date's bands averaged
onto that grid). Reads B04, B08 and SCL of both tiles straight from the public sentinel-cogs archive (latest
processing version of each); keeps SCL vegetation and bare soil.

Run from the case-study folder (needs out_district/ and inputs/). Output is in the README's "south-north" table.

Usage: python haze_dates.py YYYYMMDD [YYYYMMDD ...]
"""

import re
import sys
import urllib.request

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject

B = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
with rasterio.open("out_district/kohima_district_s2_20180104_red_nir_forest_change.tif") as c:
    f = 4
    T = c.transform * Affine.scale(f)
    shp = (c.height // f, c.width // f)
    crs = c.crs
    cl = c.read(1)[: shp[0] * f, : shp[1] * f][::f, ::f]
with rasterio.open("inputs/kohima_district_s2_20180104_red_nir.tif") as a:
    r = a.read(1)[: shp[0] * f, : shp[1] * f][::f, ::f]
    n = a.read(2)[: shp[0] * f, : shp[1] * f][::f, ::f]
nd18 = (n - r) / (n + r)
to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
lat = np.array([to_wgs84.transform(T.c + T.a * shp[1] / 2, T.f + T.e * (i + 0.5))[1] for i in range(shp[0])])
south = (lat < 25.63)[:, None] & np.ones(shp, bool)


def band(day, b):
    out = np.full(shp, np.nan, np.float32)
    for t in ("EP", "FP"):
        ym = f"{day[:4]}/{int(day[4:6])}"
        with urllib.request.urlopen(f"{B}/?list-type=2&prefix=sentinel-s2-l2a-cogs/46/R/{t}/{ym}/&delimiter=/") as u:
            xml = u.read().decode()
        names = sorted(set(re.findall(rf"S2[AB]_46R{t}_{day}_\d_L2A", xml)))
        if not names:
            continue
        p = f"/vsicurl/{B}/sentinel-s2-l2a-cogs/46/R/{t}/{ym}/{names[-1]}"
        with rasterio.open(f"{p}/{b}.tif") as s, rasterio.open(f"{p}/SCL.tif") as q:
            d = np.full(shp, np.nan, np.float32)
            m = np.full(shp, 0, np.uint8)
            src = s.read(1, out_shape=(s.height // 4, s.width // 4)).astype(np.float32)
            reproject(src, d, src_transform=s.transform * Affine.scale(4), src_crs=s.crs, dst_transform=T, dst_crs=crs,
                      resampling=Resampling.average, src_nodata=0, dst_nodata=np.nan)
            reproject(q.read(1), m, src_transform=q.transform, src_crs=q.crs, dst_transform=T, dst_crs=crs,
                      resampling=Resampling.nearest)
            d[~np.isin(m, [4, 5])] = np.nan
            out = np.where(np.isnan(out), d, out)
    return out


with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    for day in sys.argv[1:]:
        r2, n2 = band(day, "B04"), band(day, "B08")
        dd = (n2 - r2) / (n2 + r2) - nd18
        ok = (cl == 1) & np.isfinite(dd)
        ms, mn = np.median(dd[ok & south]), np.median(dd[ok & ~south])
        share = ok.mean() / max((cl == 1).mean(), 1e-9)
        print(f"{day}: dNDVI over stable forest  north {mn:+.3f}  south {ms:+.3f}  south-north {ms - mn:+.3f}  "
              f"(forest cells with data {share:.0%})")
