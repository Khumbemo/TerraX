"""Known-answer tests: radar backscatter stored as amplitude (√power), as ASF RTC products may be."""

from __future__ import annotations

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terrax.processing.radar import analyze_radar, scale_from_name, to_linear
from terrax.processing.rio import Raster

L = 4.4  # equivalent number of looks of IW GRDH speckle


def _lin(db):
    return 10 ** (db / 10)


def _tif(path, vv, vh):
    with rasterio.open(path, "w", driver="GTiff", width=vv.shape[1], height=vv.shape[0], count=2, dtype="float32", crs="EPSG:32646", transform=from_origin(500000, 2800000, 10, 10)) as d:
        d.write(vv.astype("float32"), 1)
        d.write(vh.astype("float32"), 2)
    return Raster(path, path.name)


def _pair(tmp_path, names, to_file):
    """Forest (VV −8, VH −14 dB) where the left half is cleared (VH −19 dB, a 5 dB drop) between the two dates."""
    rng = np.random.default_rng(1)

    def speckle(db, shape):
        return _lin(db) * rng.gamma(L, 1 / L, shape)

    vh_a = speckle(-14, (200, 200))
    vh_a[:, :100] = speckle(-19, (200, 100))
    before = _tif(tmp_path / names[0], to_file(speckle(-8, (200, 200))), to_file(speckle(-14, (200, 200))))
    after = _tif(tmp_path / names[1], to_file(speckle(-8, (200, 200))), to_file(vh_a))
    return [before, after]


@pytest.mark.parametrize(
    ("name", "scale"),
    [
        ("S1A_IW_20180128T161201_DVP_RTC30_G_gpuned_FD6A_VV.tif", "linear"),
        ("S1A_IW_20180128T161201_DVP_RTC30_G_gpuned_FD6A.tif", "linear"),
        ("S1B_IW_20210601T001122_DVP_RTC10_G_saufed_1A2B.tif", "amplitude"),
        ("S1A_IW_20230101T001122_DVP_RTC20_G_gdwfcm_ABCD_VH.tif", "db"),
        ("S1_GRD_2023-01-01.tif", None),
    ],
)
def test_scale_from_asf_name(name, scale):
    # ASF Sentinel-1 RTC Product Guide, naming convention: _RTCzz_u_defklm_, e = p (power), d (decibel) or a (amplitude).
    assert scale_from_name(name) == scale


def test_amplitude_is_squared_to_power():
    out = to_linear(np.array([0.5, 0.0, -1.0]), "amplitude")
    assert out[0] == pytest.approx(0.25) and np.isnan(out[1:]).all()


@pytest.mark.parametrize(
    ("names", "scale"),
    [(("amp_b.tif", "amp_a.tif"), "amplitude"), (("S1A_IW_20230101T001122_DVP_RTC10_G_gaufed_AB12.tif", "S1A_IW_20230113T001122_DVP_RTC10_G_gaufed_CD34.tif"), "auto")],
)
def test_amplitude_files_give_true_backscatter_and_find_the_clearing(tmp_path, names, scale):
    res = analyze_radar(_pair(tmp_path, names, np.sqrt), 0, 1, scale=scale)
    d = res["dates"][0]
    assert d["scale"] == "amplitude"
    assert d["vv"]["median"] == pytest.approx(-8, abs=0.1) and d["vh"]["median"] == pytest.approx(-14, abs=0.1)  # read as power: −4.1 and −7.1
    cleared = (res["change"]["classes"][:, :100] == 1).mean()
    assert cleared > 0.95  # read as power: 5 %
    if scale == "auto":
        assert "(from the ASF file name)" in next(n for n in res["notes"] if n.startswith("Inputs were read as"))


def test_auto_linear_mentions_amplitude(tmp_path):
    res = analyze_radar(_pair(tmp_path, ("p_b.tif", "p_a.tif"), lambda a: a), 0, 1)
    note = next(n for n in res["notes"] if n.startswith("Inputs were read as"))
    assert "linear power (from the values)" in note and "Amplitude cannot be told from linear power" in note
