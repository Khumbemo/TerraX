# Crash Protection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** No analysis, upload or preview can stop TerraX, and Cancel stops the work.

**Architecture:** `terrax/isolate.py` runs a function in a copy of a warm helper process and watches it (memory, time,
stop request). The job runner, uploads, previews and monitor checks go through it unless jobs run inline.

**Tech Stack:** Python `multiprocessing` (forkserver; spawn where there is none), FastAPI, Celery, React, a Vite worker.

**Spec:** docs/superpowers/specs/2026-12-23-packages-map-workers-design.md (part 1)

## Global Constraints

- Python >= 3.11; no new dependencies. Inline mode (`TERRAX_EAGER`, tests, `terrax.local`) behaves as before.
- No change to any calculation or expected test value.
- `TERRAX_JOB_MEMORY_MB`, default 0 = 80 % of the machine's or container's memory.
- New job state `cancelled`, final like `done` and `error`. No database migration (state is text).

## Review Focus

- The server or worker process dies while a job runs: the job's process must end too, not run on unseen.
- Cancel arrives just as the job finishes, or before it starts: it ends as cancelled, never stuck.
- A running job is deleted from the history: the work stops and its folder does not come back.
- A tool that stores files (Sentinel download) inside a job must not start a second helper.
- Leaving a tool while its job runs: the job still finishes and stays in the history.

### Task 1: `terrax/isolate.py`

**Produces:** `call(fn, *args, timeout_s: float, stop: Callable[[], bool] | None = None, memory_mb: int | None = None) -> Any`;
`Stopped(Exception)` with `.reason` in `crash | memory | time | cancelled` and `.detail`; `enabled() -> bool` (false
inline and inside an isolated process); `memory_limit_mb() -> int`; `warm_up() -> None`.

- [x] Tests in `tests/test_isolate.py`: result returned; exception re-raised with its type; segfault gives `crash` and the
  caller lives; allocating past `memory_mb` gives `memory`; sleeping past `timeout_s` gives `time`; `stop` gives
  `cancelled`; `enabled()` is false inside; killing the caller ends the child.
- [x] Run (fail), implement, run (pass), commit.

### Task 2: jobs through it, and cancel on the server

**Files:** `tasks.py`, `storage.py`, `config.py`, `api/main.py`; tests in `tests/test_crash_protection.py`.
**Produces:** `storage.cancel_job(jid) -> bool`, `storage.stop_requested(jid) -> bool`, `POST /api/jobs/{id}/cancel` (204).

- [x] Tests, thread mode, real processes: crashed job is `error` with "crashed" while a second job finishes; over-memory job
  says "ran out of memory"; cancelled running job is `cancelled` and its process gone; cancelled queued job never runs;
  deleted running job leaves no folder; another person's job cannot be cancelled (404).
- [x] Run (fail), implement, run (pass), commit.

### Task 3: uploads, previews and monitor checks

**Files:** `storage.save_file`, `api/main.py`, `api/rasters.py`, `monitors.py`, `tasks.py`.

Found while planning: `async def upload` reads the finished upload on the server's event loop, so every other request waits
for it. It moves to a thread.

- [x] Tests: other requests are answered while an upload is being read; an upload whose reading crashes is stored as unreadable with a message; a crashing preview answers 422; a
  crashing monitor check is recorded on the monitor and the next check is scheduled.
- [x] Run (fail), implement, run (pass), commit.

### Task 4: Cancel in the web app

**Files:** `lib/api.ts`, `lib/useJob.ts`, `HistoryPanel.tsx`, `AdminPanel.tsx`; `tests/cancelJob.test.ts`.

- [x] Tests: Cancel posts to `/cancel`; Cancel while the job is being created still cancels it; leaving the tool does not.
- [x] Run (fail), implement, run (pass), commit.

### Task 5: place search in a browser worker

**Files:** create `lib/geo.worker.ts`, `lib/geoWorker.ts`, `lib/placeIndex.ts`; modify `PlaceSearch.tsx`, `PlaceCard.tsx`.
**Produces:** `countryAt(lat, lon): Promise<string | null>`, `searchPlaces(text): Promise<PlaceHit[]>`; if the worker
fails to start or dies, waiting calls reject and the next call starts a new one.

- [x] Unit test for the restart; existing `place.spec.ts` covers behaviour. Implement, run, commit.

### Task 6: documentation and full checks

- [x] README, `.env.example`; one real run of the web server in thread mode and of a Celery worker with a crashing job.
- [x] Full pytest, mypy, ruff, tsc, unit and e2e suites; push.

## Found while building

- Celery's own worker processes may not start processes, so every job failed on a real worker while all tests passed. The
  worker now uses threads (they only wait) and shares one helper; a prefork pool works too. Checked with a real Redis,
  worker and server: a killed job fails in 0.1 s, a cancelled one ends in 0.8 s, nothing is left running.
- The helper costs memory (one container, idle: 191 MB before, 373 MB now), so `TERRAX_JOB_ISOLATION=false` turns it off;
  render.yaml does, for the 512 MB plan.
- `TERRAX_WORKER_MAX_MEMORY_MB` had nothing left to do and is gone; `TERRAX_JOB_MEMORY_MB` limits a running job.
- Browser workers were missing from the list of files kept for offline use, MapLibre's too. They are listed now.
- Watersheds, map tiles of results and accuracy samples still run in the server: they read TerraX's own result files.
