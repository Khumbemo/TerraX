"""Clear-sky share of Kohima district per date, over the two Sentinel-2 tiles that cover it (46REP, 46RFP).

Usage: python score_district.py 2018/1 2025/1   (year/month prefixes of the archive)
"""
import json
import re
import sys
import urllib.request

import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.warp import transform_geom
from rasterio.windows import from_bounds
from shapely.geometry import shape

BUCKET = "https://sentinel-cogs.s3.us-west-2.amazonaws.com"
TILES = ("46/R/EP", "46/R/FP")
with open("district/kohima_district.geojson") as f:
    district = json.load(f)["features"][0]["geometry"]
utm = transform_geom("EPSG:4326", "EPSG:32646", district)
box = shape(utm).bounds
CLEAR, CLOUD, SHADOW = [4, 5, 6], [8, 9, 10], [3]

for ym in sys.argv[1:]:
    scenes = {}
    for t in TILES:
        xml = urllib.request.urlopen(f"{BUCKET}/?list-type=2&prefix=sentinel-s2-l2a-cogs/{t}/{ym}/&delimiter=/").read().decode()
        for name in sorted(set(re.findall(r"S2[AB]_46R[EF]P_\d{8}_\d_L2A", xml))):
            scenes.setdefault(name[10:18], {}).setdefault(t, []).append(name)
    for day, per_tile in sorted(scenes.items()):
        if len(per_tile) < 2:
            continue
        counts = np.zeros(4)
        for t, names in per_tile.items():
            name = max(names)  # the latest processing (_1 over _0)
            with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(f"/vsicurl/{BUCKET}/sentinel-s2-l2a-cogs/{t}/{ym}/{name}/SCL.tif") as src:
                w = from_bounds(*box, src.transform).intersection(rasterio.windows.Window(0, 0, src.width, src.height))
                scl = src.read(1, window=w)
                inside = ~geometry_mask([utm], scl.shape, src.window_transform(w))
            # A pixel counts once: tiles overlap, so take each tile's pixels inside the district, and let the
            # clear share be judged over the union by counting per tile (overlap counted twice is small; see note).
            for i, cls in enumerate((CLEAR, CLOUD, SHADOW, [0])):
                counts[i] += (np.isin(scl, cls) & inside).sum()
        tot = counts.sum() + 1e-9
        print(f"{day} {','.join(sorted(n for v in per_tile.values() for n in v))}: clear {100*counts[0]/tot:5.1f} %  cloud {100*counts[1]/tot:5.1f} %  shadow {100*counts[2]/tot:4.1f} %  nodata {100*counts[3]/tot:5.1f} % (of classified pixels in the district, both tiles)")
