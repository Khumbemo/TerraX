"""World Magnetic Model 2025 against NOAA's published test values (WMM2025_TestValues.txt, distributed with the model)."""

from datetime import date

import pytest

from terrax.services import geomag

# Decimal year, altitude (km), geodetic lat, lon → declination, inclination (° to 2 decimals), X, Y, Z (nT).
NOAA = [
    (2025.0, 28, 89, -121, -99.77, 88.47, -255.388723, -1482.460628, 56194.288771),
    (2025.0, 65, 43, 93, 0.50, 64.10, 24299.852822, 210.517066, 50037.923998),
    (2025.0, 51, -33, 109, -5.49, -67.50, 21737.778822, -2090.274098, -52710.003920),
    (2025.0, 3, -50, -103, 27.96, -54.89, 19526.532799, 10362.990980, -31437.562789),
    (2025.5, 69, 38, -144, 12.93, 56.97, 22510.804524, 5167.636206, 35525.990264),
    (2025.5, 50, -81, -67, 28.13, -67.61, 16132.682326, 8623.494405, -44412.283868),
]


@pytest.mark.parametrize(("year", "alt", "lat", "lon", "d", "i", "x", "y", "z"), NOAA)
def test_world_magnetic_model_matches_noaa_test_values(year, alt, lat, lon, d, i, x, y, z):
    f = geomag.field(lat, lon, alt, year)
    assert f["X"] == pytest.approx(x, abs=0.01) and f["Y"] == pytest.approx(y, abs=0.01) and f["Z"] == pytest.approx(z, abs=0.01)
    assert f["D"] == pytest.approx(d, abs=0.005) and f["I"] == pytest.approx(i, abs=0.005)  # NOAA lists D and I to two decimals


def test_declination_for_a_date_and_outside_the_model_years():
    assert geomag.decimal_year(date(2025, 7, 2)) == pytest.approx(2025 + 182 / 365)
    d = geomag.declination(43, 93, date(2025, 1, 1), alt_m=65_000)  # the NOAA test point is 65 km up
    assert d["declination"] == pytest.approx(0.50, abs=0.005) and d["model"] == "WMM-2025" and "public domain" in d["source"]
    old = geomag.declination(43, 93, date(2019, 6, 1))
    assert old["declination"] is None and "2025–2030" in old["reason"]
