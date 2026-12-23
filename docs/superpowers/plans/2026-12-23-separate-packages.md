# Separate Packages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each of the 12 tools is a package of its own, in the web app and on the server, that can be added, changed or
removed without touching another tool.

**Architecture:** npm workspaces `core` ← `ui` ← `map` ← `tool-*`, assembled by a thin app; each tool package registers
one descriptor. On the server each tool is a Python package found by scanning `terrax/tools`, with shared calculations in
`terrax/processing`. A check fails the build when an import crosses a boundary. Files move; calculations do not change.

**Tech Stack:** npm workspaces, TypeScript, Vite, React; Python packages, pytest.

**Spec:** docs/superpowers/specs/2026-12-23-packages-map-workers-design.md (part 2)

## Global Constraints

- All 12 tools keep their calculations; the existing tests are the check, with unchanged expected values. Tests may change
  only their import paths, except where a task below says otherwise.
- No new dependencies and no version changes: the `package-lock.json` diff may contain only workspace entries.
- No change to the API, the database, stored browser data, element ids or texts, except the fixes named in Task 6.
- Move files with `git mv`, so that their history stays readable.
- Packages are TypeScript source, not published: `"private": true`, `"exports": {"./*": "./src/*"}`; tools export `"."`.
  Imports name the file: `import { runJob } from '@terrax/core/api.ts'`. No index file that re-exports everything: it
  would pull MapLibre into unit tests and the start page.

Tried on a copy on 2026-12-23: `tsc`, `tsx --test`, `vite build` and lazy chunks all work this way; `npm ci` refuses a lock
file without the workspaces, so the Dockerfiles must copy `packages/` before `npm ci`.

## Review Focus

- A saved report, map layer or history entry of a tool that is no longer installed: it shows the tool's id, no crash.
- One tool's Python package fails to load: every other tool still runs, and the server log names the broken one.
- One tool's screen fails while open: the top bar and the other tools stay usable.
- Weather opened from the place card for one place, then for another: it starts afresh for the second place.
- The app in another language: tool names and summaries stay translated.

## Where everything goes

