# Map at the Centre Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** With a tool open, the map fills the workspace, with the tool on the left and the layers on the right; on phones
both are sheets over the map.

**Architecture:** One `.map-stage` holds the map (full size) and the tool panel over it. The app works out how much of the
map the panels cover and hands that to MapLibre as padding, so results, searches and pop-ups land in the open part. Below
901 px the same elements become sheets through CSS and one `narrow` flag, so nothing remounts and no tool loses its work.

**Tech Stack:** React 19, TypeScript, MapLibre GL 6.11, plain CSS, Playwright, `tsx --test`.

**Spec:** docs/superpowers/specs/2026-12-23-packages-map-workers-design.md (part 3)

**Builds on:** part 2, separate packages (TerraX pull request 114).

## What you will see

```
Computer (901 px and wider)                 Phone and narrow windows
┌ TERRAX  Tools Reports Settings ────────┐  ┌ TERRAX ───────────┐
├────────────┬───────────────┬───────────┤  │ + [Search] Layers │
│ ← All tools│+ [Search]     │  [Layers] │  │                   │
│ Terrain  ⟨ │-              │ Results   │  │        MAP        │
│ [file]     │               │ ☑ Slope   │  │                   │
│ results    │      MAP      │   legend  │  ├──────  ━━  ───────┤
│ report     │               │ Base map  │  │ ← All tools       │
│ assistant  │               │ Live Earth│  │ Terrain           │
└────────────┴───────────────┴───────────┘  └───────────────────┘
⟨ hides the tool; "Show tool" brings it     The sheet has three heights:
back. Layers opens and closes the right     low, half, full. Layers opens
panel.                                      as a sheet in its place.
```

The front page and the tools without a map (Carbon, Weather) stay exactly as they are.

## Global Constraints

- The front page stays as it is; only the open-tool screens and the map view change.
- Carbon and Weather stay without a map, as now.
- No change to calculations, the API, the database or saved data. No new dependencies.
- Element ids, class names and texts that tests use stay. New texts are in English like the rest of the tool screens.
- Import order stays `core` ← `ui` ← `map` ← `tool-*`; `npm run lint` checks it.
- The map and the open tool stay mounted when a panel hides, the sheet moves or the window crosses 901 px.
- `.tool-panel` gets no `z-index`, `transform`, `filter` or `backdrop-filter`: any of them would trap a tool's full-screen
  windows inside the panel, or put them under the top bar.
- Existing browser tests change only where Task 5 lists it, and keep checking the same behaviour.

**My calls, to accept or change:** tool on the left and layers on the right, as today; the tool panel is
`clamp(420px, 40vw, 600px)` wide, about as now (576 px on a 1440 px screen, 570 today), so tool screens do not reflow; the
Layers panel is 300 px and starts open from 1201 px, and the browser remembers the choice; sheets below 901 px; the sheet
starts at half height; dragging is by its handle only, so scrolling the tool never moves the sheet.

**Tried on the running app on 2026-12-23:** with MapLibre's padding set to the panel sizes, a result's picture landed at
x 624–1096 between panels ending at 592 and starting at 1128, and on a phone wholly above a half-height sheet; the map's
centre did not change. The mock-up also showed the ⓘ map credits hidden under the Layers panel: they must stay reachable.

## Review Focus

- The sheet at full height, or a very low window: the map still finds the result (MapLibre refuses to fit a result when the
  padding is larger than the map).
- Drawing a plot on a phone: the map and the Finish button are both in reach.
- A running analysis or a half-filled form while the panel is hidden, the sheet moves or a tablet is turned: nothing is lost.
- Pop-ups and the map credits beside or under a panel: they stay readable.
- Keyboard and screen reader: the sheet's height can be changed without dragging, and hidden panels cannot take the focus.

## File structure

| File | Holds |
|---|---|
| `frontend/src/lib/workspace.ts` (new) | Plain functions: sheet heights and how much of the map is covered |
| `frontend/src/components/ToolPanel.tsx` (new) | The tool's panel or sheet: hide button, handle, scrolling |
| `frontend/packages/ui/src/useNarrow.ts` (new) | `useNarrow()`: true below 901 px |
| `frontend/packages/map/src/LayersPanel.tsx` (new) | The contents of the Layers panel, moved out of `MapPanel.tsx` (374 lines) |
| `frontend/packages/map/src/MapPanel.tsx`, `MapController.ts` | Take `insets`; the panel's place comes from CSS |
| `frontend/src/App.tsx`, `index.css` | The stage, and the state of both panels |

