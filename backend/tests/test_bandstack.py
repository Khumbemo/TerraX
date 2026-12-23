"""Raw Sentinel-2 L2A and Landsat Collection 2 Level-2 downloads stacked into one reflectance GeoTIFF (tools/sentinel/bandstack.py)."""

import tarfile
import zipfile

import numpy as np
import pytest

from tests.test_tools import run

# True surface reflectance in each band of a vegetated scene: NDVI = (0.30 − 0.05) / (0.30 + 0.05) = 0.7143.
RHO = {"blue": 0.03, "green": 0.06, "red": 0.05, "nir": 0.30, "swir1": 0.15, "swir2": 0.08}
NDVI = 0.25 / 0.35
S2_FILES = {"blue": "B02", "green": "B03", "red": "B04", "nir": "B08", "swir1": "B11", "swir2": "B12"}
GRANULE = "S2B_MSIL2A_20240105T052139_N0510_R062_T43QGU_20240105T075823.SAFE/GRANULE/L2A_T43QGU_A035587_20240105T053228/IMG_DATA"
MTD_NS = "https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-2A.xsd"


def _raster(path, a, res, driver="GTiff"):
    import rasterio
    from rasterio.transform import from_origin

    opts = {"QUALITY": 100, "REVERSIBLE": "YES"} if driver == "JP2OpenJPEG" else {}
    with rasterio.open(path, "w", driver=driver, width=a.shape[1], height=a.shape[0], count=1, dtype="uint16", crs="EPSG:32643",
                       transform=from_origin(600000, 2850000, res, res), **opts) as d:
        d.write(a.astype("uint16"), 1)


def _mtd(offset: bool) -> str:
    rows = "".join(f'<BOA_ADD_OFFSET band_id="{i}">-1000</BOA_ADD_OFFSET>' for i in range(13))
    extra = f"<BOA_ADD_OFFSET_VALUES_LIST>{rows}</BOA_ADD_OFFSET_VALUES_LIST>" if offset else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?><n1:Level-2A_User_Product xmlns:n1="{MTD_NS}"><n1:General_Info><Product_Image_Characteristics>'
            f'<BOA_QUANTIFICATION_VALUE unit="none">10000</BOA_QUANTIFICATION_VALUE>{extra}</Product_Image_Characteristics></n1:General_Info>'
            "</n1:Level-2A_User_Product>")


def s2_safe(tmp_path, offset=True, mtd=True, scl=True, name="s2.zip"):
    """A 40 × 40 px (10 m) L2A tile: 10 m B02 B03 B04 B08, 20 m B11 B12 SCL, plus a 20 m B04 that must not be used.
    The first row is no data (DN 0, SCL 0); SCL is 4 (vegetation) elsewhere."""
    add = 1000 if offset else 0
    z = zipfile.ZipFile(tmp_path / name, "w")
    for role, band in S2_FILES.items():
        res = 20 if band in ("B11", "B12") else 10
        n = 400 // res
        a = np.full((n, n), round(RHO[role] * 10000) + add)
        a[0] = 0
        p = tmp_path / f"T43QGU_20240105T052139_{band}_{res}m.jp2"
        _raster(p, a, res, "JP2OpenJPEG")
        z.write(p, f"{GRANULE}/R{res}m/{p.name}")
    p = tmp_path / "T43QGU_20240105T052139_B04_20m.jp2"
    _raster(p, np.full((20, 20), 9999), 20, "JP2OpenJPEG")
    z.write(p, f"{GRANULE}/R20m/{p.name}")
    if scl:
        a = np.full((20, 20), 4)
        a[0] = 0
        p = tmp_path / "T43QGU_20240105T052139_SCL_20m.jp2"
        _raster(p, a, 20, "JP2OpenJPEG")
        z.write(p, f"{GRANULE}/R20m/{p.name}")
    if mtd:
        z.writestr("S2B_MSIL2A_20240105T052139_N0510_R062_T43QGU_20240105T075823.SAFE/MTD_MSIL2A.xml", _mtd(offset))
    z.close()
    return tmp_path / name


