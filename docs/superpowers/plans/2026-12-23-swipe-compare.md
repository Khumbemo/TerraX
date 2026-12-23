# Swipe compare Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A slider on the map compares two results, or one result with the base map alone.

**Architecture:** The pair being compared is part of the layer list's state, handled by plain functions. A second
`MapController` in a "side" role draws the right half: it sits inside the first map just above its canvas, is cut at the
slider, takes no input and follows the first map in the same frame. `MapCompare.tsx` owns it, the slider and the bar.

**Tech Stack:** React 19, TypeScript, MapLibre GL 6.11.2, node:test, Playwright. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-22-layers-and-swipe-design.md` (section "Compare" and "Corrections from planning Compare")

## Global Constraints

- Branch from `claude/map-centre-1798006255` (Khumbemo/TerraX#115), or from `main` once that is merged. Own pull request.
- No server change. No scientific value, colour or legend changes.
- `window.__terraxMap` stays the first map. The second is `window.__terraxCompareMap`, removed when Compare closes.
- The second map exists only while Compare is open.
- `npm run lint` clean; packages keep their directions (`core` ← `ui` ← `map` ← app).
- The main script stays within 5 kB of 546.2 kB: the map package is loaded separately, so keep Compare in it.
- Existing tests change only where this plan names them.

## Found while planning (measured on the running app)

- Tile results are reported by source name (`tileReporters` in `MapController.ts`), shared by every map on the page. Two maps
  use the same names, so the second would take over the first one's reports and delete them on closing: "Not loading"
  and the switch to a map's second address would stop working. Names need the map's own prefix.
- A second map placed over the first hides its pop-ups, markers and zoom buttons on the right side. Placed directly after
  the first map's canvas (`map.getCanvas().after(el)`) it lies below them.
- `jumpTo` on the first map's `move` and `redraw()` on its `render` kept both maps at 0 px apart over a drag, wheel and
  button zoom; `redraw()` took 1.4 ms (median) and 3.3 ms at most on the build machine's software graphics.
- With `interactive: false` the second canvas is out of the tab order (`tabindex="-1"`).
- `load` may never fire when tiles are blocked. Use `style.load`, as the controller already does.

## Review Focus

- The second map is still loading, or its base map fails: the left result must never show through under the right name.
- Two results in different places: an empty half needs an explanation, not a guess.
- The compared result is removed, updated, replaced by a rerun, or gone from the server while Compare is open.
- The browser takes back a map's graphics, or allows no second map: Compare closes with a message and the first map stays.
- Panels open, close or a tablet turns: the slider stays in the uncovered part and both maps stay aligned.

## File structure

| File | Holds |
|---|---|
| `frontend/packages/map/src/layers.ts` | The pair: `compare` in `LayerState` and its functions |
| `frontend/packages/map/src/MapController.ts` | The "side" role, per-map tile reports, following another map |
| `frontend/packages/map/src/MapCompare.tsx` (new) | Second map, slider, names, bar |
| `frontend/packages/map/src/MapPanel.tsx` | Which results each map draws; shows `MapCompare` |
| `frontend/packages/map/src/ResultLayers.tsx` | Compare button; rows while comparing |
| `frontend/src/App.tsx`, `index.css` | Closing for drawing, phone sheets, styles |
| `frontend/tests/layers.test.ts`, `frontend/tests/e2e/compare.spec.ts` (new) | Tests |

---

### Task 1: The compared pair

**Files:** Modify `packages/map/src/layers.ts`; test `tests/layers.test.ts`.

**Interfaces — Produces:**

```ts
/** Keys of the results on each side; null is the base map alone. Never null on both sides. */
export interface ComparePair { left: string | null; right: string | null }
export interface LayerState { layers: ResultLayer[]; zoom: LatLngBounds | null; compare: ComparePair | null }
export function startCompare(s: LayerState): LayerState;
export function setSide(s: LayerState, side: 'left' | 'right', key: string | null): LayerState;
export function swapSides(s: LayerState): LayerState;
export function closeCompare(s: LayerState): LayerState;   // returns `s` itself when nothing is open
/** The results of a pair; undefined for a base map. */
export function comparedLayers(s: LayerState): { left?: ResultLayer; right?: ResultLayer };
/** Both sides are results and their boxes do not touch. */
export function apart(s: LayerState): boolean;
```

- [x] **Step 1: Write the failing tests** (layers A, B, C with pictures, A on top; S has shapes only)

```ts
test('Compare starts with the top visible result and the next in the list', …)
  // A visible → { left: A, right: B }; only C visible → { left: C, right: A }; none visible → { left: A, right: B }
  // one picture → { left: A, right: null }; S is never chosen; no pictures → compare stays null
