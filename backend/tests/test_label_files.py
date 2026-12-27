"""The labelled validation sample comes back from spreadsheets, GIS software and phones, not always as it was sent out."""

import csv
import io
import json

import pytest

from tests.test_tools import run, sample


@pytest.fixture()
def job(client):
    """A finished forest-loss job with a sample drawn: (its id, the sample's rows, a file's labels → the answer)."""
    a, b = sample(client, "forest_ndvi_2016_synthetic.tif"), sample(client, "forest_ndvi_2024_synthetic.tif")
    jid = run(client, "forest", {"a": a, "b": b}, {"mode": "ndvi"})["map"]["image"]["url"].split("/")[3]
    s = client.post(f"/api/jobs/{jid}/validation/sample", json={"total": 100, "minPerClass": 20}).json()
    rows = list(csv.DictReader(io.StringIO(client.get(s["downloads"][1]["url"]).text)))
    for r in rows:
        r["reference"] = r["map_class"]

    def send(name: str, data: bytes):
        up = client.post("/api/files", files={"file": (name, data)})
        assert up.status_code == 201, up.text
        return client.post(f"/api/jobs/{jid}/validation/accuracy", json={"file": up.json()["id"]})

    return rows, send


def text(rows, delimiter=","):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), delimiter=delimiter)
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def workbook(rows):
    from openpyxl import Workbook

    wb = Workbook()
    assert wb.active is not None
    wb.active.append(list(rows[0]))
    for r in rows:
        wb.active.append(list(r.values()))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@pytest.mark.parametrize("kind", ["utf-16", "cp1252", "semicolon", "tab", "xlsx"])
def test_a_table_saved_by_a_spreadsheet_is_read(job, kind):
    rows, send = job
    rows = [r | {"note": "Kohima – près du chêne"} for r in rows]
    name, data = {"utf-16": ("s.csv", text(rows).encode("utf-16")), "cp1252": ("s.csv", text(rows).encode("cp1252")), "semicolon": ("s.csv", text(rows, ";").encode()),
                  "tab": ("s.txt", text(rows, "\t").encode("utf-16")), "xlsx": ("s.xlsx", workbook(rows))}[kind]
    r = send(name, data)
    assert r.status_code == 200, r.text
    assert r.json()["samples"] == len(rows) and r.json()["overallAccuracy"] == pytest.approx(1)


def feature(p):
    return {"type": "Feature", "properties": p, "geometry": {"type": "Point", "coordinates": [94, 25]}}


@pytest.mark.parametrize("doc", [[], [1, 2], None, 5, {"type": "FeatureCollection", "features": None}, {"type": "FeatureCollection", "features": [feature([1]), 7, None]},
                                 {"type": "FeatureCollection", "features": {"id": "S0001"}}])
def test_json_that_holds_no_labels_says_so(job, doc):
    _, send = job
    r = send("s.json", json.dumps(doc).encode())
    assert r.status_code == 400 and "labelled sample" in r.json()["detail"], r.text


def test_labels_beside_a_damaged_feature_still_count(job):
    rows, send = job
    r = send("s.geojson", json.dumps({"type": "FeatureCollection", "features": [None, feature([1]), *(feature(dict(x)) for x in rows)]}).encode())
    assert r.status_code == 200 and r.json()["samples"] == len(rows)


@pytest.mark.parametrize(("name", "data"), [("photo.csv", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4), ("other.csv", b"date,rain\n2020-01-01,1\n"), ("bad.xlsx", b"PK\x03\x04 not a workbook")])
def test_a_file_that_is_not_the_sample_is_named(tmp_path, name, data):
    from fastapi import HTTPException

    from terrax.api.landcover import _read_labels

    (tmp_path / name).write_bytes(data)
    with pytest.raises(HTTPException) as err:
        _read_labels(tmp_path / name, name)
    assert err.value.status_code == 400 and name in err.value.detail and "labelled sample" in err.value.detail


@pytest.mark.parametrize("label", ["²", "9" * 5000, "٣x"])
def test_a_label_that_only_looks_like_a_number_is_refused_by_name(client, job, label):
    rows, send = job
    r = send("s.csv", text([rows[0] | {"reference": label}, *rows[1:]]).encode())
    assert r.status_code == 400 and "must be one of the map’s classes" in r.json()["detail"] and len(r.json()["detail"]) < 1000
