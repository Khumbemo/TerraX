"""Stratified validation sample for the district run, drawn by TerraX's own API (in-process): upload the inputs, run
Forest loss with the same settings as run_terrax_district.py, then POST /api/jobs/{id}/validation/sample
(300 points, at least 75 per class; TerraX's fixed default seed, so the same inputs give the same sample)."""
import json
import os

os.environ.update({"TERRAX_STORAGE": os.path.abspath("api_storage"), "TERRAX_EAGER": "true", "TERRAX_RATE_LIMITS": "false"})
from fastapi.testclient import TestClient
from pyproj import Geod
from shapely.geometry import shape
from terrax.api.main import app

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
       "forestMap": upload("inputs/kohima_worldcover_2020_v100.tif")}
BANDS = {"red": 0, "nir": 1}
params = {"mode": "ndvi", "bandsA": BANDS, "bandsB": BANDS, "mmuHa": 0.5, "lossThreshold": -0.2,
          "forestMap": {"kind": "classes", "classes": [10], "minHa": 0.5},
          "boundary": {"name": "Kohima district", "geojson": fc, "areaM2": area}}
job = c.post("/api/jobs", json={"tool": "forest", "inputs": ids, "params": params}).json()
assert job["state"] == "done", job.get("message")
print("job", job["id"], "loss", job["result"]["result"]["loss"]["ha"], "ha")
s = c.post(f"/api/jobs/{job['id']}/validation/sample", json={"total": 300, "minPerClass": 75})
s.raise_for_status()
sj = s.json()
print("points", sj["points"], "allocation", [(a["label"], a["n"], round(a["share"], 4)) for a in sj["allocation"]])
os.makedirs("sample/key", exist_ok=True)
for d in sj["downloads"]:
    r = c.get(d["url"])
    r.raise_for_status()
    with open(os.path.join("sample/key", d["filename"]), "wb") as f:
        f.write(r.content)
with open("sample/key/sample_meta.json", "w") as f:
    json.dump({"job": job["id"], "allocation": sj["allocation"], "note": sj["note"]}, f, indent=1)
print(sj["note"])
