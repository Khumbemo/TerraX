"""Old Excel workbooks (.xls) in every tool that takes a table, and iPhone photos (.heic).

The .heic files in tests/data were made once with pillow-heif: a lawn with a red house, without and with a 25 m² shed
(100 m across), and an upright picture, red above green, stored on its side as phones do."""

from __future__ import annotations

import datetime
import io
import re
from pathlib import Path

import openpyxl
import pytest
import xlwt
from PIL import Image

from tests.test_tools import run

DATA = Path(__file__).parent / "data"
TREES = [["Tree", "DBH (cm)", "Height (m)", "Species"], [1, 30.5, 18, "Pinus kesiya"], [2, 45, 25.5, "Schima wallichii"], [3, 22, 14, "Alnus nepalensis"]]
RAIN = [["Station Kohima"], ["Date", "Rainfall (mm)"]] + [[datetime.date(2020 + m // 12, m % 12 + 1, 1), 10 + 7.5 * (m % 12)] for m in range(36)]
PLOT = [["name", "lat", "lon"], ["A", 25.67, 94.1], ["B", 25.67, 94.101], ["C", 25.671, 94.101], ["D", 25.671, 94.1]]


def xls(rows, second=False):
    wb = xlwt.Workbook()
    day = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    ws = wb.add_sheet("One")
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            ws.write(i, j, v, day) if isinstance(v, datetime.date) else ws.write(i, j, v)
    if second:
        wb.add_sheet("Two").write(0, 0, "other")
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def xlsx(rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def upload(client, name, data):
    r = client.post("/api/files", files={"file": (name, data)})
    assert r.status_code == 201, r.text
    return r.json()


def heic(client, name):
    return upload(client, name, (DATA / name).read_bytes())


@pytest.mark.parametrize(("tool", "key", "rows", "params", "part"), [
    ("carbon", "file", TREES, {}, "markdown"), ("table", "file", RAIN, {}, "markdown"), ("survey", "file", PLOT, {"closeRing": True}, "boundary")])
def test_an_old_workbook_gives_what_the_new_one_gives(client, tool, key, rows, params, part):
    old, new = (upload(client, f"data.{e}", f(rows)) for e, f in (("xls", xls), ("xlsx", xlsx)))
    assert old["kind"] == new["kind"] == "table"
    a, b = (run(client, tool, {key: f["id"]}, params) for f in (old, new))
    same = lambda v: re.sub(r"[\d.]+ (KB|B)\b", "size", str(v).replace(".xlsx", ".xls").replace("XLSX", "XLS"))
    assert a[part] and same(a[part]) == same(b[part])


def test_a_second_sheet_is_mentioned(client):
    f = upload(client, "two.xls", xls(RAIN, second=True))
    assert "Only the first worksheet was read." in str(f["meta"])


def test_text_saved_under_an_xls_name_is_read_as_text(client):
    text = "\n".join("\t".join(str(v) for v in r) for r in TREES).encode()
    f = upload(client, "export.xls", text)
    assert "2" in run(client, "carbon", {"file": f["id"]}, {})["markdown"] and f["kind"] == "table"


@pytest.mark.parametrize(("data", "says"), [
    (b"<html><body><table><tr><td>Date</td></tr></table></body></html>", "web page"), (xls(TREES)[:900], "damaged")])
def test_an_xls_that_is_not_one_says_so(client, data, says):
    f = upload(client, "odd.xls", data)
    assert says in f["meta"]["error"]


def test_an_iphone_photo_keeps_its_place_and_date(client):
    f = heic(client, "plot_2024.heic")
    assert (f["kind"], f["meta"]["width"], f["meta"]["height"], f["meta"]["hasExif"]) == ("image", 500, 450, True)
    p = run(client, "photo", {"photo": f["id"]}, {})["photo"]
    assert p["exif"]["lat"] == pytest.approx(25.674) and p["exif"]["lon"] == pytest.approx(94.108) and p["exif"]["altitude"] == 1444
    assert p["exif"]["model"] == "iPhone test" and p["exif"]["dateTime"] == "2024:02:01 10:00:00"


def test_a_photo_stored_on_its_side_is_turned_once(client):
    f = heic(client, "upright.heic")
    res = run(client, "photo", {"photo": f["id"]}, {})
    im = Image.open(io.BytesIO(client.get(res["views"]["photo"]).content)).convert("RGB")
    assert im.width < im.height and im.getpixel((im.width // 2, im.height // 6))[0] > 150
    assert (res["photo"]["width"], res["photo"]["height"]) == (80, 120)


def test_residential_compares_iphone_photos(client):
    images = [{"file": heic(client, f"plot_{y}.heic")["id"], "label": str(y), "date": f"{y}-02-01"} for y in (2019, 2024)]
    res = run(client, "residential", {}, {"mode": "photo", "images": images, "outline": [[150, 300], [350, 300], [350, 150], [150, 150]], "groundWidthM": 100})
    (p,) = res["comparison"]["patches"]
    assert p["area"] == pytest.approx(25, abs=1)


def test_a_browser_can_show_an_iphone_photo(client):
    f = heic(client, "upright.heic")
    r = client.get(f"/api/files/{f['id']}/preview.jpg?t={f['token']}")
    im = Image.open(io.BytesIO(r.content))
    assert r.headers["content-type"] == "image/jpeg" and im.format == "JPEG" and im.size == (80, 120)
    assert im.convert("RGB").getpixel((40, 10))[0] > 150
    t = upload(client, "a.csv", b"a,b\n1,2\n")
    assert client.get(f"/api/files/{t['id']}/preview.jpg?t={t['token']}").status_code == 400


def test_a_damaged_workbook_is_explained_by_the_tool_as_at_upload(client):
    f = upload(client, "rain.xls", xls(RAIN * 5)[:900])
    assert "incomplete or damaged" in f["meta"]["error"]
    j = client.post("/api/jobs", json={"tool": "table", "inputs": {"file": f["id"]}, "params": {}}).json()
    assert j["state"] == "error" and j["message"] == f["meta"]["error"]
