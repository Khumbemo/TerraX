# Projects That Reopen the Map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Saving a project keeps the results on the map and the view; opening it brings them back and marks the ones whose
picture is gone.

**Architecture:** The map package turns `LayerState` into a saved form and back, with strict checks. The app puts it in the
project document as an optional `map`. One new server call tells which results the asker can open and signs their links.

**Tech Stack:** React 19, TypeScript, MapLibre GL 6; FastAPI, SQLAlchemy; pytest, node test, Playwright. No new dependencies.

**Spec:** docs/superpowers/specs/2026-12-23-projects-reopen-map-design.md

## Global Constraints

- Project format stays `terrax-project`, version 1; `map` is optional. No database change.
- Exact texts:
  - "Replace the {n} results on the map with the {m} in this project?" ("1 result" in the singular)
  - "No longer on the server. Run it again."
  - "Its picture is not available: it has expired or belongs to someone else."
- A saved project contains no signed link part (`t=`), in the file and on the server.
- Accepted links: `^/api/jobs/[a-f0-9]{32}/(artifacts|tiles)/` with no `..`, `\` or `%`. Accepted legend colours: `#rgb`,
  `#rrggbb`, `#rrggbbaa`, `rgb(…)`, `rgba(…)` with numbers only.
- Main script at most 5 kB larger than today (547.5 kB).

## Review Focus

- A project file made to load something from another address: nothing outside `/api/jobs/` is requested.
- A friend with edit rights opens a shared project and saves it: the owner's results still open for the owner.
- "Update with current" while the map is empty: the question says that the saved map results will go.
- The server cannot be reached while a project opens: results are not called expired.
- A result of a tool that this TerraX does not have, or a broken entry: the rest opens.

## File structure

| File | Holds |
|---|---|
| `backend/terrax/api/main.py`, `backend/tests/test_accounts.py` | `POST /api/jobs/links` and its tests |
| `backend/terrax/api/accounts.py` | The "too large" text |
| `frontend/packages/map/src/savedMap.ts` (new) | Saved form, checks, fresh links |
| `frontend/packages/map/src/layers.ts` | `lost` on `ResultLayer` |
| `frontend/packages/map/src/ResultLayers.tsx`, `MapController.ts`, `MapPanel.tsx` | Text for lost results; view reported and restored |
| `frontend/src/lib/project.ts`, `App.tsx`, `components/account/ProjectsPanel.tsx` | `map` in the project; opening and its question |
| `frontend/tests/savedMap.test.ts` (new), `tests/project.test.ts`, `tests/e2e/projects.spec.ts` (new) | Tests |

---

### Task 1: Which results can I open?

**Files:** Modify `backend/terrax/api/main.py`, `backend/terrax/api/accounts.py`; test `backend/tests/test_accounts.py`

**Produces:** `POST /api/jobs/links`, body `{"ids": [str]}` (at most 500), answer `{"links": {id: token | null}}`

- [x] **Step 1: Write the failing tests** (`test_links_only_for_own_results`): the owner gets a token that opens a picture
  without a session; a friend, a stranger and an unknown or badly formed id all get `null`; after `storage.purge_old()` the
  owner gets `null`; 501 ids give 422. `test_project_too_large`: the 413 text contains "results on the map".
- [x] **Step 2:** Run them. Expected: FAIL (404 or 405 for the call; text missing).
- [x] **Step 3: Implement** with one database query for all ids, `auth.can_read` and `signing.sign("job", id)`. Declare the route
  before `/api/jobs/{job_id}`. The same `null` for "deleted" and "not yours".
- [x] **Step 4:** Run the two test files that touch jobs and accounts, and mypy. Expected: pass. Commit "Say which results can be opened".

### Task 2: The saved form of the map

**Files:** Create `frontend/packages/map/src/savedMap.ts`, `frontend/tests/savedMap.test.ts`; modify `layers.ts`

**Produces:**
```ts
export interface MapPlace { lat: number; lon: number; zoom: number; bearing: number; pitch: number }
export interface SavedMap { layers: ResultLayer[]; compare: ComparePair | null; at: MapPlace | null }
export function saveMap(s: LayerState, at: MapPlace | null): SavedMap | null; // null: no results
export function parseMap(json: unknown): SavedMap | null;                      // null: absent, or no usable result
export function openMap(m: SavedMap, links: Record<string, string | null> | null, own: boolean): LayerState; // links null: server not reached
export const jobIds: (m: SavedMap) => string[];
// layers.ts: ResultLayer gets  lost?: 'expired' | 'unavailable'
```

