"""Functions the isolation tests run in their own process (importable there by name)."""

import ctypes
import os
import time
from pathlib import Path


def double(x):
    return 2 * x


def bad_value(text):
    raise ValueError(text)


def crash(*_args):
    ctypes.string_at(0)  # reads address 0, as a fault in a native library would


def sleep(seconds, pid_file=None):
    if pid_file:
        Path(pid_file).write_text(str(os.getpid()))
    time.sleep(seconds)


def allocate(mb):
    import numpy as np

    blocks = []
    for _ in range(mb // 10):
        blocks.append(np.ones(10 * 1024 * 1024 // 8))
        time.sleep(0.02)
    time.sleep(5)


def isolation_on():
    from terrax import isolate

    return isolate.enabled()


def unpicklable():
    class Odd(Exception):
        def __init__(self, a, b):
            super().__init__(f"{a} {b}")

    raise Odd("two", "parts")


# Stand-ins for a job's own work (terrax.tasks._run_here), chosen by the job's "act" setting.
def run_act(job_id):
    from terrax import storage, tasks

    storage.claim(job_id)
    p = storage.job_request(job_id)["params"]
    if "act" not in p:
        return tasks._run(job_id)
    storage.update_job(job_id, state="running", message="Starting")
    (storage.root() / f"pid-{job_id}").write_text(str(os.getpid()))
    if p["act"] == "crash":
        crash()
    if p["act"] == "memory":
        allocate(2000)
    if p["act"] == "crash after done":
        storage.write_json(storage.job_dir(job_id) / "result.json", {"ok": True})
        storage.update_job(job_id, state="done", message="Done")
        crash()
    for i in range(600):  # reports progress like a tool, which recreates nothing after a deletion
        time.sleep(0.05)
        storage.write_json(storage.job_dir(job_id) / "artifacts" / "part.json", {"i": i})


def pid(*_args):
    time.sleep(0.05)
    return os.getpid()
