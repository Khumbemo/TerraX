"""Stratified validation sample for the district run, drawn by TerraX's own API (in-process): upload the inputs, run
Forest loss with the same settings as run_terrax_district.py, then POST /api/jobs/{id}/validation/sample
(300 points, at least 75 per class; TerraX's fixed default seed, so the same inputs give the same sample).

Usage: python sample_district.py [worldcover|hansen|hansen-yearly|hansen-lasting]   (key files go to <sample folder>/key, see baselines.py)
"""
import json
import os
import sys

os.environ.update({"TERRAX_STORAGE": os.path.abspath("api_storage"), "TERRAX_EAGER": "true", "TERRAX_RATE_LIMITS": "false"})
from baselines import BASELINES, EXTRA, SAMPLE_DIRS, WITH_YEARLY, YEARLY
from fastapi.testclient import TestClient
from pyproj import Geod
from shapely.geometry import shape
from terrax.api.main import app

choice = sys.argv[1] if len(sys.argv) > 1 else "worldcover"
forest_map, forest_spec, _ = BASELINES[choice]
key_dir = os.path.join(SAMPLE_DIRS[choice], "key")

with open("district/kohima_district.geojson") as f:
    fc = json.load(f)
area = abs(Geod(ellps="WGS84").geometry_area_perimeter(shape(fc["features"][0]["geometry"]))[0])
c = TestClient(app)


def upload(path):
    with open(path, "rb") as f:
        r = c.post("/api/files", files={"file": (os.path.basename(path), f, "image/tiff")})
    r.raise_for_status()
    return r.json()["id"]


ids = {"a": upload("inputs/kohima_district_s2_20180104_red_nir.tif"), "b": upload("inputs/kohima_district_s2_20250102_red_nir.tif"),
       "forestMap": upload(forest_map)}
if choice in WITH_YEARLY:
    ids["between"] = [upload(p) for p in YEARLY]
BANDS = {"red": 0, "nir": 1}
params = {"mode": "ndvi", "bandsA": BANDS, "bandsB": BANDS, "bandsBetween": BANDS, "mmuHa": 0.5, "lossThreshold": -0.2,
          "forestMap": forest_spec, **EXTRA.get(choice, {}),
          "boundary": {"name": "Kohima district", "geojson": fc, "areaM2": area}}
job = c.post("/api/jobs", json={"tool": "forest", "inputs": ids, "params": params}).json()
assert job["state"] == "done", job.get("message")
print("job", job["id"], "loss", job["result"]["result"]["loss"]["ha"], "ha")
s = c.post(f"/api/jobs/{job['id']}/validation/sample", json={"total": 300, "minPerClass": 75})
s.raise_for_status()
sj = s.json()
print("points", sj["points"], "allocation", [(a["label"], a["n"], round(a["share"], 4)) for a in sj["allocation"]])
os.makedirs(key_dir, exist_ok=True)
for d in sj["downloads"]:
    r = c.get(d["url"])
    r.raise_for_status()
    with open(os.path.join(key_dir, d["filename"]), "wb") as f:
        f.write(r.content)
with open(os.path.join(key_dir, "sample_meta.json"), "w") as f:
    json.dump({"job": job["id"], "allocation": sj["allocation"], "note": sj["note"]}, f, indent=1)
print(sj["note"])