def landsat(tmp_path, sat="09", tar=True):
    """A 20 × 20 px (30 m) Collection 2 Level-2 scene: SR bands, QA_PIXEL, ST_B10, the MTL. The first row is fill (DN 0)."""
    sensor = "C" if sat in ("08", "09") else ("E" if sat == "07" else "T")
    pid = f"L{sensor}{sat}_L2SP_137042_20240110_20240111_02_T1"
    numbers = {"blue": 2, "green": 3, "red": 4, "nir": 5, "swir1": 6, "swir2": 7} if sensor == "C" else {"blue": 1, "green": 2, "red": 3, "nir": 4, "swir1": 5, "swir2": 7}
    paths = []
    for role, b in numbers.items():
        a = np.full((20, 20), round((RHO[role] + 0.2) / 0.0000275))
        a[0] = 0
        paths.append(tmp_path / f"{pid}_SR_B{b}.TIF")
        _raster(paths[-1], a, 30)
    paths.append(tmp_path / f"{pid}_QA_PIXEL.TIF")
    qa = np.full((20, 20), 21824)
    qa[0] = 1
    _raster(paths[-1], qa, 30)
    paths.append(tmp_path / f"{pid}_ST_B10.TIF")
    _raster(paths[-1], np.full((20, 20), 44000), 30)
    paths.append(tmp_path / f"{pid}_MTL.txt")
    paths[-1].write_text("GROUP = LANDSAT_METADATA_FILE\nEND_GROUP = LANDSAT_METADATA_FILE\nEND\n")
    if not tar:
        return paths
    with tarfile.open(tmp_path / f"{pid}.tar", "w") as t:
        for p in paths:
            t.add(p, p.name)
    return [tmp_path / f"{pid}.tar"]


def _stack(paths):
    from terrax.tools.sentinel.bandstack import build, members, plan

    p = plan(members([(q.name, q) for q in paths]))
    out = paths[0].parent / "out.tif"
    return build(p, out), out


def _read(out):
    import rasterio

    with rasterio.open(out) as d:
        return d.read(), list(d.descriptions), d.res


def test_sentinel2_safe_with_the_2022_offset(tmp_path):
    info, out = _stack([s2_safe(tmp_path)])
    a, names, res = _read(out)
    assert res == (10, 10) and a.shape == (7, 40, 40)
    assert names == ["blue (B02)", "green (B03)", "red (B04)", "nir (B08)", "swir1 (B11)", "swir2 (B12)", "scl"]
    for i, role in enumerate(S2_FILES):
        assert np.nanmax(np.abs(a[i, 2:] - RHO[role])) < 1e-6, role  # the 10 m B04, not the 20 m one; 20 m bands fill 10 m cells
    assert np.isnan(a[:6, 0]).all() and np.isnan(a[4:7, 1]).all() and np.isfinite(a[:4, 1]).all()  # 20 m row 0 covers 10 m rows 0–1
    assert np.all(a[6, 2:] == 4)
    assert info["bands"] == {"blue": 0, "green": 1, "red": 2, "nir": 3, "swir1": 4, "swir2": 5} and info["qa"] == {"band": 6, "kind": "scl"}
    assert any("MTD_MSIL2A.xml (-1000)" in n for n in info["notes"]) and any("nearest neighbour" in n for n in info["notes"])


def test_sentinel2_before_the_offset(tmp_path):
    info, out = _stack([s2_safe(tmp_path, offset=False)])
    a, _, _ = _read(out)
    assert abs(float(a[2, 5, 5]) - RHO["red"]) < 1e-6 and any("no BOA_ADD_OFFSET" in n for n in info["notes"])


@pytest.mark.parametrize("offset", [True, False])
def test_sentinel2_offset_read_from_the_data_without_the_metadata_file(tmp_path, offset):
    """Blue over vegetation (SCL 4) is 0.03: DN 1300 with the offset, 300 without."""
    info, out = _stack([s2_safe(tmp_path, offset=offset, mtd=False)])
    a, _, _ = _read(out)
    assert abs(float(a[3, 5, 5]) - RHO["nir"]) < 1e-6
    assert any(("show the offset" if offset else "show no offset") in n for n in info["notes"])


def test_sentinel2_needs_the_metadata_file_or_scl(tmp_path):
    from terrax.tools.sentinel.bandstack import StackError

    with pytest.raises(StackError, match=r"Add MTD_MSIL2A\.xml"):
        _stack([s2_safe(tmp_path, mtd=False, scl=False)])


