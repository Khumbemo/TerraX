"""Offline NASA Blue Marble (services/offline_maps.py): read from GIBS's capabilities, downloaded into MBTiles, served."""

import threading
import time

import pytest

# Shaped like NASA GIBS's WMTS capabilities (epsg3857/best): the same namespaces and elements, a shallower tile set.
CAPS = b"""<?xml version="1.0" encoding="UTF-8"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1" version="1.0.0">
  <Contents>
    <Layer>
      <ows:Identifier>MODIS_Terra_CorrectedReflectance_TrueColor</ows:Identifier>
      <Format>image/jpeg</Format>
      <TileMatrixSetLink><TileMatrixSet>GoogleMapsCompatible_Level9</TileMatrixSet></TileMatrixSetLink>
      <ResourceURL format="image/jpeg" resourceType="tile" template="https://gibs.example/MODIS/default/{Time}/{TileMatrixSet}/{TileMatrix}/{TileRow}/{TileCol}.jpg"/>
    </Layer>
    <Layer>
      <ows:Identifier>BlueMarble_NextGeneration</ows:Identifier>
      <Format>image/jpeg</Format>
      <Dimension><ows:Identifier>Time</ows:Identifier><Default>2004-08-01</Default><Value>2004-08-01</Value></Dimension>
      <TileMatrixSetLink><TileMatrixSet>GoogleMapsCompatible_Level3</TileMatrixSet></TileMatrixSetLink>
      <ResourceURL format="image/jpeg" resourceType="tile" template="https://gibs.example/BlueMarble_NextGeneration/default/{Time}/{TileMatrixSet}/{TileMatrix}/{TileRow}/{TileCol}.jpeg"/>
    </Layer>
  </Contents>
</Capabilities>"""


class FakeGibs:
    """Answers the capabilities and every tile (its bytes name its z/x/y); can fail chosen tiles."""

    def __init__(self, fail: set[tuple[int, int, int]] | None = None):
        self.fail = fail or set()
        self.tiles = 0
        self.lock = threading.Lock()

    def __call__(self, url: str) -> bytes:
        if "GetCapabilities" in url:
            return CAPS
        z, y, x = (int(v) for v in url.rsplit(".", 1)[0].split("/")[-3:])
        if (z, x, y) in self.fail:
            raise OSError(f"connection reset on {z}/{x}/{y}")
        with self.lock:
            self.tiles += 1
        return f"jpeg {z}/{x}/{y}".encode()


@pytest.fixture()
def om(tmp_path, monkeypatch):
    from terrax.services import offline_maps

    monkeypatch.setattr(offline_maps, "path", lambda name=offline_maps.NAME: tmp_path / "maps" / f"{name}.mbtiles")
    monkeypatch.setattr(offline_maps, "RETRY_PAUSE_S", 0)  # no waiting between retries
    offline_maps._job.clear()
    offline_maps._job["state"] = "idle"
    return offline_maps


def wait(om):
    for _ in range(500):
        st = om.status()
        if st["state"] != "downloading":
            return st
        time.sleep(0.01)
    raise AssertionError("the download did not finish")


def test_layer_read_from_nasa_capabilities(om):
    layer = om.parse_capabilities(CAPS)
    assert layer.maxzoom == 3 and layer.extension == "jpg"
    assert layer.url(2, 1, 3) == "https://gibs.example/BlueMarble_NextGeneration/default/2004-08-01/GoogleMapsCompatible_Level3/2/3/1.jpeg"
    with pytest.raises(om.OfflineMapError, match="no longer lists Blue_Marble_X"):
        om.parse_capabilities(CAPS, "Blue_Marble_X")


def test_whole_world_downloaded_and_served_tile_by_tile(om):
    gibs = FakeGibs()
    assert om.status()["state"] == "missing" and om.tile(0, 0, 0) is None
    om.start(gibs)
    st = wait(om)
    assert st["state"] == "ready" and st["done"] == st["total"] == 1 + 4 + 16 + 64 and st["maxzoom"] == 3
    assert gibs.tiles == 85
    # XYZ in, the tile NASA served for that z/x/y out (MBTiles stores rows from the south).
    for z, x, y in ((0, 0, 0), (2, 1, 3), (3, 7, 0), (3, 0, 7)):
        assert om.tile(z, x, y) == (f"jpeg {z}/{x}/{y}".encode(), "image/jpeg")


def test_interrupted_download_says_so_and_resumes_without_fetching_again(om):
    om.start(FakeGibs(fail={(3, 5, 5)}))
    st = wait(om)
    assert st["state"] == "incomplete" and "start it again" in st["error"].lower() and st["done"] < 85
    kept = st["done"]
    again = FakeGibs()
    om.start(again)
    st = wait(om)
    assert st["state"] == "ready" and st["done"] == 85
    assert again.tiles == 85 - kept  # only the tiles that were missing


def test_offline_tiles_and_who_may_start_the_download(client, om, monkeypatch):
    assert client.get("/api/maps/offline").json()["bluemarble"]["state"] == "missing"
    assert client.get("/api/maps/offline/bluemarble/0/0/0").status_code == 404
    monkeypatch.setattr(om, "_http_get", FakeGibs())
    # Sign-in optional (a TerraX on one's own computer): anyone using it may start it.
    assert client.post("/api/maps/offline/bluemarble").status_code == 200
    wait(om)
    r = client.get("/api/maps/offline/bluemarble/2/1/3")
    assert r.status_code == 200 and r.content == b"jpeg 2/1/3" and r.headers["content-type"] == "image/jpeg"
    # A server that requires sign-in: only an administrator.
    monkeypatch.setenv("TERRAX_AUTH", "required")
    assert client.post("/api/maps/offline/bluemarble").status_code == 401


def test_deeper_than_nasa_offers_enlarges_the_deepest_tile(om):
    """A zoom-4 tile is the matching quarter of its zoom-3 parent, enlarged: the map never goes blank."""
    import io

    import numpy as np
    from PIL import Image

    def solid(z, x, y):
        im = Image.new("RGB", (256, 256))
        im.paste((255, 0, 0), (0, 0, 128, 128))      # top-left quarter red
        im.paste((0, 0, 255), (128, 128, 256, 256))  # bottom-right quarter blue
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=95)
        return buf.getvalue()

    class Pictures(FakeGibs):
        def __call__(self, url):
            return CAPS if "GetCapabilities" in url else solid(*map(int, url.rsplit(".", 1)[0].split("/")[-3:]))

    om.start(Pictures())
    assert wait(om)["state"] == "ready"
    for (x, y), colour in (((0, 0), (255, 0, 0)), ((1, 1), (0, 0, 255)), ((1, 0), (0, 0, 0))):
        data, media = om.tile(4, x, y)  # children of the zoom-3 tile 0/0
        px = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))[128, 128]
        assert media == "image/jpeg" and np.allclose(px, colour, atol=12), (x, y, px)
