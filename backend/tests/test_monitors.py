"""Forest-loss monitoring (terrax/monitors.py) with a stand-in catalogue: reference, two-observation confirmation, alerts."""

import os
import shutil
import time
from datetime import UTC, datetime

import numpy as np
import pytest

from terrax.services.live import StacItem
from tests.areas import REL, ground_at
from tests.test_accounts import _admin, new_client, signup, uniq
from tests.test_objectstore import bucket  # noqa: F401

E0, N0 = 600000.0, 2850000.0  # 100 × 100 px of 10 m in EPSG:32646


def G(grid_ha: float) -> float:
    """Ground hectares of `grid_ha` hectares of this file's UTM grid (tests/areas.py)."""
    return ground_at(grid_ha, 32646, E0, N0)

NOW = time.time()
DAY = 86400.0


def _date(days: float) -> str:
    return (datetime.fromtimestamp(NOW + days * DAY, UTC)).strftime("%Y-%m-%dT04:30:00Z")


@pytest.fixture()
def app():
    from terrax.api.main import app as a

    return a


@pytest.fixture()
def catalogue(tmp_path, monkeypatch):
    """Five scenes: two before the monitor starts (the reference) and three after. Forest is NDVI 0.8 (red 0.04,
    NIR 0.36); cleared land is NDVI 0.2 (red 0.1, NIR 0.15). Rows 80–99 are non-forest (NDVI 0.2) throughout."""
    import rasterio
    from pyproj import Transformer
    from rasterio.transform import from_origin

    from terrax import monitors
    from terrax.services.live import StacItem

    def scene(name, cleared=(), cloud=()):
        red, nir, scl = np.full((100, 100), 0.04), np.full((100, 100), 0.36), np.full((100, 100), 4.0)
        red[80:], nir[80:] = 0.1, 0.15
        for rows, cols in cleared:
            red[rows, cols], nir[rows, cols] = 0.1, 0.15
        for rows, cols in cloud:
            red[rows, cols], nir[rows, cols], scl[rows, cols] = 0.1, 0.15, 9  # low values under a cloud the SCL flags
        p = tmp_path / f"{name}.tif"
        with rasterio.open(p, "w", driver="GTiff", width=100, height=100, count=5, dtype="float32", crs="EPSG:32646", transform=from_origin(E0, N0, 10, 10), nodata=np.nan) as d:
            for i, a in enumerate([np.full((100, 100), 0.02), np.full((100, 100), 0.05), red, nir, scl], start=1):
                d.write(a.astype(np.float32), i)
        return p

    A = (slice(20, 40), slice(20, 50))  # 600 px = 6 ha
    B = (slice(50, 52), slice(50, 52))  # 4 px, under the 0.5 ha minimum
    C = (slice(60, 70), slice(20, 40))  # under cloud in scene 3
    D = (slice(60, 70), slice(60, 80))  # 200 px = 2 ha, cleared after scene 3
    files = {
        "ref1": (scene("ref1"), -60, 5.0), "ref2": (scene("ref2"), -30, 8.0),
        "s3": (scene("s3", [A, B], [C]), 5, 12.0), "s4": (scene("s4", [A, B, D]), 10, 3.0), "s5": (scene("s5", [A, B, D]), 15, 4.0),
    }
    items = {k: StacItem(id=f"S2B_46RFQ_{k}", datetime=_date(d), cloud=c, epsg=32646) for k, (_, d, c) in files.items()}
    by_id = {it.id: files[k][0] for k, it in items.items()}

    def search(bbox, start, end, max_cloud):
        return [it for it in items.values() if start <= it.datetime[:10] <= end and (it.cloud or 0) < max_cloud]

    def read(item, bbox, out):
        shutil.copy(by_id[item.id], out)
        return [f"Reflectance (test scene {item.id})."]

    monkeypatch.setattr(monitors, "search_scenes", search)
    monkeypatch.setattr(monitors, "read_scene", read)
    monkeypatch.setattr(monitors, "search_radar", lambda bbox, start, end: [])  # radar has its own test below
    sent = []
    monkeypatch.setattr(monitors.mailer, "can_send", lambda: True)
    monkeypatch.setattr(monitors.mailer, "send", lambda to, subject, text: sent.append((to, subject, text)))
    # The watched polygon: px 5–94 across, rows 5–94 (so the non-forest rows 80–94 are inside it too).
    tr = Transformer.from_crs(32646, 4326, always_xy=True)
    xs, ys = tr.transform([E0 + 50, E0 + 950, E0 + 950, E0 + 50, E0 + 50], [N0 - 50, N0 - 50, N0 - 950, N0 - 950, N0 - 50])
    poly = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [list(zip(xs, ys, strict=True))]}}]}
    return {"items": items, "sent": sent, "poly": poly}