---

### Task 1: The sums

**Files:** Create `frontend/src/lib/workspace.ts`, `frontend/packages/core/src/insets.ts`. Test: `frontend/tests/workspace.test.ts`.

**Interfaces — produces:**

```ts
// core/insets.ts
export interface Insets { top: number; right: number; bottom: number; left: number }
export const NO_INSETS: Insets;                                   // all 0
// lib/workspace.ts
export type Stop = 'low' | 'half' | 'full';
export function nearestStop(share: number): Stop;                 // share of the stage's height, 0…1
export function stepStop(stop: Stop, by: -1 | 1): Stop;           // stays at the ends
export function stageInsets(o: { narrow: boolean; width: number; height: number;
  tool: number; layers: number; stop: Stop }): Insets;            // tool, layers: covered px, 0 when closed
```

- [x] **Step 1: Write the failing tests**

```ts
test('a sheet settles at the nearest height', () => {
  assert.deepEqual([0.05, 0.29, 0.31, 0.74, 0.76, 1].map(nearestStop), ['low', 'low', 'half', 'half', 'full', 'full']);
  assert.equal(stepStop('low', -1), 'low');
  assert.equal(stepStop('half', 1), 'full');
});
test('the covered part of the map on a wide screen', () => {
  const o = { narrow: false, width: 1440, height: 842, stop: 'half' as const };
  assert.deepEqual(stageInsets({ ...o, tool: 592, layers: 312 }), { top: 0, right: 312, bottom: 0, left: 592 });
  assert.deepEqual(stageInsets({ ...o, tool: 0, layers: 0 }), NO_INSETS);
});
test('a full sheet counts as a half one, so the map can still frame a result', () => {
  const o = { narrow: true, width: 412, height: 700, tool: 412, layers: 0 };
  assert.equal(stageInsets({ ...o, stop: 'half' }).bottom, 350);
  assert.equal(stageInsets({ ...o, stop: 'full' }).bottom, 350);
  assert.equal(stageInsets({ ...o, stop: 'low' }).bottom, 88);
});
test('at least 160 px each way stay open, whatever the window', () => {
  const i = stageInsets({ narrow: false, width: 901, height: 300, tool: 600, layers: 312, stop: 'half' });
  assert.ok(901 - i.left - i.right >= 160);
  const s = stageInsets({ narrow: true, width: 700, height: 200, tool: 700, layers: 0, stop: 'half' });
  assert.ok(200 - s.bottom >= 160);
});
```

- [x] **Step 2:** Run `npx tsx --test tests/workspace.test.ts`. Expected: FAIL, module not found.
- [x] **Step 3: Implement.** Stops are 88 px (72 cut off the name of the tool), 50 % and 100 % of the stage; the borders between them are 0.3 and 0.75. When too
  little stays open, take from `right` first, then `left`, never below 0. 160 px leaves 96 px after the 32 px margin that
  `fitBounds` adds on each side.
- [x] **Step 4:** Run it again. Expected: 4 pass. Run `npm run lint`. Expected: clean.
- [x] **Step 5:** Commit "Work out how much of the map the panels cover".

### Task 2: The map knows what is covered

**Files:** Modify `packages/map/src/MapController.ts`, `MapPanel.tsx`, `src/index.css`. Create `packages/map/src/LayersPanel.tsx`.
Test: `tests/e2e/workspace.spec.ts` (new).

**Interfaces — consumes** `Insets`, `NO_INSETS`. **Produces**, on `MapPanel`:

```ts
insets?: Insets;                       // default NO_INSETS
layersOpen: boolean;                   // the app holds it now
onLayersOpen: (open: boolean) => void;
```

`MapState` gains `insets: Insets`. `LayersPanel` takes what the panel's JSX uses today and keeps every id and class.

- [x] **Step 1: Write the failing test**, `the map keeps its view when the covered part changes`: in the page, read
  `getCenter()` and `getPadding()` through `window.__terraxMap`; open Terrain and run its sample. Assert that padding.left is
  above 400, and that the corners of the result's bounds, through `m.project`, lie between `padding.left` and
  `width − padding.right`. It passes only after Task 3; run it now to see it fail on `padding.left`.