**Web app** (`frontend/packages/<name>/src`; today's file names are kept)

| Package | May import | Holds |
|---|---|---|
| `core` | nothing of TerraX; no React | api, download, geo, zonal, stats, units, storage, idb, types, report, errorReport, basemaps, forestHandoff, `output.ts` (type `ToolOutput`) |
| `ui` | core | prefs, i18n and `locales/`, backgrounds, toast, account, useJob, chunks, `registry.ts`, FileDrop, JobStatus, ToolKit, ErrorBoundary, SentinelSearchPanel; `data/`: DataWorkspace (from DataTool), CoreAnalysisDashboard, RasterPanel, colormap, indices, qa |
| `map` | core, ui | MapPanel, MapController, MapChooser, ResultLayers, layers, earth, offlineMaps, pmtiles-store, maplibre, mapReady, PlaceSearch, PlaceCard, placeIndex, geoWorker, geo.worker; `validation/`: MapValidation, ReferenceLabeller (Forest loss and Land cover both use them) |
| `tool-<id>` × 12 | core, ui, map | `index.ts` (descriptor), the tool's screen, and what only it uses |

Used by one tool only: `forest` EmissionsPanel, ForestBreakdown, ForestMapPanel, MonitorPanel; `radar` Sentinel1SearchPanel;
`survey` vector; `weather` LiveDataPanel; `satellite` StackPanel, RawProductPanel. The rest stays in `frontend/src`, the app:
start page, telemetry, reports, assistant, settings, account and admin windows, and `index.css`.

**Server** (`backend/terrax/tools/<name>/__init__.py` is today's `tools/<name>.py`, so `terrax.tools.<name>` keeps working)

| Package | Moves in from `processing/` |
|---|---|
| canopy, carbon, photo | the module of the same name |
| forest | forest, baseline |
| raster | rasterset, breaks, seasonal |
| residential | encroachment |
| sentinel | bandstack |
| water | water, waterbodies |
| landcover, radar, survey, table, terrain | nothing: the API, monitors or other tools use their calculations too |

Two shared pieces sit in the wrong place today: `ROOT_SHOOT` (in carbon, used by emissions) moves to
`processing/biomass.py`, and `slope_rgba` (in tools/terrain, used by map tiles) moves to `processing/render.py`.
`tools/common.py` and `tools/context.py` stay shared.

---

### Task 1: The import check, and `core`

**Files:** Create `frontend/packages/core/package.json`, `frontend/scripts/check-packages.mjs`,
`frontend/tests/packages.test.ts`. Modify `frontend/package.json`, `package-lock.json`, `tsconfig.json`, `Dockerfile`,
`../Dockerfile`, and imports.

**Produces:** `checkPackages(root: string): string[]` (one message per forbidden import; empty = fine).
`npm run lint` = `tsc --noEmit && node scripts/check-packages.mjs`; `npm run build` = `node scripts/check-packages.mjs && vite build`.

- [x] **Step 1: Write the failing test.** `packages.test.ts` builds small package folders in a temporary directory and expects:

```ts
assert.match(check({ 'tool-a': "import '@terrax/tool-b';" })[0], /tool-a.*may not import.*tool-b/);
assert.match(check({ 'tool-a': "void import('@terrax/tool-b');" })[0], /tool-b/);      // lazy imports too
assert.match(check({ 'tool-a': "import '../../../src/App';" })[0], /leaves its package/);
assert.match(check({ core: "import '@terrax/ui/toast.tsx';" })[0], /core.*may not import.*ui/);
assert.match(check({ core: "import 'react';" })[0], /react.*not listed/);                // not in its package.json
assert.deepEqual(check({ 'tool-a': "import '@terrax/map/layers.ts';" }), []);
assert.deepEqual(checkPackages(fileURLToPath(new URL('..', import.meta.url))), []);      // TerraX itself
```

- [x] **Step 2:** Run `npx tsx --test tests/packages.test.ts`; expected: fails, no such module.
- [x] **Step 3:** Write `checkPackages`. List imports with TypeScript's `ts.preProcessFile`, not a regular expression. The
  allowed packages are the table above; every npm import must be listed in that package's own `package.json`.
- [x] **Step 4:** Add `"workspaces": ["packages/*"]`, move the `core` files, rewrite imports in `src` and `tests`, add
  `packages` to `tsconfig.json`, and run `npm install --package-lock-only`. Check that the lock diff has only workspace entries.
- [x] **Step 5:** In both Dockerfiles copy `packages/` before `npm ci`.
- [x] **Step 6:** Run `npm ci && npm run lint && npm test && npm run build`; expected: all pass. Commit.

### Task 2: `ui` and the registry

**Files:** Create `frontend/packages/ui/package.json`, `packages/ui/src/registry.ts`, `packages/ui/src/data/DataWorkspace.tsx`,
`frontend/src/tools.ts`, `frontend/tests/registry.test.ts`. Move the `ui` files. Delete `frontend/src/lib/tools/registry.ts`.

**Produces** (`@terrax/ui/registry.ts`):

```ts
export interface ToolProps {
  onOutput: (out: ToolOutput | null) => void;
  boundary: Boundary | null;
  onBoundary: (b: Boundary | null) => void;
  drawPoints: [number, number][] | null;
  onDraw: (p: [number, number][] | null) => void;
  target: { lat: number; lon: number; name: string };
  openFetch: boolean;
  onOpenTool: (id: ToolId) => void;
}
export type ToolId = string;
export interface Tool {
  id: ToolId; name: string; group: string; summary: string; measures: string[]; formats: string; mark: string; // English
  component: ComponentType<ToolProps>;  // from lazyRetry
  map: boolean;                         // false: full width without a map
  boundaryNote: string | null;          // shown in the boundary banner; null: the tool ignores the boundary
  takesPlace?: boolean;                 // opened from the place card: starts afresh for each place
  jobs: Record<string, string>;         // server job name → name in the history and the admin filter
}
export function registerTool(t: Tool): void;       // throws on a second tool with the same id
export function tools(): readonly Tool[];          // in the order registered
export function toolInfo(id: ToolId): Pick<Tool, 'id' | 'name' | 'group'>; // unknown id: { id, name: id, group: '' }
export function jobName(job: string): string;      // unknown job: the job's own name
```

`DataWorkspace` is `DataTool` without its two variants. Props: `tool`, `intro`, `label`, `hint`, `accept`, `samples`,
`onOutput`, `boundary`, `actions?(file, live)` (buttons above the notes) and `panels?(load: { table, liveRaster, stacked })`
(below the result). The three loaders keep the signatures of today's `loadTable`, `loadLiveRaster` and `loadStacked`.

`frontend/src/tools.ts` registers the twelve tools in today's order, for now with the screens where they are. Texts come from
today's `TOOLS` unchanged. Other values:

| Tool | map | boundaryNote | jobs |
|---|---|---|---|
| forest | yes | A | forest: Forest loss |
| carbon | no | none | carbon: Carbon & biomass |
| survey | yes | Raster tools count only the pixels inside it. | survey: Land survey |
| residential | yes | A | residential: Residential plot |
| weather | no | Applies to GeoTIFF grids, not to tables. | table: Weather & climate |
| satellite | yes | A | raster: Satellite imagery; stack: Satellite series; sentinel: Sentinel-2 scene; sentinel_composite: Sentinel-2 composite; landsat: Landsat scene; landsat_composite: Landsat composite; bandstack: Raw product |
| landcover | yes | A | landcover: Land cover |
| radar | yes | A | radar: Radar (Sentinel-1); sentinel1: Sentinel-1 scene |
| water | yes | A | water: Water & floods |
| canopy | yes | none | canopy: Canopy height |
| terrain | yes | A | terrain: Terrain; hydrology: Hydrology; contours: Contours |
| photo | yes | none | photo: Photos |

A = "Only pixels inside it are analysed." Weather and satellite set `takesPlace`.

- [x] **Step 1: Write the failing test** `registry.test.ts`: tools come back in order; the same id twice throws;
  `toolInfo('gone')` is `{ id: 'gone', name: 'gone', group: '' }`; `jobName('gone')` is `'gone'`. Importing
  `../src/tools.ts` gives the 12 ids in today's order, and no job name belongs to two tools.
- [x] **Step 2:** Run it; expected: fails.
- [x] **Step 3:** Write `registry.ts` and `tools.ts`, move the files, split `DataTool` into `WeatherTool.tsx` and `SatelliteTool.tsx`
  around `DataWorkspace`. `main.tsx` and the unit tests that need tool names import `tools.ts`.
- [x] **Step 4:** Run lint, unit tests, build and `playwright test tools.spec.ts live.spec.ts`; expected: all pass. Commit.

### Task 3: `map`

**Files:** Create `frontend/packages/map/package.json`; move the `map` files.

- [x] **Step 1:** Move the files and rewrite imports. Keep the file name `geo.worker.ts`: the offline list matches on `worker-`.
- [x] **Step 2:** Run lint, unit tests, build and `playwright test layers.spec.ts maps.spec.ts place.spec.ts phase6.spec.ts
  labelling.spec.ts`; expected: all pass, including the offline test. Commit.

### Task 4: The twelve tool packages

**Files:** Create `frontend/packages/tool-<id>/{package.json,src/index.ts}` for forest, carbon, survey, residential, weather,
satellite, landcover, radar, water, canopy, terrain, photo; move their screens.

**Produces:** each `index.ts` holds its tool's `registerTool` call from `src/tools.ts`, which keeps one
`import '@terrax/tool-<id>';` line per tool, in the same order.

- [x] **Step 1:** Move the tools one at a time, running `npm run lint` after each: it names any import that crosses to another tool.
- [x] **Step 2:** Run lint, unit tests (the twelve ids from Task 2 still pass), build and
  `playwright test tools.spec.ts water.spec.ts residential.spec.ts monitors.spec.ts live.spec.ts`; expected: all pass. Commit.

### Task 5: The app only assembles

**Files:** Modify `frontend/src/App.tsx`, `packages/map/src/PlaceCard.tsx`, `packages/ui/src/i18n.ts`. Test: `tests/units.test.ts`, `tests/e2e/tools.spec.ts`.

- [x] **Step 1: Write an e2e test** "one broken tool leaves the others working" (it should pass before and after): block the Terrain screen's file with
  `page.route`, open Terrain, expect the error card and the top bar; go back, open Land survey, expect its upload box.
- [x] **Step 2:** Replace the twelve lines in `App.tsx` with the open tool's `component`, inside the `ErrorBoundary`
  that is there now. Tools with `takesPlace` keep today's key with the place's coordinates. Use `map` and `boundaryNote`. The place
  card's buttons still open `weather`, `satellite` and `survey`; one whose tool is not registered is hidden.
- [x] **Step 3:** Remove the English tool texts from `i18n.ts`; the descriptor has them. Translations stay in `locales/`, where a
  new tool without one shows in English. In `units.test.ts` compare each language with `EN` plus the 12 descriptors' texts,
  drop the loop that compares the two English copies, and give `tool.forest.name` its descriptor text as the fallback.
- [x] **Step 4:** Add an e2e test: weather opened from the place card for two places in turn shows the second place's name.
- [x] **Step 5:** Run lint, unit tests, build and the full e2e suite; expected: all pass. The start page's main file may not grow
  by more than 5 kB (note both sizes in the commit). Commit.

### Task 6: History and admin lists from the registry

**Files:** Modify `frontend/src/components/account/HistoryPanel.tsx`, `AdminPanel.tsx`. Test: `tests/e2e/accounts.spec.ts`.

Fixes two lists that fell behind: the history shows "water" and the raw names of composites and Landsat images, and the admin
filter leaves out the image downloads.

- [x] **Step 1: Write the failing test:** with one water job in the history, its row reads "Water & floods".
- [x] **Step 2:** Use `jobName()` in the history, and all registered jobs in the admin filter (value = job name).
- [x] **Step 3:** Run `playwright test accounts.spec.ts`; expected: all pass. Commit.

### Task 7: Python tool packages

**Files:** Create `backend/tests/test_packages.py`, `backend/terrax/processing/biomass.py`, the 13 packages in `terrax/tools/`.
Modify `terrax/tools/__init__.py`, imports, and the path filter in `.github/workflows/live.yml`.

**Produces:** `load_all()` imports every package in `terrax/tools` (`pkgutil.iter_modules`, `ispkg`), so a new one needs no
list. One that fails to import is logged with its traceback and named in `FAILED: dict[str, str]`; the others load.

- [x] **Step 1: Write the failing tests:**

```python
def test_no_import_crosses_a_boundary():   # reads every file with ast, including imports inside functions
    # tools/<a> → not tools/<b>, not api; processing → not tools, not api
    assert crossings() == []

def test_every_tool_loads():
    load_all(); assert FAILED == {}

def test_a_broken_tool_leaves_the_others(...):  # a package that raises on import, on tools.__path__ for this test
    assert "broken" in FAILED and "forest" in load_all()
```

- [x] **Step 2:** Run them; expected: fail, with `processing/maptiles.py → tools.terrain` among the crossings.
- [x] **Step 3:** Move the files as in the table, move `ROOT_SHOOT` and `slope_rgba`, rewrite imports in `terrax` and `tests`.
- [x] **Step 4:** Run ruff, mypy and the full pytest suite in three parallel parts; expected: the same number of tests passes as
  before plus the new ones, and `git diff -- backend/tests` shows only import lines changed outside the new file.
- [x] **Step 5:** Install the package into an empty folder and check that `terrax tools` lists the same tools. Commit.

### Task 8: Documentation and whole-app checks

**Files:** Modify `README.md` (project layout; "Add a tool": the two folders, the one line in `src/tools.ts`, the entry in
`terrax/local.py` for the command line and QGIS), this plan.

- [x] **Step 1:** Write the README section.
- [x] **Step 2: Try it:** follow the README to add a small tool in a throwaway copy, run it, then remove it. Correct the README
  where it was wrong.
- [x] **Step 3:** Run every check once more: ruff, mypy, pytest, lint, unit tests, build, full e2e.
- [x] **Step 4:** Run the real server with Redis and a Celery worker; one Terrain and one Weather job must finish.
- [x] **Step 5:** Commit, push, and offer the pull request. CI builds the Docker images.

## Not in this part

- `index.css` stays one file. Part 3 redoes the layout; splitting it now would be done twice.
- Places outside a tool's own folders that still name it: its translations, `src/tools.ts`, `terrax/local.py`, and the place
  card's three buttons.
- Endpoints that belong to a tool (forest monitors, map validation, watersheds) stay in `terrax/api`.

## Changed while building

- The check is `scripts/check-packages.ts`, run with `tsx`: the typed test imports it.
- The app took its tools from the registry in Task 2 already, since the shared Weather and Satellite screen was split there.
- `slope_rgba` moved to `processing/terrain.py`, beside its classes; only `grid_rgba` is in `render.py`, which stays light.
- A tool package that fails after registering its job is taken off the list too.
- The browser tests for Tasks 3 and 4 ran with the full suite after Task 6.