def test_reference_confirmation_alerts_and_email(app, catalogue, tmp_path):
    from terrax import monitors, storage

    c = new_client(app)
    email = uniq("watch")
    signup(c, email)
    r = c.post("/api/monitors", json={"name": "Kohima block", "geojson": catalogue["poly"]})
    assert r.status_code == 201, r.text
    m = r.json()
    mid = m["id"]
    # Created and checked at once (eager mode in the tests): the reference comes from the two earlier scenes.
    assert m["status"].startswith("Reference built from 2 scenes") and m["lastScene"] == catalogue["items"]["ref2"].datetime
    assert (storage.root() / "monitors" / mid / "reference.tif").exists()

    # Scene 3: block A and speck B drop for the first time (pending); C is under a cloud; nothing is confirmed yet.
    out = monitors.check(mid, now=NOW + 6 * DAY)
    assert out["alerts"] == [] and "6.04 ha awaits confirmation" in out["status"]

    # Scene 4: A is low again in the next clear scene, so it is confirmed: one alert of 6 ha. B (0.04 ha) is below the
    # minimum patch. D drops for the first time. C was never seen low in a clear scene.
    out = monitors.check(mid, now=NOW + 11 * DAY)
    (a1,) = out["alerts"]
    assert a1["areaHa"] == pytest.approx(G(6), rel=REL) and a1["patches"] == 1
    assert a1["firstSeen"] == catalogue["items"]["s3"].datetime[:10] and a1["confirmed"] == catalogue["items"]["s4"].datetime[:10]
    alerts_mail = [m for m in catalogue["sent"] if "new forest loss" in m[1]]  # the sign-up's confirmation message is also sent
    assert a1["emailed"] and len(alerts_mail) == 1 and alerts_mail[0][0] == email and "6.00 ha" in alerts_mail[0][2] and "Kohima block" in alerts_mail[0][1]

    # Scene 5: D is confirmed (2 ha). A, already reported, is not reported again.
    out = monitors.check(mid, now=NOW + 16 * DAY)
    (a2,) = out["alerts"]
    assert a2["areaHa"] == pytest.approx(G(2), rel=REL) and a2["firstSeen"] == catalogue["items"]["s4"].datetime[:10]
    assert monitors.check(mid, now=NOW + 17 * DAY)["status"].startswith("No new scenes")

    got = c.get(f"/api/monitors/{mid}").json()
    assert [a["areaHa"] for a in got["alerts"]] == [pytest.approx(G(2), rel=REL), pytest.approx(G(6), rel=REL)]  # newest first
    gj = c.get(f"/api/monitors/{mid}/alerts/{a1['id']}.geojson")
    assert gj.status_code == 200 and "attachment" in gj.headers["content-disposition"]
    assert sum(f["properties"]["area_ha"] for f in gj.json()["features"]) == pytest.approx(G(6), rel=REL)
    assert c.get("/api/monitors").json()["monitors"][0]["alertCount"] == 2

    # Another account cannot see or change it; a guest cannot keep monitors at all.
    other = new_client(app)
    signup(other, uniq("other"))
    assert other.get(f"/api/monitors/{mid}").status_code == 404 and other.delete(f"/api/monitors/{mid}").status_code == 404
    assert new_client(app).get("/api/monitors").status_code == 401

    # Paused monitors are not due; deleting removes its alerts and files.
    c.patch(f"/api/monitors/{mid}", json={"active": False})
    assert mid not in monitors.due(NOW + 400 * DAY)
    assert c.delete(f"/api/monitors/{mid}").status_code == 204
    assert c.get(f"/api/monitors/{mid}").status_code == 404 and not (storage.root() / "monitors" / mid).exists()


