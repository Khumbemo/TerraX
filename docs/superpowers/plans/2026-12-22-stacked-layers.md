# Stacked Result Layers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep every positioned result on the map as a layer that can be shown, hidden, reordered, faded, renamed, zoomed to and removed.

**Architecture:** Pure functions in `lib/layers.ts` hold the list and its rules. `App.tsx` owns the list next to today's `output`. `MapController` draws one group of map layers per visible result, and a new `ResultLayers.tsx` shows the list in the Layers menu.

**Tech Stack:** React 19, TypeScript, MapLibre GL 6.11.2, `node:test` through `tsx`, Playwright. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-22-layers-and-swipe-design.md`. This plan covers its first pull request. Compare gets its own plan.

## Global Constraints

- No server change. No change to how results are computed or reported.
- No Compare button or text in this pull request.
- A new result goes on top and is shown; the other results are switched off.
- The top of the list is the top of the map. Overlays stay below results; boundary, live layers and drawing stay above.
- The list is not saved: reload, ending the session, signing out or changing account empties it. Signing in from guest keeps it.
- Reordering uses buttons only, no dragging.
- Default opacity 0.75, range 0.1–1, step 0.05, as today.
- Run Prettier on new files only. Do not reformat existing files.
- Commits end with the session's prescribed trailer. No pull request or merge without the user's word.

## Review Focus

1. Two different files with the same name in Land survey or Photos: the map must move to the new place, not stay on the old one (Task 1).
2. A layer renamed to nothing, or to a very long name: an empty name keeps the old one, and a long one is cut at 80 characters and does not widen the menu (Tasks 1 and 4).
3. The map is rebuilt after the browser takes its graphics away, or after visiting Reports or Carbon: the layers, their order and opacity come back (Task 2).
4. The base map changes while several layers are shown: the order stays right (Task 2).
5. The server cannot be reached: the layer must not claim that the result is gone (Task 3).

## Files

| File | Responsibility |
|---|---|
| `frontend/src/lib/layers.ts` (new) | Layer type and list rules, no React |
| `frontend/tests/layers.test.ts` (new) | Unit tests for those rules |
| `frontend/src/components/ResultLayers.tsx` (new) | The results list in the Layers menu |
| `frontend/tests/e2e/layers.spec.ts` (new) | Browser tests |
| `frontend/src/components/map/MapController.ts` | Draws one group per visible result |
| `frontend/src/components/MapPanel.tsx` | Passes layers through; hosts `ResultLayers` |
| `frontend/src/App.tsx` | Owns the list |
| `frontend/src/lib/tools/registry.ts`, `components/tools/LandCoverTool.tsx` | `replaces` for a renamed class |
| `frontend/src/lib/api.ts` | `resultGone` |
| `frontend/src/index.css`, `README.md` | Styles; one paragraph |

---

### Task 1: The list and its rules

**Files:** Create `frontend/src/lib/layers.ts`, `frontend/tests/layers.test.ts`. Modify `frontend/src/lib/tools/registry.ts`.

**Interfaces — Produces:**

```ts
export interface ResultLayer {
  key: string; name: string; tool: ToolId; source: string; createdAt: string; // ISO
  visible: boolean; opacity: number; shapes: boolean; // shapes: draw geojson, or the footprint when there is none
  bounds: LatLngBounds; image: ResultImage | null; geojson: FeatureCollection | null;
}
/** layers[0] is the top. zoom: where the map should go; a new array each time it should move. */
export interface LayerState { layers: ResultLayer[]; zoom: LatLngBounds | null }
export const NO_LAYERS: LayerState;
export function resultKey(out: ToolOutput): string | null; // null: has no place on the map
export function addResult(s: LayerState, out: ToolOutput, now: Date): LayerState;
export function patchLayer(s: LayerState, key: string, p: Partial<Pick<ResultLayer, 'visible' | 'opacity' | 'shapes'>>): LayerState;
export function renameLayer(s: LayerState, key: string, name: string): LayerState;
export function moveLayer(s: LayerState, key: string, by: -1 | 1): LayerState; // -1 = up
export function removeLayer(s: LayerState, key: string): LayerState; // the last removal also clears zoom
export function zoomToLayer(s: LayerState, key: string): LayerState;
export function keepsLayers(before: string | null, after: string | null): boolean; // user ids
```

`ToolOutput` gains `/** Key of the layer this result takes the place of (a rerun that only renames classes). */ replaces?: string | null;`

Decisions:

- **Position:** `map.bounds ?? map.image?.bounds`. With none, `resultKey` is `null` and `addResult` returns the same state.
- **Key, with a positioned image:** `image.url` with only its `t` query parameter removed.
- **Key, otherwise:** `` `${tool}:${name}` ``.
- **Name:** `image.label`, or the tool's name for a result without a positioned image.
- **Same key:** replace `image`, `geojson`, `bounds` and `source`. Keep `name`, `opacity`, `visible`, `shapes`, `createdAt` and position. Set a new `zoom` only when the bounds values differ.
- **`replaces` matches a layer:** same as above, and take the new key. A removed or unknown `replaces` adds normally.
- **A removed layer** comes back as new if its tool sends the result again.

- [ ] **Step 1: Write the failing tests** in `layers.test.ts`, with a helper `out(url, extra?)` that builds a Terrain `ToolOutput`.

```ts
const at: LatLngBounds = [[25, 94], [26, 95]];
const A = "/api/jobs/a/artifacts/slope.png?t=1.x";
const B = "/api/jobs/b/artifacts/slope.png?t=1.x";
const add = (s: LayerState, o: ToolOutput) => addResult(s, o, new Date("2026-12-22T14:32:00Z"));

