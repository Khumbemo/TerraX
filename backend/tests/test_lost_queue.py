"""Jobs wait in Redis (Celery). If Redis loses its data, a waiting job can never start: it must not wait for ever.

These run against a real Redis: the one at TERRAX_TEST_REDIS (it is emptied), or redis-server when it is installed.
"""

import os
import shutil
import socket
import subprocess
import time

import pytest
from sqlalchemy import update

from terrax import db, storage, tasks


@pytest.fixture(scope="module")
def redis_url(tmp_path_factory):
    """One server for the whole file: Celery keeps its connections open."""
    redis = pytest.importorskip("redis")
    if url := os.environ.get("TERRAX_TEST_REDIS", ""):
        yield url
        return
    if not shutil.which("redis-server"):
        pytest.skip("no Redis to test with")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen(["redis-server", "--port", str(port), "--save", "", "--dir", str(tmp_path_factory.mktemp("redis"))], stdout=subprocess.DEVNULL)
    try:
        with redis.Redis(port=port) as r:
            for _ in range(200):
                try:
                    r.ping()
                    break
                except redis.exceptions.ConnectionError:
                    time.sleep(0.05)
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        server.terminate()
        server.wait()


@pytest.fixture()
def queue(client, redis_url, monkeypatch):
    import redis

    monkeypatch.setenv("REDIS_URL", redis_url)
    for key in ("broker_url", "broker_read_url", "broker_write_url"):
        monkeypatch.setattr(tasks.celery_app.conf, key, redis_url)
    monkeypatch.setattr(tasks.run_job_task, "ignore_result", True)  # the results are not looked at here
    monkeypatch.setattr(tasks, "LOOK_AGAIN_S", 0.1)
    with redis.Redis.from_url(redis_url) as r:
        r.flushdb()
        yield r
        r.flushdb()


def waiting(age: float = storage.STALE_S + 60, quick: bool = False) -> str:
    """A job handed to the queue `age` seconds ago."""
    jid = storage.create_job("terrain", {}, {}, owner="g:test")
    tasks.run_job_task.apply_async((jid,), queue=tasks.QUICK if quick else "celery")
    with db.connect() as c:
        c.execute(update(db.jobs).where(db.jobs.c.id == jid).values(updated=time.time() - age))
    return jid


def test_only_jobs_the_queue_has_lost_are_ended(queue):
    lost = waiting()
    queue.flushdb()  # Redis started again without its data
    kept, small, new = waiting(), waiting(quick=True), waiting()
    queue.lrem("celery", 1, next(m for m in queue.lrange("celery", 0, -1) if new.encode() in m))
    with db.connect() as c:  # handed over a moment ago: its message may be on its way
        c.execute(update(db.jobs).where(db.jobs.c.id == new).values(updated=time.time()))
    ended = set(tasks.stale_task())
    assert lost in ended and not {kept, small, new} & ended
    st = storage.job_status(lost)
    assert st["state"] == "error" and "Run it again" in st["message"]
    assert {storage.job_status(j)["state"] for j in (kept, small, new)} == {"queued"}


def test_a_job_a_worker_has_taken_is_not_lost(queue):
    """A worker takes a message out of the list before a slot is free for it."""
    from kombu import Queue

    jid = waiting()
    with tasks.celery_app.connection_for_read() as conn, conn.channel() as ch:
        message = Queue("celery", channel=ch).get()
        assert message is not None and queue.llen("celery") == 0
        assert jid not in tasks.stale_task()
        message.ack()


def test_a_queue_that_does_not_answer_ends_nothing(client, monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    monkeypatch.setattr(tasks, "LOOK_AGAIN_S", 0.1)
    jid = storage.create_job("terrain", {}, {}, owner="g:test")
    with db.connect() as c:
        c.execute(update(db.jobs).where(db.jobs.c.id == jid).values(updated=time.time() - storage.STALE_S - 60))
    assert jid not in tasks.stale_task()
    assert storage.job_status(jid)["state"] == "queued"


@pytest.mark.parametrize("state", ["done", "error"])
def test_a_job_that_has_ended_is_not_run_again(client, state, monkeypatch):
    """Redis hands a message out again when its worker went away; by then the job may have been marked as failed, and
    run again by its owner, or have finished."""
    jid = storage.create_job("terrain", {}, {}, owner="g:test")
    storage.update_job(jid, state=state, message="As it ended")
    ran = []
    monkeypatch.setattr(tasks, "_run", ran.append)
    monkeypatch.setattr(tasks, "_run_isolated", ran.append)
    assert tasks.run_job(jid)["state"] == state and ran == []
    assert storage.job_status(jid)["message"] == "As it ended"


def test_docker_compose_keeps_the_queue_across_restarts():
    from pathlib import Path

    import yaml

    c = yaml.safe_load((Path(__file__).parents[2] / "docker-compose.yml").read_text())
    r = c["services"]["redis"]
    assert r["command"][r["command"].index("--appendonly") + 1] == "yes"
    (name, folder) = r["volumes"][0].split(":")
    assert folder == "/data" and name in c["volumes"]
