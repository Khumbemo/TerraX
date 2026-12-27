"""Jobs, uploads, previews and monitor checks in processes of their own: one that crashes or is cancelled ends alone."""

import threading
import time

import pytest

from tests import isolate_jobs
from tests.test_isolate import _gone


@pytest.fixture()
def threads(monkeypatch):
    from terrax import tasks

    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "2")
    monkeypatch.setattr(tasks, "_run_here", isolate_jobs.run_act)


def _start(client, act=None):
    f = client.post("/api/samples", json={"name": "forest_ndvi_2016_synthetic.tif"}).json()
    r = client.post("/api/jobs", json={"tool": "terrain", "inputs": {"file": f["id"]}, "params": {"act": act} if act else {}})
    assert r.status_code == 202, r.text
    return r.json()["id"]


def _wait(client, jid, states=("done", "error", "cancelled"), within=40):
    end = time.time() + within
    while time.time() < end:
        st = client.get(f"/api/jobs/{jid}").json()
        if st["state"] in states:
            return st
        time.sleep(0.05)
    raise AssertionError(st)


def _pid(jid, within=20):
    from terrax import storage

    f = storage.root() / f"pid-{jid}"
    end = time.time() + within
    while time.time() < end:
        if f.exists() and f.read_text():
            return int(f.read_text())
        time.sleep(0.02)
    raise AssertionError("the job did not start")


def _row(jid):
    from tests.test_interrupted import _row as row

    return row(jid)


def test_a_crashed_job_fails_at_once_and_alone(client, threads):
    other, bad = _start(client, "work"), _start(client, "crash")
    started = time.time()
    st = _wait(client, bad)
    assert st["state"] == "error" and "crashed" in st["message"] and time.time() - started < 15
    assert client.get(f"/api/jobs/{other}").json()["state"] == "running"
    assert _row(bad).state == "error"
    client.post(f"/api/jobs/{other}/cancel")
    assert client.get("/api/health").json()["ok"]


def test_a_job_over_its_memory_says_so(client, threads, monkeypatch):
    monkeypatch.setenv("TERRAX_JOB_MEMORY_MB", "600")
    st = _wait(client, _start(client, "memory"))
    assert st["state"] == "error" and "ran out of memory" in st["message"]


def test_a_result_recorded_before_a_crash_is_kept(client, threads):
    assert _wait(client, _start(client, "crash after done"))["state"] == "done"


def test_cancel_ends_the_work(client, threads):
    jid = _start(client, "work")
    pid = _pid(jid)
    assert client.post(f"/api/jobs/{jid}/cancel").status_code == 204
    assert _wait(client, jid)["state"] == "cancelled"
    assert _gone(pid) and _row(jid).state == "cancelled"
    assert client.post(f"/api/jobs/{jid}/cancel").status_code == 204  # again: nothing changes
    assert _row(jid).state == "cancelled"


def test_a_job_cancelled_while_waiting_never_starts(client, threads, monkeypatch):
    from terrax import storage, tasks

    monkeypatch.setattr(tasks, "is_quick", lambda _: False)  # a small job would not wait: it runs beside the other two
    first, second, waiting = _start(client, "work"), _start(client, "work"), _start(client, "work")
    _pid(first), _pid(second)
    client.post(f"/api/jobs/{waiting}/cancel")
    for j in (first, second):
        client.post(f"/api/jobs/{j}/cancel")
    assert _wait(client, waiting)["state"] == "cancelled"
    assert not (storage.root() / f"pid-{waiting}").exists()


def test_deleting_a_running_job_stops_it_for_good(client, threads):
    from terrax import storage

    jid = _start(client, "work")
    pid = _pid(jid)
    assert client.delete(f"/api/jobs/{jid}").status_code == 204
    assert _gone(pid)
    end = time.time() + 5
    while storage.job_dir(jid).exists() and time.time() < end:
        time.sleep(0.05)
    assert not storage.job_dir(jid).exists()


def test_a_finished_job_is_not_cancelled(client):
    jid = _start(client)  # inline
    state = client.get(f"/api/jobs/{jid}").json()["state"]
    assert client.post(f"/api/jobs/{jid}/cancel").status_code == 204
    assert client.get(f"/api/jobs/{jid}").json()["state"] == state == _row(jid).state


