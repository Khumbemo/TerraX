"""Celery application and the task that runs every TerraX job.

Workers start with ``celery -A terrax.tasks worker``. Without Redis, the API can
run jobs itself: TERRAX_EAGER=true runs each one inside its request (tests,
development) and TERRAX_JOB_THREADS=n runs n at a time next to it (one-container
hosting). Except inline, every job has its own process (terrax/isolate.py).
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import worker_process_init, worker_ready
from kombu import Exchange, Queue

from . import isolate, storage
from .agents import offline_ai
from .config import settings
from .monitoring import configure_logging, init_sentry, purge_errors, record_exception

log = logging.getLogger("terrax.jobs")

#: The queue of small jobs. Ordinary workers take from it too; docker-compose.yml has a worker for it alone, so a small
#: table does not wait until two large rasters are done.
QUICK = "quick"
#: A job is small when its input files together have at most this many bytes, and its images this many pixels × bands. At
#: these sizes the slowest raster tools took seconds, not minutes (4 cores).
QUICK_BYTES = 20 * 1024 * 1024
QUICK_VALUES = 4_000_000
#: Tools whose time goes into downloading scenes, whatever they are given.
DOWNLOADERS = {"sentinel", "sentinel_composite", "sentinel1", "landsat", "landsat_composite", "bandstack"}

_s = settings()
celery_app = Celery("terrax", broker=_s.redis_url, backend=_s.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,  # a job is re-queued if its worker dies mid-run
    worker_prefetch_multiplier=1,  # long jobs: one at a time per worker process
    # A worker's slots only wait for the jobs' own processes, so threads do, and all share one helper (isolate.py).
    worker_pool="threads",
    task_default_queue="celery",
    # What a worker takes from unless started with -Q.
    task_queues=[Queue(q, Exchange(q), routing_key=q) for q in ("celery", QUICK)],
    # A job's process is ended after job_minutes - 1 (_run_isolated). For a prefork pool, these also stop a worker
    # process that no longer does that.
    task_time_limit=60 * _s.job_minutes + 60,
    task_soft_time_limit=60 * _s.job_minutes,
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    # Hourly: expired uploads and results, a database backup when TERRAX_BACKUP_HOURS have passed since the last, and
    # the forest-loss monitors whose next check is due. Every minute: jobs whose worker died (no heartbeat for
    # storage.STALE_S) are marked failed.
    beat_schedule={"purge-old-files": {"task": "terrax.purge", "schedule": 3600.0}, "backup-db": {"task": "terrax.backup", "schedule": 3600.0},
                   "fail-stale-jobs": {"task": "terrax.stale", "schedule": 60.0}, "check-monitors": {"task": "terrax.monitors", "schedule": 3600.0}},
)


def run_job(job_id: str) -> dict:
    """Runs one job to completion and records the outcome in its status file.

    Unless jobs run inline, the work happens in the job's own process and this one only watches it: a crash, too much
    memory, the time limit or a cancel ends that process and nothing else (terrax/isolate.py).
    """
    if state := storage.has_ended(job_id):  # Redis hands a message out again when its worker went away
        log.info("job %s has ended already (%s)", job_id, state)
        return {"id": job_id, "state": state}
    storage.claim(job_id)
    try:
        if storage.stop_requested(job_id):  # cancelled or deleted while it waited
            return storage.record_stop(job_id)
        offline_ai.make_room()  # the analysis gets the memory, not the chat
        storage.fetch_job(job_id)  # a worker on another machine than the API gets the request from the bucket
        if isolate.enabled():
            return _run_isolated(job_id)
        status = _run(job_id)
        return storage.record_stop(job_id) if storage.stop_requested(job_id) else status
    finally:
        storage.release(job_id)


def _run_isolated(job_id: str) -> dict:
    s = settings()
    try:
        isolate.call(_run_here, job_id, timeout_s=60 * (s.job_minutes - 1), stop=lambda: storage.stop_requested(job_id))
    except isolate.Stopped as err:
        return _record_end(job_id, err)
    except Exception as err:  # _run records its own failures, so this is the recording that failed
        if storage.stop_requested(job_id):  # its folder went with the deleted job
            return storage.record_stop(job_id)
        log.exception("job %s could not be recorded", job_id)
        msg = f"The analysis failed unexpectedly ({type(err).__name__}: {err})."
        return storage.update_job(job_id, state="error", message=msg, error=msg)
    if storage.stop_requested(job_id):  # cancelled in its last moments
        return storage.record_stop(job_id)
    return storage.job_status(job_id)


def _run_here(job_id: str) -> None:
    """In the job's own process: its status and result go to storage, so nothing large is sent back."""
    storage.claim(job_id)
    configure_logging()
    init_sentry("worker")
    _run(job_id)