- [x] **Step 2: Move the Layers contents** into `LayersPanel.tsx`; `MapPanel` keeps the button, `#map-cell-size` and the place
  of the panel. Run `npm run lint` and the layer, maps and earth specs. Expected: pass unchanged.
- [x] **Step 3: Apply the insets** in `MapController.update`, before the `fitBounds` block: when they differ from the last ones,
  `map.setPadding(insets)`; if the map is moving and no new result is to be framed, wait for `moveend`, because `setPadding`
  stops a running flight. Give the pop-up the same padding (`Popup` has a `padding` option and `setPadding`).
- [x] **Step 4: Move what sits on the map** with CSS variables that `MapPanel` sets on `.map-container`: `--in-left` for the zoom
  buttons, search box, scale and notices; `--in-right` for the ⓘ credits; `--in-bottom` for everything at the bottom. All
  default to 0 px, so the front page does not move.
- [x] **Step 5:** Run the place, maps, earth, layers and worldmaps specs. Expected: pass.
- [x] **Step 6:** Commit "The map frames results in the part that is not covered".

### Task 3: The tool panel over the map

**Files:** Create `src/components/ToolPanel.tsx`, `packages/ui/src/useNarrow.ts`. Modify `src/App.tsx`, `src/index.css`.
Test: `tests/e2e/workspace.spec.ts`.

**Interfaces — produces:**

```tsx
useNarrow(): boolean                   // matchMedia('(max-width: 900px)'), follows changes
<ToolPanel over={boolean} narrow={boolean} name={string} open={boolean} onOpen={(open: boolean) => void}
  stop={Stop} onStop={(stop: Stop) => void} covered={boolean}>…</ToolPanel>
```

`over` is false for tools without a map: then it renders as a plain block, as today. `covered` is true while the Layers
sheet is open. It holds today's children in today's order: tool, report, results assistant.

- [x] **Step 1: Write the failing tests** (1440 × 1000)
  - `a tool lies over a map that fills the workspace`: `.map-container` starts at x 0, is 1440 px wide and reaches the
    bottom of the window; `.tool-panel` lies on it, 576 px wide; the page itself does not scroll.
  - `hiding the tool keeps its work`: run Terrain's sample, click `#tool-panel-hide`; `.tool-panel` is hidden and
    padding.left is 0; click `#tool-panel-show`; the report is still there and the result was not computed again (count the
    `POST /api/jobs` requests: 1).
  - `the layers panel is beside the map, and its state is remembered`: open Terrain; `#map-layers-panel` is visible and
    taller than 600 px; close it with the Layers button; reload; it stays closed.
  - `map credits and pop-ups stay in the open part`: the ⓘ button's box ends left of the Layers panel; turn on weather
    points with the stubbed response from `earth.spec.ts`, click one near the tool panel; the pop-up starts right of it.
  - `the assistant still covers the whole screen from a tool`: open the results assistant in full; `elementFromPoint` at the
    top bar's centre is inside `.chat-overlay`.
- [x] **Step 2:** Run them. Expected: FAIL on the map's width and the missing ids.
- [x] **Step 3: Implement.**
  - `App.tsx`: wrap map and tool in `.map-stage`, always present so the map never remounts; it is `display: contents` on the
    front page, in Reports and for tools without a map. Notices from the administrators stay above the stage.
  - With a tool on a map, or in the map view, `.terrax-app` is `100dvh` high and the stage takes what the top bar leaves, so
    no fixed 58 px. Remove the `--focus-map` rules.
  - Measure the stage with a `ResizeObserver` and pass `stageInsets(…)` to `MapPanel`.
  - A hidden panel has the `hidden` attribute; the focus goes to `#tool-panel-show`, and back to `#tool-panel-hide`.
  - Layers: `null | boolean` under `layersPanel` with `getJSON`/`setJSON`; `null` means open from 1201 px. The front page
    keeps its own drop-down, closed at the start.
  - Panels over the map use the solid panel colour in both themes, so text never sits on imagery.
  - Tool panel head: `#tool-panel-hide`, label "Hide the tool"; opener: `#tool-panel-show`, text "Show tool".
