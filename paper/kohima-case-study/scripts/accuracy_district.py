"""Accuracy and area (Olofsson et al. 2014) for the Kohima district map from the labelled sample.

Joins the blind labels (by point_id) with the key's map classes and the mapped areas in sample_meta.json, then calls
TerraX's own estimator (terrax.processing.accuracy.assess). Points labelled "Can't tell" are left out.

Usage: python accuracy_district.py labels.csv key.csv sample_meta.json out.json
"""

import csv
import json
import sys

import numpy as np

from terrax.processing.accuracy import assess

labels_csv, key_csv, meta_json, out_json = sys.argv[1:5]
meta = json.load(open(meta_json))
classes = [a["label"] for a in meta["allocation"]]
mapped = np.array([a["mapped"] for a in meta["allocation"]])
key = {r["point_id"]: r["map_class"] for r in csv.DictReader(open(key_csv))}
counts = np.zeros((len(classes), len(classes)), dtype=int)
skipped = []
for r in csv.DictReader(open(labels_csv)):
    ref = r["reference_class"]
    if ref not in classes:
        skipped.append(r["point_id"])
        continue
    counts[classes.index(key[r["point_id"]]), classes.index(ref)] += 1
res = assess(counts, mapped, classes)
res["leftOut"] = skipped
json.dump(res, open(out_json, "w"), indent=1)
print("rows = map class, columns = reference class:", classes)
print(counts)
print(f"overall accuracy {res['overallAccuracy']:.3f} ± {res['overallCi']:.3f}; left out {skipped}")
for c in res["classes"]:
    f = lambda v: "n/a" if v is None else f"{v:.3f}"
    print(f"{c['label']:16s} n={c['samples']:3d} UA {f(c['userAccuracy'])} ± {f(c['userCi'])}  PA {f(c['producerAccuracy'])} ± {f(c['producerCi'])}  "
          f"mapped {c['mappedArea']:9.1f} ha  estimated {c['area']:9.1f} ± {c['areaCi'] or 0:8.1f} ha")
for w in res["warnings"]:
    print("warning:", w)