test("a new result goes on top, is shown, and switches the others off", () => {
  const s = add(add(NO_LAYERS, out(A)), out(B));
  assert.deepEqual(s.layers.map((l) => [l.key, l.visible]), [
    ["/api/jobs/b/artifacts/slope.png", true],
    ["/api/jobs/a/artifacts/slope.png", false],
  ]);
});
test("the same result with a new link keeps the user's choices and does not move the map", () => {
  let s = add(NO_LAYERS, out(A));
  const k = s.layers[0].key;
  s = renameLayer(patchLayer(s, k, { opacity: 0.4, visible: false }), k, "Mine");
  const again = add(s, out(A.replace("1.x", "2.y"), { geojson: contours }));
  assert.equal(again.layers.length, 1);
  assert.deepEqual(
    [again.layers[0].name, again.layers[0].opacity, again.layers[0].visible],
    ["Mine", 0.4, false],
  );
  assert.equal(again.layers[0].geojson, contours);
  assert.equal(again.zoom, s.zoom);
});
test("only the token is taken out of the key", () => {
  assert.equal(resultKey(out("/api/x/p.png?bands=1&t=1.x")), "/api/x/p.png?bands=1");
});
test("replaces keeps the place and the choices; an unknown one adds a layer", () => {
  let s = add(add(NO_LAYERS, out(A)), out(B));
  const a = resultKey(out(A))!;
  s = add(patchLayer(s, a, { opacity: 0.3 }), { ...out("/api/jobs/c/artifacts/slope.png"), replaces: a });
  assert.deepEqual(s.layers.map((l) => l.key), ["/api/jobs/b/artifacts/slope.png", "/api/jobs/c/artifacts/slope.png"]);
  assert.equal(s.layers[1].opacity, 0.3);
  assert.equal(add(s, { ...out(A), replaces: "gone" }).layers.length, 3);
});
test("a result without a position adds nothing", () => {
  assert.equal(add(NO_LAYERS, { tool: "carbon", name: "t", markdown: "" }), NO_LAYERS);
});
test("shapes with the same name in another place move the map", () => {
  const s = add(NO_LAYERS, shapes("plot", at));
  const t = add(s, shapes("plot", [[10, 70], [11, 71]]));
  assert.equal(t.layers.length, 1);
  assert.deepEqual(t.zoom, [[10, 70], [11, 71]]);
});
test("names: trimmed, cut at 80 characters, and never empty", () => {
  const s = add(NO_LAYERS, out(A));
  const k = s.layers[0].key;
  assert.equal(renameLayer(s, k, "  ").layers[0].name, s.layers[0].name);
  assert.equal(renameLayer(s, k, ` ${"x".repeat(90)}`).layers[0].name, "x".repeat(80));
});
test("moving past either end changes nothing; removing the last layer clears the zoom", () => {
  const s = add(add(NO_LAYERS, out(A)), out(B));
  const [top, bottom] = s.layers.map((l) => l.key);
  assert.deepEqual(moveLayer(s, top, -1).layers, s.layers);
  assert.deepEqual(moveLayer(s, bottom, 1).layers, s.layers);
  assert.deepEqual(moveLayer(s, bottom, -1).layers.map((l) => l.key), [bottom, top]);
  assert.deepEqual(removeLayer(removeLayer(s, top), bottom), NO_LAYERS);
});
test("zoom to asks again even when the map was already sent there", () => {
  const s = add(NO_LAYERS, out(A));
  const z = zoomToLayer(s, s.layers[0].key);
  assert.deepEqual(z.zoom, at);
  assert.notEqual(z.zoom, s.zoom);
});
test("signing in keeps the layers; signing out or changing account does not", () => {
  assert.equal(keepsLayers(null, "u1"), true);
  assert.equal(keepsLayers("u1", "u1"), true);
  assert.equal(keepsLayers("u1", null), false);
  assert.equal(keepsLayers("u1", "u2"), false);
});
```

- [ ] **Step 2: See them fail.** `cd frontend && npx tsx --test tests/layers.test.ts` → cannot find `../src/lib/layers`.
- [ ] **Step 3: Write `layers.ts`** and add `replaces` to `ToolOutput`.
- [ ] **Step 4: See them pass.** Same command → 10 pass. `npm run lint` → clean.
- [ ] **Step 5: Commit** "Result layers: the list and its rules".

### Task 2: Draw the layers and list them

**Files:** Create `ResultLayers.tsx`, `tests/e2e/layers.spec.ts`. Modify `MapController.ts`, `MapPanel.tsx`, `App.tsx`, `index.css`, `tests/e2e/helpers.ts`, and the layer lookups in `boundary`, `tools`, `upgrades` and `residential.spec.ts`.

**Interfaces**
- Consumes: everything Task 1 produces.
- Produces:
  - `MapState` loses `image`, `geojson` and `bounds`. It gains `layers: ResultLayer[]` and `zoom: LatLngBounds | null`.
  - `LayerVis` loses `image`, `features` and `opacity`.
  - `MapPanel` props `layers: LayerState` and `onLayers: (change: (s: LayerState) => LayerState) => void` replace `image`, `geojson` and `bounds`.
  - `ResultLayers` props `{ layers: ResultLayer[]; onLayers }`.
  - Map ids: `tx-res:<key>:image-r`, `tx-res:<key>:image-outline-line` and `tx-res:<key>:features-{fill,line,point}`. Sources are `tx-res:<key>:image`, `…:image-outline` and `…:features`.
  - Test helper `resultLayerIds(page, suffix: string): Promise<string[]>`: map layer ids starting `tx-res:` and ending with `suffix`, bottom to top.

Decisions:

- **Drawing order:** overlays, then results bottom to top (each picture followed by its own shapes), then boundary, areas, live layers and drawing. Hidden results are not requested in `renderNow`, so the existing clean-up removes them.
- **Shapes:** draw `geojson`, or the footprint when it is `null`, only when `shapes` is on. While a boundary is being drawn, no result shapes are drawn.
- **App:** a `useCallback` `showResult(out)` sets `output` and, when `out` is not `null`, calls `addResult`. Every tool's `onOutput` gets it. `openTool` keeps the layers. `endSession` and a failed `keepsLayers` reset to `NO_LAYERS`.
- **Satellite base and "Result cells":** follow the top visible layer that has an image.
- **List:** a "Results" heading and `ul#result-layers`, with one `li.result-layer[data-key]` per layer. It is absent when there are no layers.
- **Each row:** a checkbox labelled with the name; tool name · source · local time; and a `⋮` button, `aria-expanded`, labelled "More for {name}".
- **`⋮` actions:** real buttons shown in the row, not a floating menu: "Zoom to", "Move up", "Move down", "Rename", "Remove". The move buttons are disabled at the ends.
- **When visible:** opacity slider "Opacity of {name}" (image layers only), legend, ramp, the existing stretched-picture note, and a "Shapes" or "Raster footprint" checkbox.
- **Rename:** a text box in the row. Enter or leaving it saves; Escape cancels.
- **Remove:** focus goes to the next row's checkbox, or to the Layers button when none is left.
- **Two or more visible image layers:** "Overlapping colours mix. Switch one off to read the other."