def test_scheduling_and_limits(app, catalogue):
    from terrax import monitors

    c = new_client(app)
    signup(c, uniq("limits"))
    mid = c.post("/api/monitors", json={"name": "a", "geojson": catalogue["poly"], "settings": {"checkHours": 12}}).json()["id"]
    m = monitors.get(mid)
    assert m["next_check"] == pytest.approx(m["last_checked"] + 12 * 3600)
    assert mid not in monitors.due(m["last_checked"] + 11 * 3600) and mid in monitors.due(m["last_checked"] + 13 * 3600)
    # Too large an area, a setting out of range, no polygons.
    big = {"type": "Polygon", "coordinates": [[[94.0, 25.6], [94.3, 25.6], [94.3, 25.9], [94.0, 25.9], [94.0, 25.6]]]}
    assert "up to 14 km" in c.post("/api/monitors", json={"geojson": big}).json()["detail"]
    assert "between 0.05 and 1" in c.post("/api/monitors", json={"geojson": catalogue["poly"], "settings": {"drop": 2}}).json()["detail"]
    assert "polygons" in c.post("/api/monitors", json={"geojson": {"type": "Point", "coordinates": [94, 25]}}).json()["detail"]
    # Rebuilding the reference starts again from the scenes before now.
    r = c.patch(f"/api/monitors/{mid}", json={"rebuildReference": True}).json()
    assert r["status"].startswith("Reference built") and r["reference"]["dates"]


def test_waiting_for_a_reference(app, catalogue, monkeypatch):
    from terrax import monitors

    monkeypatch.setattr(monitors, "search_scenes", lambda *a: [])
    c = new_client(app)
    signup(c, uniq("empty"))
    m = c.post("/api/monitors", json={"geojson": catalogue["poly"]}).json()
    assert m["status"].startswith("Waiting for scenes") and m["reference"] is None
    assert monitors.check(m["id"], now=NOW + DAY)["status"].startswith("Waiting for scenes")  # tried again at each check


def test_radar_confirms_loss_that_optical_scenes_miss(app, catalogue, monkeypatch):
    """Sentinel-1 alongside Sentinel-2. Forest VH is −13 dB; cleared, −19 dB. Patch E (rows 5–14, columns 60–69, 1 ha)
    is cleared, but the optical scenes still show it green (as under persistent haze): radar finds it in two scenes in
    a row, and the clear optical scenes between them do not cancel it. Patch F drops in one radar scene only (speckle,
    a wet canopy) and is not confirmed. Block A is still found by Sentinel-2 alone."""
    import rasterio

    from terrax import monitors

    E = (slice(5, 15), slice(60, 70))
    F = (slice(5, 15), slice(80, 90))
    radar = {"r1": (-50, ()), "r2": (-20, ()), "r3": (7, (E, F)), "r4": (12, (E,))}
    items = {k: StacItem(id=f"S1A_IW_{k}", datetime=_date(d), cloud=None, epsg=32646) for k, (d, _) in radar.items()}

    def search_radar(bbox, start, end):
        return [it for it in items.values() if start <= it.datetime[:10] <= end]

    def read_radar(item, bbox, out, match):
        low = next(v[1] for k, v in radar.items() if items[k].id == item.id)
        with rasterio.open(match) as ref:
            prof = ref.profile | {"count": 2, "dtype": "float32", "nodata": np.nan}
        vh = np.full((prof["height"], prof["width"]), 10 ** (-13 / 10), dtype=np.float32)
        for rows, cols in low:
            vh[rows, cols] = 10 ** (-19 / 10)
        with rasterio.open(out, "w", **prof) as d:
            d.write(vh * 4, 1)
            d.write(vh, 2)
        return []

    monkeypatch.setattr(monitors, "search_radar", search_radar)
    monkeypatch.setattr(monitors, "read_radar", read_radar)
    c = new_client(app)
    signup(c, uniq("radar"))
    m = c.post("/api/monitors", json={"name": "Cloudy block", "geojson": catalogue["poly"]}).json()
    assert "Radar reference from 2 Sentinel-1 scenes" in m["status"] and m["reference"]["radar"]["scenes"] == 2
    out = monitors.check(m["id"], now=NOW + 13 * DAY)
    assert len(out["alerts"]) == 2, out["status"]
    radar_alert = next(a for a in out["alerts"] if a["confirmed"] == items["r4"].datetime[:10])
    optical_alert = next(a for a in out["alerts"] if a["confirmed"] == catalogue["items"]["s4"].datetime[:10])
    assert radar_alert["firstSeen"] == items["r3"].datetime[:10] and radar_alert["areaHa"] == pytest.approx(1, abs=0.15)
    assert optical_alert["areaHa"] == pytest.approx(G(6), rel=REL)
    gj = c.get(f"/api/monitors/{m['id']}/alerts/{radar_alert['id']}.geojson").json()
    assert {f["properties"]["sensors"] for f in gj["features"]} == {"Sentinel-1 radar"}
    mail = [x for x in catalogue["sent"] if "new forest loss" in x[1] and "Found by Sentinel-1 radar" in x[2]]
    assert mail and "VH backscatter at least 3 dB" in mail[0][2]
    assert "2 radar scenes" in out["status"]
    # F was low in one radar scene only: never confirmed. The next check finds only D, the optical clearing (2 ha).
    later = monitors.check(m["id"], now=NOW + 17 * DAY)["alerts"]
    assert [a["areaHa"] for a in later] == [pytest.approx(G(2), rel=REL)] and later[0]["confirmed"] == catalogue["items"]["s5"].datetime[:10]
    d_alert = c.get(f"/api/monitors/{m['id']}/alerts/{later[0]['id']}.geojson").json()
    assert {f["properties"]["sensors"] for f in d_alert["features"]} == {"Sentinel-2"}
    # With radar off, the radar scenes are not used.
    c2 = new_client(app)
    signup(c2, uniq("noradar"))
    m2 = c2.post("/api/monitors", json={"geojson": catalogue["poly"], "settings": {"radar": 0}}).json()
    assert "Radar" not in m2["status"]
    assert all(a["confirmed"] != items["r4"].datetime[:10] for a in monitors.check(m2["id"], now=NOW + 13 * DAY)["alerts"])


