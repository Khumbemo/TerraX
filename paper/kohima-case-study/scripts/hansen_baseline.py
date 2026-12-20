"""Forest at the start from Hansen GFC v1.13: tree cover in 2000, set to 0 where Hansen maps loss in 2001-2017.

Writes a tree-cover GeoTIFF (percent, Hansen's own grid, cropped to the district with a small margin) for TerraX's
forest-map baseline (kind "cover"); TerraX applies the canopy threshold and the 0.5 ha minimum forest area.
Hansen's 2000-2012 gain layer is not used, so forest that grew after 2000 is not added.

Usage: python hansen_baseline.py district.geojson out.tif
"""
import json
import sys

import numpy as np
import rasterio
from rasterio.windows import from_bounds
from shapely.geometry import shape

URL = "/vsicurl/https://storage.googleapis.com/earthenginepartners-hansen/GFC-2025-v1.13/Hansen_GFC-2025-v1.13_{}_30N_090E.tif"
district_path, out_path = sys.argv[1:3]
with open(district_path) as f:
    w, s, e, n = shape(json.load(f)["features"][0]["geometry"]).bounds
with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
    layers = {}
    for layer in ("treecover2000", "lossyear", "datamask"):
        with rasterio.open(URL.format(layer)) as src:
            win = from_bounds(w - 0.01, s - 0.01, e + 0.01, n + 0.01, src.transform).round_offsets().round_lengths()
            layers[layer] = src.read(1, window=win)
            profile = src.profile | {"height": win.height, "width": win.width, "transform": src.window_transform(win)}
cover = layers["treecover2000"].copy()
lost = (layers["lossyear"] >= 1) & (layers["lossyear"] <= 17)  # loss years 2001-2017
cover[lost] = 0
nodata = 255
cover[layers["datamask"] != 1] = nodata  # 1 = mapped land; 0 no data, 2 water
profile.update(driver="GTiff", dtype="uint8", count=1, nodata=nodata, compress="deflate")
with rasterio.open(out_path, "w", **profile) as dst:
    dst.write(cover, 1)
    dst.update_tags(1, description="Hansen GFC v1.13 tree cover 2000 (%), 0 where loss 2001-2017; 255 = no data or water")
land = layers["datamask"] == 1
print(f"pixels {cover.size:,}; land {land.sum():,}; cover>=30 % in 2000 {((layers['treecover2000'] >= 30) & land).sum():,}; "
      f"of which lost 2001-2017 {((layers['treecover2000'] >= 30) & land & lost).sum():,}")