- [x] **Step 1: Write the failing tests**
  - round trip through JSON keeps order, names, opacity, visibility, shapes, legend, pair and place
  - `saveMap` leaves out `t=` in picture, tile and outline links, and `lost`
  - `parseMap` drops entries with a link to `https://example.org/x.png`, `//example.org/x`, `/api/jobs/<id>/../../x`, or a legend
    colour `url(https://example.org/x)`; keeps the good entry beside them; keeps one of an unknown tool
  - opacity 7 becomes 1; bounds outside ±90/±180 drop the entry; a second entry with the same key is dropped; a pair naming a
    dropped result loses that side, or closes when none is left; a place outside the world becomes `null`
  - `openMap`: a token is added to all three links; `null` gives `lost: 'expired'` (own) or `'unavailable'`; `links === null`
    marks nothing; shapes-only results are never lost; `zoom` is `null`, so nothing moves the map
- [x] **Step 2:** Run `npm test`. Expected: the new file fails.
- [x] **Step 3: Implement.** Keys do not change, so the pair and rerun matching keep working.
- [x] **Step 4:** Run `npm test` and `npm run lint`. Expected: pass. Commit "A saved form of the map".

### Task 3: Projects carry the map

**Files:** Modify `project.ts`, `App.tsx`, `ProjectsPanel.tsx`; test `project.test.ts`, create `tests/e2e/projects.spec.ts`

**Consumes:** Tasks 1 and 2. **Produces:** `Project.map?: SavedMap | null`; `applyProject(p: Project, done: string, own: boolean): Promise<boolean>`

- [x] **Step 1: Write the failing tests**
  - unit: a project without `map` still opens; a broken `map` gives `null` and the rest opens
  - browser, signed in: run two tools, rename one, set opacity and order, save, end the session, open the project: same rows in the
    same order, name and opacity, the same picture on the map; the message says "2 results on the map"
  - file import in the same browser gives the same rows
  - with one result on the map, opening asks; Cancel changes neither map nor reports
  - "Update with current" asks with "The 2 results saved in it will be removed from it." when the map is empty and the project has some
- [x] **Step 2:** Run. Expected: FAIL.
- [x] **Step 3: Implement.** Ask first, then fetch links, then apply everything at once. `own` is `p.access === 'owner'`; a file is
  `false`. The `/api/projects` list does not say how many results a project holds, so "Update with current" reads the project
  when the map is empty.
- [x] **Step 4:** Run `projects`, `accounts`, `phase6` and `layers` specs, `npm test`, lint. Expected: pass. Commit "Projects bring the map back".

### Task 4: Results without a picture

**Files:** Modify `ResultLayers.tsx`, `MapController.ts`, `MapPanel.tsx`; test `projects.spec.ts`

- [x] **Step 1: Write the failing tests**
  - a result deleted on the server (`DELETE /api/jobs/{id}`) after saving: its row shows "No longer on the server. Run it again."
    even while switched off, the other result draws, and no picture of the deleted one is requested
  - a friend opens a shared project: "Its picture is not available: …", shapes are drawn; the friend saves with edit rights; the
    owner opens it and sees the pictures
  - `/api/jobs/links` answering 500: no row is marked
  - an imported file with a link to another address: no request leaves for it
- [x] **Step 2:** Run. Expected: FAIL.
- [x] **Step 3: Implement.** `lost` decides the text and is not asked again; the controller skips the picture of a lost result and
  keeps its shapes. Results without `lost` keep today's check. Without a picture the legend stays, below the message.
- [x] **Step 4:** Run `projects`, `layers` and `compare` specs. Expected: pass. Commit "Say which results have no picture any more".

### Task 5: Where the map was

**Files:** Modify `MapController.ts` (`MapView`, `flyTo`), `MapPanel.tsx`, `App.tsx`; test `projects.spec.ts`

- [x] **Step 1: Write the failing tests:** move, zoom and turn the map, save, reload, open: centre within 0.001°, zoom within 0.01,
  same bearing and pitch; an open Compare comes back with its sides; going to Reports and back does not move the map again.
- [x] **Step 2:** Run. Expected: FAIL.
- [x] **Step 3: Implement.** `MapView` also reports centre, bearing and pitch; the app keeps the latest in a ref. `focus` takes bearing,
  pitch and `jump: true`, and is cleared once used. That also ends the older fault where a place search flew again after Reports.
- [x] **Step 4:** Run `projects`, `place`, `maps`, `mobile` specs. Expected: pass. Commit "Projects remember where the map was".

### Task 6: Guide and full check

- [x] **Step 1:** README: under "Results as layers" replace "The list is not saved …" with how projects keep it, how long pictures
  last, and what people you share with see.
- [x] **Step 2:** Screenshots of the Layers panel with an expired and an unavailable result at 1440 × 900 and Pixel 7, dark and light.
- [x] **Step 3:** Lint, unit tests, build size, mypy, all server tests, the full browser suite. Expected: pass.
- [x] **Step 4:** Commit, then the final review against the Review Focus.
