"""Runs a function in its own process, so that a crash, a memory overrun or a runaway loop in it ends only that process.

A new Python with every tool loaded takes seconds to start, so a helper process loads them once (multiprocessing's
"forkserver") and each call runs in a copy of it, which starts in about a hundredth of a second. The caller waits,
watches the copy's memory, the time and a stop request, and ends it when one of them says so.

Jobs run inline (TERRAX_EAGER: tests, scripts, notebooks) are not isolated, and neither is anything inside a process
that already is.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import pickle
import signal
import threading
import time
from collections.abc import Callable
from concurrent.futures import CancelledError, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import lru_cache
from multiprocessing import connection
from pathlib import Path
from typing import Any, Literal

from .config import settings

log = logging.getLogger("terrax.isolate")

Reason = Literal["crash", "memory", "time", "cancelled"]
#: How often a running process's memory is looked at, seconds ...
LOOK_S = 0.1
#: ... and how often the caller's stop request is asked for (a database query for jobs).
STOP_S = 1.0
#: Share of the machine's or container's memory one process may use when TERRAX_JOB_MEMORY_MB is not set.
MEMORY_SHARE = 0.8

_inside = False


class Stopped(Exception):
    """The function did not finish: its process crashed or was ended. `reason` says why, `detail` the particulars."""

    def __init__(self, reason: Reason, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason: Reason = reason
        self.detail = detail


def enabled() -> bool:
    """Whether jobs, uploads and previews get their own process here."""
    s = settings()
    return s.job_isolation and not s.eager and not _inside


@lru_cache(maxsize=1)
def _context() -> Any:
    if "forkserver" not in mp.get_all_start_methods():  # Windows: every call starts a new Python
        return mp.get_context("spawn")
    ctx = mp.get_context("forkserver")
    ctx.set_forkserver_preload(["terrax.isolate_preload"])
    return ctx


def _nothing() -> None:
    pass


def warm_up() -> None:
    """Starts the helper in the background, so the first job does not wait for the tools to load."""
    def start() -> None:
        try:
            call(_nothing, timeout_s=120)
        except Exception:
            log.exception("the helper process for analyses did not start")

    if enabled():
        threading.Thread(target=start, name="terrax-warm-up", daemon=True).start()


def _container_memory() -> int | None:
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            return int(Path(p).read_text())
        except (OSError, ValueError):  # not there, or "max"
            continue
    return None


def memory_limit_mb() -> int:
    """Memory one process may use, MB: TERRAX_JOB_MEMORY_MB, else a share of the container's or machine's (0: unknown)."""
    if (mb := settings().job_memory_mb) > 0:
        return mb
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):  # Windows
        return 0
    return int(min(total, _container_memory() or total) * MEMORY_SHARE / 1024**2)


def _rss_mb(pid: int) -> float:
    """Memory a process holds, MB (0 where the system does not say)."""
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1024**2
    except (OSError, ValueError, IndexError):
        return 0.0


def _end_with_caller() -> None:
    """Ends this process when the one that asked for it is gone, instead of working on unseen."""
    parent = mp.parent_process()
    if parent is not None:
        connection.wait([parent.sentinel])
        os._exit(1)


def _settle_in(env: dict[str, str]) -> None:
    """What every process started here does first."""
    global _inside
    _inside = True
    os.environ.clear()
    os.environ.update(env)  # the helper kept the environment it was started with
    try:  # if the machine itself runs out of memory, Linux should end this process and not the server
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    threading.Thread(target=_end_with_caller, name="terrax-caller-watch", daemon=True).start()


def _child(conn: Any, env: dict[str, str], fn: Callable[..., Any], args: tuple) -> None:
    _settle_in(env)
    out = _answer(fn, args)
    try:
        conn.send(out)
    except Exception:  # a result that cannot be sent
        conn.send((False, RuntimeError(f"{type(out[1]).__name__}: {out[1]}"[:2000])))
    conn.close()


def _answer(fn: Callable[..., Any], args: tuple) -> tuple[bool, Any]:
    """(True, result) or (False, exception), the exception in a form that can be sent."""
    try:
        return True, fn(*args)
    except BaseException as err:
        try:
            pickle.loads(pickle.dumps(err))  # some exceptions can be sent but not rebuilt
            return False, err
        except Exception:
            return False, RuntimeError(f"{type(err).__name__}: {err}"[:2000])


def _signal_name(code: int | None) -> str:
    if code is None:
        return "no exit code"
    if code < 0:
        try:
            return signal.Signals(-code).name
        except ValueError:
            return f"signal {-code}"
    return f"exit code {code}"


def call(fn: Callable[..., Any], *args: Any, timeout_s: float, stop: Callable[[], bool] | None = None, memory_mb: int | None = None) -> Any:
    """fn(*args) in its own process: its result, or its exception raised here; Stopped when the process did not finish.

    `fn` and its arguments are sent by name and value, so `fn` must be a module's top-level function. `stop` is asked
    every second; `memory_mb` overrides the limit (0: none).
    """
    limit = memory_limit_mb() if memory_mb is None else memory_mb
    ctx = _context()
    here, there = ctx.Pipe(duplex=False)
    p = ctx.Process(target=_child, args=(there, dict(os.environ), fn, args), daemon=True)
    started = time.monotonic()
    if mp.current_process().daemon:  # a Celery prefork worker, which Python would refuse a process of its own
        mp.current_process().daemon = False  # safe here: _end_with_caller ends ours when the worker goes
    p.start()
    there.close()  # this side's copy: the pipe then ends with the process
    next_stop = started
    answered = False
    try:
        while not connection.wait([here], timeout=LOOK_S):
            now = time.monotonic()
            if limit and (mb := _rss_mb(p.pid)) > limit:
                raise Stopped("memory", f"{mb:.0f} MB used, {limit} MB allowed")
            if now - started > timeout_s:
                raise Stopped("time", f"{timeout_s:.0f} s")
            if stop is not None and now >= next_stop:
                next_stop = now + STOP_S
                if stop():
                    raise Stopped("cancelled")
        try:
            ok, value = here.recv()
            answered = True
        except (EOFError, OSError):  # it ended without an answer
            p.join(5)
            # Killed from outside: Linux does that to the largest process when memory runs out.
            raise Stopped("memory" if p.exitcode == -9 else "crash", _signal_name(p.exitcode)) from None
    finally:
        if answered:
            p.join(0.5)  # it is closing down by itself
        if p.is_alive():
            p.kill()
        p.join(5)
        here.close()
    if ok:
        return value
    raise value


def maybe(fn: Callable[..., Any], *args: Any, timeout_s: float) -> Any:
    """call() where work is isolated, a plain call where it is not (inline mode, inside a job's process)."""
    return call(fn, *args, timeout_s=timeout_s) if enabled() else fn(*args)


class Pool:
    """A few standing processes for small, frequent work such as map tiles, where starting one each time would take longer
    than the work. A crash or an overrun ends them all; the next call starts new ones. They also end when nothing has been
    asked for a while, since each holds over 100 MB."""

    def __init__(self, idle_s: float = 300) -> None:
        self._idle_s = idle_s
        self._used = 0.0
        self._busy = 0
        self._lock = threading.Lock()
        self._executor: ProcessPoolExecutor | None = None

    def _get(self) -> ProcessPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ProcessPoolExecutor(settings().tile_threads, mp_context=_context(), initializer=_settle_in, initargs=(dict(os.environ),))
                self._look_again(self._executor)
            return self._executor

    def _look_again(self, executor: ProcessPoolExecutor) -> None:
        t = threading.Timer(self._idle_s, self._end_if_idle, (executor,))
        t.daemon = True
        t.start()

    def _end_if_idle(self, executor: ProcessPoolExecutor) -> None:
        with self._lock:
            if self._executor is not executor:
                return
            if self._busy or time.monotonic() - self._used < self._idle_s:
                self._look_again(executor)
                return
            self._executor = None
        executor.shutdown(wait=False)

    def _drop(self, executor: ProcessPoolExecutor) -> None:
        with self._lock:
            if self._executor is executor:
                self._executor = None
        for p in list((getattr(executor, "_processes", None) or {}).values()):
            p.kill()
        executor.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        if self._executor is not None:
            self._drop(self._executor)

    def run(self, fn: Callable[..., Any], *args: Any, timeout_s: float) -> Any:
        """Like call(), without a memory limit or a stop request. The time includes the wait for a free process."""
        with self._lock:
            self._busy += 1
        try:
            return self._run(fn, args, timeout_s)
        finally:
            with self._lock:
                self._busy -= 1
                self._used = time.monotonic()

    def _run(self, fn: Callable[..., Any], args: tuple, timeout_s: float) -> Any:
        for last in (False, True):
            executor = self._get()
            try:
                ok, value = executor.submit(_answer, fn, args).result(timeout_s)
            except (BrokenProcessPool, CancelledError, RuntimeError) as err:  # RuntimeError: another call has just closed it
                self._drop(executor)
                if last:  # once may be another call's crash
                    raise Stopped("crash", str(err)) from None
                continue
            except TimeoutError:
                self._drop(executor)
                raise Stopped("time", f"{timeout_s:.0f} s") from None
            if ok:
                return value
            raise value
        raise AssertionError("unreachable")


pool = Pool()


def pooled(fn: Callable[..., Any], *args: Any, timeout_s: float) -> Any:
    """Small, frequent work: in a standing process where work is isolated, a plain call where it is not."""
    return pool.run(fn, *args, timeout_s=timeout_s) if enabled() else fn(*args)