def _record_end(job_id: str, err: isolate.Stopped) -> dict:
    if err.reason == "cancelled" or storage.stop_requested(job_id):
        return storage.record_stop(job_id)
    status = storage.job_status(job_id)
    if status["state"] in storage.FINAL:  # it had finished and recorded its result before its process ended
        return status
    if err.reason == "memory":
        msg = MEMORY_TEXT
    elif err.reason == "time":
        msg = _time_text()
    else:
        msg = ("The analysis crashed and was stopped; TerraX and other analyses are not affected. "
               "Check that the input files open in other software, or try a smaller area.")
    tool = storage.job_request(job_id).get("tool")
    log.error("job %s (%s) ended: %s", job_id, tool, err, extra={"job_id": job_id, "tool": tool})
    record_exception("worker", err, path=f"job:{tool}:{job_id}", owner=storage.job_owner(job_id))
    return storage.update_job(job_id, state="error", message=msg, error=msg)


MEMORY_TEXT = ("The server ran out of memory for this analysis. Try a smaller area or a coarser export, "
               "or lower TERRAX_MAX_PIXELS / TERRAX_TILE_THREADS, or run it on a machine with more memory (TERRAX_JOB_MEMORY_MB sets the limit).")


def _time_text() -> str:
    return (f"The analysis took longer than the {settings().job_minutes}-minute limit and was stopped. "
            "Try a smaller area (an analysis boundary) or a coarser export, or raise TERRAX_JOB_MINUTES on the server.")


def _run(job_id: str) -> dict:
    from .tools import load_all
    from .tools.context import ToolContext, ToolError

    req = storage.job_request(job_id)
    tools = load_all()
    runner = tools.get(req["tool"])
    started = time.time()
    storage.update_job(job_id, state="running", progress=0.02, message="Starting", started=started)
    try:
        if runner is None:
            raise ToolError(f"Unknown tool “{req['tool']}”.")
        result = runner(ToolContext(job_id), req.get("inputs") or {}, req.get("params") or {})
        storage.write_json(storage.job_dir(job_id) / "result.json", result)
        storage.publish_job(job_id)
        name = result.get("name") if isinstance(result, dict) else None
        return storage.update_job(job_id, state="done", progress=1.0, message="Done", seconds=round(time.time() - started, 2), name=str(name or "")[:300])
    except ToolError as err:
        return storage.update_job(job_id, state="error", message=str(err), error=str(err))
    except ValueError as err:  # data problems raised by the processing modules
        return storage.update_job(job_id, state="error", message=str(err), error=str(err))
    except SoftTimeLimitExceeded:
        return storage.update_job(job_id, state="error", message=_time_text(), error=_time_text())
    except MemoryError:
        return storage.update_job(job_id, state="error", message=MEMORY_TEXT, error=MEMORY_TEXT)
    except Exception as err:  # record any failure so the UI stops waiting
        log.exception("job %s failed", job_id, extra={"job_id": job_id, "tool": req.get("tool")})
        record_exception("worker", err, path=f"job:{req.get('tool')}:{job_id}", owner=str(req.get("owner") or ""))
        msg = f"The analysis failed unexpectedly ({type(err).__name__}: {err})."
        return storage.update_job(job_id, state="error", message=msg, error=msg, trace=traceback.format_exc()[-4000:])


@celery_app.task(name="terrax.run_job")
def run_job_task(job_id: str) -> dict:
    return run_job(job_id)


@celery_app.task(name="terrax.purge")
def purge_task() -> int:
    from .audit import purge as purge_audit
    from .ratelimit import purge_counters

    purge_errors()
    purge_counters()
    purge_audit()
    return storage.purge_old()


