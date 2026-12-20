"""Labelling aids: for each sample point, 2018 and 2025 Sentinel-2 views in natural colour (red, green, blue) and false
colour (NIR, red, green), 61 x 61 cells (610 m) around the point, its 10 m cell at the centre of a 50 m frame. The map's class is not
shown, and neither is an NDVI change (which is how the map decides loss), so labels stay blind to the map.

Both dates use the same fixed stretch (2nd-98th percentile of clear pixels over both dates together), so a difference
between the panels is in the imagery, not the display. Cloud, shadow and other masked cells are drawn grey.
Outputs aids/NNNN_ID.png in the labelling sheet's order, and one PDF of all of them in that order.
"""
import csv
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HALF, SCALE = 30, 5
DATES = (("20180104", "2018-01-04 (Sentinel-2A)"), ("20250102", "2025-01-02 (Sentinel-2B)"))
with open("sample/key/kohima_sample_key.csv") as f:
    cell = {r["point_id"]: (int(r["row"]), int(r["col"])) for r in csv.DictReader(f)}
with open("sample/kohima_labelling_sheet.csv") as f:
    sheet = list(csv.DictReader(f))

bands, clear = {}, {}
for day, _ in DATES:
    d, rgb = np.load(f"dl/district_{day}.npz"), np.load(f"dl/rgb_{day}.npz")
    bands[day] = {"red": d["red"], "nir": d["nir"], "green": rgb["green"], "blue": rgb["blue"]}
    clear[day] = np.isin(d["scl"], [4, 5, 6]) & (d["red"] > 0)
lims = {}
for b in ("red", "green", "blue", "nir"):
    v = np.concatenate([bands[day][b][clear[day]][::7] for day, _ in DATES]).astype(float) / 10_000
    lims[b] = np.percentile(v, [2, 98])
print("stretch (reflectance, 2-98 %):", {b: [round(x, 3) for x in v] for b, v in lims.items()})


def panel(day, combo, r, c):
    h, w = clear[day].shape
    r0, c0 = r - HALF, c - HALF
    out = np.full((2 * HALF + 1, 2 * HALF + 1, 3), 128, dtype=np.uint8)
    rr0, cc0, rr1, cc1 = max(r0, 0), max(c0, 0), min(r + HALF + 1, h), min(c + HALF + 1, w)
    chans = []
    for b in combo:
        lo, hi = lims[b]
        a = bands[day][b][rr0:rr1, cc0:cc1].astype(float) / 10_000
        chans.append(np.clip((a - lo) / (hi - lo), 0, 1) ** 0.8 * 255)
    img = np.stack(chans, axis=-1).astype(np.uint8)
    img[~clear[day][rr0:rr1, cc0:cc1]] = 128
    out[rr0 - r0 : rr1 - r0, cc0 - c0 : cc1 - c0] = img
    im = Image.fromarray(out).resize(((2 * HALF + 1) * SCALE,) * 2, Image.NEAREST)
    d = ImageDraw.Draw(im)
    # An open square two cells out from the sample cell (50 m across), so the cell itself stays visible at its centre.
    a, b = (HALF - 2) * SCALE - 1, (HALF + 3) * SCALE
    d.rectangle([a - 1, a - 1, b + 1, b + 1], outline=(0, 0, 0), width=1)
    d.rectangle([a, a, b, b], outline=(255, 214, 10), width=2)
    d.line([8, im.height - 12, 8 + 10 * SCALE, im.height - 12], fill=(255, 255, 255), width=3)  # 100 m
    d.text((10, im.height - 28), "100 m", fill=(255, 255, 255))
    return im


font = ImageFont.load_default()
os.makedirs("aids", exist_ok=True)
pages = []
size = (2 * HALF + 1) * SCALE
for s in sheet:
    r, c = cell[s["point_id"]]
    canvas = Image.new("RGB", (2 * size + 30, 2 * size + 110), (20, 24, 30))
    d = ImageDraw.Draw(canvas)
    d.text((10, 8), f"#{s['order']}  {s['point_id']}   {float(s['lat']):.6f}, {float(s['lon']):.6f}   (610 m across; the sample cell is the 10 m square at the centre of the yellow 50 m frame)", fill=(255, 255, 255), font=font)
    for j, (day, label) in enumerate(DATES):
        for i, (combo, name) in enumerate(((("red", "green", "blue"), "natural colour"), (("nir", "red", "green"), "false colour: vegetation red"))):
            x, y = 10 + j * (size + 10), 30 + i * (size + 30)
            d.text((x, y), f"{label}, {name}", fill=(220, 220, 220), font=font)
            canvas.paste(panel(day, combo, r, c), (x, y + 14))
    d.text((10, canvas.height - 18), "Grey = cloud, shadow or no data. Same contrast on both dates. Label from Google Earth Pro history; these views are an aid.", fill=(200, 200, 200), font=font)
    name = f"aids/{int(s['order']):04d}_{s['point_id']}.png"
    canvas.save(name)
    pages.append(canvas)
pages[0].save("labelling_aids.pdf", save_all=True, append_images=pages[1:], resolution=100)
print(len(pages), "aids;", pages[0].size)