def _radar_scenes(monkeypatch, scenes):
    """A Sentinel-1 catalogue: {name: (day, blocks whose VH is 6 dB lower)}; returns its items by name."""
    import rasterio

    from terrax import monitors

    items = {k: StacItem(id=f"S1A_IW_{k}", datetime=_date(d), cloud=None, epsg=32646) for k, (d, _) in scenes.items()}

    def read(item, bbox, out, match):
        low = next(v[1] for k, v in scenes.items() if items[k].id == item.id)
        with rasterio.open(match) as ref:
            prof = ref.profile | {"count": 2, "dtype": "float32", "nodata": np.nan}
        vh = np.full((prof["height"], prof["width"]), 10 ** (-13 / 10), dtype=np.float32)
        for rows, cols in low:
            vh[rows, cols] = 10 ** (-19 / 10)
        with rasterio.open(out, "w", **prof) as d:
            d.write(vh * 4, 1)
            d.write(vh, 2)
        return []

    monkeypatch.setattr(monitors, "search_radar", lambda bbox, start, end: [it for it in items.values() if start <= it.datetime[:10] <= end])
    monkeypatch.setattr(monitors, "read_radar", read)
    return items


def _watch(app, catalogue, **settings):
    c = new_client(app)
    signup(c, uniq("watch"))
    r = c.post("/api/monitors", json={"name": "Block", "geojson": catalogue["poly"], "settings": settings})
    assert r.status_code == 201, r.text
    return c, r.json()


@pytest.mark.parametrize("later", [False, True], ids=["in one check", "the second tile published later"])
def test_one_pass_in_two_tiles_is_one_observation(app, catalogue, monkeypatch, later):
    """Neighbouring Sentinel-2 tiles overlap, so an area there is in both tiles of one pass, seconds apart: the same
    look at the ground (and at any cloud shadow on it), which cannot confirm itself."""
    import dataclasses

    from terrax import monitors

    _, m = _watch(app, catalogue, radar=0)
    s3 = catalogue["items"]["s3"]
    twin = dataclasses.replace(s3, id="S2B_46RGQ_s3", datetime=s3.datetime.replace("04:30:00Z", "04:30:14Z"))
    search, read, published = monitors.search_scenes, monitors.read_scene, [not later]
    monkeypatch.setattr(monitors, "search_scenes", lambda b, s, e, c: search(b, s, e, c) + ([twin] if published[0] and s <= twin.datetime[:10] <= e else []))
    monkeypatch.setattr(monitors, "read_scene", lambda item, b, out: read(s3 if item.id == twin.id else item, b, out))
    out = monitors.check(m["id"], now=NOW + 6 * DAY)
    if later:
        published[0] = True
        out = monitors.check(m["id"], now=NOW + 7 * DAY)
        assert out["status"].startswith("Checked 1 new scene")
    assert out["alerts"] == [] and "6.04 ha awaits confirmation" in out["status"]
    # The next pass confirms it, dated from the first.
    (a,) = monitors.check(m["id"], now=NOW + 11 * DAY)["alerts"]
    assert (a["firstSeen"], a["confirmed"]) == (s3.datetime[:10], catalogue["items"]["s4"].datetime[:10])