- [ ] **Step 1: Write the failing browser tests** in `layers.spec.ts`, using the "Try synthetic" buttons.

| Test | Asserts |
|---|---|
| results stay when another tool runs | Terrain then Water: 2 rows, Water first and checked, Terrain unchecked; one `:image-r` id; the visible `.map-legend` matches Water and not "Steep (15–30°)" |
| controls change the map | show both → 2 ids and the overlap line; Move down on Water → ids swap; opacity 0.4 → `raster-opacity` 0.4 on that id only; Rename → new label; Remove → id and row gone |
| contours update one layer | tick `#terrain-contours` → 1 row, and the `:features` source has features; untick "Shapes" → no `:features-line` id, picture still drawn |
| layers survive leaving the map | show both, set an order and opacity, open Reports, return → same ids, order and opacity |
| layers survive a base map change | show both, change `#layers-map-base` to `osm` → same ids in the same order |
| zoom to | pan away, press "Zoom to" → the map's bounds contain the layer's bounds |
| ending the session empties the list | end the session, start again → no `#result-layers` |

- [ ] **Step 2: See them fail.** Run the suite for `layers.spec.ts` → `#result-layers` not found.
- [ ] **Step 3: Implement** the controller, panel, list and App changes above.
- [ ] **Step 4: Point the old lookups at the new ids** with `resultLayerIds`. In `boundary.spec.ts`, use the row's checkbox and slider in place of `#layer-image` and `#layer-opacity`. Do not change expected values.
- [ ] **Step 5: See them pass.** `layers`, `boundary`, `tools`, `upgrades` and `residential` specs → all pass. `npm run lint` and `npm test` → clean.
- [ ] **Step 6: Commit** "Results stay on the map as layers".

