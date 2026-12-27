"""A small analysis does not wait behind large ones: it has a place of its own to run."""

import threading
import time

import pytest

from terrax import storage, tasks
from terrax.config import settings

MB = 1024 * 1024


@pytest.fixture()
def job(client):
    """Makes a waiting job whose inputs are uploads described as given: (kind, bytes, width, height, bands)."""

    def make(tool, *files, params=None, in_params=False):
        ids = []
        for kind, size, *dims in files:
            f = storage.save_file("x.csv", b"date,rain\n2020-01-01,1\n")
            meta = dict(zip(("width", "height", "bands"), dims, strict=False))
            storage.write_json(f.folder / "meta.json", f.public() | {"kind": kind, "size": size, "meta": meta, "owner": ""})
            ids.append(f.id)
        images = {"images": [{"file": i} for i in ids]} if in_params else {}
        return storage.create_job(tool, {} if in_params else {f"in{k}": i for k, i in enumerate(ids)}, (params or {}) | images)

    return make


@pytest.mark.parametrize(("tool", "files", "quick"), [
    ("table", [("table", 40_000)], True),
    ("survey", [("vector", 2 * MB)], True),
    ("terrain", [("raster", 2 * MB, 1000, 1000, 1)], True),
    ("terrain", [("raster", 2 * MB, 9000, 9000, 1)], False),  # small on disk only because it is compressed
    ("raster", [("raster", 9 * MB, 1200, 1200, 12)], False),
    ("forest", [("raster", MB, 1500, 1500, 1), ("raster", MB, 1500, 1500, 1)], False),  # small one by one
    ("canopy", [("pointcloud", 300 * MB)], False),
    ("terrain", [("raster", MB)], False),  # a size the file did not tell
    ("sentinel", [("raster", MB, 100, 100, 1)], False),  # its time goes into the download
    ("sentinel", [], False),
])
def test_what_counts_as_small(job, tool, files, quick):
    assert tasks.is_quick(job(tool, *files)) is quick


def test_real_uploads_are_measured(client):
    """The descriptions made at upload have what is_quick reads."""
    from pathlib import Path

    def made(tool, slot, fid):
        return tasks.is_quick(storage.create_job(tool, {slot: fid}, {}))

    def sample(name):
        return client.post("/api/samples", json={"name": name}).json()["id"]

    assert made("terrain", "dem", sample("terrain_dem_synthetic.tif")) and made("table", "file", sample("monthly_climate_1990_2024_synthetic.csv"))
    photo = Path(__file__).parent / "data" / "plot_2024.heic"
    assert made("photo", "photo", client.post("/api/files", files={"file": (photo.name, photo.read_bytes())}).json()["id"])
    # 25 million cells in a file of a few kB.
    import numpy as np
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin

    with MemoryFile() as m:
        with m.open(driver="GTiff", width=5000, height=5000, count=1, dtype="uint8", crs="EPSG:32646", transform=from_origin(5e5, 2.8e6, 10, 10), compress="deflate") as d:
            d.write(np.zeros((5000, 5000), "uint8"), 1)
        data = m.read()
    assert len(data) < tasks.QUICK_BYTES
    assert not made("terrain", "dem", client.post("/api/files", files={"file": ("flat.tif", data)}).json()["id"])


def test_docker_compose_has_a_worker_for_small_jobs():
    from pathlib import Path

    text = (Path(__file__).parents[2] / "docker-compose.yml").read_text()
    assert f'"--queues={tasks.QUICK}"' in text
    ordinary = text[text.index("\n  worker:"):text.index("\n  quick-worker:")]
    assert "--queues" not in ordinary  # it takes from both


def test_images_listed_in_the_settings_count_too(job):
    assert tasks.is_quick(job("residential", ("image", MB, 1000, 1000), ("image", MB, 1000, 1000), in_params=True))
    assert not tasks.is_quick(job("residential", ("raster", 200 * MB, 9000, 9000, 3), ("image", MB, 1000, 1000), in_params=True))


def test_celery_gives_small_jobs_their_own_queue(job, monkeypatch):
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "0")
    sent = []
    monkeypatch.setattr(tasks.run_job_task, "apply_async", lambda args, queue=None, **_: sent.append((args[0], queue)))
    small, large = job("table", ("table", 1000)), job("terrain", ("raster", MB, 9000, 9000, 1))
    tasks.submit(small)
    tasks.submit(large)
    assert sent == [(small, tasks.QUICK), (large, tasks.celery_app.conf.task_default_queue)]
    # A worker started without naming queues takes both, so small jobs also run where nobody started a quick worker.
    assert set(tasks.celery_app.amqp.queues) == {tasks.QUICK, tasks.celery_app.conf.task_default_queue}


def _busy(monkeypatch, threads):
    """Thread mode where jobs only wait for `go`; returns (go, started)."""
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", str(threads))
    assert settings().job_threads == threads
    tasks._job_pool.cache_clear()
    go, started = threading.Event(), []

    def wait(jid):
        started.append(jid)
        go.wait(20)
        storage.release(jid)

    monkeypatch.setattr(tasks, "run_job", wait)
    return go, started


def _until(ok, within=5):
    end = time.time() + within
    while not ok() and time.time() < end:
        time.sleep(0.02)
    return ok()


def test_a_small_job_starts_beside_large_ones_on_threads(job, monkeypatch):
    go, started = _busy(monkeypatch, 2)
    try:
        large = [job("terrain", ("raster", MB, 9000, 9000, 1)) for _ in range(3)]
        for j in large:
            tasks.submit(j)
        assert _until(lambda: len(started) == 2)
        small = [job("table", ("table", 1000)) for _ in range(2)]
        for j in small:
            tasks.submit(j)
        assert _until(lambda: small[0] in started)
        time.sleep(0.2)
        assert small[1] not in started and large[2] not in started  # one more at a time, not any number
    finally:
        go.set()
    assert _until(lambda: set(started) == {*large, *small})
    # Everything has ended, so small jobs use the ordinary places again: two at a time.
    go.clear()
    assert _until(lambda: tasks._in_pool.count == 0)
    again = [job("table", ("table", 1000)) for _ in range(2)]
    for j in again:
        tasks.submit(j)
    try:
        assert _until(lambda: set(again) <= set(started))
    finally:
        go.set()
        tasks._job_pool.cache_clear()


def test_a_host_set_to_one_job_at_a_time_keeps_to_it(job, monkeypatch):
    go, started = _busy(monkeypatch, 1)
    try:
        tasks.submit(job("terrain", ("raster", MB, 9000, 9000, 1)))
        assert _until(lambda: len(started) == 1)
        tasks.submit(job("table", ("table", 1000)))
        time.sleep(0.3)
        assert len(started) == 1
    finally:
        go.set()
        assert _until(lambda: len(started) == 2)
        tasks._job_pool.cache_clear()
