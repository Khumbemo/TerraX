"""Agreement between TerraX NDVI loss (2019-01-19 to 2024-01-18) and Hansen GFC v1.13 loss on the 10 m grid.

Usage: python agree.py out_ndvi [change.tif name] [hansen npz] [first-last loss year, e.g. 19-23]
"""
import sys

import numpy as np
import rasterio

NAME = sys.argv[2] if len(sys.argv) > 2 else "kohima_s2_20190119_red_nir_forest_change.tif"
with rasterio.open(sys.argv[1] + "/" + NAME) as src:
    cls = src.read(1)  # 0 no data, 1 stable forest, 2 loss, 3 non-forest, 4 gain
h = np.load(sys.argv[3] if len(sys.argv) > 3 else "dl/hansen_on_grid.npz")
y0, y1 = (int(v) for v in (sys.argv[4] if len(sys.argv) > 4 else "19-23").split("-"))
dom = (cls > 0) & (h["datamask"] == 1)
t = (cls == 2) & dom
forest = np.isin(cls, [1, 2]) & dom
ha = lambda m: m.sum() * 0.01  # 10 m cells


def blocks(m, k=9):
    """True for each k x k block (90 m) holding any True cell."""
    return m[: m.shape[0] // k * k, : m.shape[1] // k * k].reshape(m.shape[0] // k, k, m.shape[1] // k, k).any(axis=(1, 3))

print(f"domain {ha(dom):,.1f} ha; TerraX loss {ha(t):,.1f} ha")
for label, years in ((f"20{y0}-20{y1}", range(y0, y1 + 1)), (f"20{y0}-20{y1 + 1}", range(y0, y1 + 2))):
    hl = np.isin(h["lossyear"], list(years)) & dom
    both = t & hl
    print(f"\nHansen loss {label}: {ha(hl):,.1f} ha (of which in TerraX forest at the start: {ha(hl & forest):,.1f} ha)")
    print(f"  pixel: overlap {ha(both):,.1f} ha | {100*both.sum()/t.sum():.1f} % of TerraX loss is Hansen loss | {100*both.sum()/hl.sum():.1f} % of Hansen loss is TerraX loss")
    bt, bh = blocks(t), blocks(hl)
    print(f"  90 m blocks with loss: TerraX {bt.sum():,}  Hansen {bh.sum():,}  both {(bt & bh).sum():,} | {100*(bt&bh).sum()/bt.sum():.1f} % of TerraX blocks, {100*(bt&bh).sum()/bh.sum():.1f} % of Hansen blocks")