test('choosing the other side’s result swaps the two', …)
  // {A,B}: setSide(left, B) → {B,A}; {A,null}: setSide(left, null) → {null,A}; setSide(right, C) on {A,B} → {A,C}
test('a new result closes Compare; an update keeps it', …)
  // addResult(new) → compare null; same key again → same pair; `replaces: B` → pair names the new key
test('removing a compared result leaves the base map on its side, or closes', …)
  // {A,B} remove B → {A,null}; {A,null} remove A → null; remove C → unchanged
test('results in different places are apart', …)
  // boxes [[25,94],[26,95]] and [[10,10],[11,11]] → true; same box → false; one side null → false
```

- [x] **Step 2:** Run `npm test`. Expected: the five fail (functions missing), all others pass.
- [x] **Step 3: Implement.** "Next in the list" wraps to the first other picture. `NO_LAYERS` gets `compare: null`.
      `patchLayer`, `moveLayer`, `renameLayer` and `zoomToLayer` keep the pair. Reuse the existing `overlap`.
- [x] **Step 4:** Run `npm test` and `npm run lint`. Expected: pass.
- [x] **Step 5:** Commit "Keep which two results are compared".

### Task 2: A second map that follows the first

**Files:** Modify `MapController.ts`; create `MapCompare.tsx`; modify `MapPanel.tsx`, `index.css`; test `tests/e2e/compare.spec.ts`.

**Interfaces**
- Consumes: `ComparePair`, `comparedLayers`, `closeCompare`.
- Produces:

```ts
// MapController.ts: a sixth constructor parameter
export type MapRole = 'main' | 'side';
/** Follows another map frame by frame. Returns the function that stops it. */
follow(main: MlMap): () => void;

// MapCompare.tsx
interface Props {
  main: MlMap;                      // the second map's element goes right after main.getCanvas()
  state: MapState;                  // what the right side draws
  layers: LayerState;
  onLayers: (change: (s: LayerState) => LayerState) => void;
}
```

- [x] **Step 1: Write the failing browser tests** in `compare.spec.ts`. Helper `compare(page)`: runs Terrain, then Water & floods
      with their synthetic samples (as `layers.spec.ts` does), and presses `#compare-start` in the Layers panel. Helper
      `sideState(page, expr)`: `mapState` for `__terraxCompareMap`.

```ts
test('each side shows only its own result', …)
  // result picture layers of __terraxMap: only Water; of __terraxCompareMap: only Terrain; both contain tx-outlines layers
test('both maps move as one', …)
  // drag from the right half, wheel, zoom button: getCenter and getZoom equal; drag starts at elementFromPoint = main canvas
test('closing removes the second map and keeps the first', …)
  // #compare-close: canvas.maplibregl-canvas count 2 → 1; __terraxCompareMap undefined; __terraxMap is the same object as before
test('the first map still reports a base map that fails after Compare was closed', …)
  // tiles aborted by route: open and close Compare, pick another base map → .map-status names it
test('the right side is covered until its map is drawn', …)
  // hold the second map's style request: the element at the right half has an opaque background colour, not the left result
```

- [x] **Step 2:** Run the spec. Expected: FAIL, `#compare-start` not found.
- [x] **Step 3: Implement the side role.** `interactive: false`, no attribution, buttons or scale; no test handle on
      `__terraxMap`, no `MAP_READY` event, no click handler; skips framing, padding, pop-ups and all HTML markers (drawing, picked
      point, weather, place and grid labels), which the first map draws above both. Tile report names get a per-map prefix
      in `viaTxr`, `tileReporters` and `tries`; source ids stay as they are, since tests read them.
- [x] **Step 4: Implement `follow`:** `jumpTo` with centre, zoom, bearing, pitch and padding on `move` and `resize` and once at the
      start; `redraw()` on the first map's `render`.
- [x] **Step 5: Implement `MapCompare`** with a fixed cut in the middle: element `.compare-side`
      (`position: absolute; inset: 0; pointer-events: none; background: var(--bg); clip-path: inset(0 0 0 var(--cut))`,
      `aria-hidden`). `MapPanel` keys it by `mapEpoch`, so it is made anew when the first map is.
- [x] **Step 6: `MapPanel`:** while comparing, each map gets its side's result alone, as visible, with its own opacity and
      shapes; everything else in `MapState` is the same for both. The satellite base map is used on both. `onPick` is not passed on.
      The "Result cells" label is hidden.
- [x] **Step 7:** Add the `#compare-start` button ("Compare") beside the "Results" title; it is absent without a picture layer. Add a plain
      `#compare-close` ("Close").
- [x] **Step 8:** Run `compare`, `layers`, `maps`, `place` and `workspace` specs. Expected: pass. Commit "A second map shows the right side".

### Task 3: The slider and the bar

