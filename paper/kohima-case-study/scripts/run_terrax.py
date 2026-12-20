"""TerraX Forest loss (two-date NDVI) on the two reflectance images: default thresholds, then a 0.5 ha minimum patch."""
from terrax.local import run

A, B = "inputs/kohima_s2_20190119_red_nir.tif", "inputs/kohima_s2_20240118_red_nir.tif"
BANDS = {"red": 0, "nir": 1}
for out, mmu in (("out_ndvi", 0.0), ("out_mmu05", 0.5)):
    r = run("forest", {"a": A, "b": B}, {"mode": "ndvi", "bandsA": BANDS, "bandsB": BANDS, "mmuHa": mmu}, out=out)
    print(out, "loss", r["result"]["loss"]["ha"], "ha")