@celery_app.task(name="terrax.backup")
def backup_task() -> dict | None:
    from .backup import run_if_due

    return run_if_due()


@celery_app.task(name="terrax.monitors")
def monitors_task() -> int:
    from .monitors import check_due

    return check_due(run=check_monitor)


@celery_app.task(name="terrax.monitor_check")
def monitor_check_task(monitor_id: str) -> dict:
    return check_monitor(monitor_id)


def check_monitor(monitor_id: str, now: float | None = None) -> dict:
    """One check of a monitor, in its own process like a job: a scene that crashes the reader is noted on the monitor."""
    from . import monitors

    offline_ai.make_room()
    try:
        return isolate.maybe(monitors.check, monitor_id, now, timeout_s=60 * (settings().job_minutes - 1))
    except isolate.Stopped as err:
        log.error("monitor %s check ended: %s", monitor_id, err)
        record_exception("worker", err, path=f"monitor:{monitor_id}")
        why = {"memory": "it ran out of memory", "time": "it took too long"}.get(err.reason, "it crashed")
        return monitors.note_failure(monitor_id, why, now)


def submit_monitor_check(monitor_id: str) -> None:
    """Checks one monitor now: inline in eager mode, next to the API, or on a Celery worker."""
    s = settings()
    if s.eager:
        check_monitor(monitor_id)
    elif s.job_threads > 0:
        _to_job_pool(s.job_threads, check_monitor, monitor_id)
    else:
        monitor_check_task.delay(monitor_id)


@celery_app.task(name="terrax.stale")
def stale_task() -> list[str]:
    ended = storage.fail_stale(queued_too=False)
    # Queued jobs wait in Redis, which docker-compose.yml keeps across restarts. One that Redis has lost would wait for ever.
    try:
        lost = _not_in_queue(storage.stale("queued"))
        if lost:
            time.sleep(LOOK_AGAIN_S)
            lost = _not_in_queue(lost)
    except Exception:
        log.exception("the job queue could not be read")
        return ended
    if lost:
        log.warning("%d queued job(s) were no longer in Redis and are marked as failed", len(lost))
    return ended + storage.fail_lost(lost)


#: Seconds between two looks at the queue before a job counts as lost: a message that a worker takes is, for an instant, in
#: neither place.
LOOK_AGAIN_S = 2.0


def _not_in_queue(ids: list[str]) -> list[str]:
    """Which of these jobs have no message in Redis, neither waiting nor held by a worker that has not finished it."""
    import redis

    if not ids:
        return []
    with redis.Redis.from_url(settings().redis_url, socket_connect_timeout=5, socket_timeout=10) as r:
        # In this order, since messages go from the lists to "unacked". Each has the job's id in its headers (argsrepr).
        held = b"\n".join([*(m for q in ("celery", QUICK) for m in r.lrange(q, 0, -1)), *r.hvals("unacked")])
    return [i for i in ids if i.encode() not in held]


@worker_process_init.connect  # with a prefork pool, in each of its processes
def _worker_start(**_kwargs) -> None:
    configure_logging()
    init_sentry("worker")
    start_heartbeat()
    isolate.warm_up()


@worker_ready.connect
def _worker_ready(sender=None, **_kwargs) -> None:
    if type(getattr(sender, "pool", None)).__module__.endswith("concurrency.thread"):
        _worker_start()


_heartbeat_started = threading.Event()


def start_heartbeat(every_s: float = storage.HEARTBEAT_S) -> None:
    """Touches this process's unfinished jobs every minute, so they are not taken for orphans; started once."""
    if _heartbeat_started.is_set():
        return
    _heartbeat_started.set()

    def loop() -> None:
        while True:
            time.sleep(every_s)
            try:
                storage.heartbeat()
            except Exception:
                log.exception("job heartbeat failed")

    threading.Thread(target=loop, name="terrax-heartbeat", daemon=True).start()


