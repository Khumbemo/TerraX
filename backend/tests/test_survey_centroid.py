"""The centroid reported by Land survey is the centre of area, not the mean of the corners."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pyproj import Transformer
from shapely.geometry import Polygon, shape

from terrax.processing.survey import measure_geometry

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "samples" / "survey_plot_synthetic.geojson"


def _reference(rings: list) -> tuple[float, float]:
    lon0, lat0 = shape({"type": "Polygon", "coordinates": rings}).centroid.coords[0]
    t = Transformer.from_crs("EPSG:4326", f"+proj=laea +lat_0={lat0} +lon_0={lon0} +datum=WGS84", always_xy=True)
    c = Polygon([t.transform(*p[:2]) for p in rings[0]], [[t.transform(*p[:2]) for p in h] for h in rings[1:]]).centroid
    lon, lat = t.transform(c.x, c.y, direction="INVERSE")
    return lat, lon


def test_sample_plot_centroid_matches_an_independent_equal_area_centroid():
    g = json.loads(SAMPLE.read_text())["features"][0]["geometry"]
    lat, lon = measure_geometry("plot", g)[0]["centroid"]
    rlat, rlon = _reference(g["coordinates"])
    assert lat == pytest.approx(rlat, abs=1e-7) and lon == pytest.approx(rlon, abs=1e-7)


def test_extra_corners_along_one_side_do_not_pull_the_centroid():
    # A 0.01° square with eight extra points along its east side: the corner mean would shift east, the area centre must not.
    east = [[0.01, 0.001 * i] for i in range(1, 9)]
    ring = [[0, 0], [0.01, 0], *east, [0.01, 0.01], [0, 0.01], [0, 0]]
    lat, lon = measure_geometry("sq", {"type": "Polygon", "coordinates": [ring]})[0]["centroid"]
    assert lon == pytest.approx(0.005, abs=1e-6) and lat == pytest.approx(0.005, abs=1e-5)


def test_l_shape_and_hole():
    ring = [[0, 0], [0.02, 0], [0.02, 0.01], [0.01, 0.01], [0.01, 0.02], [0, 0.02], [0, 0]]
    lat, lon = measure_geometry("L", {"type": "Polygon", "coordinates": [ring]})[0]["centroid"]
    rlat, rlon = _reference([ring])
    assert (lat, lon) == pytest.approx((rlat, rlon), abs=1e-7)
    # Three equal squares put the area centre at 0.0250/3 = 0.00833°; the mean of the six corners is 0.01°.
    assert lon == pytest.approx(0.0083333, abs=2e-5)
    hole = [[0.012, 0.002], [0.018, 0.002], [0.018, 0.008], [0.012, 0.008], [0.012, 0.002]]
    _lat_h, lon_h = measure_geometry("L", {"type": "Polygon", "coordinates": [ring, hole]})[0]["centroid"]
    assert lon_h < lon  # removing area on the east side moves the centre west


def test_plot_across_the_antimeridian():
    ring = [[179.99, -16.0], [-179.99, -16.0], [-179.99, -15.99], [179.99, -15.99], [179.99, -16.0]]
    lat, lon = measure_geometry("fiji", {"type": "Polygon", "coordinates": [ring]})[0]["centroid"]
    assert abs(abs(lon) - 180) < 1e-6 and lat == pytest.approx(-15.995, abs=1e-5)


def test_line_centroid_is_the_middle_of_its_length():
    line = [[0, 0], [0.001, 0], [0.002, 0], [0.003, 0], [0.01, 0]]
    _lat, lon = measure_geometry("road", {"type": "LineString", "coordinates": line})[0]["centroid"]
    assert lon == pytest.approx(0.005, abs=1e-6)


def _fc(geom: dict) -> dict:
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "P"}, "geometry": geom}]}


def test_a_boundary_that_crosses_itself_is_flagged():
    from terrax.processing.survey import measure_survey

    bowtie = {"type": "Polygon", "coordinates": [[[94, 25], [94.01, 25.01], [94.01, 25], [94, 25.01], [94, 25]]]}
    r = measure_survey("b.geojson", "GeoJSON", _fc(bowtie), [])
    assert r["features"][0]["crossesItself"] is True
    assert any("crosses itself" in w for w in r["warnings"])
    square = {"type": "Polygon", "coordinates": [[[94, 25], [94.01, 25], [94.01, 25.01], [94, 25.01], [94, 25]]]}
    r = measure_survey("s.geojson", "GeoJSON", _fc(square), [])
    assert r["features"][0]["crossesItself"] is False and r["warnings"] == []


def test_swapped_latitude_and_longitude_are_named():
    from terrax.processing.survey import measure_survey

    swapped = {"type": "Polygon", "coordinates": [[[25, 94], [25.01, 94], [25.01, 94.01], [25, 94]]]}
    with pytest.raises(ValueError, match="look swapped"):
        measure_survey("x.geojson", "GeoJSON", _fc(swapped), [])
    utm = {"type": "Polygon", "coordinates": [[[500000, 2840000], [501000, 2840000], [501000, 2841000], [500000, 2840000]]]}
    with pytest.raises(ValueError, match="projected CRS"):
        measure_survey("u.geojson", "GeoJSON", _fc(utm), [])