def test_a_reference_needs_two_passes_not_two_tiles(app, catalogue, monkeypatch):
    import dataclasses

    from terrax import monitors

    ref, read = catalogue["items"]["ref1"], monitors.read_scene
    twin = dataclasses.replace(ref, id="S2B_46RGQ_ref1", datetime=ref.datetime.replace("04:30:00Z", "04:30:14Z"))
    monkeypatch.setattr(monitors, "search_scenes", lambda b, s, e, c: [ref, twin])
    monkeypatch.setattr(monitors, "read_scene", lambda item, b, out: read(ref, b, out))
    _, m = _watch(app, catalogue, radar=0)
    assert m["status"].startswith("Waiting for scenes") and m["reference"] is None


def test_first_seen_is_not_taken_from_a_cancelled_candidate(app, catalogue, monkeypatch):
    """Block A is low in one optical scene (day 5) and green again in the next (day 10). It is cleared later, when radar
    sees it on days 40 and 52: that loss was first seen on day 40."""
    import dataclasses

    from terrax import monitors

    A = (slice(20, 40), slice(20, 50))
    radar = _radar_scenes(monkeypatch, {"r1": (-50, ()), "r2": (-20, ()), "r3": (40, (A,)), "r4": (52, (A,))})
    _, m = _watch(app, catalogue)
    it, read = catalogue["items"], monitors.read_scene
    green = dataclasses.replace(it["s4"], id="S2B_46RFQ_green")
    monkeypatch.setattr(monitors, "search_scenes", lambda b, s, e, c: [i for i in (it["s3"], green) if s <= i.datetime[:10] <= e])
    monkeypatch.setattr(monitors, "read_scene", lambda item, b, out: read(it["ref1"] if item.id == green.id else item, b, out))
    (a,) = monitors.check(m["id"], now=NOW + 53 * DAY)["alerts"]
    assert (a["firstSeen"], a["confirmed"]) == (radar["r3"].datetime[:10], radar["r4"].datetime[:10])


def test_a_small_patch_that_grows_keeps_its_first_date(app, catalogue, monkeypatch):
    """Six hectares are confirmed on day 10, under this monitor's 7 ha minimum. Two more beside them are confirmed on day
    20: the 8 ha alert was first seen on day 5."""
    import dataclasses

    import rasterio

    from terrax import monitors

    _, m = _watch(app, catalogue, radar=0, minAreaHa=7)
    it, read = catalogue["items"], monitors.read_scene
    grown = {k: dataclasses.replace(it["s5"], id=f"S2B_46RFQ_{k}", datetime=_date(d)) for k, d in (("g1", 15), ("g2", 20))}

    def reader(item, bbox, out):
        if item not in grown.values():
            return read(it["s3"] if item.id == it["s4"].id else item, bbox, out)
        read(it["s3"], bbox, out)
        with rasterio.open(out, "r+") as d:
            for band, v in ((3, 0.1), (4, 0.15)):
                a = d.read(band)
                a[20:40, 50:60] = v  # 2 ha more, next to block A
                d.write(a, band)
        return []

    monkeypatch.setattr(monitors, "search_scenes", lambda b, s, e, c: [i for i in (it["s3"], it["s4"], *grown.values()) if s <= i.datetime[:10] <= e])
    monkeypatch.setattr(monitors, "read_scene", reader)
    assert monitors.check(m["id"], now=NOW + 11 * DAY)["alerts"] == []
    (a,) = monitors.check(m["id"], now=NOW + 21 * DAY)["alerts"]
    assert a["areaHa"] == pytest.approx(G(8), rel=REL)
    assert (a["firstSeen"], a["confirmed"]) == (it["s3"].datetime[:10], grown["g2"].datetime[:10])


