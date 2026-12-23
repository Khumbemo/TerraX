# Separate packages, map at the centre, and workers that cannot take the app down

Approved in conversation on 2026-12-23. Three parts, each with its own plan and pull request, in this order.

## Why

One bad file or one broken tool must not bring TerraX down, the screen must stay responsive, and a tool must be
possible to add, change or remove without touching the others. The model is GeoLibre's structure (packages, map in the
middle, worker pool); its architecture page could not be opened from the build session, so nothing here is copied from it.

## Today (measured 2026-12-23)

- One-container mode runs jobs on threads of the web server: a forced crash in native code ended the server (signal 11).
- Celery mode survives, but a crashed job shows as running until the 5-minute stale check marks it failed.
- "Cancel" only stops the browser waiting; the server finishes the job.
- `TERRAX_WORKER_MAX_MEMORY_MB` defaults to 0 and only acts after a job ends, so a running job has no memory limit.
- Uploads are read (GDAL, laspy, pandas) inside the web server.
- Loading all tools takes 2.5 s in a new process, but 0.013 s in a copy of a warm one (`forkserver`).
- In the browser, country lookups take 6-32 ms each and building the search list 51 ms on the build machine; a search
  does up to eight lookups per keystroke, on the screen's thread. MapLibre already has its own worker.

## Part 1: crash protection

- Every analysis runs in its own process, in the one-container and the Docker Compose version.
- A crash, a memory overrun or the time limit fails only that job, at once, with a message saying which.
- Cancel stops the work on the server. Leaving a tool does not: the job finishes and shows in the history, as now.
- Reading an upload, drawing previews of it and monitor checks run in their own process too.
- Memory limit per job: `TERRAX_JOB_MEMORY_MB`; 0 (default) is 80 % of the machine's or container's memory.
- Place search and country lookups move to a browser worker. One worker, not a pool: that work is small.

## Part 2: separate packages

- npm workspaces under `frontend/packages`: `core` (types, API client, units), `map`, `ui`, and one per tool; the app
  only assembles them. Each tool exports one descriptor (id, texts, component, whether it uses the map or a boundary)
  and registers itself. A check fails the build when a tool imports another tool or the app.
- Python: one package per tool holding its job and its own processing, with shared processing in a common package.
- All 12 tools keep their calculations; the existing tests are the check, with unchanged expected values.

## Part 3: map at the centre

- The map fills the workspace; layers on one side, the open tool on the other. On phones they are sheets.
- Carbon and Weather stay without a map, as now.
- The front page stays as it is; only the open-tool screens and the map view change (decided 2026-12-23).
- Swipe compare (designed 2026-12-22) follows on this layout.

## Not included

Analyses in the browser (the tested Python methods stay on the server, which also handles large images); plugins from
outside TerraX.

## Approaches considered

- **Process per job from a warm helper (chosen).** Same code in both versions; 13 ms per job.
- Fresh Python per job: simplest, but adds 2.5 s to every run, including Land survey's live measuring.
- Pool of long-lived worker processes: as fast, but a cancelled or crashed job means replacing a pool member, and
  Python's own process pool stops working altogether when one member dies.