def test_only_the_owner_can_cancel(client, threads):
    from fastapi.testclient import TestClient

    from terrax.api.main import app

    jid = _start(client, "work")
    assert TestClient(app).post(f"/api/jobs/{jid}/cancel").status_code == 404
    assert client.get(f"/api/jobs/{jid}").json()["state"] in ("queued", "running")
    client.post(f"/api/jobs/{jid}/cancel")
    _wait(client, jid)


def test_a_cancel_as_the_job_starts_or_finishes_stands(client):
    from terrax import storage

    for late in ("running", "done"):
        jid = storage.create_job("terrain", {}, {}, owner="g:test")
        assert storage.cancel_job(jid)
        storage.update_job(jid, state=late, message="late")
        assert _row(jid).state == "cancelled" and storage.stop_requested(jid)


def _upload(client, name="field.tif", data=b"not a real image"):
    return client.post("/api/files", files={"file": (name, data)})


def test_an_upload_that_crashes_the_reader_is_kept_as_unreadable(client, threads, monkeypatch):
    from terrax import inspect

    monkeypatch.setattr(inspect, "describe", isolate_jobs.crash)
    r = _upload(client)
    assert r.status_code == 201
    assert r.json()["kind"] == "other" and "could not be read" in r.json()["meta"]["error"] and "damaged" in r.json()["meta"]["error"]


def test_a_preview_in_its_own_process_answers_as_before(client, threads, monkeypatch):
    from terrax.api import rasters

    f = client.post("/api/samples", json={"name": "forest_ndvi_2016_synthetic.tif"}).json()
    url = f"/api/rasters/{f['id']}"
    ok = client.get(f"{url}/composite.png?bands=0,0,0")
    assert ok.status_code == 200 and ok.content[:4] == b"\x89PNG"
    assert client.get(f"{url}/pixel?col=1&row=1&width=10&height=10").json()["values"][0] is not None
    bad = client.get(f"{url}/composite.png?bands=0,9,0")  # its own refusals pass through
    assert bad.status_code == 400 and "Choose three bands" in bad.text
    monkeypatch.setattr(rasters, "_composite", isolate_jobs.crash)
    r = client.get(f"{url}/composite.png?bands=0,0,0")
    assert r.status_code == 422 and "damaged" in r.text


def test_a_crashing_monitor_check_is_noted_and_tried_again(client, threads, monkeypatch):
    from terrax import monitors, tasks

    changed = {}
    monkeypatch.setattr(monitors, "check", isolate_jobs.crash)
    monkeypatch.setattr(monitors, "get", lambda _mid: {"settings": {"checkHours": 24}})
    monkeypatch.setattr(monitors, "change", lambda _mid, **v: changed.update(v))
    out = tasks.check_monitor("m1", 1000.0)
    assert "it crashed" in out["status"] and out["alerts"] == []
    assert changed["next_check"] == 1000.0 + 24 * 3600 and changed["status"] == out["status"]


def test_others_are_answered_while_an_upload_is_read(monkeypatch):
    """The reading used to run on the server's event loop, where it held up every request."""
    import asyncio

    import httpx

    from terrax import storage
    from terrax.api.main import app

    reading, release = threading.Event(), threading.Event()

    def slow(_path):
        reading.set()
        release.wait(10)
        return "other", {}

    monkeypatch.setattr(storage, "_describe", slow)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            up = asyncio.create_task(c.post("/api/files", files={"file": ("a.txt", b"x")}))
            while not reading.is_set():
                await asyncio.sleep(0.01)
            other = await asyncio.wait_for(c.get("/api/samples"), 5)
            still_reading = not up.done()
            release.set()
            return other.status_code, still_reading, (await up).status_code

    assert asyncio.run(run()) == (200, True, 201)


def test_isolation_can_be_turned_off(client, monkeypatch):
    from terrax import isolate, tasks

    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "1")
    monkeypatch.setenv("TERRAX_JOB_ISOLATION", "false")
    monkeypatch.setattr(isolate, "call", lambda *_a, **_k: pytest.fail("a process was started"))
    held, go = threading.Event(), threading.Event()
    monkeypatch.setattr(tasks, "_run", lambda jid, run=tasks._run: (held.set(), go.wait(20), run(jid))[-1])
    first, waiting = _start(client), _start(client)
    assert held.wait(20)
    client.post(f"/api/jobs/{waiting}/cancel")
    go.set()
    assert _wait(client, first)["state"] in ("done", "error")
    assert _wait(client, waiting)["state"] == "cancelled"