def is_quick(job_id: str) -> bool:
    """Whether a job is small enough for the quick queue, by its files. Unsure means no: it then waits its turn."""
    req = storage.job_request(job_id)
    if req.get("tool") in DOWNLOADERS:
        return False
    ids = {x for v in [*(req.get("inputs") or {}).values(), storage.param_files(req.get("params") or {})] for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x}
    if not ids:
        return False
    size = values = 0
    for fid in ids:
        try:
            f = storage.get_file(fid)
        except (KeyError, ValueError):
            return False
        size += f.size
        if f.kind in ("raster", "image"):
            w, h = f.meta.get("width"), f.meta.get("height")
            if not w or not h:
                return False
            values += int(w) * int(h) * _bands(f.meta)
    return size <= QUICK_BYTES and values <= QUICK_VALUES


def _bands(meta: dict) -> int:
    b = meta.get("bands")
    return len(b) if isinstance(b, list) else int(b or 1)


@lru_cache(maxsize=1)
def _job_pool(threads: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=threads, thread_name_prefix="terrax-job")


@lru_cache(maxsize=1)
def _quick_pool() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix="terrax-quick")


class _Count:
    """Jobs and monitor checks handed to the job pool that have not ended."""

    def __init__(self) -> None:
        self.count = 0
        self._lock = threading.Lock()

    def add(self, n: int) -> None:
        with self._lock:
            self.count += n


_in_pool = _Count()


def _submit_to_threads(job_id: str, threads: int) -> None:
    """A small job runs beside the others when they fill every place. A host set to one job at a time keeps to it: that
    is how little memory it has."""
    if threads > 1 and _in_pool.count >= threads and is_quick(job_id):
        _quick_pool().submit(run_job, job_id)
    else:
        _to_job_pool(threads, run_job, job_id)


def _to_job_pool(threads: int, fn: Callable[[str], object], ident: str) -> None:
    _in_pool.add(1)
    try:
        _job_pool(threads).submit(fn, ident).add_done_callback(lambda _: _in_pool.add(-1))
    except BaseException:
        _in_pool.add(-1)
        raise


def submit(job_id: str) -> None:
    """Queues a job on the workers, runs it on a background thread, or runs it right away in eager mode."""
    s = settings()
    if s.eager:
        run_job(job_id)
    elif s.job_threads > 0:
        storage.claim(job_id)  # queued in this process: its status lives on this disk from now on
        _submit_to_threads(job_id, s.job_threads)
    else:
        run_job_task.apply_async((job_id,), queue=QUICK if is_quick(job_id) else "celery")


def job_mode() -> str:
    """How jobs run: "inline" (eager), "threads" or "celery"."""
    s = settings()
    return "inline" if s.eager else "threads" if s.job_threads > 0 else "celery"


_purge_started = threading.Event()


def start_purge_thread(every_s: float = 3600.0, tick_s: float = 60.0) -> None:
    """Without Celery beat (thread mode), started once per process: every minute, jobs orphaned by a restart are
    marked failed; every hour, the clean-up and (when due) a database backup."""
    if _purge_started.is_set():
        return
    _purge_started.set()
    start_heartbeat()

    def hourly() -> None:
        try:
            from .audit import purge as purge_audit
            from .ratelimit import purge_counters

            purge_errors()
            purge_counters()
            purge_audit()
            n = storage.purge_old()
            if n:
                log.info("purged %d old upload/job folders", n)
        except Exception:  # a failed clean-up must not stop later ones
            log.exception("purge failed")
        try:
            from .backup import run_if_due

            run_if_due()
        except Exception:
            log.exception("database backup failed")
        try:
            from .monitors import check_due

            check_due(run=check_monitor)
        except Exception:
            log.exception("checking monitors failed")

    def loop() -> None:
        last = 0.0
        while True:
            try:
                # Jobs here wait in this process's memory, which a restart empties: queued ones can be orphaned too.
                gone = storage.fail_stale(queued_too=True)
                if gone:
                    log.warning("marked %d interrupted job(s) as failed", len(gone))
            except Exception:
                log.exception("checking for interrupted jobs failed")
            if time.monotonic() - last >= every_s or not last:
                last = time.monotonic()
                hourly()
            time.sleep(tick_s)

    threading.Thread(target=loop, name="terrax-purge", daemon=True).start()
