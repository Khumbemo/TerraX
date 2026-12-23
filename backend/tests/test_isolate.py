"""Functions run in their own process: results and errors come back, and nothing they do ends the caller."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from terrax import isolate
from tests import isolate_jobs as jobs


def _gone(pid: int, within: float = 5.0) -> bool:
    end = time.time() + within
    while time.time() < end:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state == "Z":  # ended, waiting to be collected by its parent
            return True
        time.sleep(0.05)
    return False


def test_results_and_errors_come_back():
    assert isolate.call(jobs.double, 21, timeout_s=30) == 42
    with pytest.raises(ValueError, match="no such band"):
        isolate.call(jobs.bad_value, "no such band", timeout_s=30)
    with pytest.raises(RuntimeError, match="Odd: two parts"):  # an exception that cannot be sent back still says what it was
        isolate.call(jobs.unpicklable, timeout_s=30)


def test_large_results_come_back():
    assert len(isolate.call(jobs.double, b"x" * 5_000_000, timeout_s=30)) == 10_000_000


@pytest.mark.parametrize("fn, args, kw, reason", [
    (jobs.crash, (), {}, "crash"),
    (jobs.sleep, (30,), {"timeout_s": 0.5}, "time"),
    (jobs.allocate, (2000,), {"memory_mb": 600}, "memory"),
    (jobs.sleep, (30,), {"stop": lambda: True}, "cancelled"),
])
def test_what_ends_a_process_is_named(fn, args, kw, reason):
    started = time.time()
    with pytest.raises(isolate.Stopped) as e:
        isolate.call(fn, *args, **{"timeout_s": 30, **kw})
    assert e.value.reason == reason
    assert time.time() - started < 15
    if reason == "crash":
        assert "SIGSEGV" in e.value.detail


def test_a_stopped_process_is_really_gone(tmp_path):
    f = tmp_path / "pid"
    with pytest.raises(isolate.Stopped):
        isolate.call(jobs.sleep, 60, str(f), timeout_s=60, stop=f.exists)
    assert _gone(int(f.read_text()))


def test_no_isolation_inside_an_isolated_process_or_inline(monkeypatch):
    assert not isolate.enabled()  # the tests run jobs inline
    monkeypatch.setenv("TERRAX_EAGER", "false")
    monkeypatch.setenv("TERRAX_JOB_THREADS", "2")
    assert isolate.enabled()
    assert isolate.call(jobs.isolation_on, timeout_s=30) is False


def test_the_process_ends_with_its_caller(tmp_path):
    f = tmp_path / "pid"
    code = ("import sys; from terrax import isolate; from tests import isolate_jobs as j\n"
            "isolate.call(j.sleep, 120, sys.argv[1], timeout_s=120)")
    p = subprocess.Popen([sys.executable, "-c", code, str(f)], cwd=Path(__file__).parent.parent)
    try:
        for _ in range(300):
            if f.exists() and f.read_text():
                break
            time.sleep(0.1)
        pid = int(f.read_text())
        os.kill(pid, 0)
    finally:
        p.kill()
        p.wait()
    assert _gone(pid)


def test_the_automatic_memory_limit_is_below_the_machines_memory():
    mb = isolate.memory_limit_mb()
    assert 0 < mb < os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**2


def test_a_celery_prefork_worker_can_start_one(monkeypatch):
    """Celery marks its worker processes "daemonic", and Python refuses those children of their own."""
    import multiprocessing as mp

    monkeypatch.setitem(mp.current_process()._config, "daemon", True)
    assert isolate.call(jobs.double, 4, timeout_s=30) == 8


def test_the_celery_worker_uses_threads_and_starts_its_helper(monkeypatch):
    from celery.concurrency.prefork import TaskPool as Prefork
    from celery.concurrency.thread import TaskPool as Threads

    from terrax import tasks

    started = []
    monkeypatch.setattr(tasks, "_worker_start", lambda: started.append(1))
    assert tasks.celery_app.conf.worker_pool == "threads"
    for pool, n in ((Threads, 1), (Prefork, 1)):  # prefork processes start their own, on worker_process_init
        tasks._worker_ready(sender=type("Consumer", (), {"pool": pool.__new__(pool)})())
        assert len(started) == n
