"""Watersheds, validation samples and map tiles are worked out outside the server's own process, and a tile asked for while its
result is being deleted is "not found", not a failure."""

from __future__ import annotations

import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from terrax import isolate, storage
from tests import isolate_jobs as jobs
from tests.test_isolate import _gone
from tests.test_tools import run, sample


@pytest.fixture()
def pool():
    p = isolate.Pool()
    yield p
    p.close()


@pytest.fixture()
def apart(monkeypatch):
    """As on a server: work gets its own processes."""
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "2")
    assert isolate.enabled()


def test_the_standing_processes_are_reused_and_few(pool):
    with ThreadPoolExecutor(20) as t:
        pids = set(t.map(lambda _: pool.run(jobs.pid, timeout_s=30), range(40)))
    assert os.getpid() not in pids and 1 <= len(pids) <= isolate.settings().tile_threads


def test_errors_come_back_and_the_pool_goes_on(pool):
    with pytest.raises(ValueError, match="no such band"):
        pool.run(jobs.bad_value, "no such band", timeout_s=30)
    with pytest.raises(RuntimeError, match="Odd: two parts"):
        pool.run(jobs.unpicklable, timeout_s=30)
    assert pool.run(jobs.double, 4, timeout_s=30) == 8


@pytest.mark.parametrize(("fn", "args", "limit", "reason"), [(jobs.crash, (), 30, "crash"), (jobs.sleep, (60,), 1, "time")])
def test_a_crash_or_a_runaway_ends_and_the_next_call_works(pool, fn, args, limit, reason):
    old = pool.run(jobs.pid, timeout_s=30)
    with pytest.raises(isolate.Stopped) as e:
        pool.run(fn, *args, timeout_s=limit)
    assert e.value.reason == reason and _gone(old)
    assert pool.run(jobs.double, 4, timeout_s=30) == 8


def test_idle_processes_end_and_come_back():
    p = isolate.Pool(idle_s=1)
    try:
        old = p.run(jobs.pid, timeout_s=30)
        p.run(jobs.sleep, 2.5, timeout_s=30)  # longer than the idle time, but at work
        assert _gone(old, within=8)
        assert p.run(jobs.pid, timeout_s=30) != old
    finally:
        p.close()


@pytest.fixture()
def hydrology(client):
    dem = sample(client, "terrain_dem_synthetic.tif")
    r = client.post("/api/jobs", json={"tool": "hydrology", "inputs": {"dem": dem}, "params": {}}).json()
    assert r["state"] == "done", r
    return r


def tile_url(client):
    r = run(client, "terrain", {"dem": sample(client, "terrain_dem_synthetic.tif")}, {})
    t = next(v["tiles"] for v in _dicts(r) if isinstance(v.get("tiles"), dict) and "/tiles/slope/" in v["tiles"].get("url", ""))
    import math

    w, s, e, n = t["bounds"]
    z, lon, lat = t["maxzoom"], (w + e) / 2, math.radians((s + n) / 2)
    x, y = int((lon + 180) / 360 * 2**z), int((1 - math.asinh(math.tan(lat)) / math.pi) / 2 * 2**z)
    return t["url"].replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))


def _dicts(v):
    if isinstance(v, dict):
        yield v
    for x in v.values() if isinstance(v, dict) else v if isinstance(v, list) else ():
        yield from _dicts(x)


def test_results_are_the_same_apart_or_not(client, hydrology, monkeypatch):
    url = tile_url(client)
    lc = client.post("/api/jobs", json={"tool": "forest", "inputs": {k: sample(client, f"forest_ndvi_{y}_synthetic.tif") for k, y in (("a", 2016), ("b", 2024))}, "params": {"mode": "ndvi"}}).json()
    flow = hydrology["result"]["flow"]

    def ask():
        ws = client.post(f"/api/terrain/{hydrology['id']}/watershed", json={"col": flow["width"] // 2, "row": flow["height"] - 5})
        sm = client.post(f"/api/jobs/{lc['id']}/validation/sample", json={"total": 60, "minPerClass": 20})
        t = client.get(url)
        assert (ws.status_code, sm.status_code, t.status_code) == (200, 200, 200), (ws.text, sm.text)
        ws, sm = ws.json(), sm.json()
        assert client.get(ws["layer"]).status_code == 200 and all(client.get(d["url"]).status_code == 200 for d in sm["downloads"])
        return {k: v for k, v in ws.items() if k != "layer"}, {k: v for k, v in sm.items() if k != "downloads"}, t.content

    here = ask()
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "2")
    assert ask() == here


def test_the_server_only_passes_heavy_work_on(client, hydrology, monkeypatch):
    """Whatever ends the work says so to the person, and the server answers the next request."""
    def crash(*_a, **_k):
        raise isolate.Stopped("crash", "SIGSEGV")

    url = tile_url(client)
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "2")
    monkeypatch.setattr(isolate, "call", crash)
    monkeypatch.setattr(isolate.pool, "run", crash)
    r = client.post(f"/api/terrain/{hydrology['id']}/watershed", json={"col": 5, "row": 5})
    assert r.status_code == 503 and "watershed" in r.json()["detail"]
    assert client.get(url).status_code == 503


def test_a_message_for_the_person_survives_the_other_process(client, apart, monkeypatch):
    monkeypatch.setenv("TERRAX_EAGER", "true")
    r = client.post("/api/jobs", json={"tool": "terrain", "inputs": {"dem": sample(client, "terrain_dem_synthetic.tif")}, "params": {}}).json()
    monkeypatch.setenv("TERRAX_EAGER", "false")
    ws = client.post(f"/api/terrain/{r['id']}/watershed", json={"col": 5, "row": 5})
    assert (ws.status_code, ws.json()["detail"]) == (400, "Run the hydrology step first.")


@pytest.mark.parametrize("gone", ["all", "json"])
def test_a_tile_of_a_result_deleted_meanwhile_is_not_found(client, monkeypatch, gone):
    from terrax.api import main

    url = tile_url(client)
    jid = url.split("/")[3]
    real = main._tile_png

    def deleted_first(path, *a):
        shutil.rmtree(storage.job_dir(jid)) if gone == "all" else path.with_suffix(".json").unlink()
        return real(path, *a)

    monkeypatch.setattr(main, "_tile_png", deleted_first)
    assert client.get(url).status_code == 404