- [x] **Step 4:** Run `workspace.spec.ts`, including Task 2's test. Expected: pass.
- [x] **Step 5:** Map view: the bar stays, the map fills the rest of the workspace edge to edge, and Layers is the same right
  panel. Run `place.spec.ts`. Expected: pass, full screen included.
- [x] **Step 6:** Commit "The map fills the workspace; the tool and the layers lie over it".

### Task 4: Sheets on phones

**Files:** Modify `src/components/ToolPanel.tsx`, `src/App.tsx`, `packages/map/src/MapPanel.tsx`, `src/index.css`.
Test: `tests/e2e/mobile.spec.ts`.

- [x] **Step 1: Write the failing tests** (Pixel 7)
  - `phone: the tool is a sheet over the map`: at the start the sheet covers half the stage (± 2 px); pressing
    `#sheet-handle` goes half → full → low → half; dragging the handle to 10 % of the height settles at low; Arrow up and
    Arrow down on the handle move one height; the page does not scroll.
  - `phone: a result shows above the sheet`: run Terrain's sample at half and at full height; the result's corners
    project above the half-height line both times.
  - `phone: layers open in the sheet's place`: press Layers; the tool sheet is hidden and cannot take the focus; close with
    Escape; the tool sheet is back at its height and the focus is on the Layers button.
  - `phone: drawing keeps the map and the Finish button in reach`: open Land survey, set the sheet to full, press
    `#draw-start`; the sheet goes to half; tap three points on the open map; `#draw-finish` is in the viewport; press it;
    "Drawn plot" appears.
  - `turning a tablet keeps the work`: run Terrain's sample at 1180 × 820, set the window to 820 × 1180 and back; the
    report stays, with one `POST /api/jobs` in all.
- [x] **Step 2:** Run them. Expected: FAIL, no `#sheet-handle`.
- [x] **Step 3: Implement.** The handle is a 44 px high button labelled "Tool panel height: half" (or low, full), with pointer
  capture and `touch-action: none`; on release `nearestStop` decides. The height changes with a 200 ms transition on
  `height`, none under `prefers-reduced-motion`. Starting to draw turns `full` into `half` and scrolls the sheet to its top,
  where the drawing bar is. The Layers sheet is at most 70 % of the stage, and starts closed. Respect
  `env(safe-area-inset-bottom)`.
- [x] **Step 4:** Run `mobile.spec.ts` with its two existing tests. Expected: pass.
- [x] **Step 5:** Commit "On phones the tool and the layers are sheets over the map".

### Task 5: Existing tests, guide and the whole check

**Files:** Modify `tests/e2e/helpers.ts`, `boundary.spec.ts`, `accounts.spec.ts`, `tools.spec.ts`, `layers.spec.ts`,
`mobile.spec.ts`, `README.md`, and this plan's boxes.

- [x] **Step 1: Helpers.** `openLayers(page)` and `closeLayers(page)` press the Layers button only when needed;
  `openMap(page)` returns the box of the uncovered part from `getPadding()`.
- [x] **Step 2: Allowed changes to existing tests**, nothing else:

| Test | Change |
|---|---|
| Tests that open Layers inside a tool | `openLayers` instead of a click, because the panel may already be open |
| `boundary.spec.ts`, drawing | The same clicks, measured from the uncovered part's corner |
| `accounts.spec.ts:259`, "beside it, on the right" | The uncovered part of the map starts right of the tool |

- [x] **Step 3: README.** In the map section: how to hide the tool, the Layers panel, and the sheets on a phone.
- [x] **Step 4: Look at it.** Screenshots at 1440 × 900, 1201 × 800, 1000 × 800 and Pixel 7, dark and light, for Terrain,
  Forest loss, Residential plot and Land survey while drawing. Expected: no text over imagery, nothing cut off, zoom,
  search, scale and ⓘ all visible. Fix what is not.
- [x] **Step 5: Everything.** `npm run lint`, `npm test`, `npm run build`, the full browser suite (106 pass today, plus the
  new ones) and `pytest`. Expected: all pass, and the main file at most 5 kB above 542.54 kB.
- [x] **Step 6:** Commit "Tests and guide for the new layout".

## Not in this plan

- Swipe compare: it follows on this layout, with its own plan. `.map-stage` is where its second map will go.
- Any change to the front page, Reports, Settings or the top bar. On a phone the top bar takes 140 px, which leaves less room
  for the map; that is worth its own decision.
