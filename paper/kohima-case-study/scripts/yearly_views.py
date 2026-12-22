"""Yearly views per sample point: one January Sentinel-2 image per year, 2018-2025, natural colour (red, green, blue)
and false colour (NIR, red, green), 41 x 41 cells (410 m) around the point, the 10 m cell at the centre of a 50 m
frame. One fixed stretch for all years (2nd-98th percentile of clear pixels pooled over the years), so differences
between years are in the imagery. No map class and no NDVI change are shown. Masked cells (cloud, shadow) are grey.

Outputs <out>/NNNN_ID.png in the labelling sheet's order.

With --blind: TerraX numbers its points class by class, so an id gives away the map class. The views then show only
a new number, in a new random order, and are saved as <out>/NNNN.png; <sample folder>/key/blind_order.csv maps the
numbers back to ids. With --skip SHEET, points at the same place as in that other labelling sheet (already labelled
there) are left out.

Usage: python yearly_views.py [sample folder] [out folder] [--blind] [--skip other_sheet.csv]   (defaults: sample, yearly)
"""
import csv
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HALF, SCALE = 20, 4
YEARS = [("2018", "dl/district_20180104.npz", "dl/rgb_20180104.npz", "01-04"), ("2019", "dl/year_20190124.npz", None, "01-24"),
         ("2020", "dl/year_20200114.npz", None, "01-14"), ("2021", "dl/year_20210103.npz", None, "01-03"),
         ("2022", "dl/year_20220108.npz", None, "01-08"), ("2023", "dl/year_20230103.npz", None, "01-03"),
         ("2024", "dl/year_20240123.npz", None, "01-23"), ("2025", "dl/district_20250102.npz", "dl/rgb_20250102.npz", "01-02")]
args = sys.argv[1:]
BLIND = "--blind" in args
SKIP = args[args.index("--skip") + 1] if "--skip" in args else None
pos = [a for i, a in enumerate(args) if not a.startswith("--") and not (i and args[i - 1] == "--skip")]
D = pos[0] if pos else "sample"
OUT = pos[1] if len(pos) > 1 else "yearly"
with open(f"{D}/key/kohima_sample_key.csv") as f:
    cell = {r["point_id"]: (int(r["row"]), int(r["col"])) for r in csv.DictReader(f)}
with open(f"{D}/kohima_labelling_sheet.csv") as f:
    sheet = list(csv.DictReader(f))
if SKIP:
    with open(SKIP) as f:
        done = {(r["lat"], r["lon"]) for r in csv.DictReader(f)}
    sheet = [s for s in sheet if (s["lat"], s["lon"]) not in done]
if BLIND:
    random.Random(20261220).shuffle(sheet)
    for i, s in enumerate(sheet, start=1):
        s["order"] = str(i)
    with open(f"{D}/key/blind_order.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["blind_order", "point_id"])
        w.writerows([s["order"], s["point_id"]] for s in sheet)

data = {}
for y, main, rgb, _ in YEARS:
    d = dict(np.load(main))
    if rgb:
        d |= dict(np.load(rgb))
    data[y] = ({b: d[b] for b in ("red", "green", "blue", "nir")}, np.isin(d["scl"], [4, 5, 6]) & (d["red"] > 0))
lims = {b: np.percentile(np.concatenate([v[0][b][v[1]][::23] for v in data.values()]).astype(float) / 10_000, [2, 98]) for b in ("red", "green", "blue", "nir")}
print("stretch:", {b: [round(x, 3) for x in v] for b, v in lims.items()})


def panel(y, combo, r, c):
    bands, clear = data[y]
    h, w = clear.shape
    out = np.full((2 * HALF + 1, 2 * HALF + 1, 3), 128, dtype=np.uint8)
    r0, c0 = r - HALF, c - HALF
    a0, b0, a1, b1 = max(r0, 0), max(c0, 0), min(r + HALF + 1, h), min(c + HALF + 1, w)
    img = np.stack([np.clip((bands[b][a0:a1, b0:b1] / 10_000 - lims[b][0]) / (lims[b][1] - lims[b][0]), 0, 1) ** 0.8 * 255 for b in combo], -1).astype(np.uint8)
    img[~clear[a0:a1, b0:b1]] = 128
    out[a0 - r0 : a1 - r0, b0 - c0 : b1 - c0] = img
    im = Image.fromarray(out).resize(((2 * HALF + 1) * SCALE,) * 2, Image.NEAREST)
    d = ImageDraw.Draw(im)
    p, q = (HALF - 2) * SCALE - 1, (HALF + 3) * SCALE
    d.rectangle([p - 1, p - 1, q + 1, q + 1], outline=(0, 0, 0), width=1)
    d.rectangle([p, p, q, q], outline=(255, 214, 10), width=2)
    return im


font = ImageFont.load_default()
size = (2 * HALF + 1) * SCALE
os.makedirs(OUT, exist_ok=True)
for s in sheet:
    r, c = cell[s["point_id"]]
    canvas = Image.new("RGB", (8 * (size + 6) + 70, 2 * (size + 18) + 46), (20, 24, 30))
    d = ImageDraw.Draw(canvas)
    d.text((8, 6), f"#{s['order']}  {'' if BLIND else s['point_id']}  {float(s['lat']):.6f}, {float(s['lon']):.6f}   January of each year, 410 m across; sample cell at the centre of the yellow 50 m frame; grey = cloud or shadow", fill=(255, 255, 255), font=font)
    for i, (combo, name) in enumerate(((("red", "green", "blue"), "natural"), (("nir", "red", "green"), "false colour"))):
        d.text((8, 30 + i * (size + 18) + size // 2), name, fill=(200, 200, 200), font=font)
        for j, (y, _, _, md) in enumerate(YEARS):
            x, yy = 70 + j * (size + 6), 24 + i * (size + 18)
            d.text((x, yy), f"{y}-{md}", fill=(220, 220, 220), font=font)
            canvas.paste(panel(y, combo, r, c), (x, yy + 14))
    canvas.save(f"{OUT}/{int(s['order']):04d}.png" if BLIND else f"{OUT}/{int(s['order']):04d}_{s['point_id']}.png")
print(len(sheet), "yearly pages", canvas.size)