**Files:** Modify `MapCompare.tsx`, `index.css`; test `compare.spec.ts`.

**Interfaces — Produces:** `cutAt(share: number, width: number, insets: Insets): number` in `MapCompare.tsx` — pixels from the map's left
edge, `insets.left + share × (width − insets.left − insets.right)`; share is kept between 0.02 and 0.98.

- [x] **Step 1: Write the failing tests**

```ts
test('the slider is dragged or moved with the arrow keys', …)
  // role=slider "Divider between left and right", aria-valuenow 50; ArrowRight → 52; Home → 2; End → 98; drag to 25 % of the open part → 25 ± 1
  // the clip-path of .compare-side matches the slider's x within 1 px
test('the slider stays in the open part when a panel opens or closes', …)
  // at 50: x is the middle of openMap(page); after #tool-panel-hide it is the middle of the new open part
test('the bar changes, swaps and names the sides', …)
  // selects "Left side" and "Right side" list both results and "Base map only"; Swap exchanges names and map layers
  // choosing the other side's result swaps; tags read "Water · 10 m cells" style: name, then cellSize when the result has tiles
test('results in different places are explained', …)
  // text: "These two results are in different places. Use Zoom to in Layers to see each one."
```

- [x] **Step 2:** Run. Expected: FAIL on the missing slider.
- [x] **Step 3: Implement.** Handle 44 × 44 px, `role="slider"`, step 2, pointer capture; only the handle takes input, so the map can
      be dragged beside the line. The names hang on the line, right-aligned left of it and left-aligned right of it, below the
      search box, each cut off with "…" within its own side. The bar `#compare-bar` lies at the bottom of the open part above the
      scale and credits: two selects, Swap, Close; it wraps on phones. `.map-status` moves above the bar while comparing.
      Opening puts the focus on the handle; closing puts it on the Layers button.
- [x] **Step 4:** Run the spec and `npm run lint`. Expected: pass. Commit "Slider, names and choice of the two sides".

### Task 4: The rest of the app while comparing

**Files:** Modify `ResultLayers.tsx`, `LayersPanel.tsx`, `MapPanel.tsx`, `App.tsx`, `index.css`; tests `compare.spec.ts`, `layers.spec.ts:72`.

**Interfaces — Produces:** `MapPanel` prop `onCompareStart?: () => void`, called after Compare opens.

- [x] **Step 1: Write the failing tests**

```ts
test('the Layers panel follows Compare', …)
  // both compared rows: "Left side" / "Right side", legend and opacity shown; every on/off box disabled; fading the right row changes only __terraxCompareMap
  // hint: "Close Compare to switch results on and off."; after closing, the boxes are as they were before
test('a new result closes Compare, and drawing does too', …)
  // run a third tool → second map gone, its result shown; compare again, Land survey → #draw-start → second map gone
test('clicking the map while comparing opens no place card', …)      // map view: no [data-testid=place-card]; a weather marker on the right half still opens its pop-up
test('a compared result that is gone says so', …)                    // resultGone stubbed: the row shows "No longer on the server. Run it again."
test('Compare closes when the browser gives no second map', …)       // getContext returns null for later canvases: toast, one canvas, first map works
test('phone: Compare lowers the sheets', …)                          // mobile project: Layers sheet closed, tool sheet low, bar and handle in view, no sideways scroll
```

- [x] **Step 2:** Run. Expected: FAIL.
- [x] **Step 3: Implement.** The overlap hint becomes "Overlapping colours mix. Use Compare to read each one." (spec; the text in
      `layers.spec.ts:72` changes with it). `App.tsx` closes Compare when `drawPts` becomes non-null, and in `onCompareStart` closes the place
      card and, when narrow, the Layers sheet, and sets the tool sheet to `low`. A constructor error or `onLost` of the second map
      closes Compare with the toast "Compare closed: this browser could not draw a second map."
- [x] **Step 4:** Run `compare`, `layers`, `mobile`, `boundary` and `earth` specs. Expected: pass. Commit "Layers, drawing and phones while comparing".

### Task 5: Guide and full check

- [x] **Step 1:** README: under "Results as layers" say how to compare, that the two sides show differences to the eye and do not
      measure change, and that pictures without tiles are approximate at their edges.
- [x] **Step 2:** Screenshots at 1440 × 900, 1201 × 800, 1000 × 800 and Pixel 7, dark and light; look at each: the bar covers neither the
      scale nor the credits, and both names can be read.
- [x] **Step 3:** `npm run lint`, `npm test`, `npm run build` (main script ≤ 551.2 kB), the full browser suite (120 today plus the new ones) and
      the server tests. Expected: all pass.
- [x] **Step 4:** Commit, then the final review against the Review Focus above.
