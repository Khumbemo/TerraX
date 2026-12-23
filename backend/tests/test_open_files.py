"""Files people really have, read as they are: Excel and semicolon inventories, month names, year-by-month tables, titles above
the header, UTF-16 text, KMZ, GeoPackage, phone tracks, NDVI stored as whole numbers, and a plain message for a cut-off image."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date

import geopandas as gpd
import numpy as np
import openpyxl
import pandas as pd
import pytest
from pyproj import Geod
from rasterio.transform import from_origin
from shapely.geometry import Polygon

from terrax.processing.table import read_table
from tests.test_file_forms import AGB, CLEARING, TREES, UPRIGHT, block_ha, tif, upload
from tests.test_tools import run
from tests.test_tools import run_err as _run_err


def run_err(client, tool, inputs, params=None):
    return _run_err(client, tool, inputs, params or {})


MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MONTHS = [(2020 + i // 12, i % 12 + 1) for i in range(36)]
RAIN = [round(100 + 50 * float(np.sin(i / 2)), 1) for i in range(36)]
EXPECTED = {date(y, m, 1): v for (y, m), v in zip(MONTHS, RAIN, strict=True)}
ISO = "date,rainfall_mm\n" + "".join(f"{y}-{m:02}-01,{v}\n" for (y, m), v in zip(MONTHS, RAIN, strict=True))


def excel(rows) -> bytes:
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(list(r))
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def send(client, name, data) -> str:
    r = client.post("/api/files", files={"file": (name, data if isinstance(data, bytes) else data.encode())})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ── Weather tables ───────────────────────────────────────────────────────────


def series(tmp_path, data, name="r.csv"):
    p = tmp_path / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    t = read_table(p)
    (c,) = t.numeric_columns()
    return {d: r[c] for d, r in zip(t.times or [], t.rows, strict=True)}, c, t


def lines(f, head):
    return head + "\n" + "".join(f"{f(y, m)},{v}\n" for (y, m), v in zip(MONTHS, RAIN, strict=True))


@pytest.mark.parametrize(
    "text",
    [
        lines(lambda y, m: f"{MON[m - 1]}-{y % 100}", "Month,Rainfall (mm)"),
        lines(lambda y, m: f"{MON[m - 1]} {y}", "Month,Rainfall (mm)"),
        lines(lambda y, m: f"{y}-{MON[m - 1].upper()}", "Month,Rainfall (mm)"),
        lines(lambda y, m: f"1-{MON[m - 1]}-{y}", "Date,Rainfall (mm)"),
        lines(lambda y, m: f"01 {MON[m - 1]} {y % 100}", "Date,Rainfall (mm)"),
        lines(lambda y, m: f"{y}{m:02}", "date,rainfall_mm"),
        lines(lambda y, m: f"{y}{m:02}01", "Date,rainfall_mm"),
        lines(lambda y, m: f"{y},{m}", "Year,Month,Rainfall_mm"),
        lines(lambda y, m: f"{y},{MON[m - 1]}", "YEAR,Month,Rainfall_mm"),
        lines(lambda y, m: f"{y},{m},1", "YEAR,MO,DY,PRECTOTCORR"),
        lines(lambda y, m: f"{y},{(date(y, m, 1) - date(y, 1, 1)).days + 1}", "YEAR,DOY,Rainfall"),
        "Station: Kohima\nSource: IMD\n\n" + ISO,
        "Station,Kohima\nLatitude,25.67\nLongitude,94.11\nElevation,1444\n" + ISO,
        "latitude,longitude,elevation\n25.67,94.11,1444\n\n" + ISO,
    ],
    ids=["Jan-20", "Jan 2020", "2020-JAN", "1-Jan-2020", "01 Jan 20", "yyyymm", "yyyymmdd", "Year+Month", "Year+month name", "POWER days", "POWER day of year",
         "title lines", "station table above", "Open-Meteo"],
)
def test_months_are_read_however_they_are_written(tmp_path, text):
    got, _, _ = series(tmp_path, text)
    assert got == EXPECTED


def wide(extra_head="", extra=lambda i: "", lead_head="Year", lead=lambda i: str(2020 + i)):
    return f"{lead_head},{','.join(MON)}{extra_head}\n" + "".join(f"{lead(i)},{','.join(map(str, RAIN[i * 12 : i * 12 + 12]))}{extra(i)}\n" for i in range(3))


def test_a_table_of_years_by_months_becomes_one_series(tmp_path):
    got, name, t = series(tmp_path, wide(",Annual,JJAS", lambda i: f",{sum(RAIN[i * 12 : i * 12 + 12]):.1f},99"), "kohima_rainfall.csv")
    assert got == EXPECTED
    assert "rainfall" in name.lower() and any("file name" in w for w in t.warnings) and any("Annual" in w for w in t.warnings)
    got, name, t = series(tmp_path, wide(), "kohima.csv")
    assert got == EXPECTED and any("does not say what" in w for w in t.warnings)


def test_years_by_months_for_several_places(tmp_path):
    a, b = wide(lead_head="SUBDIVISION,YEAR", lead=lambda i: f"North,{2020 + i}"), wide(lead_head="x,y", lead=lambda i: f"South,{2020 + i}").split("\n", 1)[1]
    p = tmp_path / "rainfall.csv"
    p.write_text(a + b.replace(str(RAIN[0]), "7.5", 1))
    t = read_table(p)
    north, south = t.numeric_columns()
    assert "North" in north and "South" in south and len(t.rows) == 36
    assert t.rows[0][north] == RAIN[0] and t.rows[0][south] == 7.5 and t.rows[1][south] == RAIN[1]


def test_a_missing_month_in_a_wide_table_stays_missing(tmp_path):
    got, _, _ = series(tmp_path, wide().replace(f",{RAIN[2]},", ",-999.9,", 1))
    assert got == {**EXPECTED, date(2020, 3, 1): None}


def test_other_tables_keep_their_header_and_columns(tmp_path):
    # A row of words inside the data, a real column called Month without a year, and a count that happens to look like yyyymm.
    p = tmp_path / "t.csv"
    p.write_text("site,ndvi\nA,0.5\nB,0.6\nnot measured,none given\n" + "C,0.7\n" * 30)
    assert len(read_table(p).rows) == 33
    p.write_text("site,year planted,trees\nA,2001,5\nsite,year planted,trees\n" + "B,2002,6\n" * 30)  # the header again, after a page break
    assert len(read_table(p).rows) == 32
    p.write_text("Month,Rainfall\n" + "".join(f"{m},{v}\n" for m, v in enumerate(RAIN[:12], 1)))
    t = read_table(p)
    assert [c["name"] for c in t.columns] == ["Month", "Rainfall"] and t.times is None
    p.write_text("date,count\n" + "".join(f"2020-01-{d:02},2020{d % 12 + 1:02}\n" for d in range(1, 29)))
    assert read_table(p).numeric_columns() == ["count"]


def test_two_digit_years_say_which_century(tmp_path):
    got, _, t = series(tmp_path, "Month,Rainfall\nJan-51,1\nFeb-51,2\nMar-51,3\n")
    assert list(got) == [date(1951, 1, 1), date(1951, 2, 1), date(1951, 3, 1)]
    assert any("two-digit" in w for w in t.warnings)


@pytest.mark.parametrize("enc", ["utf-16", "utf-16-le", "utf-16-be", "utf-8-sig"])
def test_unicode_text_from_excel(tmp_path, enc):
    assert series(tmp_path, ISO.replace(",", "\t").encode(enc), "r.txt")[0] == EXPECTED


# ── Tree inventories ─────────────────────────────────────────────────────────


PLAIN = "plot\tspecies\tdbh\theight\n" + "".join(f"1\tx\t{d}\t{h}\n" for d, h in TREES)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("t.xlsx", excel([["Survey 2024"], ["plot", "species", "DBH (cm)", "Height"], *[[1, "x", d, h] for d, h in TREES]])),
        ("t.csv", "plot;species;dbh;height\n" + "".join(f"1;x;{d},0;{h},0\n" for d, h in TREES)),
        ("t.txt", PLAIN),
        ("t.txt", PLAIN.encode("utf-16")),
    ],
    ids=["excel", "semicolon", "tab", "utf-16"],
)
def test_inventories(client, name, data):
    res = run(client, "carbon", {"file": send(client, name, data)}, {"plotAreaM2": 400, "defaultDensity": 0.6})
    line = next(x for x in res["markdown"].splitlines() if x.startswith("|") and "bove-ground" in x)
    assert float(line.split("|")[2].split()[0]) == pytest.approx(AGB, rel=2e-3)


def test_a_wood_density_table_from_excel(client):
    trees = send(client, "t.csv", PLAIN.replace("\t", ",").replace("x", "Schima wallichii"))
    table = send(client, "wd.xlsx", excel([["Species", "Wood density (g/cm3)"], ["Schima wallichii", 0.6]]))
    res = run(client, "carbon", {"file": trees, "densityTable": table}, {"plotAreaM2": 400, "defaultDensity": 0.3})
    line = next(x for x in res["markdown"].splitlines() if x.startswith("|") and "bove-ground" in x)
    assert float(line.split("|")[2].split()[0]) == pytest.approx(AGB, rel=2e-3)


# ── Boundaries ───────────────────────────────────────────────────────────────

P = [(94.10, 25.67), (94.10, 25.68), (94.11, 25.68), (94.11, 25.67)]
M2 = abs(Geod(ellps="WGS84").polygon_area_perimeter(*zip(*P, strict=True))[0])
KML = ('<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>P</name><Polygon><outerBoundaryIs><LinearRing><coordinates>'
       + " ".join(f"{x},{y},0" for x, y in [*P, P[0]]) + "</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark></Document></kml>")
CORNERS = "id,lat,lon\n" + "".join(f"{i},{y},{x}\n" for i, (x, y) in enumerate(P))


def kmz(files) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return b.getvalue()


def gpkg(tmp_path) -> bytes:
    g = gpd.GeoDataFrame({"n": [1], "when": [pd.Timestamp("2024-03-01 10:00")]}, geometry=[Polygon(P)], crs=4326).to_crs(32646)
    g.to_file(tmp_path / "p.gpkg", layer="plots")
    g.set_geometry(g.centroid).to_file(tmp_path / "p.gpkg", layer="trees")
    pd.DataFrame({"a": [1]}).pipe(gpd.GeoDataFrame).to_file(tmp_path / "p.gpkg", layer="notes")
    return (tmp_path / "p.gpkg").read_bytes()


@pytest.mark.parametrize("form", ["kmz", "gpkg", "xlsx", "utf-16", "ansi degrees"])
def test_boundaries(client, tmp_path, form):
    name, data = {
        "kmz": lambda: ("p.kmz", kmz({"files/icon.png": "x", "doc.kml": KML})),
        "gpkg": lambda: ("p.gpkg", gpkg(tmp_path)),
        "xlsx": lambda: ("p.xlsx", excel([["id", "Latitude", "Longitude"], *[[i, y, x] for i, (x, y) in enumerate(P)]])),
        "utf-16": lambda: ("p.txt", CORNERS.replace(",", "\t").encode("utf-16")),
        "ansi degrees": lambda: ("p.csv", "lat;lon\n25°40'12;94°06'00\n25°40'48;94°06'00\n25°40'48;94°06'36\n25°40'12;94°06'36\n".encode("cp1252")),
    }[form]()
    s = run(client, "survey", {"file": send(client, name, data)}, {"closeRing": True})["survey"]
    areas = [f["area"] for f in s["features"] if f.get("area")]
    assert areas == [pytest.approx(M2, rel=1e-6)]
    assert len(s["features"]) == (2 if form == "gpkg" else 1)


def test_a_traverse_from_excel(client):
    rows = [["bearing", "distance"], [0, 100], [90, 100], [180, 100], [270, 100]]
    r = run(client, "survey", {"file": send(client, "t.xlsx", excel(rows))}, {"closeRing": True, "start": "25.67, 94.10"})["survey"]
    assert r["features"][0]["area"] == pytest.approx(10_000, rel=1e-4)


def test_a_phone_track_in_kml(client):
    coord = "".join(f"<gx:coord>{x} {y} 1444</gx:coord>" for x, y in P)
    t = f'<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2"><Placemark><name>T</name><gx:MultiTrack><gx:Track>{coord}</gx:Track></gx:MultiTrack></Placemark></kml>'
    res = run(client, "survey", {"file": send(client, "t.kml", t)})
    g = res["map"]["geojson"]["features"][0]["geometry"]
    assert g["type"] == "LineString" and [c[:2] for c in g["coordinates"]] == [list(p) for p in P] and g["coordinates"][0][2] == 1444


@pytest.mark.parametrize(("name", "data", "say"), [("p.kmz", b"not a zip", "KMZ"), ("p.kmz", kmz({"a.txt": "x"}), "no KML"), ("p.gpkg", b"not one", "GeoPackage")])
def test_damaged_boundary_files_say_so(client, name, data, say):
    assert say in run_err(client, "survey", {"file": send(client, name, data)})


def test_shapefile_with_a_date_column(client, tmp_path):
    gpd.GeoDataFrame({"when": [pd.Timestamp("2024-03-01")]}, geometry=[Polygon(P)], crs=4326).to_file(tmp_path / "s.shp")
    z = kmz({f.name: f.read_bytes() for f in tmp_path.glob("s.*")})
    assert run(client, "survey", {"file": send(client, "s.zip", z)})["survey"]["features"][0]["area"] == pytest.approx(M2, rel=1e-6)


# ── Images ───────────────────────────────────────────────────────────────────


def ndvi(client, tmp_path, scale, dtype, fill, shift=0):
    before, after = np.full((200, 200), 0.8), np.full((200, 200), 0.79)
    after[CLEARING] = 0.2
    ids = []
    for y, a in ((2016, before * scale), (2024, after * scale)):
        if fill is not None:
            a[:20] = fill
        t = from_origin(500_000 + (shift if y == 2024 else 0), 2_840_000, 30, 30)
        ids.append(upload(client, tif(tmp_path / f"ndvi_{y}.tif", np.round(a, 4), "EPSG:32646", t, dtype)))
    return {"a": ids[0], "b": ids[1]}


@pytest.mark.parametrize(("scale", "dtype", "fill"), [(10_000, "int16", None), (10_000, "int16", -3000), (10_000, "int16", -32768), (1, "float32", -9999), (1, "float32", -3.4028234663852886e38)])
def test_ndvi_as_whole_numbers_or_with_an_undeclared_fill(client, tmp_path, scale, dtype, fill):
    res = run(client, "forest", ndvi(client, tmp_path, scale, dtype, fill), {"mode": "ndvi"})
    assert sum(float(p["ha"]) for p in res["result"]["patchTable"]) == pytest.approx(block_ha("EPSG:32646", UPRIGHT), rel=0.002)
    assert res["result"]["coverage"]["share"]["both"] == pytest.approx(0.9 if fill else 1)
    if scale != 1:
        assert "10,000" in res["markdown"]
    if fill:
        assert "no-data value" in res["markdown"]


def test_an_undeclared_fill_does_not_bleed_when_grids_are_lined_up(client, tmp_path):
    res = run(client, "forest", ndvi(client, tmp_path, 1, "float32", -9999, shift=15), {"mode": "ndvi"})
    assert sum(float(p["ha"]) for p in res["result"]["patchTable"]) == pytest.approx(block_ha("EPSG:32646", UPRIGHT), rel=0.03)


def test_an_image_that_is_not_ndvi_is_still_refused(client, tmp_path):
    a, b = (upload(client, tif(tmp_path / f"r_{y}.tif", np.random.default_rng(y).integers(200, 9000, (200, 200)), "EPSG:32646", UPRIGHT, "uint16")) for y in (2016, 2024))
    assert "does not look like" in run_err(client, "forest", {"a": a, "b": b}, {"mode": "ndvi"})


@pytest.mark.parametrize("tool", ["terrain", "canopy"])
def test_a_cut_off_image_is_called_incomplete(client, tmp_path, tool):
    p = tif(tmp_path / "dem.tif", np.random.default_rng(0).random((200, 200)) * 20, "EPSG:32646", UPRIGHT)
    p.write_bytes(p.read_bytes()[: p.stat().st_size // 2])
    msg = run_err(client, tool, {"dem" if tool == "terrain" else "chm": upload(client, p)})
    assert "dem.tif" in msg and "incomplete" in msg and "unexpectedly" not in msg


def test_geojson_still_reads(client):
    gj = {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[*P, P[0]]]}}
    assert run(client, "survey", {"file": send(client, "p.geojson", json.dumps(gj))})["survey"]["features"][0]["area"] == pytest.approx(M2, rel=1e-6)