### Task 3: Renamed classes and expired results

**Files:** Modify `LandCoverTool.tsx`, `api.ts`, `ResultLayers.tsx`, `layers.spec.ts`. Create `frontend/tests/resultGone.test.ts`.

**Interfaces**
- Consumes: `resultKey`, `ToolOutput.replaces`, `ResultLayers`.
- Produces: `resultGone(url: string): Promise<boolean>` in `api.ts`.

Decisions:

- **Rename:** only a run labelled `'relabel'` sets `replaces`, to the key of the output it refreshes. Classify and boundary reruns do not.
- **`resultGone`:** a GET of the picture with `credentials: 'include'` and `cache: 'no-store'`, dropped once the status is known. `true` only for 404. Any other status or a network failure gives `false`. The route does not take HEAD, and browsers may hold the picture for a day.
- **When:** for each visible image layer when the menu opens, and when a layer is switched on with the menu open.
- **Message, in the row with `role="status"`:** "No longer on the server. Run it again."

- [ ] **Step 1: Write the failing tests.**
  - Unit, with a stubbed `fetch`: 404 → `true`; 200 → `false`; 500 → `false`; rejected → `false`; the request uses `no-store`.
  - Browser: Land cover sample, rename class 1 to "River" → still 1 row, its legend shows "River". Then run with `k` = 3 → 2 rows.
  - Browser: Terrain sample, `DELETE /api/jobs/{id}` from the page, open the menu → the message shows, and Remove works.
- [ ] **Step 2: See them fail** (`resultGone` is not exported; the rename gives 2 rows; no message).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: See them pass**, with the five existing `land cover:` tests.
- [ ] **Step 5: Commit** "Layers: keep one layer per renamed map, and say when a result has expired".

### Task 4: Phone, README and the full check

**Files:** Modify `mobile.spec.ts`, `index.css`, `README.md`.

- [ ] **Step 1: Write the phone test:** Terrain sample, open Layers, rename to 80 × "W" → `document.documentElement.scrollWidth <= innerWidth`, the menu itself has no sideways scroll, and every `⋮` action can be clicked after scrolling to it.
- [ ] **Step 2: Run it**, and fix the styles if it fails: long names wrap with `overflow-wrap: anywhere`, and buttons wrap onto new lines.
- [ ] **Step 3: README:** in the map section, say that results stack under Layers, what can be done with each, that a new result switches the others off, and that a reload empties the list. Update test counts only if the README states a number that has changed.
- [ ] **Step 4: Full check:** `npm run lint`, `npm test`, `npm run build`, the whole Playwright suite, and `pytest` → all pass, apart from tests already marked as skipped.
- [ ] **Step 5: Look at it:** screenshots of the menu with two layers, on desktop and phone, in dark and light themes. Check that the text is readable and nothing overlaps.
- [ ] **Step 6: Commit and push** the branch. Stop there: opening a pull request is the user's call.