def test_radar_starts_once_its_catalogue_answers(app, catalogue, monkeypatch):
    from terrax import monitors

    def down(*_):
        raise OSError("no answer")

    monkeypatch.setattr(monitors, "search_radar", down)
    _, m = _watch(app, catalogue)
    assert "could not be searched" in m["status"] and "tries again" in m["status"] and "radar" not in m["reference"]
    E = (slice(5, 15), slice(60, 70))
    radar = _radar_scenes(monkeypatch, {"r1": (-50, ()), "r2": (-20, ()), "r3": (7, (E,)), "r4": (12, (E,))})
    out = monitors.check(m["id"], now=NOW + 13 * DAY)
    assert "Radar reference from 2 Sentinel-1 scenes" in out["status"] and "2 radar scenes" in out["status"]
    assert monitors.get(m["id"])["reference"]["radar"]["scenes"] == 2
    assert any(a["firstSeen"] == radar["r3"].datetime[:10] and a["confirmed"] == radar["r4"].datetime[:10] for a in out["alerts"])
    # Built once: later checks do not repeat it.
    assert "Radar reference" not in monitors.check(m["id"], now=NOW + 17 * DAY)["status"]


def test_radar_can_be_turned_on_later(app, catalogue, monkeypatch):
    from terrax import monitors

    _radar_scenes(monkeypatch, {"r1": (-50, ()), "r2": (-20, ())})
    c, m = _watch(app, catalogue, radar=0)
    assert "radar" not in m["reference"]
    assert c.patch(f"/api/monitors/{m['id']}", json={"settings": {"radar": 1}}).status_code == 200
    assert "Radar reference from 2 Sentinel-1 scenes" in monitors.check(m["id"], now=NOW + DAY)["status"]


@pytest.mark.parametrize("by_admin", [False, True])
def test_deleting_an_account_removes_its_monitors_files(app, catalogue, by_admin):
    from terrax import monitors, storage

    c, m = _watch(app, catalogue)
    folder = storage.root() / "monitors" / m["id"]
    assert (folder / "reference.tif").exists()
    if by_admin:
        r = _admin(app).delete(f"/api/admin/users/{c.get('/api/auth/me').json()['user']['id']}")
    else:
        r = c.post("/api/auth/delete-account", json={"password": "correct horse battery"})
    assert r.status_code in (200, 204), r.text
    assert not folder.exists()
    with pytest.raises(KeyError):
        monitors.get(m["id"])


def test_with_a_bucket_a_new_reference_starts_from_nothing(app, catalogue, bucket, tmp_path):  # noqa: F811
    from terrax import monitors, storage

    c, m = _watch(app, catalogue, radar=0)
    folder = storage.root() / "monitors" / m["id"]

    def pending():
        return monitors._load_state(monitors.get(m["id"]), (100, 100))["pending"].any()

    monitors.check(m["id"], now=NOW + 6 * DAY)
    assert pending()
    shutil.copy(folder / "state.npz", tmp_path)  # what a second machine has on its disk
    assert c.patch(f"/api/monitors/{m['id']}", json={"rebuildReference": True}).status_code == 200
    assert not pending()
    shutil.copy(tmp_path / "state.npz", folder)
    assert not pending()  # nor does that machine go on with it


def test_turning_on_a_bucket_later_keeps_what_the_disk_has(app, catalogue, bucket, monkeypatch):  # noqa: F811
    from terrax import monitors

    name = os.environ["TERRAX_S3_BUCKET"]
    monkeypatch.setenv("TERRAX_S3_BUCKET", "")
    _, m = _watch(app, catalogue, radar=0)
    monitors.check(m["id"], now=NOW + 6 * DAY)
    built = monitors.get(m["id"])["reference"]["built"]
    monkeypatch.setenv("TERRAX_S3_BUCKET", name)
    (a,) = monitors.check(m["id"], now=NOW + 11 * DAY)["alerts"]
    assert a["areaHa"] == pytest.approx(G(6), rel=REL) and monitors.get(m["id"])["reference"]["built"] == built


def test_with_a_bucket_another_machines_last_check_counts(app, catalogue, bucket, tmp_path):  # noqa: F811
    """Two workers take turns. The one that comes back finds its own older copy on its disk; what the other found and
    reported meanwhile is in the bucket."""
    from terrax import monitors, storage

    _, m = _watch(app, catalogue, radar=0)
    folder = storage.root() / "monitors" / m["id"]
    monitors.check(m["id"], now=NOW + 6 * DAY)
    shutil.copytree(folder, tmp_path / "first")
    assert len(monitors.check(m["id"], now=NOW + 11 * DAY)["alerts"]) == 1  # by the second worker
    shutil.rmtree(folder)
    shutil.copytree(tmp_path / "first", folder)
    (a,) = monitors.check(m["id"], now=NOW + 16 * DAY)["alerts"]
    assert a["areaHa"] == pytest.approx(G(2), rel=REL)  # D, confirmed now; A was reported by the other
