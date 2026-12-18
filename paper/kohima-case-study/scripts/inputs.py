"""Two-band (red, NIR) surface-reflectance GeoTIFFs for TerraX: value / 10,000 (the archive already removed the
baseline-04.00 offset; checked on the pixels), NaN where SCL is not vegetation (4), bare soil (5) or water (6)."""
import numpy as np
import rasterio
from affine import Affine

for sc, name in (("S2A_46RFP_20190119_0_L2A", "kohima_s2_20190119_red_nir.tif"), ("S2B_46RFP_20240118_0_L2A", "kohima_s2_20240118_red_nir.tif")):
    d = np.load(f"dl/{sc}.npz")
    keep = np.isin(d["scl"], [4, 5, 6]) & (d["red"] > 0) & (d["nir"] > 0)
    out = np.where(keep, np.stack([d["red"], d["nir"]]) / 10_000.0, np.nan).astype("float32")
    prof = {"driver": "GTiff", "width": 2000, "height": 2000, "count": 2, "dtype": "float32", "crs": "EPSG:32646",
            "transform": Affine(*d["transform"]), "nodata": float("nan"), "compress": "deflate", "tiled": True}
    with rasterio.open(f"inputs/{name}", "w", **prof) as dst:
        dst.write(out)
        dst.set_band_description(1, "red (B04) reflectance")
        dst.set_band_description(2, "nir (B08) reflectance")
    print(name, "kept %.1f %%" % (100 * keep.mean()))
