"""TerraX Forest loss over Kohima district: loss where NDVI falls by 0.2 or more (TerraX default), minimum loss patch
0.5 ha. Forest at the start (patches of at least 0.5 ha) from one of two baselines:

- worldcover (default): ESA WorldCover 2020 tree cover (class 10) -> out_district
- hansen: Hansen GFC tree cover 2000 >= 30 %, minus Hansen loss 2001-2017 (hansen_baseline.py) -> out_district_hansen
- hansen-yearly: the same, with the January images of 2019-2024 in between, so loss is a drop from any January to the
  next, every drop counted (needs TerraX with images in between, Khumbemo/TerraX#105) -> out_district_hansen_yearly
- hansen-lasting: the same, but a drop counts only if it lasts to the next image (Khumbemo/TerraX#106)
  -> out_district_hansen_lasting

Usage: python run_terrax_district.py [worldcover|hansen|hansen-yearly|hansen-lasting]
"""
import json
import sys

from baselines import BASELINES, EXTRA, WITH_YEARLY, YEARLY
from pyproj import Geod
from shapely.geometry import shape
from terrax.local import run

choice = sys.argv[1] if len(sys.argv) > 1 else "worldcover"
forest_map, forest_spec, out_dir = BASELINES[choice]

with open("district/kohima_district.geojson") as f:
    fc = json.load(f)
area = abs(Geod(ellps="WGS84").geometry_area_perimeter(shape(fc["features"][0]["geometry"]))[0])
BANDS = {"red": 0, "nir": 1}
r = run("forest",
        {"a": "inputs/kohima_district_s2_20180104_red_nir.tif", "b": "inputs/kohima_district_s2_20250102_red_nir.tif",
         "forestMap": forest_map, **({"between": YEARLY} if choice in WITH_YEARLY else {})},
        {"mode": "ndvi", "bandsA": BANDS, "bandsB": BANDS, "bandsBetween": BANDS, "mmuHa": 0.5, "lossThreshold": -0.2,
         "forestMap": forest_spec, **EXTRA.get(choice, {}),
         "boundary": {"name": "Kohima district", "geojson": fc, "areaM2": area}},
        out=out_dir)
res = r["result"]
print("forest at start", res["forestBefore"], "\nloss", res["loss"], "\ngain", res["gain"], "\npatches", res["patches"]["count"], "largest", res["patches"]["largest"])
print("valid pixels", res["validPixels"])
for st in res.get("lossBySteps") or []:
    print("step", st["from"], "->", st["to"], round(st["ha"], 1), "ha")
for n in res["notes"]:
    print("-", n)