@pytest.mark.parametrize("sat,codes", [("09", ["B2", "B3", "B4", "B5", "B6", "B7"]), ("05", ["B1", "B2", "B3", "B4", "B5", "B7"])])
def test_landsat_tar(tmp_path, sat, codes):
    info, out = _stack(landsat(tmp_path, sat))
    a, names, res = _read(out)
    assert res == (30, 30) and a.shape == (7, 20, 20)
    assert names == [f"{r} ({c})" for r, c in zip(RHO, codes, strict=True)] + ["qa_pixel"]
    for i, role in enumerate(RHO):
        assert np.nanmax(np.abs(a[i, 1:] - RHO[role])) < 2e-5, role  # DN rounding: half of 0.0000275
    assert np.isnan(a[:6, 0]).all() and a[6, 0, 0] == 1 and a[6, 5, 5] == 21824  # QA_PIXEL keeps its fill bit for the mask
    assert info["qa"] == {"band": 6, "kind": "landsat"}


def test_landsat_band_files_uploaded_one_by_one(tmp_path):
    paths = [p for p in landsat(tmp_path, tar=False) if p.suffix == ".TIF" and "_SR_B" in p.name and not p.name.endswith(("B6.TIF", "B1.TIF"))]
    info, out = _stack(paths)  # B2–B5 and B7 of Landsat 9: no SWIR1, so SWIR2 is left out too, and no QA band
    a, names, _ = _read(out)
    assert a.shape[0] == 4 and names[2] == "red (B4)" and info["qa"] is None
    assert any("Only SWIR2 was given" in n for n in info["notes"])


@pytest.mark.parametrize("names,match", [
    (["S2B_MSIL1C_20240105T052139_N0510_R062_T43QGU_20240105T075823.zip"], "Level-1"),
    (["LC09_L1TP_137042_20240110_20240111_02_T1_B4.TIF"], "Level-1"),
    (["field_photo.jpg"], "No Sentinel-2 L2A or Landsat"),
])
def test_refusals(tmp_path, names, match):
    from terrax.tools.sentinel.bandstack import Member, StackError, plan

    with pytest.raises(StackError, match=match):
        plan([Member(n, str(tmp_path / n)) for n in names])


def test_one_scene_at_a_time_and_every_visible_band(tmp_path):
    from terrax.tools.sentinel.bandstack import Member, StackError, plan

    two = [Member(f"T43QGU_{d}T052139_B04_10m.jp2", "x") for d in ("20240105", "20240115")]
    with pytest.raises(StackError, match="2 tiles or dates"):
        plan(two)
    with pytest.raises(StackError, match=r"missing: red \(B04\)"):
        plan([Member(f"T43QGU_20240105T052139_{b}_10m.jp2", "x") for b in ("B02", "B03", "B08")])


def test_an_implausibly_large_band_is_refused(tmp_path, monkeypatch):
    from terrax.tools.sentinel import bandstack

    monkeypatch.setattr(bandstack, "MAX_SIDE", 10)
    with pytest.raises(bandstack.StackError, match="20 × 20 pixels"):
        _stack(landsat(tmp_path))


def test_bandstack_job_gives_an_image_ready_for_indices(client, tmp_path):
    path = s2_safe(tmp_path)
    with path.open("rb") as fh:
        up = client.post("/api/files", files={"file": (path.name, fh, "application/zip")}).json()
    assert up["kind"] == "archive"
    res = run(client, "bandstack", {"files": [up["id"]]})
    f = res["file"]
    assert f["kind"] == "raster" and f["name"] == "S2_L2A_T43QGU_20240105.tif" and f["meta"]["bands"] == 7
    assert f["meta"]["guessedBands"] == res["bands"]  # the satellite tool's own band guess agrees with the stack
    view = {"mode": "index", "index": "ndvi", "bands": res["bands"], "qa": res["qa"]}
    ds = run(client, "raster", {"file": f["id"]}, {"view": view})["dataset"]
    assert ds["stats"]["mean"] == pytest.approx(NDVI, abs=1e-4)
    assert not any("Landsat" in h for h in ds["hints"])
