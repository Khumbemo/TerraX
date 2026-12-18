"""TerraX Forest loss over Kohima district: forest at the start from ESA WorldCover 2020 tree cover (class 10, patches
of at least 0.5 ha), loss where NDVI falls by 0.2 or more (TerraX default), minimum loss patch 0.5 ha."""
import json

from pyproj import Geod
from shapely.geometry import shape
from terrax.local import run

with open("district/kohima_district.geojson") as f:
    fc = json.load(f)
area = abs(Geod(ellps="WGS84").geometry_area_perimeter(shape(fc["features"][0]["geometry"]))[0])
BANDS = {"red": 0, "nir": 1}
r = run("forest",
        {"a": "inputs/kohima_district_s2_20180104_red_nir.tif", "b": "inputs/kohima_district_s2_20250102_red_nir.tif",
         "forestMap": "inputs/kohima_worldcover_2020_v100.tif"},
        {"mode": "ndvi", "bandsA": BANDS, "bandsB": BANDS, "mmuHa": 0.5, "lossThreshold": -0.2,
         "forestMap": {"kind": "classes", "classes": [10], "minHa": 0.5},
         "boundary": {"name": "Kohima district", "geojson": fc, "areaM2": area}},
        out="out_district")
res = r["result"]
print("forest at start", res["forestBefore"], "\nloss", res["loss"], "\ngain", res["gain"], "\npatches", res["patches"]["count"], "largest", res["patches"]["largest"])
print("valid pixels", res["validPixels"])
for n in res["notes"]:
    print("-", n)
